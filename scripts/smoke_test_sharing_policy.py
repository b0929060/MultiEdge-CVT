"""Deterministic policy and dispatch tests; no model, Docker or network needed."""
from datetime import datetime, timedelta, timezone
from dataclasses import replace
from pathlib import Path
import json
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.sharing_policy import (Capabilities, PolicyConfig, decide_sharing,
                                append_decision, dispatch_decision)

NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)
STAMP = NOW.isoformat()
OLD = (NOW - timedelta(seconds=10)).isoformat()
CFG = PolicyConfig.from_json(ROOT / 'configs/sharing_policy.json')
CAP = Capabilities(True, True, True)
S = dict(camera='c007', sampled_at_utc=STAMP, process_cpu_capacity_percent=30, queue_depth=0)
R = dict(camera='c006', sampled_at_utc=STAMP, process_cpu_capacity_percent=20, process_rss_budget_percent=30, queue_depth=0)
L = dict(camera='c006', sampled_at_utc=STAMP, configured_bandwidth_mbps=30, http_healthy=True, http_probe_latency_ms=5)


def decision(s=None, r=None, l=None, cap=CAP, prev=None):
    return decide_sharing(S if s is None else s, R if r is None else r, L if l is None else l,
                          capabilities=cap, config=CFG, previous_mode=prev, now=NOW)


def check(condition, name):
    if not condition:
        raise AssertionError(name)
    print('[PASS]', name)


def main():
    busy = dict(S, process_cpu_capacity_percent=90)
    scenarios = [
        ('normal resources', 'float32', {}),
        ('low bandwidth', 'int8', dict(l=dict(L, configured_bandwidth_mbps=3))),
        ('source overload', 'jpeg', dict(s=busy)),
        ('queue pressure', 'jpeg', dict(s=dict(S, queue_depth=4))),
        ('receiver overloaded', 'float32', dict(s=busy, r=dict(R, process_cpu_capacity_percent=90))),
        ('receiver memory pressure', 'float32', dict(s=busy, r=dict(R, process_rss_budget_percent=90))),
        ('receiver queue pressure', 'float32', dict(s=busy, r=dict(R, queue_depth=3))),
        ('high HTTP probe delay', 'float32', dict(s=busy, l=dict(L, http_probe_latency_ms=80))),
        ('low bandwidth beats offload', 'int8', dict(s=busy, l=dict(L, configured_bandwidth_mbps=3))),
        ('stale receiver snapshot', 'float32', dict(s=busy, r=dict(R, sampled_at_utc=OLD))),
        ('missing receiver queue', 'float32', dict(s=busy, r=dict(R, queue_depth=None))),
        ('unknown bandwidth', 'float32', dict(s=busy, l=dict(L, configured_bandwidth_mbps=None))),
        ('unhealthy peer', 'defer', dict(l=dict(L, http_healthy=False))),
        ('stale peer probe', 'defer', dict(l=dict(L, sampled_at_utc=OLD))),
        ('peer camera mismatch', 'defer', dict(l=dict(L, camera='c009'))),
        ('receiver model unavailable', 'float32', dict(s=busy, cap=replace(CAP, receiver_reid_ready=False))),
        ('source model unavailable, safe offload', 'jpeg', dict(cap=replace(CAP, source_reid_ready=False))),
        ('both models unavailable', 'defer', dict(cap=Capabilities(False, False, True))),
        ('cached embedding avoids redundant offload', 'float32', dict(s=busy, cap=replace(CAP, embedding_cached=True))),
        ('full precision override', 'float32', dict(cap=replace(CAP, require_float32=True), l=dict(L, configured_bandwidth_mbps=3))),
        ('Int8 hysteresis hold', 'int8', dict(prev='int8', l=dict(L, configured_bandwidth_mbps=6))),
        ('Int8 hysteresis release', 'float32', dict(prev='int8', l=dict(L, configured_bandwidth_mbps=8))),
        ('JPEG hysteresis hold', 'jpeg', dict(prev='jpeg', s=dict(S, process_cpu_capacity_percent=70), l=dict(L, configured_bandwidth_mbps=17))),
        ('JPEG hysteresis release', 'float32', dict(prev='jpeg', s=dict(S, process_cpu_capacity_percent=60))),
        ('nonfinite CPU not interpreted as idle', 'float32', dict(s=busy, r=dict(R, process_cpu_capacity_percent=float('nan')))),
    ]
    decisions = []
    for name, expected, kwargs in scenarios:
        d = decision(**kwargs)
        check(d.mode == expected, f'{name}: {d.mode} ({d.reason})')
        decisions.append(d)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'decisions.jsonl'
        for d in decisions:
            append_decision(path, d)
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        check(len(rows) == len(decisions) and rows[2]['mode'] == 'jpeg' and 'thresholds' in rows[2], 'JSONL decision logging')
    calls = []
    crop = object()
    embedding = object()
    def extract(c):
        calls.append('extract')
        assert c is crop
        return embedding
    def send(*args, **kwargs):
        calls.append(kwargs)
        return kwargs
    args = dict(source_camera='c007', target_camera='c006', global_id='test', event_time=145.0,
                peer_url='http://localhost:8006', crop=crop, extract_embedding=extract, send=send)
    dispatch_decision(decision(s=busy), **args)
    check(len(calls) == 1 and calls[0]['mode'] == 'jpeg' and calls[0]['crop'] is crop and 'embedding' not in calls[0], 'JPEG dispatch skips source Re-ID')
    calls.clear()
    dispatch_decision(decision(), **args)
    check(len(calls) == 2 and calls[0] == 'extract' and calls[1]['embedding'] is embedding and 'crop' not in calls[1], 'Float32 dispatch extracts once')
    calls.clear()
    dispatch_decision(decision(l=dict(L, configured_bandwidth_mbps=3)), **args, cached_embedding=embedding)
    check(len(calls) == 1 and calls[0]['mode'] == 'int8' and calls[0]['embedding'] is embedding, 'Int8 dispatch reuses cache')
    calls.clear()
    check(dispatch_decision(decision(l=dict(L, http_healthy=False)), **args) is None and not calls, 'defer does not infer or send')
    def broken(*a, **kw):
        calls.append('failed')
        raise RuntimeError('simulated transport failure')
    try:
        dispatch_decision(decision(s=busy), **dict(args, send=broken))
    except RuntimeError:
        check(calls == ['failed'], 'no blind retransmission on transport failure')
    else:
        raise AssertionError('transport failure was swallowed')
    print('[OK] Adaptive sharing policy smoke test passed (31 checks)')


if __name__ == '__main__':
    main()
