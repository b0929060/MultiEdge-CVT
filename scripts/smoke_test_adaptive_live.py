"""Test actual API+policy with controlled snapshots and injected inference/transport."""
import asyncio
import base64
import sys
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import cv2
import numpy as np
from fastapi import FastAPI
import httpx
from src.adaptive_api import install_adaptive_api
from src.adaptive_runtime import AdaptiveRuntime

class Worker:
    calls=0
    def extract(self,image):
        self.calls+=1
        return np.ones(512,dtype=np.float32)/np.sqrt(512)

state={'source_ready':False,'receiver_ready':True,'cpu':10,'queue':0,'remote_up':True}
transmissions=[]

def fetch(url,camera):
    if camera=='c006' and not state['remote_up']: raise OSError('offline')
    t=datetime.now(timezone.utc).isoformat(); source=camera=='c007'
    return dict(camera=camera,stale=False,reid={'model_ready':state['source_ready'] if source else state['receiver_ready']},
        process=dict(camera=camera,sampled_at_utc=t,process_cpu_capacity_percent=state['cpu'] if source else 10,
            process_rss_budget_percent=20,queue_depth=state['queue'] if source else 0),
        peers={'c006':dict(camera='c006',sampled_at_utc=t,stale=False,http_healthy=True,http_probe_latency_ms=3)})

def send(source,target,gid,t,**kw):
    mode=kw['mode']; transmissions.append(mode)
    assert ('crop' in kw)==(mode=='jpeg')
    assert ('embedding' in kw)==(mode!='jpeg')
    return dict(event_id='test',response=dict(accepted=True,event_id='test',mode=mode,camera=target))

async def main():
    rt=AdaptiveRuntime('c007','http://source',{'c006':'http://remote'},send=send)
    rt._fetch=fetch; worker=Worker(); app=FastAPI(); install_adaptive_api(app,'c007',worker,runtime=rt)
    body=dict(png_b64=base64.b64encode(cv2.imencode('.png',np.zeros((20,20,3),np.uint8))[1]).decode(),target_camera='c006',global_id='test',event_time=100.)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app,client=('127.0.0.1',50000)),base_url='http://test') as c:
        async def run(bw,mode,reason=None):
            before=worker.calls
            r=await c.post('/handoff/adaptive',json=dict(body,bandwidth_mbps=bw)); assert r.status_code==200,r.text
            row=r.json(); assert row['decision']['mode']==mode,row
            if reason: assert row['decision']['reason']==reason,row
            assert worker.calls-before==row['source_reid_calls']==(1 if mode in ('float32','int8') else 0),row
            assert row['outcome']==('deferred' if mode=='defer' else 'accepted'),row
            print('[PASS]',mode,row['decision']['reason'])
        await run(30,'jpeg','source_reid_unavailable_offload')
        state['source_ready']=True
        await run(None,'float32')
        await run(2,'int8')
        state['cpu']=90
        await run(30,'jpeg','source_overloaded_offload')
        state['cpu']=10;state['queue']=3
        await run(30,'jpeg','source_overloaded_offload')
        state['receiver_ready']=False
        await run(30,'float32')
        state['remote_up']=False
        await run(30,'defer')
        assert (await c.post('/reid/local',json={'png_b64':'bad'})).status_code==400
        assert (await c.post('/reid/local',json=body)).status_code==200
        print('[PASS] local route and invalid crop handling')
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app,client=('172.18.0.2',50000)),base_url='http://test') as c:
        assert (await c.post('/handoff/adaptive',json=body)).status_code==403
        assert (await c.post('/reid/local',json=body)).status_code==403
    print('[PASS] non-loopback callers rejected')
    print('[OK] 9 live API fixture checks; no real model or network')

if __name__=='__main__':asyncio.run(main())
