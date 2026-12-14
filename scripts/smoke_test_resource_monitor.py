"""Verify portable metrics and HTTP probes without Docker or models."""
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.resource_monitor import ResourceMonitor, probe_peer


def require(condition, name):
    if not condition:
        raise RuntimeError(name)
    print(f"[PASS] {name}")


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path == '/health' else 503)
        self.end_headers()
        self.wfile.write(b'{}')

    def log_message(self, *args):
        pass


def main():
    monitor = ResourceMonitor('c007', cpu_capacity_cores=1, memory_budget_bytes=512*1024**2)
    first = monitor.sample()
    require(first['process_cpu_percent_one_core'] is None, 'first CPU sample is unknown')
    require(first['queue_depth'] is None, 'unknown queue is not reported as zero')
    deadline = time.perf_counter() + 0.4
    while time.perf_counter() < deadline:
        sum(i*i for i in range(500))
    second = monitor.sample(queue_depth=3)
    require(second['process_cpu_percent_one_core'] > 0, 'CPU load detected')
    require(second['process_rss_bytes'] > 0, 'process RSS measured')
    require(second['process_cpu_capacity_percent'] == second['process_cpu_percent_one_core'], 'CPU budget normalization')
    require(second['process_rss_budget_percent'] > 0, 'memory budget normalization')
    require(second['queue_depth'] == 3, 'provided queue depth preserved')
    print(json.dumps(second, indent=2, allow_nan=False))
    try:
        monitor.sample(queue_depth=-1)
    except ValueError:
        print('[PASS] invalid queue depth rejected')
    else:
        raise RuntimeError('negative queue depth accepted')
    with ThreadingHTTPServer(('127.0.0.1', 0), HealthHandler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f'http://127.0.0.1:{server.server_port}'
            good = probe_peer('c006', url+'/health', configured_bandwidth_mbps=10)
            require(good['http_healthy'] and good['http_probe_latency_ms'] >= 0, 'peer health and HTTP latency')
            require(good['configured_bandwidth_mbps'] == 10, 'configured bandwidth recorded, not measured')
            bad = probe_peer('c009', url+'/fail')
            require(not bad['http_healthy'] and bad['http_status'] == 503, 'peer HTTP failure detected')
            require(bad['configured_bandwidth_mbps'] is None, 'unknown bandwidth preserved')
            print(json.dumps(good, indent=2, allow_nan=False))
        finally:
            server.shutdown()
            thread.join()
    print('[OK] Resource monitoring smoke test passed')


if __name__ == '__main__':
    main()
