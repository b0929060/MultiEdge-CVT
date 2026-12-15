"""Offline evaluation of logged cross-camera identity predictions against CityFlow GT."""
from __future__ import annotations
import csv
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
import numpy as np
from scipy.optimize import linear_sum_assignment

CAMERAS = ('c007','c006','c009')
TRACK_FIELDS = ('camera','frame_id','global_time','local_id','x1','y1','x2','y2')

def integer(x):
    n = float(x)
    if not math.isfinite(n) or n != int(n): raise ValueError(f'invalid integer: {x}')
    return int(n)

def finite(x):
    n=float(x)
    if not math.isfinite(n): raise ValueError(f'invalid number: {x}')
    return n

def read_tracks(path):
    groups=defaultdict(list); keys=set()
    with path.open(encoding='utf-8-sig',newline='') as f:
        reader=csv.DictReader(f)
        if not set(TRACK_FIELDS).issubset(reader.fieldnames or []): raise ValueError('tracking CSV missing required columns')
        for r in reader:
            c=r['camera']; frame=integer(r['frame_id']); lid=integer(r['local_id'])
            if c not in CAMERAS or frame<1 or lid<0: raise ValueError('invalid camera/frame/local_id')
            key=(c,frame,lid)
            if key in keys: raise ValueError(f'duplicate tracking row {key}')
            keys.add(key)
            b=tuple(finite(r[k]) for k in ('x1','y1','x2','y2'))
            if b[2]<=b[0] or b[3]<=b[1]: raise ValueError(f'invalid tracking box {key}')
            groups[c,frame].append((lid,b,finite(r['global_time'])))
    if not keys: raise ValueError('empty tracking results')
    return groups

def read_gt(path, frames):
    groups=defaultdict(list); seen=set()
    with path.open(encoding='utf-8-sig',newline='') as f:
        for r in csv.reader(f):
            if not r or not any(s.strip() for s in r): continue
            if len(r)<6: raise ValueError(f'invalid GT row in {path}')
            frame, gid=integer(r[0]),integer(r[1])
            if frame not in frames: continue
            # CityFlow MOT-style labels; ignore explicitly unmarked or negative IDs.
            if gid<0 or (len(r)>6 and finite(r[6])==0): continue
            x,y,w,h=map(finite,r[2:6])
            if w<=0 or h<=0: continue
            if (frame,gid) in seen: raise ValueError(f'duplicate GT ID/frame in {path}: {frame},{gid}')
            seen.add((frame,gid)); groups[frame].append((gid,(x,y,x+w,y+h)))
    return groups

def associate(groups, gt_root, iou):
    """Maximize number of valid one-to-one matches, then summed IoU."""
    matches={}; rows=[]; first={}; stats={}
    for c in CAMERAS:
        frames={f for cc,f in groups if cc==c}
        gt=read_gt(gt_root/c/'gt'/'gt.txt',frames)
        pred_count=matched_count=0
        for frame in sorted(frames):
            p=groups[c,frame]; g=gt.get(frame,[]); pred_count+=len(p)
            if not g: continue
            a=np.array([x[1] for x in p]); b=np.array([x[1] for x in g])
            wh=np.maximum(0,np.minimum(a[:,None,2:],b[None,:,2:])-np.maximum(a[:,None,:2],b[None,:,:2]))
            inter=wh.prod(axis=2)
            union=(a[:,2:]-a[:,:2]).prod(axis=1)[:,None]+(b[:,2:]-b[:,:2]).prod(axis=1)[None,:]-inter
            sim=inter/np.maximum(union,1e-12)
            valid=sim>=iou
            weights=np.where(valid,min(sim.shape)+1+sim,0)
            ii,jj=linear_sum_assignment(-weights)
            for i,j in zip(ii,jj):
                if not valid[i,j]: continue
                lid,_,t=p[i]; gid,_=g[j]; score=float(sim[i,j]); matched_count+=1
                matches[c,frame,lid]=(gid,score,t)
                first[c,gid]=min(t,first.get((c,gid),math.inf))
                rows.append(dict(camera=c,frame_id=frame,local_id=lid,gt_id=gid,iou=score,global_time=t))
        stats[c]={'tracked_boxes':pred_count,'gt_matched_boxes':matched_count,'coverage':ratio(matched_count,pred_count)}
    return matches,rows,first,stats

def ratio(n,d): return n/d if d else None

def read_log(path):
    with path.open(encoding='utf-8-sig') as f:
        for n,line in enumerate(f,1):
            if not line.strip(): continue
            try: row=json.loads(line)
            except ValueError as e: raise ValueError(f'bad JSONL line {n}') from e
            if not isinstance(row,dict): raise ValueError(f'invalid log record {n}')
            yield n,row

def evaluate_log(log_path, matches, first):
    events={}; assignments=[]; queries=[]; first_assign={}; opportunities=set(); handoffs=0
    run_start=None
    for n,r in read_log(log_path):
        kind=r.get('kind')
        if kind=='run_start':
            if run_start is not None: raise ValueError('multiple run_start records')
            run_start=r; continue
        if kind not in ('handoff','match'): continue
        if run_start is None: raise ValueError('missing run_start before events')
        c=r['camera']; frame=integer(r['frame_id']); lid=integer(r['local_id']); t=finite(r['global_time']); result=r['result']
        if c not in CAMERAS: raise ValueError('unexpected camera')
        gt=matches.get((c,frame,lid)); gid=gt[0] if gt else None
        if kind=='handoff':
            handoffs+=1
            if result.get('outcome')!='accepted': continue
            tx=result.get('transmission') or {}; eid=tx.get('event_id')
            if not eid or eid in events: raise ValueError(f'missing/duplicate accepted event ID at line {n}')
            target=r['target']; global_id=result.get('global_id'); ack=tx.get('response') or {}
            if (not global_id or result.get('source_camera')!=c or result.get('target_camera')!=target
                or ack.get('event_id')!=eid or ack.get('accepted') is not True or ack.get('camera')!=target):
                raise ValueError(f'inconsistent accepted event at line {n}')
            events[eid]=dict(source_camera=c,source_frame=frame,source_local_id=lid,source_time=t,
                source_gt_id=gid,global_id=global_id,target=target,mode=(result.get('decision') or {}).get('mode'))
            continue
        if c=='c007': raise ValueError('unexpected source-camera match request')
        if result.get('camera')!=c or integer(result['local_id'])!=lid or not isinstance(result.get('matched'),bool):
            raise ValueError(f'inconsistent match response at line {n}')
        key=(c,lid); predicted=result['matched']; eligible=(first.get(('c007',gid),math.inf)<=t+0.00051) if gid is not None else None
        if eligible: opportunities.add(key)
        status='unmatched' if not predicted else 'unknown'
        reason='target_gt_unmapped' if gid is None else ('no_predicted_link' if not predicted else '')
        ev=None
        if predicted:
            ev=events.get(result.get('event_id'))
            if ev is None: reason='source_event_missing'
            elif (ev['target']!=c or ev['global_id']!=result.get('global_id') or ev['source_camera']!=result.get('source_camera') or ev['source_time']>t+0.00051): reason='source_event_inconsistent'
            elif ev['source_gt_id'] is None: reason='source_gt_unmapped'
            elif gid is None: reason='target_gt_unmapped'
            else:
                status='correct' if gid==ev['source_gt_id'] else 'wrong'
                reason='same_gt_id' if status=='correct' else 'different_gt_id'
        row=dict(log_line=n,camera=c,frame_id=frame,local_id=lid,video_time=t,target_gt_id=gid,
            predicted_match=predicted,previous_source_gt_observed=eligible,status=status,reason=reason,
            global_id=result.get('global_id'),event_id=result.get('event_id'),similarity=result.get('similarity'),
            source_camera=ev['source_camera'] if ev else None,source_frame=ev['source_frame'] if ev else None,
            source_local_id=ev['source_local_id'] if ev else None,source_gt_id=ev['source_gt_id'] if ev else None,
            sharing_mode=ev['mode'] if ev else None)
        queries.append(row)
        if predicted and key not in first_assign:
            first_assign[key]=row; assignments.append(row)
    if run_start is None: raise ValueError('missing run_start')
    return queries,assignments,opportunities,handoffs,len(events),run_start

def metrics(queries,assignments,opportunities):
    def counts(rows):
        ct=Counter(r['status'] for r in rows)
        correct,wrong,unknown=(ct[k] for k in ('correct','wrong','unknown'))
        return dict(correct=correct,wrong=wrong,unknown=unknown,predicted=correct+wrong+unknown,
            precision_verified=ratio(correct,correct+wrong),verified_prediction_coverage=ratio(correct+wrong,correct+wrong+unknown),
            precision_lower_bound=ratio(correct,correct+wrong+unknown))
    def score(rows,positive):
        m=counts(rows)
        good=sum(r['status']=='correct' and (r['camera'],r['local_id']) in positive for r in rows)
        recall=ratio(good,len(positive)); precision=m['precision_lower_bound']
        m.update(eligible_target_tracklets=len(positive),verified_correct_eligible=good,observed_opportunity_recall_lower_bound=recall,
            observed_opportunity_f1_lower_bound=(2*precision*recall/(precision+recall) if precision and recall else 0.0 if precision is not None and recall is not None else None))
        return m
    q=counts(queries); q.update(requests=len(queries),unmatched=sum(not r['predicted_match'] for r in queries),target_gt_known=sum(r['target_gt_id'] is not None for r in queries))
    return {'all_match_requests':q,'first_assignment_per_target_local_id':score(assignments,opportunities),
        'per_target_camera':{c:score([r for r in assignments if r['camera']==c],{k for k in opportunities if k[0]==c}) for c in CAMERAS if c!='c007'}}

def write_csv(path,rows,fields):
    with path.open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)

QUERY_FIELDS='log_line camera frame_id local_id video_time target_gt_id predicted_match previous_source_gt_observed status reason global_id event_id similarity source_camera source_frame source_local_id source_gt_id sharing_mode'.split()

def evaluate(run,gt_root,output,*,iou=0.5):
    run=Path(run);gt_root=Path(gt_root);output=Path(output)
    if not 0<iou<=1: raise ValueError('IoU must be in (0,1]')
    summary=json.loads((run/'adaptive_summary.json').read_text(encoding='utf-8-sig'))
    groups=read_tracks(run/'tracking_results.csv')
    matches,frame_rows,first,coverage=associate(groups,gt_root,iou)
    queries,assignments,positive,handoffs,accepted,start=evaluate_log(run/'adaptive_tracking.jsonl',matches,first)
    checks={'handoff_attempts':handoffs,'outcome_accepted':accepted,'match_attempts':len(queries),
        'matched':sum(r['predicted_match'] for r in queries),'unmatched':sum(not r['predicted_match'] for r in queries),'unique_target_assignments':len(assignments)}
    for k,v in checks.items():
        if summary.get(k,0)!=v: raise ValueError(f'summary/log mismatch {k}: {summary.get(k)} != {v}')
    # The registry is a separate cross-check of first predictions, not a GT source.
    with (run/'global_id_mapping.csv').open(encoding='utf-8-sig',newline='') as f:
        registry=list(csv.DictReader(f))
    expected={(r['camera'],r['local_id'],r['global_id'],r['event_id']) for r in assignments}
    actual={(r['camera'],integer(r['local_id']),r['global_id'],r['event_id']) for r in registry}
    if expected!=actual or len(registry)!=len(actual): raise ValueError('final registry differs from first predicted assignments')
    report=dict(run=run.name,scenario='S02',iou_threshold=iou,frame_indexing='1-based exact local frame; no time offset applied to GT',
        scope='recorded target match requests; not full MTMC IDF1 or tracking recall',
        opportunity_definition='distinct target local ID with at least one GT-associated query whose GT ID was observed in a GT-associated c007 tracked box at or before that query in the same run; no TTL restriction',
        notes=['unknown predictions excluded from verified precision and counted as unverified in lower-bound metrics','opportunity recall is conditional on observed tracks and queries, not all GT vehicles','repeated existing identities counted separately in request metrics, once in first-assignment metrics'],
        run_parameters=start,log_counts=checks,frame_association=coverage,**metrics(queries,assignments,positive))
    output.mkdir(parents=True,exist_ok=False)
    write_csv(output/'frame_matches.csv',frame_rows,['camera','frame_id','local_id','gt_id','iou','global_time'])
    write_csv(output/'match_evaluation.csv',queries,QUERY_FIELDS)
    write_csv(output/'assignment_evaluation.csv',assignments,QUERY_FIELDS)
    write_csv(output/'observed_opportunities.csv',[dict(camera=c,local_id=i) for c,i in sorted(positive)],['camera','local_id'])
    (output/'evaluation_summary.json').write_text(json.dumps(report,indent=2,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf-8')
    return report
