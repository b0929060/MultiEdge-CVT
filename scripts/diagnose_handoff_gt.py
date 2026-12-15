"""Read-only diagnostic for the Stage 5.1.1 CityFlow GT evaluator."""
from __future__ import annotations
import argparse
import csv
from collections import Counter, defaultdict
from pathlib import Path
import sys

import numpy as np
from scipy.optimize import linear_sum_assignment

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.handoff_evaluation import CAMERAS, read_tracks, read_gt, integer

SHIFTS = (-20, -10, -5, -2, -1, 0, 1, 2, 5, 10, 20)


def compare(pred, gt, threshold):
    if not pred or not gt:
        return [], np.zeros(len(pred))
    a = np.asarray([p[1] for p in pred]); b = np.asarray([g[1] for g in gt])
    wh = np.maximum(0, np.minimum(a[:, None, 2:], b[None, :, 2:]) - np.maximum(a[:, None, :2], b[None, :, :2]))
    inter = wh.prod(axis=2)
    union = (a[:, 2:]-a[:, :2]).prod(axis=1)[:, None] + (b[:, 2:]-b[:, :2]).prod(axis=1)[None, :] - inter
    sim = inter / np.maximum(union, 1e-12)
    valid = sim >= threshold
    ii, jj = linear_sum_assignment(-np.where(valid, min(sim.shape)+1+sim, 0))
    return [(int(i), int(j)) for i,j in zip(ii,jj) if valid[i,j]], sim.max(axis=1)


def candidate(votes, frames, frame, window=10):
    """Conservative candidate evidence only, never used to change GT labels."""
    if frame not in frames:
        return None
    near = [(f,g) for f,g in votes if abs(f-frame)<=window]
    if len(near)<3 or len({g for _,g in near})!=1:
        return None
    if not (any(f<frame for f,_ in near) and any(f>frame for f,_ in near)):
        return None
    # Prevent crossing gaps in the observed tracklet.
    lo, hi = min(f for f,_ in near), max(f for f,_ in near)
    if any(f not in frames for f in range(lo,hi+1)):
        return None
    return near[0][1]


def pct(a,b):
    return f'{100*a/b:7.2f}%' if b else '     N/A'


def diagnose(run, gt_root, threshold=.5):
    groups = read_tracks(run/'tracking_results.csv')
    votes = defaultdict(list); seen = defaultdict(set); exact = {}
    for c in CAMERAS:
        frames = sorted(f for cc,f in groups if cc==c)
        if not frames:
            print(f'\n{c}: no tracked frames'); continue
        gt = read_gt(gt_root/c/'gt'/'gt.txt', {f+s for f in frames for s in SHIFTS if f+s>=1})
        total = sum(len(groups[c,f]) for f in frames)
        reasons = Counter(); lengths=Counter(); results=[]
        for shift in SHIFTS:
            count=gt_count=0
            for f in frames:
                pred=groups[c,f]; labels=gt.get(f+shift,[]); gt_count+=len(labels)
                pairs, best=compare(pred,labels,threshold); count+=len(pairs)
                if shift!=0: continue
                assigned={i for i,_ in pairs}
                for i,(lid,_,_) in enumerate(pred):
                    lengths[lid]+=1; seen[c,lid].add(f)
                    if i in assigned: continue
                    if not labels: why='no_gt_in_frame'
                    elif best[i]==0: why='no_overlap'
                    elif best[i]<threshold: why='overlap_below_threshold'
                    else: why='one_to_one_conflict'
                    reasons[why]+=1
                for i,j in pairs:
                    lid=pred[i][0]; gid=labels[j][0]
                    votes[c,lid].append((f,gid)); exact[c,f,lid]=gid
            results.append((shift,count,gt_count))
        zero=next(x for x in results if x[0]==0)
        print(f'\n=== {c}: local frames {frames[0]}..{frames[-1]}, {len(frames)} tracked frames ===')
        print(f'Pred boxes={total}; GT boxes on tracked frames={zero[2]}; matched={zero[1]}')
        print(f'Pred coverage={pct(zero[1],total)}; GT box recovery on tracked frames={pct(zero[1],zero[2])}')
        print('Unmatched prediction boxes:',dict(reasons))
        print(f'Unique local IDs={len(lengths)}; IDs with <=3 observed boxes={sum(v<=3 for v in lengths.values())}; median boxes/ID={np.median(list(lengths.values())):.1f}')
        print('Track IDs with GT evidence:',sum(bool(votes[c,l]) for l in lengths),' ; with conflicting GT IDs:',sum(len({g for _,g in votes[c,l]})>1 for l in lengths))
        print('Shift = GT frame - predicted local frame (diagnostic only)')
        print(' shift  matched  pred_coverage  GT_box_recovery')
        for s,n,g in results:
            print(f'{s:6d} {n:8d} {pct(n,total):>14} {pct(n,g):>16}')
    path=run/'handoff_evaluation'/'assignment_evaluation.csv'
    print('\n=== Unknown assignments: evidence audit ===')
    with path.open(encoding='utf-8-sig',newline='') as f:
        unknown=[r for r in csv.DictReader(f) if r['status']=='unknown']
    ct=Counter()
    for r in unknown:
        if r['reason'] not in ('source_gt_unmapped','target_gt_unmapped'):
            ct['other_reason']+=1; continue
        a=(r['source_camera'],integer(r['source_frame']),integer(r['source_local_id']))
        b=(r['camera'],integer(r['frame_id']),integer(r['local_id']))
        def inspect(key):
            c,fr,lid=key
            g=exact.get(key)
            if g is not None:return 'exact',g
            g=candidate(votes[c,lid],seen[c,lid],fr)
            return ('candidate',g) if g is not None else ('unresolved',None)
        sa,ga=inspect(a); sb,gb=inspect(b)
        ct[f'{sa}/{sb}']+=1
        if ga is not None and gb is not None:
            ct['candidate_same_id' if ga==gb else 'candidate_different_id']+=1
    print('Unknown first assignments:',len(unknown))
    for k,v in sorted(ct.items()):print(f'{k}: {v}')
    print('Candidate evidence requires >=3 unanimous exact GT matches within +/-10 local frames, on both sides, and uninterrupted observed frames. No labels or metrics changed.')
    print('Done. Read-only audit; do not select frame shift or IoU based on final test accuracy.')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run-dir',type=Path,required=True)
    p.add_argument('--gt-root',type=Path,default=ROOT/'datasets/CityFlowV2/validation/S02')
    p.add_argument('--iou',type=float,default=.5)
    a=p.parse_args()
    if not 0<a.iou<=1:p.error('IoU must be in (0,1]')
    diagnose(a.run_dir,a.gt_root,a.iou)

if __name__=='__main__':main()
