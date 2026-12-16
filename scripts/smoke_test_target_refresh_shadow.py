"""Synthetic checks for causal decision, continuity, refresh age and offline file schema."""
import csv
from pathlib import Path
import sys
import tempfile
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from src.target_refresh_shadow import replay, summarize


def fixture():
    c='c006'; lid=1; frames=range(1,72); tracks={(c,lid):{f:dict(bbox=(100.,100.,180.,160.),confidence=.9,class_id=2) for f in frames}}
    features={};matches={}; a=np.zeros(512);a[0]=1
    for f in range(1,72,10):
        key=(c,f,lid);features[key]=a.copy()
        r=dict(camera=c,local_id=lid,matched=f>=11)
        if f>=11:r.update(global_id='test-c007-2',event_id='evt',similarity=.8,candidate_count=1 if f==11 else 0,matching_ms=1. if f==11 else 0.)
        if f>11:r['reason']='existing_identity'
        matches[key]=r
    return tracks,features,matches


def reject(fn,fragment):
    try:fn()
    except ValueError as e:assert fragment in str(e),str(e)
    else:raise AssertionError('expected rejection: '+fragment)


def main():
    tracks,features,matches=fixture()
    rows=replay(tracks,features,matches,10,.4);candidates=[r['frame_id'] for r in rows if r['would_reuse']]
    assert candidates==[31,51,71],candidates
    assert summarize(rows)['overall']['existing_identity_returns']==6
    assert not rows[0]['would_reuse'] and rows[1]['actual_first_assignment'] and not rows[1]['would_reuse']
    assert rows[4]['decision']=='refresh_due_or_irregular_interval'
    # A different current feature changes only the audit, not the decision.
    features['c006',31,1]=np.eye(1,512,1).reshape(-1)
    changed=replay(tracks,features,matches,10,.4)
    assert [r['would_reuse'] for r in changed]==[r['would_reuse'] for r in rows]
    assert changed[3]['audit_low_cosine'] and changed[3]['cached_vs_current_baseline_pooled_cosine']==0
    # Separate camera with same local ID must not inherit assignment.
    tracks['c009',1]=tracks['c006',1].copy();features['c009',31,1]=features['c006',31,1].copy();matches['c009',31,1]=dict(camera='c009',local_id=1,matched=False)
    rows=replay(tracks,features,matches,10,.4)
    assert next(r for r in rows if r['camera']=='c009')['decision']=='no_prior_assignment'
    # Missing observation and abrupt geometry force actual refresh.
    tracks,features,matches=fixture();del tracks['c006',1][25]
    rows=replay(tracks,features,matches,10,.4);assert rows[3]['decision']=='track_gap';assert not rows[4]['would_reuse']
    tracks,features,matches=fixture();tracks['c006',1][30]['bbox']=(1000.,1000.,1080.,1060.)
    assert replay(tracks,features,matches,10,.4)[3]['decision']=='abrupt_motion'
    tracks,features,matches=fixture();tracks['c006',1][29]['confidence']=.25
    assert replay(tracks,features,matches,10,.4)[3]['decision']=='low_detection_confidence'
    tracks,features,matches=fixture();matches['c006',31,1]['event_id']='changed'
    reject(lambda:replay(tracks,features,matches,10,.4),'registry invariant changed')
    tracks,features,matches=fixture();del features['c006',31,1]
    reject(lambda:replay(tracks,features,matches,10,.4),'feature/match keys differ')
    print('[PASS] causal recommendations, first/unmatched protection, bounded refresh, camera isolation, gap/geometry guards and registry audit')
    # Actual output readers against an NPZ/CSV fixture, not just in-memory policy objects.
    from analyze_target_refresh_shadow import load_tracks,load_features
    with tempfile.TemporaryDirectory() as d:
        run=Path(d);ctx={'cameras':{'c006':{'fps':10.,'offset':0.}}}
        fields=['camera','local_id','frame_id','class_id','confidence','x1','y1','x2','y2']
        with (run/'tracking_results.csv').open('w',newline='') as f:
            w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerow(dict(camera='c006',local_id=1,frame_id=11,class_id=2,confidence=.9,x1=100,y1=100,x2=180,y2=160))
        def write(t):np.savez_compressed(run/'feature_events.npz',cameras=np.array(['c006']),local_ids=np.array([1]),frame_ids=np.array([11]),global_times=np.array([t]),bboxes=np.array([[100,100,180,160]],np.float32),embeddings=np.eye(1,512,dtype=np.float32))
        tracks=load_tracks(run);write(1.);assert load_features(run,tracks,ctx)['c006',11,1].shape==(512,)
        write(1.2);reject(lambda:load_features(run,tracks,ctx),'feature time/box mismatch')
    print('[PASS] tracking CSV/feature NPZ schema and exact frame clock validation')
    print('[OK] Target refresh shadow smoke tests passed')

if __name__=='__main__':main()
