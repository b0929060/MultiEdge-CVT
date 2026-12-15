"""Mock transport checks; no GPU, model or Docker required."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import tempfile
from types import SimpleNamespace
import base64
import json
import numpy as np
from src.tracking_integration import TrackingIntegration
from install_tracking_integration import transform

class FakeRelay:
    def __init__(self,c): self.c=c; self.calls=[]; self.closed=False
    def call(self,path,body=None):
        self.calls.append((path,body))
        if path=='/health': return {'camera':self.c}
        if path=='/resources': return {'stale':False,'reid':{'model_ready':True}}
        if path=='/reset': return {'status':'reset'}
        if path=='/handoff/adaptive':
            assert self.c=='c007' and body['target_camera']=='c006' and body['event_time']==145.0
            assert base64.b64decode(body['png_b64']).startswith(b'\x89PNG')
            return {'decision':{'mode':'jpeg'},'outcome':'accepted','source_reid_calls':0,'source_reid_ms':0}
        if path=='/reid/local': return {'camera':self.c,'embedding_b64':base64.b64encode(np.ones(512,dtype='<f4').tobytes()).decode()}
        if path=='/match': return {'camera':self.c,'local_id':body['local_id'],'matched':True,'global_id':'example'}
        if path=='/identities': return [{'camera':self.c,'local_id':4,'global_id':'example'}]
        raise AssertionError(path)
    def close(self): self.closed=True

def main():
    a=SimpleNamespace(adaptive_target='c006',adaptive_bandwidth_mbps=30,adaptive_ttl=15,adaptive_threshold=.4,reid_interval=10)
    with tempfile.TemporaryDirectory() as d:
        x=TrackingIntegration(d,a,FakeRelay)
        crop=np.zeros((40,50,3),np.uint8)
        assert x.due(1,1) and x.source(1,1,145.0,crop)==[] and not x.due(1,10) and x.due(1,11)
        assert not any(p=='/reid/local' for p,_ in x.relays['c007'].calls)
        print('[PASS] JPEG source bypass and separate interval schedule')
        f=x.extract('c006',crop); x.match('c006',4,12,146,f); x.match('c009',5,12,146,f)
        assert f.shape==(512,) and not any(p=='/match' for p,_ in x.relays['c009'].calls)
        print('[PASS] target worker extraction and fixed target matching')
        x.finish(); x.close(); assert all(r.closed for r in x.relays.values())
        summary=json.loads((Path(d)/'adaptive_summary.json').read_text())
        assert summary['mode_jpeg']==1 and summary['source_reid_calls']==0 and summary['unique_target_assignments']==1
        assert (Path(d)/'global_id_mapping.csv').is_file()
        print('[PASS] logs, mapping, summary and relay cleanup')
    # Fixture reproduces the exact anchors observed in the upstream script, not a full tracker execution.
    s='''args = parser.parse_args()
OUTPUT = (ROOT / "results" / "multicam_tracking" / run_name)
reid_model = VehicleReID(
    ROOT / "models" / "vehicle_reid.onnx"
)
def frame():
    if True:
        if True:
            if cache.should_extract(
                local_id,
                index + 1
            ):
                if True:
                    reid_start = time.perf_counter()
                    feature = reid_model.extract(
                        crop
                    )
                    cache.update(local_id, index + 1, feature)
                    feature_events.append({"embedding": feature})
            cx = (x1 + x2) / 2
try:
    pass
finally:
    cv2.destroyAllWindows()
'''
    new=transform(s); assert 'integration.source' in new and 'integration.match' in new
    try: transform(new)
    except ValueError: pass
    else: raise AssertionError('reapply should fail')
    print('[PASS] guarded installer fixture and duplicate install rejection')
    print('[OK] Tracking integration smoke test passed')
if __name__=='__main__': main()
