"""JSON-lines relay over docker exec, only to this container's loopback API."""
import json
import sys
from rpc_http_client import RPCClient, STATS_PATH

PATHS = {'/health': 'GET', '/resources': 'GET', '/identities': 'GET',
         '/handoff/reuse-capability': 'GET', '/reset': 'POST', '/reid/local': 'POST', '/handoff/adaptive': 'POST', '/match': 'POST'}

def serve():
    client = RPCClient()
    for line in sys.stdin:
        try:
            msg = json.loads(line)
            path = msg['path']
            if path == STATS_PATH:
                if msg.get('body') not in (None, {}):
                    raise ValueError('stats command takes no body')
                print(json.dumps({'ok': True, 'data': client.report()}, allow_nan=False), flush=True)
                continue
            method = PATHS[path]
            data = json.dumps(msg.get('body') or {}, allow_nan=False).encode() if method == 'POST' else None
            result = {'ok': True, 'data': client.request(path, method, data)}
        except Exception as e:
            result = {'ok': False, 'error': str(e)}
        print(json.dumps(result, allow_nan=False), flush=True)
    client.close()

if __name__ == '__main__':
    serve()
