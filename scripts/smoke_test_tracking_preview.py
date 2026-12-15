"""Preview writer, guarded hook, control flag, and API tests without model/Docker."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import base64,json,tempfile,threading,subprocess
from urllib.request import urlopen
from urllib.error import HTTPError
import numpy as np
import cv2
from src.tracking_preview import TrackingPreview
from install_tracking_preview import transform
import run_dashboard as d
from dashboard_control import Controller
from smoke_test_dashboard_control import Child

def main():
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp); p=root/'20261215_181006';p.mkdir(); old=root/'20261215_151307';old.mkdir()
        w=TrackingPreview(p,'run123'); image=np.zeros((480,640,3),np.uint8)
        w.record('handoff',{'camera':'c007','target':'c006','local_id':12,'global_time':145.,'result':{'decision':{'mode':'jpeg','reason':'source_overloaded_offload'},'outcome':'accepted','source_reid_calls':0,'transmission':{'payload_bytes':15000,'response':{'receiver_reid_ms':8}}}})
        w.record('match',{'camera':'c006','local_id':7,'result':{'matched':True,'global_id':'run123-c007-12'}})
        w.record('match',{'camera':'c009','local_id':9,'result':{'matched':False}})
        for c,lid in [('c007',12),('c006',7),('c009',9)]:w.frame(c,1,145.,image,[lid],[[10,20,200,220]])
        r=d.preview_details(root,p.name);assert len(r['frames'])==3 and r['event']['placement']==['c006'] and r['event']['source_reid_calls']==0
        assert r['frames']['c007']['mapped']==1 and r['frames']['c006']['mapped']==1 and r['frames']['c009']['mapped']==0
        decoded=cv2.imdecode(np.frombuffer(base64.b64decode(r['frames']['c007']['jpeg_b64']),np.uint8),cv2.IMREAD_COLOR);assert decoded.shape[0]<=450 and decoded.shape[1]<=800
        assert not image.any();w.frame('c007',2,145.1,image,[],[]);assert d.preview_details(root,p.name)['frames']['c007']['frame_id']==1
        w.record('handoff',{'camera':'c007','target':'c009','local_id':99,'result':{'decision':{'mode':'defer'},'outcome':'deferred','source_reid_calls':0}});r=d.preview_details(root,p.name);assert not r['event']['placement'] and ('c007',99) not in w.ids
        assert not d.preview_details(root,old.name)['frames']
        # Simulate Windows sharing violations without requiring Windows.
        from unittest.mock import patch
        original_replace=Path.replace
        attempts=[]
        def flaky_replace(path, target):
            attempts.append(path.name)
            if len(attempts)==1: raise PermissionError('simulated temporary reader lock')
            return original_replace(path,target)
        w.last.clear()
        with patch.object(Path,'replace',flaky_replace):
            w.frame('c007',3,146.,image,[],[])
        assert len(attempts)==2 and d.preview_details(root,p.name)['frames']['c007']['frame_id']==3
        w.last.clear()
        with patch.object(Path,'replace',side_effect=PermissionError('simulated persistent reader lock')):
            w.frame('c007',4,147.,image,[],[])
            w.record('handoff',{'camera':'c007','target':'c006','local_id':98,'result':{'decision':{'mode':'int8'},'outcome':'accepted'}})
        assert d.preview_details(root,p.name)['frames']['c007']['frame_id']==3
        assert not list(w.folder.glob('*.tmp'))
        w.last.clear()
        w.frame('c007',5,148.,image,[],[])
        w.frame('c006',5,148.,image,[],[])
        w.record('handoff',{'camera':'c007','target':'c009','local_id':99,'result':{'decision':{'mode':'defer'},'outcome':'deferred'}})
        r=d.preview_details(root,p.name)
        assert r['frames']['c007']['frame_id']==5 and r['frames']['c006']['frame_id']==5 and r['event']['outcome']=='deferred'
        print('[PASS] Temporary lock retry, persistent lock preserves snapshot, later frame and event recovery')
        print('[PASS] Actual JPEG snapshot, non-destructive overlay, predicted IDs, throttling and event placement')
        server=d.ThreadingHTTPServer(('127.0.0.1',0),d.make_handler(root,d.ROOT/'dashboard'));t=threading.Thread(target=server.serve_forever,daemon=True);t.start();base=f'http://127.0.0.1:{server.server_port}'
        try:
            with urlopen(base+'/api/preview?id='+p.name) as res: assert len(json.load(res)['frames'])==3
            with urlopen(base+'/preview.js') as res: assert res.status==200
            try: urlopen(base+'/api/preview?id=../');raise AssertionError('invalid path accepted')
            except HTTPError as e: assert e.code==400
        finally:server.shutdown();server.server_close();t.join()
        print('[PASS] Preview HTTP, history without preview, path validation')
        calls=[]
        def run(argv,**kw):return subprocess.CompletedProcess(argv,0,'qdisc noqueue 0: root refcnt 2')
        def spawn(argv,**kw):calls.append(argv);return Child()
        c=Controller(root,run=run,spawn=spawn);config=dict(start=145,end=150,interval=10,target='both',benchmark=True)
        try: c.start(dict(config,web_preview='true'));raise AssertionError('invalid preview accepted')
        except ValueError:pass
        assert c.start(dict(config,web_preview=True))['job']['web_preview'] is True and '--web-preview' in calls[-1]
        print('[PASS] Dashboard opt-in flag and validation')
    fixture='''# Stage 4.1.1: adaptive preflight before output
args = parser.parse_args()
def process_frame(camera,stream):
    perf_writer.writerow([
        camera,
    ])
'''
    new=transform(fixture);assert 'integration.preview_frame' in new and '--web-preview requires --adaptive' in new
    try:transform(new);raise AssertionError('reapplication accepted')
    except ValueError:pass
    print('[PASS] Guarded installer and duplicate protection')
    print('[OK] Tracking preview smoke test passed')
if __name__=='__main__':main()
