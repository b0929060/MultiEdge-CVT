"""Host synthetic test; --real tests the installed ONNX model inside an Edge image."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from src.openvino_tuning import compile_cpu, configuration, validate_effective, ENV, REPORT_ENV, PROFILES


class Compiled:
    def __init__(self, config):self.config=config
    def get_property(self,k):return self.config.get(k,{'INFERENCE_NUM_THREADS':8,'NUM_STREAMS':1,'PERFORMANCE_HINT':'LATENCY','INFERENCE_PRECISION_HINT':'f32'}[k] if k in ('INFERENCE_NUM_THREADS','NUM_STREAMS','PERFORMANCE_HINT','INFERENCE_PRECISION_HINT') else None)

class Core:
    def __init__(self):self.calls=[]
    def compile_model(self,*args):self.calls.append(args);return Compiled(args[2] if len(args)==3 else {})


def fake():
    with tempfile.TemporaryDirectory() as td:
        model=Path(td)/'model.onnx';model.write_bytes(b'test');report=Path(td)/'report.json'
        core=Core();obj=object()
        for profile in PROFILES:
            with patch.dict(os.environ,{ENV:profile,REPORT_ENV:str(report)}):
                compiled=compile_cpu(core,obj,model,'mock')
            assert core.calls[-1]==((obj,'CPU') if profile=='auto' else (obj,'CPU',configuration(profile)))
            r=json.loads(report.read_text());assert r['profile']==profile and r['model_sha256']==hashlib.sha256(b'test').hexdigest()
            assert r['requested']==configuration(profile);validate_effective(profile,r['effective'])
        with patch.dict(os.environ,{ENV:'invalid'}):
            try:compile_cpu(core,obj,model,'mock')
            except ValueError:pass
            else:raise AssertionError('invalid profile accepted')
        for bad in ({'NUM_STREAMS':1,'INFERENCE_NUM_THREADS':1},{'NUM_STREAMS':2,'INFERENCE_NUM_THREADS':2},{}):
            try:validate_effective('t2',bad)
            except ValueError:pass
            else:raise AssertionError('wrong effective properties accepted')
    print('[PASS] default compile parity, explicit settings, effective-property rejection and report hashing')
    from compare_openvino_tuning import config_gates, compare, timing_metrics, CAMERAS
    import copy
    config={c:dict(image_id='image',model_sha256='sha',openvino_version='version',cpu_count=16,affinity=[0,1],cgroup={},effective={'INFERENCE_PRECISION_HINT':'f32','PERFORMANCE_HINT':'LATENCY'}) for c in CAMERAS}
    r=dict(configs=config,metadata={'adapter_wall_s':1},counts={'source':167},frames={'c007':1},tracking='csv',routes={1:2},matches={1:2},sets={'correct_first':{1},'correct_any':{1}})
    other=copy.deepcopy(r);other['metadata']['adapter_wall_s']=2;assert all(compare(r,other).values())
    other['matches']={1:3};assert not compare(r,other)['matches_equal']
    other['configs']['c009']['effective'].pop('INFERENCE_PRECISION_HINT');assert not config_gates(r['configs'],other['configs'])['same_precision_and_hint']
    other['configs']['c006']['image_id']='changed';assert not config_gates(r['configs'],other['configs'])['same_runtime']
    edge={'phases':[],'endpoints':[]}
    for c in CAMERAS:
        ep='/handoff/adaptive' if c=='c007' else '/reid/local';edge['phases'].append(dict(camera=c,endpoint=ep,path='model > model_inference',inclusive={'count':1,'total_ms':2}));edge['endpoints'].append(dict(camera=c,endpoint=ep,server={'count':1},host={'count':1}))
    assert timing_metrics(edge)['c009']['inference']['total_ms']==2
    print('[PASS] configuration/identity parity gates, inference metrics')
    print('[OK] OpenVINO tuning host smoke tests passed')


def real():
    import numpy as np
    from src.reid import VehicleReID
    path=os.environ.get('MULTIEDGE_REID_MODEL')
    if not path or not Path(path).is_file():raise RuntimeError('real mounted ONNX model required')
    y,x=np.indices((208,208));img=np.stack((x%256,y%256,(x+y)%256),axis=-1).astype(np.uint8)
    baseline=None;original_precision=None
    with tempfile.TemporaryDirectory() as td:
        report=Path(td)/'probe.json'
        for profile in PROFILES:
            # Never overwrite the live server's compiled report.
            with patch.dict(os.environ,{ENV:profile,REPORT_ENV:str(report)}):
                model=VehicleReID(path);embedding=model.extract(img)
            assert embedding.shape==(512,) and np.isfinite(embedding).all()
            r=json.loads(report.read_text());validate_effective(profile,r['effective'])
            precision=r['effective'].get('INFERENCE_PRECISION_HINT');assert precision is not None, r['property_errors']
            if baseline is None:baseline=embedding.copy();original_precision=precision
            assert precision==original_precision,(profile,precision,original_precision)
            cosine=float(np.dot(baseline,embedding)/(np.linalg.norm(baseline)*np.linalg.norm(embedding)))
            assert cosine>=0.99999,(profile,cosine)
            print(profile,r['effective'],'cosine',cosine,flush=True)
            del model
    print('[OK] real ONNX CPU compile/readback and synthetic-input embedding smoke test passed')

if __name__=='__main__':
    if sys.argv[1:]==['--real']:real()
    elif not sys.argv[1:]:fake()
    else:raise SystemExit('usage: smoke_test_openvino_tuning.py [--real]')
