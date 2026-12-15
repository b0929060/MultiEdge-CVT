"""Real source-side adaptive API test; run inside edge-c007. No synthetic metrics."""
import argparse
import base64
import json
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
ROOT = Path(__file__).resolve().parents[1]
LOCAL = 'http://127.0.0.1:8000'


def get_resources(url):
    r = requests.get(url+'/resources', timeout=8)
    r.raise_for_status()
    data = r.json()
    if data['stale']:
        raise RuntimeError('stale resource snapshot: '+url)
    return data


def post(path, body):
    r = requests.post(LOCAL+path, json=body, timeout=150)
    if not r.ok:
        raise RuntimeError(f'{path}: {r.status_code} {r.text[:1000]}')
    return r.json()


def wait_for(fn, timeout=30, description='condition'):
    deadline = time.monotonic()+timeout
    last = None
    while time.monotonic()<deadline:
        last = fn()
        if last:
            return last
        time.sleep(.2)
    raise RuntimeError('Not observed: '+description)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--crop',default='/tmp/c007_fixture.png')
    p.add_argument('--target',choices=['c006','c009'],default='c006')
    p.add_argument('--scenario',choices=['cold','normal','low','busy'],required=True)
    p.add_argument('--bandwidth-mbps',type=float,default=None)
    args=p.parse_args()
    if args.scenario in ('cold','busy') and (args.bandwidth_mbps is None or args.bandwidth_mbps < 20):
        p.error('cold/busy require actual configured source egress >=20 Mbps')
    if args.scenario=='low' and not (args.bandwidth_mbps is not None and 0<args.bandwidth_mbps<=5):
        p.error('low requires actual configured source egress <=5 Mbps')
    if args.scenario=='normal' and args.bandwidth_mbps is not None:
        p.error('normal test uses unknown bandwidth (conservative fallback)')
    png={'png_b64':base64.b64encode(Path(args.crop).read_bytes()).decode('ascii')}
    target_url=f'http://edge-{args.target}:8000'
    cfg=json.loads((ROOT/'configs/sharing_policy.json').read_text())
    remote_before=get_resources(target_url)['reid']
    if args.scenario in ('cold','busy') and not remote_before['model_ready']:
        raise RuntimeError('Warm target via Stage 3.2 JPEG test first')
    local_before=get_resources(LOCAL)['reid']
    if args.scenario=='cold':
        assert local_before['model_ready'] is False and local_before['completed']==0 and local_before['failed']==0, local_before
    else:
        if not local_before['model_ready']:
            post('/reid/local',png)
            wait_for(lambda:get_resources(LOCAL)['reid']['model_ready'],description='source ready')
        local_before=get_resources(LOCAL)['reid']
    token=uuid.uuid4().hex
    body=dict(png,target_camera=args.target,global_id='live-'+token,event_time=float(int(token[:8],16)%900_000_000+1000),bandwidth_mbps=args.bandwidth_mbps)
    expected={'cold':'jpeg','normal':'float32','low':'int8','busy':'jpeg'}[args.scenario]
    stop=threading.Event()
    def generate_load():
        while not stop.is_set():
            post('/reid/local',png)
    def qualifying_load():
        a=get_resources(LOCAL); b=get_resources(target_url)
        s=a['process']; r=b['process']; l=a['peers'].get(args.target,{})
        cpu_s=s.get('process_cpu_capacity_percent'); cpu_r=r.get('process_cpu_capacity_percent'); mem=r.get('process_rss_budget_percent')
        ready=(a['reid']['model_ready'] and b['reid']['model_ready'] and
            ((cpu_s is not None and cpu_s>=cfg['source_cpu_enter_pct']) or s['queue_depth']>=cfg['source_queue_high']) and
            cpu_r is not None and cpu_r<=cfg['receiver_cpu_max_pct'] and mem is not None and mem<=cfg['receiver_memory_max_pct'] and
            r['queue_depth']<=cfg['receiver_queue_max'] and l.get('stale') is False and l.get('http_healthy') is True and
            l.get('http_probe_latency_ms') is not None and l['http_probe_latency_ms']<=cfg['jpeg_probe_max_ms'])
        return (s,r,l) if ready else None
    if args.scenario=='busy':
        with ThreadPoolExecutor(max_workers=6) as pool:
            jobs=[pool.submit(generate_load) for _ in range(6)]
            try:
                wait_for(qualifying_load,timeout=45,description='real source overload AND receiver/network eligibility; inspect resources and thresholds')
                row=post('/handoff/adaptive',body)
            finally:
                stop.set()
                for job in jobs: job.result()
    else:
        row=post('/handoff/adaptive',body)
    print(json.dumps(row,ensure_ascii=False,indent=2),flush=True)
    assert row['decision']['mode']==expected and row['outcome']=='accepted',row
    assert row['readiness_source']=='resource_api',row
    assert row['source_reid_calls']==(0 if expected=='jpeg' else 1),row
    ack=row['transmission']['response']
    assert (ack['receiver_reid_ms']>0 if expected=='jpeg' else ack['receiver_reid_ms']==0),ack
    if args.scenario=='busy':
        assert row['decision']['reason']=='source_overloaded_offload',row
    if expected=='jpeg':
        wait_for(lambda:get_resources(target_url)['reid']['completed']==remote_before['completed']+1,description='receiver completed one inference')
    else:
        wait_for(lambda:get_resources(LOCAL)['reid']['completed']==local_before['completed']+1,description='source completed one inference')
        assert get_resources(target_url)['reid']['completed']==remote_before['completed'], 'unexpected receiver inference'
    if args.scenario=='cold':
        assert get_resources(LOCAL)['reid']['completed']==0 and get_resources(LOCAL)['reid']['model_ready'] is False
    print(f'[PASS] {args.scenario}: {expected}; source calls={row["source_reid_calls"]}; receiver Re-ID={ack["receiver_reid_ms"]:.2f} ms')

if __name__=='__main__':main()
