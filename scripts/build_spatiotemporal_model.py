"""Build offline camera-pair priors from historical CityFlowV2 GT."""
import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.spatiotemporal_model import CAMERAS, Camera, read_observations, build_model


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--dataset-root',type=Path,default=ROOT/'datasets/CityFlowV2')
    p.add_argument('--output',type=Path,default=ROOT/'results/spatiotemporal/S02_train_000_130')
    p.add_argument('--train-start',type=float,default=0.)
    p.add_argument('--train-end',type=float,default=130.)
    p.add_argument('--test-start',type=float,default=145.)
    p.add_argument('--test-end',type=float,default=195.)
    p.add_argument('--offset6',type=float,default=0.)
    p.add_argument('--offset7',type=float,default=-8.)
    p.add_argument('--offset9',type=float,default=0.)
    p.add_argument('--gap',type=float,default=2.)
    p.add_argument('--margin',type=float,default=1.)
    p.add_argument('--min-support',type=int,default=5)
    a=p.parse_args()
    try:
        import cv2
        if a.output.exists(): raise ValueError(f'Output already exists: {a.output}; select a new --output')
        root=a.dataset_root/'validation'/'S02'
        timestamp=a.dataset_root/'cam_timestamp'/'S02.txt'
        offsets={}
        for line in timestamp.read_text(encoding='utf-8-sig').splitlines():
            if not line.strip(): continue
            c,v=line.split()
            if c in offsets: raise ValueError(f'Duplicate camera offset {c}')
            offsets[c]=float(v)
        cameras={}
        for c in CAMERAS:
            cap=cv2.VideoCapture(str(root/c/'vdo.avi'))
            try:
                if not cap.isOpened(): raise ValueError(f'Cannot open video: {c}')
                m=Camera(cap.get(cv2.CAP_PROP_FPS),offsets[c]-getattr(a,'offset'+str(int(c[1:]))),
                         int(cap.get(cv2.CAP_PROP_FRAME_COUNT)),int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)))
                m.validate(); cameras[c]=m
            finally: cap.release()
        data,counts=read_observations(root,cameras)
        model,pairs=build_model(data,cameras,train_start=a.train_start,train_end=a.train_end,test_start=a.test_start,test_end=a.test_end,gap_s=a.gap,margin_s=a.margin,min_support=a.min_support)
        model['official_offsets_s']={c:offsets[c] for c in CAMERAS}
        model['manual_offsets_s']={c:getattr(a,'offset'+str(int(c[1:]))) for c in CAMERAS}
        model['input_sha256']={c:hashlib.sha256((root/c/'gt'/'gt.txt').read_bytes()).hexdigest() for c in CAMERAS}
        model['timestamp_sha256']=hashlib.sha256(timestamp.read_bytes()).hexdigest()
        # Counts are input audit only, not model estimates.
        model['input_gt_boxes_full_recording']=counts
        a.output.mkdir(parents=True,exist_ok=False)
        (a.output/'camera_model.json').write_text(json.dumps(model,indent=2,allow_nan=False)+'\n',encoding='utf-8')
        fields=list(pairs[0]) if pairs else ['gt_id','source','target','status','source_exit_zone','source_tail_direction','exit_to_entry_s']
        with (a.output/'training_pairs.csv').open('x',encoding='utf-8',newline='') as f:
            w=csv.DictWriter(f,fieldnames=fields); w.writeheader(); w.writerows(pairs)
        print('=== Clock (same convention as tracking) ===')
        for c,m in cameras.items(): print(f'{c}: fps={m.fps:g}, official={offsets[c]:g}, effective={m.offset:g}, resolution={m.width}x{m.height}, frames={m.frames}')
        print('=== Training audit ==='); print(json.dumps(model['split'],indent=2)); print(json.dumps(model['audit'],indent=2))
        print('=== Route summaries ==='); print(json.dumps(model['routes'],indent=2))
        print('=== Exit zones ==='); print(json.dumps(model['source_exit_zones'],indent=2))
        print('=== Zone route support (arrivals / eligible) ===')
        for z,routes in model['by_exit_zone'].items(): print(z, ' '.join(f"{c}={r['observed_arrivals']}/{r['eligible_source_ids']}" for c,r in routes.items()))
        print('Saved:',a.output)
        if not all(r['timing_support_ok'] for r in model['routes'].values()): print('[WARN] Insufficient support for at least one route; keep broadcast. No threshold fitting on reserved test.')
    except (OSError,ValueError,KeyError,ImportError) as e: p.exit(1,f'Model build failed: {e}\n')
if __name__=='__main__':main()
