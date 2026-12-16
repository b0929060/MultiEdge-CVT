"""Synthetic ASGI/context, actual installed worker/model paths, count and isolation checks."""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import uuid
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from src import edge_timing as et


def request(app,path,body):
    data=json.dumps(body).encode();messages=[];sent=False
    async def receive():
        nonlocal sent
        if sent:return {'type':'http.disconnect'}
        sent=True;return {'type':'http.request','body':data,'more_body':False}
    async def send(m):messages.append(m)
    scope=dict(type='http',asgi={'version':'3.0'},http_version='1.1',method='POST',scheme='http',path=path,raw_path=path.encode(),query_string=b'',root_path='',headers=[(b'content-type',b'application/json'),(b'content-length',str(len(data)).encode())],client=('127.0.0.1',1234),server=('127.0.0.1',8000))
    asyncio.run(app(scope,receive,send))
    assert messages[0]['status']==200,messages
    return json.loads(b''.join(m.get('body',b'') for m in messages if m['type']=='http.response.body'))


def main():
    import numpy as np
    import cv2,base64
    from src.reid import VehicleReID
    from src.reid_workload import TrackedReID
    from src.adaptive_api import install_adaptive_api
    from fastapi import FastAPI
    # Use real installed VehicleReID.extract/preprocess without loading OpenVINO weights.
    model=VehicleReID.__new__(VehicleReID);model.output='out';model.compiled=lambda x:{'out':np.arange(1,513,dtype=np.float32)[None,:]}
    engine=TrackedReID(lambda:model,lambda x:x);worker=SimpleNamespace(engine=engine,extract=engine.extract)
    app=FastAPI();install_adaptive_api(app,'c007',worker,runtime=SimpleNamespace(peers={}))
    png=base64.b64encode(cv2.imencode('.png',np.zeros((8,12,3),np.uint8))[1].tobytes()).decode()
    old=et.BASE
    with tempfile.TemporaryDirectory() as d:
        et.BASE=Path(d)/'timing';token=uuid.uuid4().hex
        try:
            first=request(app,'/reid/local',{'png_b64':png});assert not et.BASE.exists()
            et.control('start',token)
            try:et.control('start',uuid.uuid4().hex)
            except ValueError:pass
            else:raise AssertionError('active session overwritten')
            second=request(app,'/reid/local',{'png_b64':png})
            et.control('stop',token);third=request(app,'/reid/local',{'png_b64':png})
            assert first['embedding_b64']==second['embedding_b64']==third['embedding_b64']
            rows=[json.loads(x) for x in (et.BASE/(token+'.jsonl')).read_text().splitlines()];assert len(rows)==1
            row=rows[0];assert row['status']==200 and not row['error'] and not row['open_scopes']
            leaves=[s['path'].split(' > ')[-1] for s in row['spans']]
            for k in ('local_endpoint','png_decode','worker_extract','worker_queue_wait','worker_model_and_validation','model_extract','preprocess','model_inference','postprocess'):assert leaves.count(k)==1,(k,leaves)
            assert 'model_load' not in leaves
            for s in row['spans']:assert 0<=s['exclusive_ms']<=s['inclusive_ms']<=row['total_ms']
            assert et._current.get() is None
        finally:et.BASE=old
    print('[PASS] real model/worker call paths with fake compiled model, ASGI sync thread context, warmup exclusion, embedding parity, session isolation')
    # Reuse stage regression covers policy mode and accounting invariance with the installed hooks disabled.
    print('[OK] Edge timing smoke tests passed')

def analyzer_test():
    from analyze_edge_timing import read_edge
    from analyze_performance import stats
    model=['worker_extract','worker_queue_wait','model_extract','preprocess','model_inference','postprocess']
    source=['runtime_handoff','resource_fetch','resource_fetch','policy_decision','reuse_prepare','reuse_provider','dispatch']+model
    token=uuid.uuid4().hex
    with tempfile.TemporaryDirectory() as d:
        run=Path(d);folder=run/'edge_timing';folder.mkdir()
        (folder/'manifest.json').write_text(json.dumps(dict(schema=1,completed=True,run=run.name,session=token)))
        def row(c,ep,labels):
            return dict(schema=1,session=token,camera=c,endpoint=ep,request_id=uuid.uuid4().hex,status=200,error=False,open_scopes=0,total_ms=20.,response_start_ms=19.,spans=[dict(path=k,inclusive_ms=.1,exclusive_ms=.1,error=False) for k in labels])
        items={'c007':[row('c007','/handoff/adaptive',source),row('c007','/handoff/adaptive',source[:-len(model)])], 'c006':[row('c006','/reid/local',model),row('c006','/match',[]),row('c006','/handoff/multi',[])], 'c009':[row('c009','/handoff/multi',[])]}
        for c,rs in items.items():(folder/(c+'.jsonl')).write_text(''.join(json.dumps(x)+'\n' for x in rs))
        p=dict(metadata=dict(source_reuse_enabled=True,mode_float32=2,handoff_attempts=2,outcome_accepted=2,source_reid_calls=1,target_local_reid_calls=1),matches={'c006':{'attempts':1}},route_counts={'c006':{'transmissions':1},'c009':{'transmissions':1}},host_profile={'phases':{f'root > rpc:{c}:{ep}':{'inclusive':stats([25.]*n)} for c,ep,n in [('c007','/handoff/adaptive',2),('c006','/reid/local',1),('c006','/match',1)]}})
        r=read_edge(run,p);assert r['request_counts']['c007 /handoff/adaptive']==2
        assert next(x for x in r['phases'] if x['camera']=='c007' and x['path']=='model_inference')['inclusive']['count']==1
        # Reject missing requests instead of treating missing telemetry as zero-cost work.
        (folder/'c009.jsonl').write_text('')
        try:read_edge(run,p)
        except ValueError as e:assert 'expected 1 got 0' in str(e),str(e)
        else:raise AssertionError('missing request accepted')
    print('[PASS] Edge/Host request reconciliation, cache hit vs actual inference, missing telemetry rejection')

if __name__=='__main__':
    if sys.argv[1:]==['--analyzer-only']:analyzer_test()
    elif not sys.argv[1:]:main()
    else:raise SystemExit('usage: smoke_test_edge_timing.py [--analyzer-only]')
