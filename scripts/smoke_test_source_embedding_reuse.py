"""Synthetic cache, actual Edge API/runtime and Host adapter tests (no GPU/Docker)."""
import json
import os
from pathlib import Path
import sys
import tempfile
from datetime import datetime, timezone
from types import SimpleNamespace
import uuid
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from src.source_embedding_reuse import GroupEmbedding, ENV, PROTOCOL, validate_accounting
from src.adaptive_runtime import AdaptiveRuntime
from src.adaptive_api import install_adaptive_api
from src.tracking_integration import TrackingIntegration, png_body
from fastapi import FastAPI
from starlette.requests import Request

CROP=np.zeros((8,12,3),np.uint8)
PNG=png_body(CROP)['png_b64']

class Worker:
    def __init__(self):
        # Mirror ReceiverReID: the loaded model belongs to TrackedReID (engine).
        self.engine=SimpleNamespace(model=object());self.calls=0;self.fail=False
    def extract(self,image):
        self.calls+=1
        if self.fail: raise RuntimeError('synthetic failure')
        return np.arange(1,513,dtype=np.float32)


def cache_test():
    w=Worker(); now=[0.]; cache=GroupEmbedding(clock=lambda:now[0]); token=uuid.uuid4().hex
    def provide(target,group=token,png=PNG):
        return cache.prepare(group,'gid',1.,png,target,lambda:w.engine.model)(CROP,w.extract)
    v,hit=provide('c006');assert not hit and w.calls==1
    v[0]=-99
    v,hit=provide('c009');assert hit and w.calls==1 and v[0]==1
    assert not provide('c009')[1] and w.calls==2
    assert not provide('c006',uuid.uuid4().hex)[1] and w.calls==3
    token2=uuid.uuid4().hex;assert not provide('c006',token2)[1];now[0]=31;assert not provide('c009',token2)[1]
    token3=uuid.uuid4().hex;assert not provide('c006',token3)[1];w.engine.model=object();assert not provide('c009',token3)[1]
    token4=uuid.uuid4().hex;provide('c006',token4)
    try: provide('c009',token4,png=PNG+'A')
    except ValueError: pass
    else: raise AssertionError('changed crop accepted')
    assert cache.vector is None
    token5=uuid.uuid4().hex;w.fail=True
    try: provide('c006',token5)
    except RuntimeError: pass
    else: raise AssertionError('failed extraction accepted')
    assert cache.vector is None
    print('[PASS] group isolation, copy safety, duplicates, expiry, model change, changed crop and inference failure')


def fixture_runtime(w):
    # Real AdaptiveRuntime / decide_sharing / dispatch_decision, synthetic fresh monitor data and send.
    received=[]; cfg={'cpu':10.,'healthy':True}
    def fetch(url,camera):
        stamp=datetime.now(timezone.utc).isoformat()
        return dict(camera=camera,stale=False,process=dict(camera=camera,sampled_at_utc=stamp,
            process_cpu_capacity_percent=cfg['cpu'] if camera=='c007' else 10.,process_rss_budget_percent=10.,queue_depth=0),
            peers={c:dict(camera=c,stale=False,sampled_at_utc=stamp,http_healthy=cfg['healthy'],http_probe_latency_ms=1.) for c in ('c006','c009')},reid=dict(model_ready=True))
    def send(source,target,gid,event_time,**kw):
        eid=uuid.uuid4().hex; received.append((target,kw['mode'],np.asarray(kw['embedding']).copy() if 'embedding' in kw else None))
        return dict(event_id=eid,payload_bytes=100,response=dict(accepted=True,event_id=eid,camera=target,mode=kw['mode']))
    runtime=AdaptiveRuntime('c007','http://source',{'c006':'http://c006','c009':'http://c009'},send=send)
    runtime._fetch=fetch
    app=FastAPI();install_adaptive_api(app,'c007',w,runtime=runtime)
    routes={r.path:r.endpoint for r in app.routes if hasattr(r,'endpoint')}
    request=Request({'type':'http','client':('127.0.0.1',1234),'headers':[]})
    from src.adaptive_api import AdaptiveRequest
    def call(body): return routes['/handoff/adaptive'](AdaptiveRequest(**body),request)
    return call,received,cfg,routes,request


def api_test():
    w=Worker();call,received,cfg,routes,req=fixture_runtime(w)
    assert routes['/handoff/reuse-capability'](req)==dict(camera='c007',protocol=PROTOCOL)
    def pair(modes,enabled=True):
        token=uuid.uuid4().hex if enabled else None; base=dict(png_b64=PNG,global_id='gid',event_time=1.)
        if enabled: base['reuse_group']=token
        results=[]; before=w.calls
        for target,bandwidth,cpu,healthy in zip(('c006','c009'),*zip(*modes)):
            cfg.update(cpu=cpu,healthy=healthy)
            row=call(dict(base,target_camera=target,bandwidth_mbps=bandwidth))
            validate_accounting(row,enabled,token);results.append((row['decision']['mode'],row['source_reid_calls'],row['source_embedding_reuse_hits']))
        assert w.calls-before==sum(r[1] for r in results)
        return results
    normal=(None,10.,True); low=(2.,10.,True); jpeg=(30.,95.,True); defer=(None,10.,False)
    assert pair([normal,normal],False)==[('float32',1,0),('float32',1,0)]
    assert pair([normal,normal])==[('float32',1,0),('float32',0,1)]
    assert np.array_equal(received[-2][2],received[-1][2])
    assert pair([low,normal])==[('int8',1,0),('float32',0,1)]
    assert pair([normal,jpeg])==[('float32',1,0),('jpeg',0,0)]
    assert pair([jpeg,normal])==[('jpeg',0,0),('float32',1,0)]
    assert pair([defer,normal])==[('defer',0,0),('float32',1,0)]
    assert pair([jpeg,jpeg])==[('jpeg',0,0),('jpeg',0,0)]
    assert pair([defer,defer])==[('defer',0,0),('defer',0,0)]
    print('[PASS] real policy/runtime/API with synthetic resources: off/on, Float32/Int8, JPEG both orders, Defer, worker-call parity')


def host_test():
    a=SimpleNamespace(adaptive_target='both',adaptive_bandwidth_mbps=None,adaptive_ttl=15.,adaptive_threshold=.4,reid_interval=10)
    old=os.environ.get(ENV)
    try:
        with tempfile.TemporaryDirectory() as d:
            for enabled in (False,True):
                os.environ[ENV]=str(int(enabled));w=Worker();call,received,cfg,routes,req=fixture_runtime(w)
                class Relay:
                    def __init__(self,c): self.c=c;self.requests=[]
                    def call(self,p,b=None):
                        self.requests.append((p,b))
                        if p=='/reset':return {}
                        if p=='/identities':return []
                        if p=='/handoff/reuse-capability':return dict(camera='c007',protocol=PROTOCOL)
                        if p=='/handoff/adaptive':return call(b)
                        raise AssertionError(p)
                    def close(self):pass
                out=Path(d)/str(enabled);x=TrackingIntegration(out,a,Relay,preflight=lambda _:None)
                try:
                    assert len(x.source(1,10,1.,CROP))==(1 if enabled else 2)
                    assert len(x.source(1,20,2.,CROP))==(1 if enabled else 2)
                    x.finish()
                finally:x.close()
                s=json.loads((out/'adaptive_summary.json').read_text());assert s['handoff_attempts']==4 and s['source_reid_calls']==w.calls==(2 if enabled else 4)
                assert s['source_embedding_reuse_hits']==(2 if enabled else 0) and s['source_reuse_enabled'] is enabled
                bodies=[b for p,b in x.relays['c007'].requests if p=='/handoff/adaptive']
                if enabled:assert bodies[0]['reuse_group']==bodies[1]['reuse_group']!=bodies[2]['reuse_group']==bodies[3]['reuse_group']
                else:assert all('reuse_group' not in b for b in bodies)
    finally:
        if old is None:os.environ.pop(ENV,None)
        else:os.environ[ENV]=old
    print('[PASS] Host adapter opt-in, unique group IDs, real API accounting and baseline behavior')

def comparison_test():
    from smoke_test_active_camera_selection import run, write_csv, fixture
    from src.fixed_gt_opportunities import build
    from compare_source_embedding_reuse import compare
    old=os.environ.get(ENV)
    os.environ[ENV]='0'
    try:
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); m,ctx=fixture();model=root/'model.json';model.write_text(json.dumps(m));gt=root/'gt'
            for c,frame in [('c007',1455),('c006',1457),('c009',1457)]:
                write_csv(gt/c/'gt'/'gt.txt',[[frame,1,0,0,10,10,1]])
            sh,_=run(root,'shadow',model,ctx); fixed=build(sh,gt)
            pair=[]
            for enabled in (False,True):
                out,_=run(root,'active',model,ctx,stationary=True,name=str(enabled));pair.append(out)
                p=out/'adaptive_tracking.jsonl';rows=[json.loads(line) for line in p.read_text().splitlines()];token=uuid.uuid4().hex
                rows[0]['source_reuse_enabled']=enabled
                i=0
                for row in rows:
                    if row['kind']=='handoff':
                        r=row['result'];r['decision']['mode']='float32'; r['source_reid_calls']=int(not enabled or i==0);r['source_reid_ms']=float(r['source_reid_calls']);r['source_embedding_reuse_hits']=int(enabled and i==1);r['source_reuse_enabled']=enabled;r['source_reuse_group']=token if enabled else None;row['host_roundtrip_ms']=2.;i+=1
                assert i==2
                p.write_text('\n'.join(map(json.dumps,rows))+'\n')
                p=out/'adaptive_summary.json';s=json.loads(p.read_text());s.pop('mode_jpeg');s.update(mode_float32=2,source_reid_calls=1 if enabled else 2,source_embedding_reuse_hits=int(enabled),source_reuse_enabled=enabled,target_local_reid_calls=0,unmatched=0);p.write_text(json.dumps(s))
                write_csv(out/'performance.csv',[['camera','frame_id','tracking_ms','decode_ms','tracked_objects','gpu_allocated_mb','gpu_reserved_mb'],['c007',1455,1,1,1,1,1],['c006',1457,1,1,1,1,1],['c009',1457,1,1,1,1,1]])
            result=compare(*pair,gt,fixed);assert result['development_parity_pass'] and result['actual_source_reid_reduction']==1
            assert result['first_recovery_changes']['retained']==2
            p=pair[1]/'adaptive_summary.json';s=json.loads(p.read_text());s['source_embedding_reuse_hits']=0;p.write_text(json.dumps(s))
            try:compare(*pair,gt,fixed)
            except ValueError as e:assert 'reuse summary/log mismatch' in str(e)
            else:raise AssertionError('incorrect reuse accounting accepted')
    finally:
        if old is None:os.environ.pop(ENV,None)
        else:os.environ[ENV]=old
    print('[PASS] fixed GT and event parity comparator, mismatched counters rejected')

if __name__=='__main__':
    cache_test();api_test();host_test();comparison_test();print('[OK] Source embedding reuse smoke tests passed')
