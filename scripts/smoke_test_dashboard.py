"""Exercise dashboard API with temporary records; does not require Docker."""
import json
import tempfile
import threading
from pathlib import Path
from urllib.request import urlopen
from urllib.error import HTTPError
from unittest.mock import patch
import run_dashboard as d

def main():
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp); p=root/'20261215_151342'; p.mkdir()
        rows=[{'kind':'run_start','bandwidth_mbps':2}, {'kind':'handoff','global_time':145.3,'camera':'c007','target':'c009','local_id':3,'result':{'decision':{'mode':'int8','reason':'low_bandwidth'},'outcome':'accepted','source_reid_calls':1,'transmission':{'payload_bytes':800,'request_rtt_ms':30,'response':{}}}}, {'kind':'match','global_time':146.2,'camera':'c009','local_id':7,'result':{'matched':True,'global_id':'run-c007-3','similarity':0.65}}]
        (p/'adaptive_tracking.jsonl').write_text(''.join(json.dumps(x)+'\n' for x in rows)+'{"kind":',encoding='utf-8')
        (p/'global_id_mapping.csv').write_text('camera,local_id,global_id,similarity,assigned_time\nc009,7,run-c007-3,0.65,146.2\n',encoding='utf-8')
        r=d.run_details(root,p.name); assert r['summary'] is None and r['records']==2 and r['partial_counts']['matched']==1 and r['partial_counts']['mode_int8']==1
        assert r['traffic']['int8']['payload_bytes']==800 and r['traffic']['float32']['payload_bytes'] is None
        assert r['recent'][1]['reason']=='low_bandwidth' and r['mappings'][0]['local_id']=='7'
        print('[PASS] Partial log, incomplete line, transmission fields and mapping')
        summary={'handoff_attempts':1,'mode_int8':1,'matched':1,'unique_target_assignments':1,'adapter_wall_s':12.5}; (p/'adaptive_summary.json').write_text(json.dumps(summary))
        assert d.run_list(root)[0]['summary']==summary and d.run_details(root,p.name)['summary']==summary
        print('[PASS] Completed summary and run discovery')
        (root/'unrelated').mkdir(); assert len(d.run_list(root))==1
        try: d.run_details(root,'../'); raise AssertionError('invalid path accepted')
        except ValueError: pass
        print('[PASS] Run ID validation')
        fake={'c007':{'reachable':True,'snapshot':{'camera':'c007','stale':False}},'c006':{'reachable':False,'error':'offline'},'c009':{'reachable':False,'error':'offline'}}
        with patch.object(d,'resources',return_value=fake):
            server=d.ThreadingHTTPServer(('127.0.0.1',0),d.make_handler(root,d.ROOT/'dashboard'))
            thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
            base='http://127.0.0.1:'+str(server.server_port)
            try:
                for path in ('/','/app.js','/style.css'):
                    with urlopen(base+path) as res: assert res.status==200 and res.read()
                with urlopen(base+'/api/resources') as res: assert json.load(res)['nodes']==fake
                with urlopen(base+'/api/runs') as res: assert json.load(res)['runs'][0]['id']==p.name
                with urlopen(base+'/api/run?id='+p.name) as res: assert json.load(res)['summary']==summary
                try: urlopen(base+'/api/run?id=../'); raise AssertionError('invalid path accepted')
                except HTTPError as e: assert e.code==400
            finally: server.shutdown();server.server_close();thread.join()
        print('[PASS] HTTP routes, static assets, offline data and invalid run')
    print('[OK] Dashboard smoke test passed')
if __name__=='__main__': main()
