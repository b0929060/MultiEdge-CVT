"""Real localhost HTTP test. Default JPEG uses an explicitly isolated test extractor."""
import argparse
import base64
import os
from pathlib import Path
import runpy
import socket
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import cv2
import numpy as np
import requests
from src import multi_mode_sharing as sharing


def dummy_feature(image):
    # Deterministic image-dependent test descriptor, not a vehicle Re-ID model.
    return sharing.normalize512(cv2.resize(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), (32, 16)).astype(np.float32))


class TestExtractor:
    def extract(self, image):
        return dummy_feature(image)


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def require(condition, name):
    if not condition:
        raise AssertionError(name)
    print('[PASS]', name, flush=True)


def match(url, local_id, event_time, feature):
    r = requests.post(url + '/match', json=dict(local_id=local_id, event_time=event_time, threshold=0.95, embedding_b64=base64.b64encode(feature.astype('<f4').tobytes()).decode()), timeout=5)
    r.raise_for_status()
    return r.json()


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--reid-model', type=Path, help='Optional real model; default uses test extractor only')
    p.add_argument('--_serve-test', type=int, help=argparse.SUPPRESS)
    args = p.parse_args()
    if args._serve_test is not None:
        sharing.make_reid = lambda path: TestExtractor()
        sys.argv = [str(ROOT / 'scripts/edge_server.py'), '--camera', 'c006', '--port', str(args._serve_test)]
        runpy.run_path(sys.argv[0], run_name='__main__')
        return
    port = free_port()
    url = f'http://127.0.0.1:{port}'
    env = os.environ.copy()
    if args.reid_model:
        path = args.reid_model.resolve()
        if not path.is_file():
            raise SystemExit(f'Model not found: {path}')
        env['MULTIEDGE_REID_MODEL'] = str(path)
        command = [sys.executable, str(ROOT / 'scripts/edge_server.py'), '--camera', 'c006', '--port', str(port)]
    else:
        command = [sys.executable, __file__, '--_serve-test', str(port)]
    print('JPEG backend:', 'REAL VehicleReID' if args.reid_model else 'TEST EXTRACTOR (not real Re-ID accuracy)', flush=True)
    with tempfile.TemporaryFile(mode='w+b') as log:
        proc = subprocess.Popen(command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            for _ in range(150):
                if proc.poll() is not None:
                    raise RuntimeError('Server exited during startup')
                try:
                    if requests.get(url + '/health', timeout=0.4).ok:
                        break
                except requests.RequestException:
                    pass
                time.sleep(0.1)
            else:
                raise RuntimeError('Server startup timeout')
            require(True, 'Receiving Edge health check')
            f = sharing.normalize512(np.random.default_rng(42).normal(size=512))
            crop = np.random.default_rng(7).integers(0, 256, size=(96, 144, 3), dtype=np.uint8)
            sizes = {}
            for i, mode in enumerate(('float32', 'int8', 'jpeg')):
                event_time = float(100 + i * 100)
                gid = 'test-' + mode
                kwargs = {'crop': crop, 'quality': 75} if mode == 'jpeg' else {'embedding': f}
                result = sharing.send_multimode_handoff('c007', 'c006', gid, event_time, mode=mode, peer_url=url, **kwargs)
                require(result['response']['accepted'] and result['response']['mode'] == mode, mode + ' HTTP handoff')
                sizes[mode] = result['payload_bytes']
                if mode == 'jpeg':
                    image = sharing.codec.decode_jpeg(sharing.make_payload('jpeg', crop=crop, quality=75))
                    if args.reid_model:
                        target = sharing.normalize512(sharing.make_reid(path).extract(image))
                    else:
                        target = dummy_feature(image)
                else:
                    target = f
                matched = match(url, i + 1, event_time + 1, target)
                require(matched['matched'] and matched['global_id'] == gid, mode + ' Global ID matching')
                print(f'  body={sizes[mode]} B, RTT={result["request_rtt_ms"]:.2f} ms, receiver Re-ID={result["response"]["receiver_reid_ms"]:.2f} ms')
            require(sizes['int8'] < sizes['float32'], 'Int8 reduces actual JSON body bytes')
            legacy = dict(event_id=str(uuid.uuid4()), source_camera='c007', target_camera='c006', global_id='legacy', event_time=500., valid_until=510., embedding_b64=base64.b64encode(f.astype('<f4').tobytes()).decode())
            r = requests.post(url + '/handoff', json=legacy, timeout=5)
            require(r.ok and r.json()['accepted'], 'Legacy /handoff compatibility')
            require(match(url, 99, 501., f)['global_id'] == 'legacy', 'Legacy Global ID matching')
            base = {k: v for k, v in legacy.items() if k != 'embedding_b64'}
            base['event_id'] = str(uuid.uuid4())
            good = sharing.make_payload('int8', embedding=f)
            cases = [('wrong target', {**base, 'target_camera': 'wrong', 'payload': good}, 400),
                     ('bad Base64', {**base, 'payload': {**good, 'data': '!!!'}}, 400),
                     ('bad scale', {**base, 'payload': {**good, 'scale': -1}}, 400),
                     ('invalid time', {**base, 'valid_until': 0, 'payload': good}, 400),
                     ('unknown mode', {**base, 'payload': {**good, 'mode': 'unknown'}}, 422)]
            for label, body, expected in cases:
                r = requests.post(url + '/handoff/multi', json=body, timeout=5)
                require(r.status_code == expected, label + ' rejected')
            print('[OK] Multi-mode sharing smoke test passed')
        except Exception:
            log.seek(0)
            print(log.read().decode(errors='replace'), file=sys.stderr)
            raise
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


if __name__ == '__main__':
    main()
