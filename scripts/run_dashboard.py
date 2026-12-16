"""Local monitoring and experiment control for MultiEdge-CVT Stage 4.2 (stdlib only)."""
import argparse
import csv
import json
import re
import time
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from urllib.request import build_opener, ProxyHandler
from dashboard_control import Controller
from dashboard_camera_selection import SelectionView, model_catalog
from dashboard_predictive import PredictiveView, historical_config, deployment

ROOT = Path(__file__).resolve().parents[1]
PORTS = {'c007': 8007, 'c006': 8006, 'c009': 8009}
RUN_RE = re.compile(r'\d{8}_\d{6}')
MAX_LOG = 32 * 1024 * 1024

def read_json(path):
    try:
        if path.stat().st_size > 1024 * 1024: return None
        with path.open(encoding='utf-8-sig') as f: return json.load(f)
    except (OSError, ValueError): return None

def resources():
    def get(item):
        camera, port = item
        try:
            with build_opener(ProxyHandler({})).open(f'http://127.0.0.1:{port}/resources', timeout=2) as r:
                snap = json.loads(r.read(1024 * 1024))
            if snap.get('camera') != camera: raise ValueError('camera mismatch')
            return camera, {'reachable': True, 'snapshot': snap}
        except (OSError, ValueError, TypeError, AttributeError) as e:
            return camera, {'reachable': False, 'error': str(e)}
    with ThreadPoolExecutor(max_workers=3) as pool:
        return dict(pool.map(get, PORTS.items()))

def run_list(root):
    if not root.is_dir(): return []
    rows=[]
    for p in sorted(root.iterdir(), reverse=True):
        if not RUN_RE.fullmatch(p.name) or not p.is_dir() or p.is_symlink() or p.resolve().parent != root.resolve(): continue
        summary=read_json(p/'adaptive_summary.json')
        summary=summary if isinstance(summary,dict) else None
        try: has_log=(p/'adaptive_tracking.jsonl').stat().st_size>0
        except OSError: has_log=False
        rows.append({'id':p.name, 'summary':summary, 'status':'complete' if summary is not None else 'partial' if has_log else 'empty'})
    return rows

def run_details(root, name):
    if not RUN_RE.fullmatch(name): raise ValueError('invalid run ID')
    p=root/name
    if not p.is_dir() or p.is_symlink() or p.resolve().parent!=root.resolve(): raise FileNotFoundError('run not found')
    recent=deque(maxlen=60); counts=Counter(); payload=Counter(); rtts=Counter(); rtt_n=Counter(); bytes_n=Counter(); settings={}; warning=[]; malformed=0; total=0
    log=p/'adaptive_tracking.jsonl'
    selection_view=SelectionView(); predictive_view=PredictiveView(); selection_log_available=False
    if log.is_file():
        with log.open('rb') as f:
            # Read only complete lines up to a fixed snapshot size; never count a partial write.
            size=log.stat().st_size
            selection_log_available=size<=MAX_LOG
            if size>MAX_LOG:
                warning.append('Log exceeds 32 MiB; showing final summary only.'); size=0
            while f.tell()<size:
                line=f.readline(size-f.tell())
                if not line.endswith(b'\n'): break
                try: row=json.loads(line)
                except (ValueError,UnicodeError): malformed+=1; continue
                if not isinstance(row,dict): malformed+=1; continue
                selection_view.add(row)
                predictive_view.add(row)
                if row.get('kind')=='run_start': settings=row; continue
                result=row.get('result')
                if not isinstance(result,dict): continue
                if row.get('kind')=='handoff':
                    decision=result.get('decision') or {}; tx=result.get('transmission') or {}; response=tx.get('response') or {}
                    mode=decision.get('mode','unknown'); outcome=result.get('outcome','unknown')
                    counts['handoff_attempts']+=1; counts['mode_'+mode]+=1; counts['outcome_'+outcome]+=1
                    counts['source_reid_calls']+=result.get('source_reid_calls') or 0
                    b=tx.get('payload_bytes'); rtt=tx.get('request_rtt_ms')
                    if isinstance(b,(int,float)): payload[mode]+=b; bytes_n[mode]+=1
                    if isinstance(rtt,(int,float)): rtts[mode]+=rtt; rtt_n[mode]+=1
                    recent.append(dict(kind='handoff',time=row.get('global_time'),camera=row.get('camera'),target=row.get('target'),local_id=row.get('local_id'),mode=mode,reason=decision.get('reason'),outcome=outcome,bytes=b,rtt_ms=rtt,source_reid_calls=result.get('source_reid_calls'),receiver_reid_ms=response.get('receiver_reid_ms')))
                elif row.get('kind')=='match':
                    counts['match_attempts']+=1; counts['matched' if result.get('matched') else 'unmatched']+=1
                    recent.append(dict(kind='match',time=row.get('global_time'),camera=row.get('camera'),local_id=row.get('local_id'),outcome='matched' if result.get('matched') else 'unmatched',global_id=result.get('global_id'),similarity=result.get('similarity')))
                total+=1
    if malformed: warning.append(f'{malformed} malformed log records skipped')
    summary=read_json(p/'adaptive_summary.json'); summary=summary if isinstance(summary,dict) else None
    mappings=[]
    try:
        with (p/'global_id_mapping.csv').open(encoding='utf-8-sig',newline='') as f:
            for row in csv.DictReader(f):
                if len(mappings)>=100: warning.append('Showing first 100 mappings'); break
                mappings.append(row)
    except OSError: pass
    return dict(predictive_view=predictive_view.finish(summary,selection_log_available,malformed),predictive_config=historical_config(p),camera_selection_view=selection_view.finish(summary,selection_log_available,malformed),id=name,status='complete' if summary is not None else 'partial' if settings or total or (log.is_file() and log.stat().st_size>0) else 'empty',summary=summary,partial_counts=dict(counts),settings=settings,recent=list(reversed(recent)),mappings=mappings,records=total,warnings=warning,traffic={m:{'payload_bytes':payload[m] if bytes_n[m] else None,'payload_samples':bytes_n[m],'mean_rtt_ms':rtts[m]/rtt_n[m] if rtt_n[m] else None,'rtt_samples':rtt_n[m]} for m in ('float32','int8','jpeg')})

def preview_details(root, name):
    if not RUN_RE.fullmatch(name): raise ValueError('invalid run ID')
    p=root/name
    if not p.is_dir() or p.is_symlink() or p.resolve().parent!=root.resolve(): raise FileNotFoundError('run not found')
    folder=p/'preview'
    if folder.is_symlink() or folder.resolve().parent!=p.resolve(): raise ValueError('invalid preview directory')
    def snapshot(filename):
        f=folder/filename
        if f.is_symlink(): return None
        obj=read_json(f)
        if not isinstance(obj,dict): return None
        at=obj.get('at')
        obj['age_s']=max(0,time.time()-at) if isinstance(at,(int,float)) else None
        return obj
    frames={}
    for c in PORTS:
        row=snapshot(c+'.json')
        if row and row.get('camera')==c and isinstance(row.get('jpeg_b64'),str): frames[c]=row
    return {'id':name,'frames':frames,'event':snapshot('event.json'),
            'complete':isinstance(read_json(p/'adaptive_summary.json'),dict)}

def live_preview_details(root, control):
    job = control.preview_job()
    data = None
    if job['enabled'] and job['run_id']:
        try:
            data = preview_details(root, job['run_id'])
        except (FileNotFoundError, OSError, ValueError):
            pass  # startup, partial Windows snapshot, or invalid path; never guess a Run
    # A new job might have started while its predecessor's files were read.
    current = control.preview_job()
    if current['job_id'] != job['job_id'] or current['run_id'] != job['run_id']:
        return dict(current, preview=None)
    return dict(current, preview=data)

def make_handler(root, static, control=None):
    control = control or Controller(ROOT)
    class Handler(BaseHTTPRequestHandler):
        def reply(self,status,body,kind='application/json; charset=utf-8'):
            if not isinstance(body,bytes): body=json.dumps(body,ensure_ascii=False,allow_nan=False).encode('utf-8')
            self.send_response(status); self.send_header('Content-Type',kind); self.send_header('Content-Length',str(len(body))); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.send_header('Content-Security-Policy',"default-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'"); self.end_headers(); self.wfile.write(body)
        def do_GET(self):
            # Refuse non-loopback Host values (including DNS-rebinding requests).
            host=self.headers.get('Host','').split(':')[0]
            if host not in ('127.0.0.1','localhost'): return self.reply(403,{'error':'local access only'})
            u=urlsplit(self.path)
            assets={'/':('index.html','text/html; charset=utf-8'),'/app.js':('app.js','text/javascript; charset=utf-8'),'/style.css':('style.css','text/css; charset=utf-8'),'/control.js':('control.js','text/javascript; charset=utf-8'),'/preview.js':('preview.js','text/javascript; charset=utf-8')}
            assets['/camera_selection.js']=('camera_selection.js','text/javascript; charset=utf-8')
            assets['/predictive.js']=('predictive.js','text/javascript; charset=utf-8')
            try:
                if u.path=='/api/deployment':
                    try: return self.reply(200,deployment(control))
                    except RuntimeError as e: return self.reply(409,{'error':str(e)})
                if u.path=='/api/camera-models': return self.reply(200,model_catalog(control.root))
                if u.path in assets:
                    name,kind=assets[u.path]; return self.reply(200,(static/name).read_bytes(),kind)
                if u.path=='/api/resources': return self.reply(200,{'at':datetime.now(timezone.utc).isoformat(),'nodes':resources()})
                if u.path=='/api/live-preview': return self.reply(200,live_preview_details(root,control))
                if u.path=='/api/control/status': return self.reply(200,control.status())
                if u.path=='/api/runs': return self.reply(200,{'runs':run_list(root)})
                if u.path=='/api/preview': return self.reply(200,preview_details(root,parse_qs(u.query).get('id',[''])[0]))
                if u.path=='/api/run': return self.reply(200,run_details(root,parse_qs(u.query).get('id',[''])[0]))
                return self.reply(404,{'error':'not found'})
            except (ValueError,FileNotFoundError) as e: return self.reply(400,{'error':str(e)})
            except OSError: return self.reply(503,{'error':'file temporarily unavailable'})
        def do_POST(self):
            host=self.headers.get('Host','')
            allowed={f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}'}
            if host not in allowed or self.headers.get('Origin')!='http://'+host or self.headers.get('X-MultiEdge-Control')!='1':
                return self.reply(403,{'error':'same-origin local control only'})
            if self.headers.get_content_type()!='application/json': return self.reply(415,{'error':'JSON required'})
            try:
                length=int(self.headers.get('Content-Length','0'))
                if not 0<length<=4096: raise ValueError('Invalid body length')
                data=json.loads(self.rfile.read(length))
                if not isinstance(data,dict): raise ValueError('JSON object required')
                path=urlsplit(self.path).path
                if path=='/api/control/network': result=control.network(data)
                elif path=='/api/control/start': result=control.start(data)
                elif path=='/api/control/stop': result=control.stop()
                else: return self.reply(404,{'error':'not found'})
                return self.reply(200,result)
            except (ValueError,TypeError) as e: return self.reply(400,{'error':str(e)})
            except (RuntimeError,OSError) as e: return self.reply(409,{'error':str(e)})
        def log_message(self,*args): pass
    return Handler

def main():
    p=argparse.ArgumentParser(); p.add_argument('--port',type=int,default=8501); args=p.parse_args()
    control=Controller(ROOT)
    server=ThreadingHTTPServer(('127.0.0.1',args.port),make_handler(ROOT/'results/adaptive_tracking', ROOT/'dashboard',control))
    print(f'Dashboard: http://127.0.0.1:{args.port} (Ctrl+C to stop)',flush=True)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally:
        if control.running():
            print('Tracking child still running. Stop it from the dashboard before shutdown; log:',control.log,flush=True)
        server.server_close()
if __name__=='__main__': main()
