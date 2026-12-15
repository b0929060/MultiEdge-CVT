"""Run inside c007. Real JPEG requests then check monitored workload counters."""
import argparse
import json
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cv2
import requests
from src.multi_mode_sharing import send_multimode_handoff


def resources(camera):
    r = requests.get(f'http://edge-{camera}:8000/resources', timeout=5)
    r.raise_for_status()
    return r.json()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--crop', default='/tmp/c007_fixture.png')
    p.add_argument('--source', choices=['c007','c006'], default='c007')
    args = p.parse_args()
    crop = cv2.imread(args.crop)
    if crop is None:
        raise RuntimeError('missing fixture: ' + args.crop)
    source = args.source
    for target in (('c006','c009') if source == 'c007' else ('c007',)):
        before = resources(target)['reid']
        token = uuid.uuid4().hex
        t = float(int(token[:8],16)%900_000_000 + 1000)
        def send(i):
            return send_multimode_handoff(source,target,f'workload-{token}-{i}',t+i*100,
                mode='jpeg',peer_url=f'http://edge-{target}:8000',crop=crop,timeout=120)
        peak_wait = peak_active = 0
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs = [pool.submit(send,i) for i in range(3)]
            deadline = time.monotonic() + 150
            while not all(j.done() for j in jobs):
                if time.monotonic() > deadline:
                    raise TimeoutError('JPEG jobs timed out')
                r = resources(target)['reid']
                peak_wait = max(peak_wait, r['queue_depth'])
                peak_active = max(peak_active, r['active_inference'])
                time.sleep(.05)
            for job in jobs:
                result = job.result()
                ack = result['response']
                assert ack.get('accepted') is True and ack.get('mode') == 'jpeg' and ack.get('event_id') == result['event_id'] and ack.get('camera') == target, ack
                assert ack['receiver_reid_ms'] > 0
        deadline = time.monotonic() + 15
        while True:
            r = resources(target)
            w = r['reid']
            if (not r['stale'] and w['completed'] == before['completed'] + 3 and
                w['failed'] == before['failed'] and w['model_ready'] is True and
                w['queue_depth'] == w['active_inference'] == r['process']['queue_depth'] == 0):
                break
            if time.monotonic() >= deadline:
                raise AssertionError(f'{target}: {r}')
            time.sleep(.2)
        assert w['last_inference_ms'] >= 0 and w['last_queue_wait_ms'] >= 0
        print(f'[PASS] {target}: 3 real JPEG inferences; ready; counters and queue drain verified')
        print(json.dumps(w, ensure_ascii=False))
        print(f'  observed sampled peak waiting={peak_wait}, active={peak_active} (fast jobs may finish between samples)')
    print('[OK] Real Re-ID workload Compose test passed')

if __name__ == '__main__':
    main()
