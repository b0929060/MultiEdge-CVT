"""JSON-lines relay over docker exec, only to this container's loopback API."""
import json
import sys
from urllib.request import Request, build_opener, ProxyHandler
from urllib.error import HTTPError

PATHS = {'/health': 'GET', '/resources': 'GET', '/identities': 'GET',
         '/handoff/reuse-capability': 'GET', '/reset': 'POST', '/reid/local': 'POST', '/handoff/adaptive': 'POST', '/match': 'POST'}

def serve():
    opener = build_opener(ProxyHandler({}))
    for line in sys.stdin:
        try:
            msg = json.loads(line)
            path = msg['path']
            method = PATHS[path]
            data = json.dumps(msg.get('body') or {}, allow_nan=False).encode() if method == 'POST' else None
            req = Request('http://127.0.0.1:8000'+path, data=data, method=method,
                          headers={'Content-Type':'application/json'})
            with opener.open(req, timeout=150) as resp:
                result = {'ok': True, 'data': json.load(resp)}
        except HTTPError as e:
            result = {'ok': False, 'error': f'HTTP {e.code}: {e.read(1500).decode(errors="replace")}'}
        except Exception as e:
            result = {'ok': False, 'error': str(e)}
        print(json.dumps(result, allow_nan=False), flush=True)

if __name__ == '__main__':
    serve()
