"""Run inside c007. Real JPEG receiver inference, then independent same-crop matching oracle."""
import argparse
import base64
import sys
import time
import uuid
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import cv2
import numpy as np
from src import multi_mode_sharing as sharing
from src import embedding_codec as codec
from smoke_test_handoff import call, require


def send(target, mode, t, gid, **kwargs):
    result = sharing.send_multimode_handoff('c007', target, gid, t, mode=mode,
        peer_url=f'http://edge-{target}:8000', timeout=120, **kwargs)
    ack = result['response']
    require(ack.get('accepted') is True and ack.get('mode') == mode and
            ack.get('event_id') == result['event_id'] and ack.get('camera') == target,
            f'{target} {mode} accepted')
    ms = float(ack['receiver_reid_ms'])
    require(np.isfinite(ms) and (ms > 0 if mode == 'jpeg' else ms == 0), f'{target} {mode} receiver Re-ID timing')
    print(f'  body={result["payload_bytes"]} B; HTTP RTT={result["request_rtt_ms"]:.2f} ms; receiver Re-ID={ms:.2f} ms', flush=True)
    return result


def match(target, gid, t, lid, feature, result):
    ack, _, _ = call(f'http://edge-{target}:8000', '/match', dict(local_id=lid,event_time=t+1,threshold=.95,
            embedding_b64=base64.b64encode(feature.astype('<f4').tobytes()).decode('ascii')))
    require(ack.get('matched') is True and ack.get('global_id') == gid and ack.get('event_id') == result['event_id'], f'{target} {result["mode"]} expected Global ID')
    print(f'  match response={ack}', flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--crop', default='/tmp/c007_fixture.png')
    p.add_argument('--quality', type=int, default=75)
    a = p.parse_args()
    crop = cv2.imread(a.crop)
    if crop is None:
        raise RuntimeError(f'Cannot read {a.crop}')
    token = uuid.uuid4().hex
    t0 = float(int(token[:8],16)%900_000_000 + 1000)
    lid = int(token[8:15],16)*8
    targets = ('c006','c009')
    jpeg_events = []
    # No model constructed in the source before these requests.
    for target in targets:
        for i in range(2):
            t = t0+i*100
            gid = f'real-{token}-{target}-jpeg-{i}'
            print(f'{target}: JPEG request {i+1} (first may include model loading)',flush=True)
            result = send(target,'jpeg',t,gid,crop=crop,quality=a.quality)
            jpeg_events.append((target,gid,t,lid+i,result))
    print('[OK] JPEG requests completed before source reference inference',flush=True)
    # Independent test oracle only, not part of JPEG handoff execution.
    model = sharing.ReceiverReID()
    original = sharing.normalize512(model.extract(crop))
    decoded = codec.decode_jpeg(sharing.make_payload('jpeg',crop=crop,quality=a.quality))
    reference = sharing.normalize512(model.extract(decoded))
    print(f'  512D reference; original vs decoded JPEG cosine={float(np.dot(original,reference)):.6f}',flush=True)
    for target,gid,t,local,result in jpeg_events:
        match(target,gid,t,local,reference,result)
    for target in targets:
        for i, mode in enumerate(('float32','int8'), start=2):
            t=t0+i*100
            gid=f'real-{token}-{target}-{mode}'
            result=send(target,mode,t,gid,embedding=original)
            match(target,gid,t,lid+i,original,result)
    print('[OK] Real-model JPEG/Float32/Int8 transport smoke test passed (same-crop validation, not cross-camera accuracy).')

if __name__ == '__main__':
    main()
