"""Compare verified identity recovery on the existing fixed GT opportunity set.
Uses exported GT evaluator CSVs; does not replace the raw-log GT evaluator.
"""
import argparse
import csv
import hashlib
import json
import statistics
from collections import Counter
from pathlib import Path


def load(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def rows(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def require(ok, message):
    if not ok:
        raise ValueError(message)


def clock(ctx, camera, frame):
    m = ctx['cameras'][camera]
    return (int(frame)-1)/m['fps'] + m['offset']


def in_window(ctx, camera, frame):
    return ctx['start_s'] <= clock(ctx, camera, frame) < ctx['end_s']


def stats(values):
    return dict(n=len(values), mean_s=statistics.mean(values) if values else None,
                median_s=statistics.median(values) if values else None,
                min_s=min(values) if values else None, max_s=max(values) if values else None)


def write_csv(path, data, fields):
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader(); w.writerows(data)


def analyze(run, label, fixed, camera_mode, schedule_mode):
    s = load(run/'adaptive_summary.json'); ctx = s['camera_context']
    require(all(s.get(k)==v for k,v in fixed['parameters'].items()), f'{label}: fixed reference parameters mismatch')
    require(s['camera_selection']['mode']==camera_mode and s['handoff_schedule']['mode']==schedule_mode, f'{label}: wrong mode')
    if camera_mode=='active':
        m=s['camera_selection']; require(m.get('model_compatible') is True and m.get('model_sha256')==fixed['model_sha256'] and m.get('policy')==fixed['policy'], f'{label}: selector mismatch')
    if schedule_mode=='predictive':
        m=s['handoff_schedule']; require(m.get('model_compatible') is True and m.get('model_sha256')==fixed['model_sha256'] and m.get('policy_sha256'), f'{label}: scheduler mismatch')
    folder=run/'handoff_evaluation'
    ev=load(folder/'evaluation_summary.json')
    require(ev['iou_threshold']==0.5 and ev['run_parameters']['camera_context']==ctx, f'{label}: evaluation clock/IoU mismatch')
    for k in ('camera_selection','handoff_schedule'):
        require(ev['run_parameters'][k]==s[k], f'{label}: evaluator {k} mismatch')
    for k in ('handoff_attempts','outcome_accepted','match_attempts','matched','unmatched','unique_target_assignments'):
        require(ev['log_counts'][k]==s.get(k,0), f'{label}: {k} mismatch')
    matches=rows(folder/'match_evaluation.csv'); assignments=rows(folder/'assignment_evaluation.csv')
    require(len(matches)==s['match_attempts'] and len(assignments)==s['unique_target_assignments'], f'{label}: CSV counts mismatch')
    require(sum(r['predicted_match']=='True' for r in matches)==s['matched'], f'{label}: matched count mismatch')
    require(Counter(r['status'] for r in matches)==Counter({k:ev['all_match_requests'].get(k,0) for k in ('correct','wrong','unknown','unmatched')}), f'{label}: status counts mismatch')
    for r in matches+assignments:
        require(abs(float(r['video_time'])-clock(ctx,r['camera'],r['frame_id']))<=.00051, f'{label}: target clock mismatch')
        if r['status']=='correct':
            require(r['source_camera']=='c007' and r['source_gt_id']==r['target_gt_id'] and r['event_id'] and r['predicted_match']=='True', f'{label}: invalid correct row')
            require(clock(ctx,'c007',r['source_frame'])<=float(r['video_time'])+.00051, f'{label}: noncausal correct event')
    # Optional raw-log source decision linkage, exact local ID and frame only.
    raw=run/'adaptive_tracking.jsonl'; events={}; schedule={}
    if raw.is_file():
        with raw.open(encoding='utf-8-sig') as f:
            for line in f:
                r=json.loads(line); kind=r.get('kind')
                if kind=='predictive_handoff': schedule[(int(r['local_id']),int(r['frame_id']))]=r
                elif kind=='handoff' and r['result'].get('outcome')=='accepted':
                    eid=(r['result'].get('transmission') or {}).get('event_id')
                    require(eid and eid not in events, f'{label}: duplicate/missing accepted event'); events[eid]=r
    details=[]; cases=[]
    for o in fixed['opportunities']:
        cam=o['camera']; gid=str(o['gt_id']); frame=o['target_first_eligible_frame']; t0=clock(ctx,cam,frame)
        def eligible(r):
            return r['camera']==cam and r['target_gt_id']==gid and int(r['frame_id'])>=frame and in_window(ctx,cam,r['frame_id'])
        def correct(r):
            return eligible(r) and r['status']=='correct' and in_window(ctx,'c007',r['source_frame'])
        q=[r for r in matches if eligible(r)]; good=[r for r in q if correct(r)]
        first=min(good,key=lambda r:(int(r['frame_id']),int(r['log_line']))) if good else None
        d=dict(group=label,camera=cam,gt_id=int(gid),eligible_frame=frame,eligible_time_s=round(t0,6),
               query_count=len(q),correct_first=any(correct(r) for r in assignments),correct_any=bool(first),
               first_correct_frame=None,first_correct_time_s=None,recovery_delay_s=None,source_frame=None,source_time_s=None,
               source_local_id=None,event_id=None,similarity=None)
        if first:
            t=clock(ctx,cam,first['frame_id']); d.update(first_correct_frame=int(first['frame_id']),first_correct_time_s=round(t,6),recovery_delay_s=round(t-t0,6),source_frame=int(first['source_frame']),source_time_s=round(clock(ctx,'c007',first['source_frame']),6),source_local_id=int(first['source_local_id']),event_id=first['event_id'],similarity=float(first['similarity']))
        details.append(d)
        if int(gid) in (147,169,183) and cam=='c009':
            for r in q:
                src_t=clock(ctx,'c007',r['source_frame']) if r['source_frame'] else None
                sr=schedule.get((int(r['source_local_id']),int(r['source_frame']))) if r['source_frame'] and r['source_local_id'] else None
                linked=events.get(r['event_id'])
                if raw.is_file() and r['event_id'] and r['source_frame']:
                    require(linked is not None and int(linked['frame_id'])==int(r['source_frame']) and int(linked['local_id'])==int(r['source_local_id']) and linked['target']==cam, f'{label}: source event mismatch')
                cases.append(dict(group=label,**r,source_time_s=src_t,source_schedule_decision=sr.get('decision') if sr else None,source_schedule_reason=sr.get('reason') if sr else None,source_fixed_due=sr.get('fixed_due') if sr else None,raw_event_linked=bool(linked) if raw.is_file() else None))
    return s, details, cases


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for g in 'abcd': p.add_argument('--'+g,required=True,type=Path)
    p.add_argument('--fixed-set',required=True,type=Path); p.add_argument('--output',required=True,type=Path)
    args=p.parse_args(); fixed=load(args.fixed_set)
    require(fixed['schema_version']==1 and len({(r['camera'],r['gt_id']) for r in fixed['opportunities']})==len(fixed['opportunities'])>0,'invalid fixed set')
    data={}; all_details=[]; all_cases=[]; metadata={}
    for g,cm,sm in [('A','broadcast','fixed'),('B','active','fixed'),('C','broadcast','predictive'),('D','active','predictive')]:
        path=getattr(args,g.lower()); s,d,c=analyze(path,g,fixed,cm,sm); data[g]=d; all_details.extend(d); all_cases.extend(c); metadata[g]=s
    require(metadata['C']['handoff_schedule']['policy_sha256']==metadata['D']['handoff_schedule']['policy_sha256'],'predictive policy mismatch')
    result={'fixed_set_sha256':hashlib.sha256(args.fixed_set.read_bytes()).hexdigest(),'groups':{},'pairs':{},'notes':['Video-clock first verified correct match minus first eligible GT observation. Not RPC or wall-clock latency.','Unrecovered identities have no measured delay; never treated as zero.','CSV-derived verification, not independent raw GT recomputation. Run existing GT evaluator first.','Any recovery includes repeated matches; not necessarily correct initial assignment.']}
    paired=[]
    for g,d in data.items():
        delays=[r['recovery_delay_s'] for r in d if r['correct_any']]; result['groups'][g]=dict(opportunities=len(d),first=sum(r['correct_first'] for r in d),any=len(delays),unrecovered=len(d)-len(delays),recovery_delay=stats(delays))
    for x,y in [('A','B'),('A','C'),('B','D'),('A','D'),('C','D')]:
        key=x+'_'+y; both=[]; lost=[]; gained=[]
        for a,b in zip(data[x],data[y]):
            k=[a['camera'],a['gt_id']]; require(k==[b['camera'],b['gt_id']],'identity order mismatch')
            delta=None
            if a['correct_any'] and b['correct_any']: delta=round(b['recovery_delay_s']-a['recovery_delay_s'],6); both.append(delta)
            elif a['correct_any']: lost.append(k)
            elif b['correct_any']: gained.append(k)
            paired.append(dict(pair=key,camera=k[0],gt_id=k[1],baseline_delay_s=a['recovery_delay_s'],comparison_delay_s=b['recovery_delay_s'],delta_s=delta))
        result['pairs'][key]=dict(common_recovered=len(both),lost=lost,gained=gained,paired_delta=stats(both))
    args.output.mkdir(parents=True,exist_ok=False)
    write_csv(args.output/'recovery_by_identity.csv',all_details,list(all_details[0]))
    write_csv(args.output/'paired_recovery.csv',paired,list(paired[0]))
    case_fields=['group']+list(rows(getattr(args,'a')/'handoff_evaluation'/'match_evaluation.csv')[0])+['source_time_s','source_schedule_decision','source_schedule_reason','source_fixed_due','raw_event_linked']
    write_csv(args.output/'case_events.csv',all_cases,case_fields)
    (args.output/'summary.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(result,indent=2))


if __name__=='__main__':
    main()
