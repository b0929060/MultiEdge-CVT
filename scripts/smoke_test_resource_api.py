"""Read-only test against three running Compose services, executed on Windows host."""
import json
import time
from urllib.request import build_opener, ProxyHandler

OPENER = build_opener(ProxyHandler({}))
PORTS = {'c007': 8007, 'c006': 8006, 'c009': 8009}


def get(camera):
    with OPENER.open(f'http://127.0.0.1:{PORTS[camera]}/resources', timeout=3) as r:
        return json.load(r)


def check(camera, r):
    assert r['camera'] == camera and not r['stale']
    p, c = r['process'], r['container']
    assert p['process_rss_bytes'] > 0 and p['process_cpu_percent_one_core'] is not None
    assert c and c['scope'] == 'cgroup_v2', 'cgroup v2 metrics unavailable'
    assert c['cpu_quota_cores'] == 1.0 and c['memory_limit_bytes'] == 536870912
    assert c['cpu_percent_one_core'] is not None and c['memory_current_bytes'] > 0
    workload = r.get('reid')
    if workload is None:
        assert p['queue_depth'] is None
    else:
        assert p['queue_depth'] == workload['queue_depth']
        assert type(workload['queue_depth']) is int and workload['queue_depth'] >= 0
        assert workload['active_inference'] in (0, 1) and type(workload['model_ready']) is bool
    assert set(r['peers']) == set(PORTS) - {camera}
    for peer in r['peers'].values():
        assert peer['http_healthy'] is True and not peer['stale']
        assert peer['http_probe_latency_ms'] >= 0 and peer['configured_bandwidth_mbps'] is None


def main():
    deadline = time.monotonic() + 30
    while True:
        try:
            first = {c: get(c) for c in PORTS}
            for c, r in first.items():
                check(c, r)
            break
        except (OSError, ValueError, KeyError, TypeError, AssertionError) as exc:
            if time.monotonic() >= deadline:
                raise RuntimeError('Resource API not ready or validation failed') from exc
            time.sleep(1)
    time.sleep(2.2)
    for camera in PORTS:
        r = get(camera)
        check(camera, r)
        assert r['process']['sampled_at_utc'] != first[camera]['process']['sampled_at_utc']
        print(f"[PASS] {camera}: process + cgroup metrics, limits, peer probes, periodic sampling")
        print(f"       container CPU={r['container']['cpu_quota_percent']:.2f}% of quota; memory={r['container']['memory_current_bytes']/1048576:.2f} MiB")
        for name, p in r['peers'].items():
            print(f"       {name}: HTTP latency={p['http_probe_latency_ms']:.2f} ms")
    print('[OK] Resource API smoke test passed')


if __name__ == '__main__':
    main()
