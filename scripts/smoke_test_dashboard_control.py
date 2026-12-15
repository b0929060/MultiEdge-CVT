"""Mock Docker and child process; test the controller and HTTP access rules."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from unittest.mock import patch
from dashboard_control import Controller, source_bandwidth
import run_dashboard as d

class Child:
    pid=12345
    code=None
    def poll(self): return self.code
    def send_signal(self,sig): self.code=1

def main():
    assert source_bandwidth('qdisc noqueue 0: root refcnt 2') is None
    assert source_bandwidth('qdisc netem 10: root refcnt 17 delay 20ms rate 2Mbit')==2
    assert source_bandwidth('qdisc netem 10: root rate 500Kbit')==.5
    try: source_bandwidth('qdisc fq_codel 0: root'); raise AssertionError('unknown qdisc accepted')
    except RuntimeError: pass
    print('[PASS] configured bandwidth parsing and unknown qdisc rejection')
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp); commands=[]; child=Child()
        def run(argv,**kwargs):
            commands.append(argv); return subprocess.CompletedProcess(argv,0,'qdisc netem 10: root rate 2Mbit')
        def spawn(argv,**kwargs):
            commands.append(argv); kwargs['stdout'].write(b'preflight\n'); return child
        c=Controller(root,run=run,spawn=spawn)
        config=dict(start=145,end=150,interval=10,target='both',benchmark=True)
        c.network(dict(action='set',edge='c007',delay_ms=20,rate_mbps=2,loss_pct=0)); assert 'set' in commands[-1]
        for invalid in (dict(action='set',edge='bad',delay_ms=0,rate_mbps=2,loss_pct=0),dict(action='set',edge='c007',delay_ms=0,rate_mbps=0,loss_pct=0)):
            try: c.network(invalid); raise AssertionError('invalid network accepted')
            except ValueError: pass
        try: c.start(dict(config,end=144)); raise AssertionError('invalid interval accepted')
        except ValueError: pass
        print('[PASS] validated network and tracking parameters')
        s=c.start(config); assert s['state']=='running' and s['job']['configured_bandwidth_mbps']==2 and s['output']=='preflight\n'
        assert commands[-1][-2:]==['--adaptive-bandwidth-mbps','2.0']
        assert '--benchmark' in commands[-1]
        for fn in (lambda:c.start(config),lambda:c.network(dict(action='clear',edge='c007'))):
            try: fn(); raise AssertionError('concurrent mutation allowed')
            except RuntimeError: pass
        print('[PASS] command construction, log, duplicate-start and shaping locks')
        if os.name=='nt': c.stop()
        else:
            with patch('dashboard_control.os.killpg', side_effect=lambda *a:setattr(child,'code',1)):
                c.stop()
        assert c.status()['state']=='stopped'
        print('[PASS] interrupt request and exit state (mock child)')
        server=d.ThreadingHTTPServer(('127.0.0.1',0),d.make_handler(root,d.ROOT/'dashboard',c))
        t=threading.Thread(target=server.serve_forever,daemon=True);t.start();base=f'http://127.0.0.1:{server.server_port}'
        def post(path,data,origin=base,header='1'):
            req=Request(base+path,data=json.dumps(data).encode(),headers={'Content-Type':'application/json','Origin':origin,'X-MultiEdge-Control':header})
            with urlopen(req) as res:return json.load(res)
        try:
            with urlopen(base+'/api/control/status') as res: assert json.load(res)['state']=='stopped'
            with urlopen(base+'/control.js') as res: assert res.status==200
            for origin,header in [('https://example.com','1'),(base,'0')]:
                try: post('/api/control/network',{'action':'show'},origin,header); raise AssertionError('cross-origin accepted')
                except HTTPError as e: assert e.code==403
            assert 'qdisc' in post('/api/control/network',{'action':'show'})['output']
            try: post('/api/control/start',dict(config,target='bad')); raise AssertionError('invalid target accepted')
            except HTTPError as e: assert e.code==400
            print('[PASS] HTTP routes, same-origin guard and error responses')
        finally:server.shutdown();server.server_close();t.join()
    print('[OK] Dashboard control smoke test passed')
if __name__=='__main__': main()
