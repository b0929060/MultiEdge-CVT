"""Causal, offline target refresh recommendations. Never changes tracking or registry."""
from dataclasses import dataclass, asdict
from collections import defaultdict, Counter
import math
import numpy as np

TARGETS = ('c006', 'c009')


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


@dataclass(frozen=True)
class Policy:
    version: str = 'target-refresh-shadow-v1'
    min_prior_matches: int = 2
    score_margin: float = .10
    max_age_intervals: int = 2
    min_confidence: float = .40
    min_adjacent_iou: float = .50
    min_size_ratio: float = .75
    max_size_ratio: float = 1.3333333333333333
    audit_cosine_threshold: float = .95


def iou(a, b):
    x = max(0., min(a[2], b[2]) - max(a[0], b[0]))
    y = max(0., min(a[3], b[3]) - max(a[1], b[1]))
    inter = x*y
    union = (a[2]-a[0])*(a[3]-a[1])+(b[2]-b[0])*(b[3]-b[1])-inter
    return inter/union if union > 0 else 0.


def identity(result):
    require(type(result.get('matched')) is bool, 'missing/nonboolean matched status')
    if not result['matched']:
        return None
    gid, eid = result.get('global_id'), result.get('event_id')
    require(isinstance(gid,str) and gid and isinstance(eid,str) and eid, 'invalid matched identity')
    score = float(result['similarity'])
    require(math.isfinite(score) and -1.00001 <= score <= 1.00001, 'invalid assignment score')
    return gid, eid, score


def recommend(frame, state, track, interval, threshold, p):
    """Only history and boxes through current frame; never current match/embedding."""
    if state.get('identity') is None:
        return 'no_prior_assignment'
    if state['matched_streak'] < p.min_prior_matches:
        return 'insufficient_prior_responses'
    if state['identity'][2] < threshold + p.score_margin:
        return 'low_original_assignment_score'
    last = state['last_refresh']
    age = frame-last
    if age != interval or age >= p.max_age_intervals*interval:
        return 'refresh_due_or_irregular_interval'
    segment = [track.get(f) for f in range(last,frame+1)]
    if any(x is None for x in segment):
        return 'track_gap'
    if any(x['confidence'] < p.min_confidence for x in segment):
        return 'low_detection_confidence'
    if len({x['class_id'] for x in segment}) != 1:
        return 'class_change'
    boxes = [x['bbox'] for x in segment]
    if any(iou(a,b) < p.min_adjacent_iou for a,b in zip(boxes,boxes[1:])):
        return 'abrupt_motion'
    a=boxes[0]; w=a[2]-a[0]; h=a[3]-a[1]
    for b in boxes[1:]:
        if not (p.min_size_ratio <= (b[2]-b[0])/w <= p.max_size_ratio and p.min_size_ratio <= (b[3]-b[1])/h <= p.max_size_ratio):
            return 'size_change'
    return 'would_reuse'


def replay(tracks, features, matches, interval, threshold, policy=Policy()):
    """One recommendation per baseline extraction/match key. State is per camera/local ID.

    Only the proposed refresh clock is counterfactual; recorded identity responses and
    pooled embeddings remain baseline observations. No counterfactual match is run.
    """
    require(type(interval) is int and interval>0 and -1<=threshold<=1, 'bad interval/threshold')
    require(set(features)==set(matches) and bool(features), 'feature/match keys differ or empty')
    rows=[]; states={}; previous={}
    for key in sorted(matches, key=lambda k:(k[0],k[1],k[2])):
        c,f,lid=key; track=tracks.get((c,lid),{})
        require(c in TARGETS and f in track, f'missing target observation: {key}')
        feature=features[key]
        state=states.setdefault((c,lid),dict(identity=None,matched_streak=0,last_refresh=None,last_refresh_feature=None))
        prior=state['identity']; last=state['last_refresh']; reference=state['last_refresh_feature']
        if last is not None: require(f>last, 'nonincreasing frame')
        prev=previous.get((c,lid)); require(prev is None or f-prev>=interval, 'unexpected baseline refresh interval')
        reason=recommend(f,state,track,interval,threshold,policy)
        candidate=reason=='would_reuse'
        # Audit is deliberately AFTER recommendation; current feature/result are not inputs.
        result=matches[key]; current=identity(result); existing=result.get('reason')=='existing_identity'
        if prior is None:
            require(not existing, f'existing identity without prior assignment: {key}')
        else:
            require(existing and current==prior, f'registry invariant changed: {key}')
        if existing:
            require(result.get('candidate_count')==0 and float(result.get('matching_ms',-1))==0, f'existing identity unexpectedly recomputed: {key}')
        if candidate: require(prior is not None and existing and current==prior and reference is not None, 'candidate audit failure')
        cosine=float(np.clip(np.dot(reference,feature),-1,1)) if candidate else None
        rows.append(dict(camera=c,frame_id=f,local_id=lid,decision=reason,would_reuse=candidate,
                         last_shadow_refresh_frame=last,age_frames=None if last is None else f-last,
                         prior_assignment_score=None if prior is None else prior[2],
                         prior_identity_responses=state['matched_streak'],
                         actual_matched=result['matched'],actual_existing_identity=existing,
                         actual_first_assignment=current is not None and prior is None,
                         cached_vs_current_baseline_pooled_cosine=cosine,
                         audit_low_cosine=cosine is not None and cosine<policy.audit_cosine_threshold))
        if not candidate:
            state['last_refresh']=f; state['last_refresh_feature']=feature.copy()
        state['identity']=current
        continuous = prev is not None and all(k in track for k in range(prev,f+1))
        state['matched_streak']=(state['matched_streak']+1 if continuous else 1) if current is not None else 0
        previous[(c,lid)]=f
    return rows


def summarize(rows, policy=Policy()):
    def group(rs):
        n=len(rs); candidates=[r for r in rs if r['would_reuse']]; count=len(candidates)
        sims=[r['cached_vs_current_baseline_pooled_cosine'] for r in candidates]
        upper=sum(r['actual_existing_identity'] for r in rs)
        return dict(target_reid_calls=n,first_assignments=sum(r['actual_first_assignment'] for r in rs),
                    existing_identity_returns=upper,unmatched=sum(not r['actual_matched'] for r in rs),
                    would_reuse=count,would_reuse_fraction=count/n if n else None,
                    hypothetical_target_reid_calls=n-count,existing_identity_upper_bound_fraction=upper/n if n else None,
                    candidate_existing_identity_audit_pass=all(r['actual_existing_identity'] and not r['actual_first_assignment'] for r in candidates),
                    candidate_pooled_cosine=dict(count=count,min=min(sims) if sims else None,mean=float(np.mean(sims)) if sims else None,
                        p05=float(np.percentile(sims,5)) if sims else None,below_threshold=sum(r['audit_low_cosine'] for r in candidates)),
                    decisions=dict(Counter(r['decision'] for r in rs)))
    return dict(policy=asdict(policy),overall=group(rows),per_camera={c:group([r for r in rows if r['camera']==c]) for c in TARGETS})
