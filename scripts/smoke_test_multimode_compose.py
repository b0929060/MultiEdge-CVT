"""Run inside edge-c007; exercises real peer APIs without model weights."""
import base64
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import numpy as np
import requests
from src import multi_mode_sharing as sharing
from smoke_test_handoff import call, require


def main():
    token = uuid.uuid4().hex
    origin = float(int(token[:8], 16) % 900_000_000 + 1000)
    lid = int(token[8:15], 16) * 8
    feature = sharing.normalize512(np.random.default_rng(42).normal(size=512))
    crop = np.random.default_rng(7).integers(0, 256, (96, 144, 3), dtype=np.uint8)
    for camera in ('c006', 'c009'):
        url = f'http://edge-{camera}:8000'
        health, _, _ = call(url, '/health')
        require(health.get('camera') == camera, f'{camera} health')
        resource, _, _ = call(url, '/resources')
        require(resource.get('camera') == camera and not resource.get('stale'), f'{camera} resource API')
        sizes = {}
        for i, mode in enumerate(('float32', 'int8')):
            t = origin + i * 100
            gid = f'compose-{token}-{camera}-{mode}'
            result = sharing.send_multimode_handoff('c007', camera, gid, t, mode=mode, peer_url=url, embedding=feature)
            ack = result['response']
            require(ack.get('accepted') is True and ack.get('mode') == mode, f'{camera} {mode} handoff accepted')
            matched, _, _ = call(url, '/match', dict(local_id=lid+i, event_time=t+1, threshold=.95,
                embedding_b64=base64.b64encode(feature.astype('<f4').tobytes()).decode('ascii')))
            require(matched.get('matched') is True and matched.get('global_id') == gid and matched.get('event_id') == result['event_id'], f'{camera} {mode} Global ID')
            sizes[mode] = result['payload_bytes']
            print(f'  body={sizes[mode]} B, RTT={result["request_rtt_ms"]:.2f} ms', flush=True)
        require(sizes['int8'] < sizes['float32'], f'{camera} Int8 smaller than Float32')
        print(f'  JSON body reduction: {(1-sizes["int8"]/sizes["float32"])*100:.2f}%')
        # This image intentionally has no Re-ID runtime/model. Check the actual
        # server's failure path, not a mock successful inference.
        msg = dict(event_id=str(uuid.uuid4()), source_camera='c007', target_camera=camera,
                   global_id=f'jpeg-{token}-{camera}', event_time=origin+200, valid_until=origin+215,
                   payload=sharing.make_payload('jpeg', crop=crop))
        try:
            r = requests.post(url+'/handoff/multi', json=msg, timeout=15)
            require(r.status_code == 503, f'{camera} JPEG unavailable returns 503 (no model)')
        except requests.RequestException as exc:
            raise RuntimeError(f'{camera}: JPEG request failed before HTTP response') from exc
    print('[OK] Docker multi-mode transport smoke test passed (Float32/Int8; JPEG unavailable path only).')


if __name__ == '__main__':
    main()
