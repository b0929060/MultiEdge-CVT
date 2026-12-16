"""Synthetic checks of split, clocks, pair semantics, and actual CLI file output."""
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.spatiotemporal_model import CAMERAS, Camera, build_model, read_observations, zone


def core_tests():
    m={c:Camera(10.,0.,3000,100,100) for c in CAMERAS}
    def visit(t,x=.8,y=.8):
        return [(int(round((t+i*.1)*10))+1,t+i*.1,x+i*.005,y) for i in range(5)]
    data={1:{'c007':visit(20),'c006':visit(23),'c009':visit(20.2)},
          2:{'c007':visit(30),'c006':visit(28)},
          3:{'c007':visit(40),'c006':visit(150)},
          4:{'c007':visit(50),'c009':visit(52)+visit(60)},
          5:{'c007':visit(0.1)},6:{'c007':visit(70),'c009':visit(129.5)},
          7:{'c007':visit(80)+visit(90)},8:{'c007':visit(100)[:2]}}
    model,rows=build_model(data,m,min_support=2)
    assert model['audit']['eligible_source_ids']==4
    assert model['audit']['excluded_outside_train_identity']==1
    assert {r['gt_id'] for r in rows}=={1,2,4,6}
    assert all(r['source_exit_s']<130 for r in rows)
    assert not any('gt_id' in r for r in model['routes'].values())
    print('[PASS] Temporal and identity separation, short/gap/boundary exclusion')
    r=model['routes']; assert r['c006']['observed_arrivals']==1 and r['c006']['prior_only']==1
    assert r['c006']['not_observed']==2 and r['c006']['eligible_source_ids']==4
    assert r['c009']['observed_arrivals']==1 and r['c009']['overlap_arrivals']==1
    assert r['c009']['ambiguous_target']==2 and r['c009']['eligible_source_ids']==2
    assert r['c009']['exit_to_entry_s']['median']==-.2
    assert r['c006']['exit_to_entry_s']['median']==2.6
    assert not r['c009']['timing_support_ok'] and model['safe_default'].startswith('broadcast')
    print('[PASS] Positive/negative gap, prior-only, no GT, ambiguity, sparse support')
    assert Camera(10,8,3000,100,100).time(1)==8
    assert Camera(10,8,3000,100,100).time(1371)==145
    assert zone(1,1)=='r2c2' and zone(0,0)=='r0c0'
    assert model['source_exit_zones']=={'r2c2':4}
    print('[PASS] 1-based frame clock, normalized zone and boundary handling')
    try: build_model(data,m,train_end=140)
    except ValueError: pass
    else: raise AssertionError('Insufficient guard accepted')
    empty,_=build_model({3:data[3]},m)
    assert empty['routes']['c006']['observed_arrival_fraction'] is None
    assert empty['routes']['c006']['exit_to_entry_s']['median'] is None
    json.dumps(empty,allow_nan=False)
    print('[PASS] Guard enforcement and empty model safely represented')


def cli_test():
    import cv2
    import numpy as np
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp); dataset=root/'dataset'; (dataset/'cam_timestamp').mkdir(parents=True)
        (dataset/'cam_timestamp/S02.txt').write_text('c007 0\nc006 0\nc009 0\n')
        for c in CAMERAS:
            d=dataset/'validation/S02'/c; (d/'gt').mkdir(parents=True)
            video=cv2.VideoWriter(str(d/'vdo.avi'),cv2.VideoWriter_fourcc(*'MJPG'),10.,(64,48))
            assert video.isOpened(),'MJPG encoder required for synthetic CLI test'
            frame=np.zeros((48,64,3),np.uint8)
            for _ in range(2100): video.write(frame)
            video.release()
            # Source effective offset defaults to 0; explicit -8 gives +8 and overlap.
            base={'c007':11,'c006':121,'c009':93}[c]
            with (d/'gt/gt.txt').open('w',newline='') as f:
                w=csv.writer(f)
                for i in range(5): w.writerow([base+i,1,10+i,20,20,15,1,-1,-1,-1])
        out=root/'out'
        cmd=[sys.executable,str(ROOT/'scripts/build_spatiotemporal_model.py'),'--dataset-root',str(dataset),'--output',str(out)]
        result=subprocess.run(cmd,capture_output=True,text=True)
        assert result.returncode==0,result.stdout+result.stderr
        model=json.loads((out/'camera_model.json').read_text())
        assert model['manual_offsets_s']['c007']==0
        assert model['cameras']['c007']['offset']==0
        assert model['routes']['c006']['exit_to_entry_s']['median']==10.6
        assert model['routes']['c009']['exit_to_entry_s']['median']==7.8
        legacy_out=root/'legacy_offset'
        legacy_cmd=cmd[:-1]+[str(legacy_out),'--offset7','-8']
        legacy_result=subprocess.run(legacy_cmd,capture_output=True,text=True)
        assert legacy_result.returncode==0,legacy_result.stdout+legacy_result.stderr
        legacy_model=json.loads((legacy_out/'camera_model.json').read_text())
        assert legacy_model['manual_offsets_s']['c007']==-8
        assert legacy_model['cameras']['c007']['offset']==8
        assert legacy_model['routes']['c006']['exit_to_entry_s']['median']==2.6
        assert legacy_model['routes']['c009']['exit_to_entry_s']['median']==-.2
        print('[PASS] Default official clock and explicit legacy offset')
        with (out/'training_pairs.csv').open() as f: assert len(list(csv.DictReader(f)))==2
        result=subprocess.run(cmd,capture_output=True,text=True)
        assert result.returncode!=0 and 'already exists' in result.stderr
        print('[PASS] CLI reads actual AVI metadata and GT, writes model/pairs, rejects overwrite')
        # Malformed input is rejected instead of silently producing a misleading model.
        bad=dataset/'validation/S02/c006/gt/gt.txt'
        with bad.open('a') as f: f.write('9999,2,0,0,10,10,1\n')
        result=subprocess.run(cmd[:-1]+[str(root/'bad')],capture_output=True,text=True)
        assert result.returncode!=0 and 'Frame outside video' in result.stderr and not (root/'bad').exists()
        print('[PASS] Invalid GT frame rejected before output')

if __name__=='__main__':
    core_tests(); cli_test(); print('7 checks passed.')
