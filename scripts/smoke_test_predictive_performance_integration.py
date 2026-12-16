"""Joint scheduler/reuse/cache regression using actual API/runtime and synthetic transport."""
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from src.tracking_integration import TrackingIntegration
from src.source_embedding_reuse import ENV, PROTOCOL
from src.resource_snapshot_cache import summarize_handoffs
from smoke_test_source_embedding_reuse import Worker, fixture_runtime
from smoke_test_camera_selection import fixture, at
from analyze_predictive_handoff import load, audit_source_reuse
from analyze_predictive_active import audit


def reject(fn, message):
    try: fn()
    except (RuntimeError, ValueError): return
    raise AssertionError(message)


def main():
    with tempfile.TemporaryDirectory() as d, patch.dict(os.environ,{ENV:'1','MULTIEDGE_RESOURCE_CACHE':'1'}):
        root=Path(d); model,ctx=fixture(); path=root/'model.json';path.write_text(json.dumps(model))
        crop=np.zeros((50,60,3),np.uint8)
        def setup(name,schedule='predictive',selection='broadcast'):
            w=Worker(); call,received,cfg,_,_=fixture_runtime(w)
            class Relay:
                def __init__(self,c): self.c=c;self.requests=[]
                def close(self): pass
                def call(self,p,b=None):
                    self.requests.append((p,b))
                    if p=='/reset':return {}
                    if p=='/identities':return []
                    if p=='/handoff/reuse-capability':return dict(camera='c007',protocol=PROTOCOL)
                    if p=='/handoff/adaptive':return call(b)
                    raise AssertionError(p)
            args=SimpleNamespace(camera_model=path,camera_context=ctx,camera_selection=selection,
                handoff_schedule=schedule,predictive_policy='v2',adaptive_target='both',
                adaptive_bandwidth_mbps=None,adaptive_ttl=15.,adaptive_threshold=.4,reid_interval=10)
            x=TrackingIntegration(root/name,args,Relay,preflight=lambda _:None)
            return x,w,cfg
        def observe(x,f,box,valid=True):
            x.observe_source(1,f,box,1920,1080)
            return x.observe_predictive(1,f,at(f),box,1920,1080,valid) if x.predictive else x.due(1,f)
        for selection in ('broadcast','active'):
            for schedule,expected in [('fixed',5),('shadow',5),('predictive',3)]:
                x,w,cfg=setup(selection+'-'+schedule,schedule,selection)
                try:
                    for j in range(41):
                        f=1451+j
                        if observe(x,f,(900,440,960,550)):x.source(1,f,at(f),crop)
                    x.finish()
                finally:x.close()
                rows,start,s=load(x.output); c=audit_source_reuse(rows,start,s)
                assert s['handoff_attempts']==2*expected and w.calls==c['source_reid_calls']==expected
                assert c['source_embedding_reuse_hits']==expected
                r=summarize_handoffs(rows,expected_enabled=True)
                # Actual monotonic age can expire on a slow runner; exact hits not a timing test.
                assert r['receiver_fetch_calls']==2*expected and r['total_fetch_calls']==4*expected-r['hits']
                if schedule!='shadow':assert audit(rows,start,s)['actual_opportunities']==expected
                bad=deepcopy(rows); h=[r for r in bad if r['kind']=='handoff']; h[1]['result']['source_reuse_group']='0'*32
                reject(lambda:audit_source_reuse(bad,start,s),'cross-group hit accepted')
                bad=deepcopy(s);bad['source_embedding_reuse_hits']+=1
                reject(lambda:audit_source_reuse(rows,start,bad),'bad hit summary accepted')
        print('[PASS] Fixed/Shadow/v2 with both camera modes, actual runtime, reuse ON and resource cache ON')
        x,w,cfg=setup('narrowed',selection='active')
        try:
            for j in range(5):
                f=1451+j; box=(1370+j*20,440,1430+j*20,550)
                if observe(x,f,box,j==4):x.source(1,f,at(f),crop)
            x.finish()
        finally:x.close()
        rows,start,s=load(x.output);h=[r for r in rows if r['kind']=='handoff']
        assert len(h)==1 and h[0]['target']=='c009' and w.calls==1 and s['source_embedding_reuse_hits']==0
        assert x.predictive.tracks[1]['actual'].get('c006') is None
        assert audit(rows,start,s)['actual_costs']['source_reid_calls']==1
        print('[PASS] narrowed dispatch, no false ACK or reuse for excluded target')
        x,w,cfg=setup('failed-health')
        try:
            f=1451;assert observe(x,f,(900,440,960,550))
            cfg['healthy']=False;x.source(1,f,at(f),crop)
            assert w.calls==0 and all(r['outcome']=='deferred' for r in x.predictive.tracks[1]['actual'].values())
            cfg['healthy']=True
            for j in range(1,11):
                f=1451+j;gate=observe(x,f,(900,440,960,550))
                if gate:x.source(1,f,at(f),crop)
            assert w.calls==1 # no suppression based on deferred ACK
            x.finish()
        finally:x.close()
        rows,start,s=load(x.output);assert audit(rows,start,s)['actual_costs']['accepted']==2
        print('[PASS] deferred delivery cannot refresh predictive cache; later valid dispatch recovers')
        x,w,cfg=setup('invalid-gate',selection='active')
        try:
            f=1451;assert observe(x,f,(900,440,960,550))
            reject(lambda:x.source(1,f+1,at(f+1),crop),'mismatched gate dispatched')
            assert not any(p=='/handoff/adaptive' for p,b in x.relays['c007'].requests)
            reject(x.finish,'unfinished gate accepted')
        finally:x.close()
        print('[PASS] mismatched or incomplete dispatch rejected before transmission')
    matrix_test()
    print('[OK] Predictive/performance integration smoke tests passed')

def matrix_test():
    import base64
    from src.fixed_gt_opportunities import build, clock
    from smoke_test_active_camera_selection import write_csv, run as reference_run
    import run_integrated_validation as runner
    with tempfile.TemporaryDirectory() as d:
        root=Path(d);m,ctx=fixture();model=root/'model.json';model.write_text(json.dumps(m));gt=root/'gt'
        for c,f in [('c007',1455),('c006',1457),('c009',1457)]:
            write_csv(gt/c/'gt'/'gt.txt',[[f,1,0,0,10,10,1]])
        with patch.dict(os.environ,{ENV:'0','MULTIEDGE_RESOURCE_CACHE':'0'}):
            ref,_=reference_run(root,'shadow',model,ctx,stationary=True)
        fixed=root/'fixed.json';fixed.write_text(json.dumps(build(ref,gt)))
        runs=root/'results/adaptive_tracking';runs.mkdir(parents=True)
        def fake_tracking(args,name):
            def arg(k):return args[args.index(k)+1]
            w=Worker();call,_,_,_,_=fixture_runtime(w);events={};ids={}
            class Relay:
                def __init__(self,c):self.c=c
                def close(self):pass
                def call(self,p,b=None):
                    if p=='/reset':return {}
                    if p=='/identities':return list(ids.get(self.c,{}).values())
                    if p=='/handoff/reuse-capability':return dict(camera='c007',protocol=PROTOCOL)
                    if p=='/handoff/adaptive':
                        r=call(b);events.setdefault(b['target_camera'],r);return r
                    if p=='/reid/local':return dict(camera=self.c,embedding_b64=base64.b64encode(np.ones(512,dtype='<f4').tobytes()).decode())
                    if p=='/match':
                        r=events[self.c];row=dict(camera=self.c,local_id=b['local_id'],matched=True,event_id=r['transmission']['event_id'],global_id=r['global_id'],source_camera='c007',similarity=.8)
                        ids.setdefault(self.c,{})[b['local_id']]=dict(row,assigned_time=b['event_time']);return row
                    raise AssertionError(p)
            a=SimpleNamespace(adaptive_target='both',adaptive_bandwidth_mbps=None,adaptive_ttl=15.,adaptive_threshold=.4,reid_interval=10,reid_history=5,camera_selection=arg('--camera-selection'),camera_model=model,camera_context=ctx,start=145.,end=195.,benchmark=True,web_preview=False,imgsz=640,conf=.25,handoff_schedule=arg('--handoff-schedule'),predictive_policy='v2' if '--predictive-policy' in args else 'v1')
            out=runs/name;x=TrackingIntegration(out,a,Relay,preflight=lambda _:None);crop=np.zeros((50,60,3),np.uint8)
            track=[['camera','frame_id','global_time','local_id','x1','y1','x2','y2']]
            perf=[['camera','frame_id','tracking_ms','decode_ms','tracked_objects','gpu_allocated_mb','gpu_reserved_mb']]
            try:
                for j in range(41):
                    f=1455+j;t=at(f);box=(900,440,960,550);x.observe_source(1,f,box,1920,1080)
                    gate=x.observe_predictive(1,f,t,box,1920,1080,True) if x.predictive else x.due(1,f)
                    if gate:x.source(1,f,t,crop)
                    track.append(['c007',f,round(t,3),1,0,0,10,10]);perf.append(['c007',f,1,1,1,1,1])
                    if j==0:
                        for c in ('c006','c009'):
                            tf=1457;tt=clock(ctx,c,tf);x.match(c,20,tf,tt,x.extract(c,crop))
                            track.append([c,tf,round(tt,3),20,0,0,10,10]);perf.append([c,tf,1,1,1,1,1])
                x.finish()
            finally:x.close()
            write_csv(out/'tracking_results.csv',track);write_csv(out/'performance.csv',perf)
        calls=[]
        def cmd(args,env=None,capture=False):
            if args[:2]==['git','branch']:return 'integration/predictive-performance\n'
            if args[:2]==['git','diff']:return ''
            if 'printenv' in args:return '\n'.join(runner.ENV[k] for k in args[args.index('printenv')+1:])+'\n'
            if 'scripts/track_multicam_online.py' in args:
                name=f'fixture-{len(calls)}';calls.append(name);fake_tracking(args,name);return None
            if 'scripts/network_emulation.py' in args:return None
            raise AssertionError(args)
        configs={c:dict(profile='t2',model_sha256='synthetic',openvino_version='synthetic',effective={'INFERENCE_NUM_THREADS':2,'NUM_STREAMS':1,'INFERENCE_PRECISION_HINT':'float32','PERFORMANCE_HINT':'LATENCY'},property_errors={}) for c in runner.CAMERAS}
        before={k:os.environ.get(k) for k in runner.ENV}
        with patch.multiple(runner,ROOT=root,cmd=cmd,warm=lambda:None,snapshots=lambda *a:configs,fingerprint=lambda:'fixture'):
            matrix=root/'matrix';out=root/'analysis';runner.run(matrix,fixed,model,gt);r=runner.analyze(matrix,out,fixed,gt)
            assert r['workload_comparability_pass'] and r['verified_recovery_no_loss_all_pairs']
            assert r['runs']['A']['counts']['attempts']==10 and r['runs']['D2']['counts']['attempts']==6
            assert r['runs']['D2']['actual_costs']['source_embedding_reuse_hits']==3
            assert r['runs']['D2']['fixed_gt']['overall']['verified_correct_any']==2
            assert (out/'integration_overview.csv').is_file()
        assert before=={k:os.environ.get(k) for k in runner.ENV}
    print('[PASS] four-case runner, environment restore, raw GT/route/cache accounting and integrated comparison on synthetic fixtures')

if __name__=='__main__':main()
