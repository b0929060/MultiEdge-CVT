"""Adapter regression using a local HTTP fixture and injected transport."""
import json
import sys
import threading
from datetime import datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.adaptive_runtime import AdaptiveRuntime


def stamp():
    return datetime.now(timezone.utc).isoformat()


state = {'down': False, 'stale': False, 'reject': False, 'calls': []}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        camera = self.path.split('/')[1]
        if camera == 'c006' and state['down']:
            self.send_error(503)
            return
        sampled = stamp()
        if camera == 'c007' and state['stale']:
            sampled = (datetime.now(timezone.utc)-timedelta(seconds=30)).isoformat()
        payload = dict(camera=camera, stale=False,
            process=dict(camera=camera, sampled_at_utc=stamp(), process_cpu_capacity_percent=20,
                         process_rss_budget_percent=10, queue_depth=None),
            peers={'c006': dict(camera='c006', sampled_at_utc=sampled, stale=False,
                                http_healthy=True, http_probe_latency_ms=3)})
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode())


def send(source, target, gid, t, **kwargs):
    state['calls'].append(kwargs['mode'])
    return dict(event_id='fixture', mode=kwargs['mode'], response=dict(accepted=not state['reject'],
        camera=target, event_id='fixture', mode=kwargs['mode']))


def main():
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f'http://127.0.0.1:{server.server_port}'
    try:
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'decisions.jsonl'
            rt = AdaptiveRuntime('c007', base+'/c007', {'c006':base+'/c006'}, log_path=path, send=send)
            def run(bw, mode, outcome='accepted'):
                row = rt.handoff('c006', 'fixture-gid', 100., bandwidth_mbps=bw, cached_embedding=[1])
                assert row['decision']['mode'] == mode, row
                assert row['outcome'] == outcome, row
                print(f'[PASS] {bw}: {mode}, {outcome}')
            run(None, 'float32')
            run(2, 'int8')
            run(6, 'int8')
            run(8, 'float32')
            state['reject'] = True
            run(2, 'int8', 'unconfirmed')
            assert rt.previous['c006'] == 'float32'
            state['reject'] = False
            state['down'] = True
            run(2, 'defer', 'deferred')
            state['down'] = False
            state['stale'] = True
            run(2, 'defer', 'deferred')
            assert len(state['calls']) == 5
            assert len(path.read_text().splitlines()) == 7
            print('[OK] Adaptive runtime fixture tests passed (7 cases; injected transport).')
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


if __name__ == '__main__':
    main()
