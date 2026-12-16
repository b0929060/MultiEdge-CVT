"""Real loopback HTTP/1.1 transport tests; optional installed host analyzer tests."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import io
import contextlib
import sys
import socket
import threading
import time
from rpc_http_client import RPCClient, IDLE_LIMIT_S


class Handler(BaseHTTPRequestHandler):
    protocol_version='HTTP/1.1'
    def log_message(self,*a):pass
    def do_GET(self):self.do_POST()
    def do_POST(self):
        body=self.rfile.read(int(self.headers.get('Content-Length','0')))
        self.server.calls.append((self.path,body))
        if self.path=='/lost':
            self.connection.shutdown(socket.SHUT_RDWR);self.close_connection=True;return
        status=502 if self.path=='/bad' else 200
        data=b'{broken' if self.path=='/invalid' else json.dumps(dict(path=self.path,body=body.decode())).encode()
        self.send_response(status);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(data)))
        if self.path=='/close':self.send_header('Connection','close');self.close_connection=True
        self.end_headers();self.wfile.write(data)


def transport():
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);server.calls=[]
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    port=server.server_address[1];clients=[]
    def client(enabled,diagnostics=True):
        c=RPCClient(enabled,diagnostics,port=port,timeout=2);clients.append(c);return c
    def fail(c,path):
        n=len(server.calls)
        try:c.request(path,'POST',b'{}')
        except Exception:pass
        else:raise AssertionError('expected failure')
        assert len(server.calls)==n+1, 'request automatically retried'
    try:
        replies=[]
        for enabled in (False,True):
            c=client(enabled);c.request('/health','GET',None);c.request('/reset','POST',b'{}')
            reply=[c.request('/match','POST',b'{"a":1}'),c.request('/reid/local','POST',b'{"b":2}'),c.request('/identities','GET',None)]
            replies.append(reply);r=c.report();assert r['reset_count']==1 and len(r['rows'])==3
            assert [x['connects'] for x in r['rows']]==([1,0,0] if enabled else [1,1,1])
            assert [x['reused'] for x in r['rows']]==([False,True,True] if enabled else [False]*3)
            c.close()
        assert replies[0]==replies[1]
        print('[PASS] real HTTP/1.1 OFF/ON parity, actual TCP counts, reset scope')
        c=client(True);c.request('/reset','POST',b'{}');c.request('/close','GET',None);c.request('/match','POST',b'{}')
        assert [x['connects'] for x in c.report()['rows']]==[1,1]
        time.sleep(IDLE_LIMIT_S+.05);c.request('/match','POST',b'{}');assert c.report()['rows'][-1]['connects']==1
        for path in ('/bad','/invalid','/lost'):
            fail(c,path);assert c.conn is None and c.report()['rows'][-1]['ok'] is False
            c.request('/match','POST',b'{}');assert c.report()['rows'][-1]['connects']==1
        # New request after an observed failure is distinct; no automatic retry of failed POST.
        c.close();c=client(False,False);assert c.request('/health','GET',None)['path']=='/health';assert not c.rows
        try:c.report()
        except ValueError:pass
        else:raise AssertionError('diagnostics should be disabled')
        print('[PASS] explicit close, idle retirement, HTTP error, malformed JSON, lost POST without replay, diagnostics OFF')
        # Exercise installed JSON-lines relay using the same real loopback server.
        import tracking_rpc
        old_client=tracking_rpc.RPCClient;old_stdin=sys.stdin
        output=io.StringIO();n=len(server.calls)
        try:
            tracking_rpc.RPCClient=lambda:client(True)
            messages=[dict(path='/reset',body={}),dict(path='/match',body={'test':1}),dict(path='/reid/local',body={'test':2}),dict(path='/not-whitelisted'),dict(path='/__rpc/stats')]
            sys.stdin=io.StringIO(''.join(json.dumps(m)+'\n' for m in messages))
            with contextlib.redirect_stdout(output):tracking_rpc.serve()
        finally:
            tracking_rpc.RPCClient=old_client;sys.stdin=old_stdin
        replies=[json.loads(line) for line in output.getvalue().splitlines()]
        assert [r['ok'] for r in replies]==[True,True,True,False,True]
        assert len(server.calls)==n+3
        assert [x['connects'] for x in replies[-1]['data']['rows']]==[1,0]
        print('[PASS] installed JSON-lines relay, HTTP allowlist, local diagnostics do not send HTTP')
    finally:
        for c in clients:c.close()
        server.shutdown();server.server_close();thread.join()


def analyzer():
    from compare_rpc_keepalive import relay_metrics,CAMERAS
    import copy
    host=dict(run='fixture',adapter_run_id='fixture-id',phases={'source > rpc:c007:/handoff/adaptive':{'inclusive':{'count':2,'total_ms':10.}},'finish > rpc:c006:/identities':{'inclusive':{'count':1,'total_ms':5.}}})
    expected={('c007','/handoff/adaptive'):2,('c006','/identities'):1}
    r=dict(schema=1,run='fixture',adapter_run_id='fixture-id',cameras={c:dict(schema=1,enabled=True,reset_count=1,scope='after_reset_including_final_identities',rows=[]) for c in CAMERAS})
    def row(path,connects,reused,method='POST'):return dict(path=path,method=method,ok=True,connects=connects,reused=reused,elapsed_ms=1.)
    r['cameras']['c007']['rows']=[row('/handoff/adaptive',1,False),row('/handoff/adaptive',0,True)]
    r['cameras']['c006']['rows']=[row('/identities',1,False,'GET')]
    out=relay_metrics(r,host,expected,True);assert out['requests']==2 and out['tcp_connects']==1 and out['reused_requests']==1 and len(out['endpoints'])==2
    for mutation in ('missing','fake_reuse','wrong_run','wrong_flag','failed'):
        x=copy.deepcopy(r)
        if mutation=='missing':x['cameras']['c007']['rows'].pop()
        elif mutation=='fake_reuse':x['cameras']['c007']['rows'][1]['connects']=1
        elif mutation=='wrong_run':x['adapter_run_id']='other'
        elif mutation=='wrong_flag':x['cameras']['c007']['enabled']=False
        else:x['cameras']['c007']['rows'][1]['ok']=False
        try:relay_metrics(x,host,expected,True)
        except ValueError:pass
        else:raise AssertionError(mutation+' accepted')
    print('[PASS] host/relay counts, final identities exclusion, report association, invalid accounting rejection')
    # Verify modified Host wrapper takes reports after timed finish, not through RPC hook.
    from run_profiled_tracking import Recorder,instrument
    from types import SimpleNamespace
    import os
    calls=[]
    class Relay:
        def call(self,path):calls.append(path);return {'ok':True}
    class Adapter:
        def __init__(self):self.relays={c:Relay() for c in CAMERAS}
        def due(self):pass
        def observe_source(self):pass
        def source(self):pass
        def record(self):pass
        def extract(self,c):pass
        def match(self,c):pass
        def call(self,c,path):return self.relays[c].call(path)
        def finish(self):self.call('c006','/identities');return 'finished'
    mod=SimpleNamespace(TrackingIntegration=Adapter,png_body=lambda x:x)
    rec=Recorder();old=os.environ.get('MULTIEDGE_RPC_DIAGNOSTICS');original=Adapter.finish
    try:
        os.environ['MULTIEDGE_RPC_DIAGNOSTICS']='1'
        with instrument(mod,rec):
            assert Adapter().finish()=='finished'
    finally:
        if old is None:os.environ.pop('MULTIEDGE_RPC_DIAGNOSTICS',None)
        else:os.environ['MULTIEDGE_RPC_DIAGNOSTICS']=old
    assert calls==['/identities']+['/__rpc/stats']*3 and set(rec.rpc_reports)==set(CAMERAS)
    assert 'finish > rpc:c006:/identities' in rec.report() and not any('/__rpc/stats' in k for k in rec.report())
    assert Adapter.finish is original
    print('[PASS] host diagnostic collection outside timed finish and original hook restoration')


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--host',action='store_true');a=p.parse_args()
    transport()
    if a.host:analyzer()
    print('[OK] RPC keep-alive smoke tests passed')
