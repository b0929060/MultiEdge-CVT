"""Run INSIDE edge-c007; use real resource APIs and real handoff transport."""
import argparse
import base64
import json
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import numpy as np
from src.adaptive_runtime import AdaptiveRuntime
from src.sharing_policy import PolicyConfig
from src.multi_mode_sharing import normalize512
from smoke_test_handoff import call, require


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--bandwidth-mbps', type=float, default=None, help='Configured c007 egress rate; omit when unknown/unshaped')
    p.add_argument('--expect-mode', choices=['float32', 'int8', 'defer'], required=True)
    p.add_argument('--target', choices=['c006', 'c009', 'all'], default='all')
    p.add_argument('--log', default='/tmp/adaptive_decisions.jsonl')
    args = p.parse_args()
    peers = {'c006': 'http://edge-c006:8000', 'c009': 'http://edge-c009:8000'}
    runtime = AdaptiveRuntime('c007', 'http://127.0.0.1:8000', peers,
        config=PolicyConfig.from_json(ROOT/'configs/sharing_policy.json'), log_path=args.log)
    token = uuid.uuid4().hex
    t = float(int(token[:8], 16) % 900_000_000 + 1000)
    lid = int(token[8:15], 16) * 8
    feature = normalize512(np.random.default_rng(42).normal(size=512))
    for i, target in enumerate(peers if args.target == 'all' else [args.target]):
        gid = f'adaptive-{token}-{target}'
        row = runtime.handoff(target, gid, t, bandwidth_mbps=args.bandwidth_mbps, cached_embedding=feature)
        decision = row['decision']
        print(f'{target}: mode={decision["mode"]}, reason={decision["reason"]}', flush=True)
        print(json.dumps(decision['metrics'], ensure_ascii=False), flush=True)
        require(decision['mode'] == args.expect_mode, f'{target} expected mode')
        if args.expect_mode == 'defer':
            require(row['outcome'] == 'deferred' and row['transmission'] is None, f'{target} no transmission')
            continue
        require(decision['metrics']['source_fresh'] and decision['metrics']['receiver_fresh'] and decision['metrics']['link_fresh'], f'{target} live resource snapshots')
        require(row['outcome'] == 'accepted', f'{target} adaptive handoff accepted')
        result = row['transmission']
        matched, _, _ = call(peers[target], '/match', dict(local_id=lid+i, event_time=t+1, threshold=.95,
            embedding_b64=base64.b64encode(feature.astype('<f4').tobytes()).decode('ascii')))
        require(matched.get('matched') is True and matched.get('global_id') == gid and matched.get('event_id') == result['event_id'], f'{target} Global ID matched')
        print(f'  body={result["payload_bytes"]} B; RTT={result["request_rtt_ms"]:.2f} ms')
    print('[OK] Adaptive Docker smoke test passed (synthetic embeddings; no JPEG inference).')


if __name__ == '__main__':
    main()
