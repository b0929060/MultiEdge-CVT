"""Mock relay startup, failure cleanup, guarded tracker installer and run states."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import base64,json,tempfile
from types import SimpleNamespace
import numpy as np
from src.tracking_integration import TrackingIntegration, ensure_ready, CAMERAS
from install_startup_fix import transform
from run_dashboard import run_details, run_list

class Fake:
    def __init__(self,c,*,cold=False,offline=False,fail=False,stale=False):
        self.c=c;self.ready=not cold;self.offline=offline;self.fail=fail;self.stale=stale;self.calls=[];self.closed=False
    def call(self,path,body=None):
        self.calls.append(path)
        if path=='/health':
            if self.offline: raise RuntimeError('offline')
            return {'camera':self.c}
        if path=='/resources': return {'camera':self.c,'stale':self.stale,'reid':{'model_ready':self.ready,'queue_depth':0,'active_inference':0}}
        if path=='/reid/local':
            if self.fail: raise RuntimeError('model load failed')
            self.ready=True
            return {'camera':self.c,'embedding_b64':base64.b64encode(np.ones(512,dtype='<f4').tobytes()).decode()}
        if path=='/reset': return {'status':'reset'}
        raise AssertionError(path)
    def close(self):self.closed=True

def setup(root,**kw):
    relays={c:Fake(c,**(kw if c=='c009' else {})) for c in CAMERAS}
    args=SimpleNamespace(adaptive_target='both',adaptive_bandwidth_mbps=None,adaptive_ttl=15,adaptive_threshold=.4,start=145,end=150,benchmark=True)
    def create():return TrackingIntegration(root,args,relays.__getitem__,preflight=lambda r:ensure_ready(r,wait_s=0,poll_s=0,body_factory=lambda:{'png_b64':'fixture'}))
    return relays,create

def main():
    with tempfile.TemporaryDirectory() as d:
        root=Path(d);p=root/'20261215_190001'
        relays,create=setup(p,cold=True);x=create();x.close()
        assert all(r.closed for r in relays.values())
        assert relays['c009'].calls.count('/reid/local')==1 and all('/reid/local' not in relays[c].calls for c in ('c007','c006'))
        assert all('/reset' in r.calls for r in relays.values())
        row=json.loads((p/'adaptive_tracking.jsonl').read_text());assert row['kind']=='run_start' and row['start_s']==145 and row['timing_scope']=='after_preflight'
        print('[PASS] Cold worker warmed once; ready workers skipped; valid run created')
        for i,kw in enumerate(({'offline':True},{'cold':True,'fail':True},{'stale':True})):
            p=root/f'20261215_19000{i+2}';relays,create=setup(p,**kw)
            try:create()
            except RuntimeError as e:assert 'c009' in str(e)
            else:raise AssertionError('startup should fail')
            assert not p.exists() and all(r.closed and '/reset' not in r.calls for r in relays.values())
            print('[PASS] Failed startup leaves no run and closes relays:',kw)
        empty=root/'20261215_190005';empty.mkdir();(empty/'adaptive_tracking.jsonl').touch()
        assert run_details(root,empty.name)['status']=='empty' and run_list(root)[0]['status']=='empty'
        assert run_list(root)[-1]['status']=='partial'
        print('[PASS] Legacy empty run is distinguished from partial data')
    s='''args = parser.parse_args()
OUTPUT = ROOT / "results" / "adaptive_tracking" / run_name
OUTPUT.mkdir(parents=True, exist_ok=True)
streams = {}
integration = None
if args.adaptive:
    from src.tracking_integration import TrackingIntegration
    integration = TrackingIntegration(OUTPUT, args)
    reid_model = None
else:
    reid_model = VehicleReID(ROOT / "models" / "vehicle_reid.onnx")
for camera in CAMERAS:
    streams[camera] = initialize(camera)
track_file = open(OUTPUT / "tracking_results.csv", "w")
'''
    new=transform(s);assert new.index('integration = TrackingIntegration')>new.index('streams[camera] = initialize')
    assert new.index('integration = TrackingIntegration')<new.index('track_file = open')
    assert 'if not args.adaptive:\n    OUTPUT.mkdir' in new
    try:transform(new)
    except ValueError:pass
    else:raise AssertionError('duplicate install should fail')
    print('[PASS] Guarded installer preserves baseline and moves adaptive preflight before output')
    print('[OK] Startup fix smoke test passed')
if __name__=='__main__':main()
