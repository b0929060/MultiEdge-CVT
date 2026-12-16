"""Deterministic cache, actual runtime/API, telemetry and strict accounting tests."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
import uuid
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from src.resource_snapshot_cache import SourceResourceCache, ENV, TTL_MS, summarize_handoffs


def data(camera, stamp, healthy=True, ready=True):
    return dict(camera=camera,stale=False,process=dict(camera=camera,sampled_at_utc=stamp.isoformat(),process_cpu_capacity_percent=10.,process_rss_budget_percent=10.,queue_depth=0),reid=dict(model_ready=ready),peers={c:dict(camera=c,stale=False,http_healthy=healthy,sampled_at_utc=stamp.isoformat(),http_probe_latency_ms=1.) for c in ('c006','c009')})


def cache_test():
    now=[0.]; utc=[datetime.now(timezone.utc)]; cache=SourceResourceCache(True,clock=lambda:now[0],utc_clock=lambda:utc[0]);calls=[];snapshot=[data('c007',utc[0])]
    def fetch(url,camera):calls.append(camera);return deepcopy(snapshot[0]) if camera=='c007' else data(camera,utc[0])
    accepted=dict(outcome='accepted',monitoring_errors=[],decision=dict(mode='float32'))
    def request(token,target,*,eligible=True,row=accepted):
        cache.begin(token,'gid',1.,target,eligible=eligible)
        r=cache.fetch_source(fetch,'http://source','c007',target,5.);cache.fetch_receiver(fetch,'http://'+target,target);a=cache.audit();cache.finish(row);return r,a
    def pair(second_time=.05,change=None,row=accepted):
        now[0]=0;token=uuid.uuid4().hex;snapshot[0]=data('c007',utc[0]);r,a=request(token,'c006',row=row);assert a['source_fetch_calls']==1
        now[0]=second_time
        if change:change()
        return request(token,'c009')
    assert pair()[1]['source_status']=='hit';assert calls==['c007','c006','c009']
    assert pair(.101)[1]['reason']=='expired'
    assert pair(-.001)[1]['reason']=='expired'
    assert pair(row=dict(accepted,outcome='deferred'))[1]['source_status']=='miss'
    assert pair(row=dict(accepted,monitoring_errors=['receiver failed']))[1]['source_status']=='miss'
    assert pair(row=dict(accepted,decision={'mode':'jpeg'}))[1]['source_status']=='miss'
    assert pair(change=lambda:utc.__setitem__(0,utc[0]+timedelta(seconds=6)))[1]['reason']=='snapshot_not_fresh_or_ready'
    now[0]=0;snapshot[0]=data('c007',utc[0]);snapshot[0]['peers']['c009']['http_healthy']=False
    token=uuid.uuid4().hex;request(token,'c006');assert request(token,'c009')[1]['reason']=='snapshot_not_fresh_or_ready'
    snapshot[0]=data('c007',utc[0]);token=uuid.uuid4().hex;r,a=request(token,'c006');r['process']['camera']='bad';assert request(token,'c009')[0]['process']['camera']=='c007'
    assert request(token,'c009')[1]['source_status']=='bypass'
    token=uuid.uuid4().hex;request(token,'c006');assert request(token,'c006')[1]['source_status']=='bypass'
    token=uuid.uuid4().hex;request(token,'c006');assert request(uuid.uuid4().hex,'c009')[1]['source_status']=='miss'
    token=uuid.uuid4().hex;request(token,'c006',eligible=False);assert request(token,'c009')[1]['source_status']=='miss'
    cache.enabled=False;token=uuid.uuid4().hex;assert request(token,'c006')[1]['source_status']=='bypass' and request(token,'c009')[1]['source_fetch_calls']==1
    print('[PASS] bounded TTL, donor acceptance, stale/health/clock guards, group and target isolation, copy safety, disabled/ineligible bypass')


def runtime_test():
    from src.adaptive_runtime import AdaptiveRuntime
    from src.adaptive_api import install_adaptive_api, AdaptiveRequest
    from src.tracking_integration import png_body
    from fastapi import FastAPI
    from starlette.requests import Request
    import numpy as np
    from types import SimpleNamespace
    from src.edge_timing import timed
    crop=np.zeros((8,12,3),np.uint8);png=png_body(crop)['png_b64'];calls=[];fail=[False];deliver=[True];busy=[False]
    worker=SimpleNamespace(engine=SimpleNamespace(model=object()),extract=lambda x:np.arange(1,513,dtype=np.float32))
    def send(source,target,gid,event_time,**kw):
        eid=uuid.uuid4().hex
        return dict(event_id=eid,payload_bytes=100,response=dict(accepted=deliver[0],event_id=eid,camera=target,mode=kw['mode']))
    @timed('resource_fetch')
    def fetch(url,camera):
        calls.append(camera)
        if fail[0] and camera=='c009':raise OSError('simulated peer down')
        d=data(camera,datetime.now(timezone.utc));d['process']['process_cpu_capacity_percent']=95. if camera=='c007' and busy[0] else 10.;return d
    runtime=AdaptiveRuntime('c007','http://source',{'c006':'http://c006','c009':'http://c009'},send=send);runtime._fetch=fetch;runtime.resource_cache=SourceResourceCache(True)
    app=FastAPI();install_adaptive_api(app,'c007',worker,runtime=runtime);fn=next(r.endpoint for r in app.routes if r.path=='/handoff/adaptive');req=Request({'type':'http','client':('127.0.0.1',1234),'headers':[]})
    def pair(bw=None,before_second=None):
        token=uuid.uuid4().hex;rows=[];calls.clear()
        for target in ('c006','c009'):
            if target=='c009' and before_second:before_second()
            r=fn(AdaptiveRequest(png_b64=png,global_id='gid',event_time=1.,target_camera=target,bandwidth_mbps=bw,reuse_group=token),req)
            rows.append(dict(kind='handoff',target=target,frame_id=10,local_id=1,result=r))
        return rows
    rows=pair();a=summarize_handoffs(rows,expected_enabled=True);assert a['hits']==1 and a['total_fetch_calls']==3 and calls==['c007','c006','c009'];assert [x['result']['source_reid_calls'] for x in rows]==[1,0]
    for bad in ('age','receiver','donor','group','missing'):
        b=deepcopy(rows);r=b[1]['result'];m=r['resource_cache']
        if bad=='age':m['source_age_ms']=TTL_MS+1
        elif bad=='receiver':m['receiver_fetch_calls']=0
        elif bad=='donor':m['donor_target']='c009'
        elif bad=='group':b[1]['frame_id']=20
        else:r.pop('resource_cache')
        try:summarize_handoffs(b,expected_enabled=True)
        except ValueError:pass
        else:raise AssertionError('invalid audit accepted: '+bad)
    rows=pair(before_second=lambda:fail.__setitem__(0,True));assert rows[1]['result']['outcome']=='deferred' and calls==['c007','c006','c009'];fail[0]=False
    for bw,mode in [(2.,'int8'),(30.,'jpeg')]:
        busy[0]=True;rows=pair(bw);assert all(x['result']['decision']['mode']==mode and x['result']['resource_cache']['source_status']=='bypass' for x in rows);assert len(calls)==4
    busy[0]=False;deliver[0]=False;rows=pair();assert len(calls)==4 and rows[1]['result']['resource_cache']['source_status']=='miss';deliver[0]=True
    runtime.resource_cache.enabled=False;rows=pair();assert summarize_handoffs(rows,expected_enabled=False)['total_fetch_calls']==4
    print('[PASS] installed runtime/API, actual policy Float32/Int8/JPEG/Defer, receiver failure overrides cache, accounting rejects corruption')


def analyzer_test():
    from analyze_edge_timing import read_edge
    from analyze_performance import stats
    # minimal two-target group, 1 actual model inference, one source resource hit
    token=uuid.uuid4().hex;group=uuid.uuid4().hex
    from src.resource_snapshot_cache import VERSION
    def audit(hit,target):
        return dict(version=VERSION,enabled=True,eligible=True,ttl_ms=TTL_MS,source_status='hit' if hit else 'miss',reason='same_group_fresh_source' if hit else 'first_or_no_donor',source_fetch_calls=0 if hit else 1,receiver_fetch_calls=1,source_age_ms=10. if hit else None,donor_target='c006' if hit else None)
    logs=[dict(kind='handoff',target=c,frame_id=1,local_id=1,result=dict(target_camera=c,source_reuse_enabled=True,source_reuse_group=group,bandwidth_source='unknown',outcome='accepted',monitoring_errors=[],decision={'mode':'float32'},resource_cache=audit(i,c))) for i,c in enumerate(('c006','c009'))]
    model=['worker_extract','worker_queue_wait','model_extract','preprocess','model_inference','postprocess'];source=['runtime_handoff','resource_fetch','policy_decision','reuse_prepare','reuse_provider','dispatch','resource_cache_lookup']
    with tempfile.TemporaryDirectory() as d:
        run=Path(d);folder=run/'edge_timing';folder.mkdir();(folder/'manifest.json').write_text(json.dumps(dict(schema=1,completed=True,run=run.name,session=token)))
        (run/'adaptive_tracking.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in logs))
        def row(c,ep,labels):return dict(schema=1,session=token,camera=c,endpoint=ep,request_id=uuid.uuid4().hex,status=200,error=False,open_scopes=0,total_ms=20.,response_start_ms=19.,spans=[dict(path=k,inclusive_ms=.1,exclusive_ms=.1,error=False) for k in labels])
        items={'c007':[row('c007','/handoff/adaptive',source+['resource_fetch']+model),row('c007','/handoff/adaptive',source)],'c006':[row('c006','/reid/local',model),row('c006','/match',[]),row('c006','/handoff/multi',[])],'c009':[row('c009','/handoff/multi',[])]}
        def save():
            for c,rs in items.items():(folder/(c+'.jsonl')).write_text(''.join(json.dumps(x)+'\n' for x in rs))
        save();p=dict(metadata=dict(source_reuse_enabled=True,mode_float32=2,handoff_attempts=2,outcome_accepted=2,source_reid_calls=1,target_local_reid_calls=1),matches={'c006':{'attempts':1}},route_counts={'c006':{'transmissions':1},'c009':{'transmissions':1}},host_profile={'phases':{f'root > rpc:{c}:{ep}':{'inclusive':stats([25.]*n)} for c,ep,n in [('c007','/handoff/adaptive',2),('c006','/reid/local',1),('c006','/match',1)]}})
        r=read_edge(run,p);from compare_resource_cache import fetch_metrics
        assert fetch_metrics(r,summarize_handoffs(logs))['fetch']['count']==3
        # Same aggregate count, wrong per-request histogram must be rejected.
        spans=items['c007'][1]['spans'];s=next(s for s in spans if s['path']=='resource_fetch');spans.remove(s);items['c007'][0]['spans'].append(s);save()
        try:read_edge(run,p)
        except ValueError as e:assert 'histogram' in str(e),str(e)
        else:raise AssertionError('wrong histogram accepted')
    print('[PASS] host audit / actual Edge fetch count and per-request histogram reconciliation')


def pair_test():
    from compare_resource_cache import compare_pair, CAMERAS
    configs={c:dict(image_id='image',model_sha256='sha',openvino_version='version',cpu_count=16,affinity=[0,1],cgroup={},effective={'INFERENCE_PRECISION_HINT':'f32','PERFORMANCE_HINT':'LATENCY','INFERENCE_NUM_THREADS':2,'NUM_STREAMS':1}) for c in CAMERAS}
    a=dict(profile='t2',configs=configs,metadata={'adapter_wall_s':10.,'mode_float32':2,'handoff_attempts':2,'outcome_accepted':2,'adaptive_bandwidth_mbps':None},counts={'attempts':2,'source_groups':1},frames={'c007':1},tracking='csv',routes={1:2},matches={1:2},sets={'correct_first':{1},'correct_any':{1}})
    b=deepcopy(a);b['metadata']['adapter_wall_s']=9.
    off=dict(enabled=False,hits=0,receiver_fetch_calls=2,total_fetch_calls=4);on=dict(enabled=True,hits=1,receiver_fetch_calls=2,total_fetch_calls=3)
    assert all(compare_pair(a,b,off,on).values())
    assert all(compare_pair(a,b,off,dict(on,hits=0,total_fetch_calls=4)).values()) # zero hits is valid but no savings
    assert not compare_pair(a,b,off,dict(on,total_fetch_calls=4))['fetch_reduction_equals_hits']
    b['matches']={1:3};assert not compare_pair(a,b,off,on)['matches_equal'];b['configs']['c009']['effective']['NUM_STREAMS']=2;assert not compare_pair(a,b,off,on)['same_effective_properties']
    print('[PASS] OFF/ON parity gates, zero-hit case, mismatch rejection')


def runner_test():
    import run_resource_cache as runner
    from unittest.mock import patch
    from src.resource_snapshot_cache import VERSION
    from src.openvino_tuning import ENV as OV_ENV
    with tempfile.TemporaryDirectory() as d:
        root=Path(d);runs=root/'results/adaptive_tracking';runs.mkdir(parents=True);out=root/'matrix';calls=[];config={'fixture':1}
        def cmd(args,env=None,capture=False):
            calls.append(list(args))
            if 'printenv' in args:return os.environ[ENV]+'\n'
            if 'scripts/run_edge_profiled_tracking.py' in args:
                enabled=os.environ[ENV]=='1';r=runs/('20261216_200002' if enabled else '20261216_200001');r.mkdir();(r/'edge_timing').mkdir();(r/'edge_timing/manifest.json').write_text('{}');(r/'host_profile.json').write_text('{}');(r/'adaptive_summary.json').write_text(json.dumps({'handoff_attempts':1}));group=uuid.uuid4().hex
                audit=dict(version=VERSION,enabled=enabled,eligible=enabled,ttl_ms=TTL_MS,source_status='miss' if enabled else 'bypass',reason='first_or_no_donor' if enabled else 'disabled',source_fetch_calls=1,receiver_fetch_calls=1,source_age_ms=None,donor_target=None)
                row=dict(kind='handoff',frame_id=1,local_id=1,target='c006',result=dict(target_camera='c006',source_reuse_enabled=True,source_reuse_group=group,bandwidth_source='unknown',outcome='accepted',monitoring_errors=[],decision={'mode':'float32'},resource_cache=audit))
                (r/'adaptive_tracking.jsonl').write_text(json.dumps(row)+'\n')
            return ''
        with patch.dict(os.environ,{ENV:'0',OV_ENV:'auto','MULTIEDGE_SOURCE_REUSE':'0'}),patch.object(runner,'ROOT',root),patch.object(runner,'cmd',cmd),patch.object(runner,'snapshots',lambda *a:config),patch.object(runner,'warm',lambda:None):
            runner.run(out,['--adaptive','--benchmark']);assert os.environ[ENV]=='0' and os.environ[OV_ENV]=='auto' and os.environ['MULTIEDGE_SOURCE_REUSE']=='0'
        m=json.loads((out/'matrix.json').read_text());assert m['completed'] and [r['enabled'] for r in m['runs']]==[False,True];assert len([a for a in calls if '--force-recreate' in a])==2
        for r in runs.iterdir():assert (r/'resource_cache_run.json').is_file() and (r/'openvino_tuning.json').is_file()
    print('[PASS] mocked matrix run association, container setting readback, environment restoration')


if __name__=='__main__':
    cache_test();runtime_test();analyzer_test();pair_test();runner_test();print('[OK] Resource snapshot cache smoke tests passed')
