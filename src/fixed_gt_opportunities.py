"""Offline, query-independent GT camera/identity opportunities for S02."""
from collections import defaultdict, Counter
from pathlib import Path
import csv
import hashlib
import json
import math
from src.handoff_evaluation import CAMERAS, read_gt, read_tracks, associate, evaluate_log

TARGETS=CAMERAS[1:]
PARAMS=('camera_context','reid_interval','reid_history','imgsz','conf','benchmark','web_preview','adaptive_ttl','adaptive_threshold','adaptive_bandwidth_mbps')

def require(ok,msg):
    if not ok: raise ValueError(msg)

def sha(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def load(path): return json.loads(Path(path).read_text(encoding='utf-8-sig'))
def ratio(n,d): return n/d if d else None

def clock(ctx,c,frame):
    m=ctx['cameras'][c]; return (frame-1)/m['fps']+m['offset']

def in_window(ctx,c,frame):
    return ctx['start_s']<=clock(ctx,c,frame)<ctx['end_s']

def gt_hashes(gt_root): return {c:sha(Path(gt_root)/c/'gt'/'gt.txt') for c in CAMERAS}

def build(reference,gt_root):
    s=load(Path(reference)/'adaptive_summary.json'); ctx=s['camera_context']; meta=s['camera_selection']
    require(meta['mode']=='shadow' and meta['model_compatible'] is True and meta['model_sha256'],'need compatible shadow reference')
    require(ctx['scenario']=='S02' and set(ctx['cameras'])==set(CAMERAS),'unexpected context')
    require(all(ctx['manual_offsets_s'][c]==0 for c in CAMERAS),'official clock required')
    require(ctx['start_s']<ctx['end_s'],'invalid window')
    sightings={}
    hashes=gt_hashes(gt_root)
    for c in CAMERAS:
        m=ctx['cameras'][c]; require(m['fps']>0 and m['frames']>0 and m['offset']==ctx['official_offsets_s'][c],'invalid clock')
        frames={f for f in range(1,int(m['frames'])+1) if in_window(ctx,c,f)}
        gt=read_gt(Path(gt_root)/c/'gt'/'gt.txt',frames); by=defaultdict(list)
        for f,rows in sorted(gt.items()):
            for gid,_ in rows: by[gid].append(f)
        sightings[c]=by
    rows=[]
    for c in TARGETS:
        for gid,frames in sorted(sightings[c].items()):
            if gid not in sightings['c007']: continue
            sf=sightings['c007'][gid][0]; st=clock(ctx,'c007',sf)
            eligible=[f for f in frames if clock(ctx,c,f)>=st]
            if eligible: rows.append(dict(camera=c,gt_id=gid,source_first_frame=sf,target_first_eligible_frame=eligible[0],target_last_eligible_frame=eligible[-1],target_eligible_gt_boxes=len(eligible)))
    require(gt_hashes(gt_root)==hashes,'GT changed during build')
    require(rows,'no fixed opportunities; inspect GT and window')
    return dict(schema_version=1,definition='unique (target camera, GT vehicle ID) with a source GT observation in the same half-open evaluation window at or before at least one target GT observation; no TTL restriction; includes undetected vehicles',reference_run=Path(reference).name,gt_sha256=hashes,model_sha256=meta['model_sha256'],policy=meta['policy'],parameters={k:s[k] for k in PARAMS},opportunities=rows)

def evaluate_fixed(run,gt_root,fixed):
    run=Path(run); s=load(run/'adaptive_summary.json'); ctx=s['camera_context']; meta=s['camera_selection']
    require(fixed['schema_version']==1 and fixed['parameters']=={k:s[k] for k in PARAMS},'run parameters differ from fixed reference')
    require(gt_hashes(gt_root)==fixed['gt_sha256'],'GT hashes differ')
    if meta['mode'] in ('active','shadow'):
        require(meta['model_compatible'] is True and meta['model_sha256']==fixed['model_sha256'] and meta['policy']==fixed['policy'],'selector model/policy mismatch')
    require(meta['mode'] in ('broadcast','shadow','active'),'invalid selection mode')
    rows=fixed['opportunities']; keys={(r['camera'],r['gt_id']) for r in rows}; require(len(keys)==len(rows)>0,'invalid opportunity set')
    # Recompute associations and event-linked GT status rather than trusting old report CSV.
    groups=read_tracks(run/'tracking_results.csv')
    for (c,f), boxes in groups.items():
        require(1<=f<=ctx['cameras'][c]['frames'] and all(abs(t-clock(ctx,c,f))<=.00051 for _,_,t in boxes),'tracking frame clock mismatch')
    matches,frame_rows,first,coverage=associate(groups,Path(gt_root),.5)
    queries,assignments,_,attempts,accepted,start=evaluate_log(run/'adaptive_tracking.jsonl',matches,first)
    require(start['camera_context']==ctx and start['camera_selection']==meta and start['targets']==list(TARGETS),'run_start mismatch')
    require(attempts==s.get('handoff_attempts',0) and accepted==s.get('outcome_accepted',0) and len(queries)==s.get('match_attempts',0) and len(assignments)==s.get('unique_target_assignments',0) and sum(q['predicted_match'] for q in queries)==s.get('matched',0),'run counts mismatch')
    require(sum(not q['predicted_match'] for q in queries)==s.get('unmatched',0),'unmatched count mismatch')
    with (run/'global_id_mapping.csv').open(encoding='utf-8-sig',newline='') as file:
        registry=list(csv.DictReader(file))
    expected={(r['camera'],r['local_id'],r['global_id'],r['event_id']) for r in assignments}
    actual={(r['camera'],int(r['local_id']),r['global_id'],r['event_id']) for r in registry}
    require(expected==actual and len(actual)==len(registry),'final registry mismatch')
    # Only exact frame-level GT evidence in the fixed window counts. The evaluator already checks source event causality.
    lookup={(r['camera'],r['gt_id']):r for r in rows}
    def qualifies(c,gid,f):
        r=lookup.get((c,gid)); return r is not None and in_window(ctx,c,f) and f>=r['target_first_eligible_frame']
    detected={(r['camera'],r['gt_id']) for r in frame_rows if qualifies(r['camera'],r['gt_id'],r['frame_id'])}
    queried={(r['camera'],r['target_gt_id']) for r in queries if qualifies(r['camera'],r['target_gt_id'],r['frame_id'])}
    def correct(items):
        return {(r['camera'],r['target_gt_id']) for r in items if r['status']=='correct' and qualifies(r['camera'],r['target_gt_id'],r['frame_id']) and in_window(ctx,'c007',r['source_frame'])}
    good_first=correct(assignments); good_any=correct(queries)
    def metrics(kk):
        return dict(opportunities=len(kk),target_gt_associated=len(kk&detected),queried_gt=len(kk&queried),verified_correct_first=len(kk&good_first),verified_correct_any=len(kk&good_any),fixed_first_recovery_lower_bound=ratio(len(kk&good_first),len(kk)),fixed_any_recovery_lower_bound=ratio(len(kk&good_any),len(kk)))
    detail=[dict(**r,target_associated=(r['camera'],r['gt_id']) in detected,queried=(r['camera'],r['gt_id']) in queried,correct_first=(r['camera'],r['gt_id']) in good_first,correct_any=(r['camera'],r['gt_id']) in good_any) for r in rows]
    return dict(run=run.name,mode=meta['mode'],overall=metrics(keys),per_camera={c:metrics({k for k in keys if k[0]==c}) for c in TARGETS},first_assignment_status=dict(Counter(r['status'] for r in assignments)),all_request_status=dict(Counter(r['status'] for r in queries)),frame_association=coverage),detail
