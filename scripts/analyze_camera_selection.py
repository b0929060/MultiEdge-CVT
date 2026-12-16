"""Offline shadow accounting, using the existing GT evaluator outputs."""
import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path


def check(ok,msg):
    if not ok: raise ValueError(msg)


def key(r): return int(r['frame_id']),int(r['local_id'])


def ratio(n,d): return n/d if d else None


def analyze(run, evaluation):
    run=Path(run); evaluation=Path(evaluation)
    summary=json.loads((run/'adaptive_summary.json').read_text(encoding='utf-8-sig'))
    start=None; decisions={}; handoffs=defaultdict(dict); events={}; match_log={}; counts=Counter(); per=defaultdict(Counter)
    with (run/'adaptive_tracking.jsonl').open(encoding='utf-8-sig') as f:
        for n,line in enumerate(f,1):
            if not line.strip(): continue
            r=json.loads(line); kind=r['kind']
            if kind=='run_start': check(start is None,'duplicate run_start');start=r
            elif kind=='camera_selection':
                k=key(r); check(k not in decisions,'duplicate selection'); decisions[k]=r
            elif kind=='handoff':
                k=key(r); target=r['target']; check(target not in handoffs[k],'duplicate handoff'); handoffs[k][target]=r
            elif kind=='match': match_log[n]=r
    check(start and start['camera_selection']['mode']=='shadow','not a shadow run')
    check(summary['camera_selection']==start['camera_selection'],'summary metadata mismatch')
    check(decisions and decisions.keys()==handoffs.keys(),'missing or incomplete selection groups')
    fallback=Counter(); recommendations=Counter(); excluded_events=set()
    for k,d in decisions.items():
        rows=handoffs[k]; targets=d['candidate_targets']; rec=d['recommended_targets']; excl=d['excluded_targets']
        check(len(set(targets))==len(targets) and set(targets)==set(start['targets'])==set(rows),'broadcast targets differ')
        check(rec and len(set(rec))==len(rec) and set(rec)<=set(targets) and set(excl)==set(targets)-set(rec),'invalid recommendation')
        check(d['actual_targets']==targets and d['attempted_targets']==targets,'shadow changed actual dispatch')
        check(d['transmitted_targets']==[c for c in targets if rows[c]['result'].get('transmission') is not None],'transmission list mismatch')
        check(d['accepted_targets']==[c for c in targets if rows[c]['result']['outcome']=='accepted'],'accepted list mismatch')
        if d['fallback_reason']:
            check(not excl,'fallback excluded targets');fallback[d['fallback_reason']]+=1
        recommendations['+'.join(rec)]+=1
        counts['decisions']+=1;counts['narrowed_decisions']+=bool(excl)
        for c,r in rows.items():
            check(r['global_time']==d['global_time'],'time mismatch')
            out=r['result']; tx=out.get('transmission'); is_excluded=c in excl
            for counter in (counts,per[c]):
                counter['attempts']+=1;counter['would_skip_attempts']+=is_excluded
                counter['source_reid_calls']+=out['source_reid_calls'];counter['would_skip_source_reid_calls']+=out['source_reid_calls'] if is_excluded else 0
                if tx is not None:
                    size=tx['payload_bytes'];check(type(size) is int and size>=0,'bad payload_bytes')
                    counter['recorded_transmissions']+=1;counter['would_skip_transmissions']+=is_excluded
                    counter['http_body_bytes']+=size;counter['would_skip_http_body_bytes']+=size if is_excluded else 0
                if out['outcome']=='accepted':
                    counter['accepted']+=1;counter['would_skip_accepted']+=is_excluded
            if out['outcome']=='accepted':
                eid=tx['event_id'];check(eid and eid not in events,'bad accepted event ID');events[eid]=(c,k)
                if is_excluded: excluded_events.add(eid)
    for k,sk in [('attempts','handoff_attempts'),('accepted','outcome_accepted'),('source_reid_calls','source_reid_calls')]:
        check(counts[k]==summary.get(sk,0),'summary count mismatch: '+sk)
    report=json.loads((evaluation/'evaluation_summary.json').read_text(encoding='utf-8-sig'))
    check(report['run']==run.name and report['run_parameters']==start and report['iou_threshold']==.5,'GT report does not match run / IoU')
    risk={}; details=[]; first_seen=set(); first_rows=[]
    for fname,section in [('match_evaluation.csv','all_match_requests'),('assignment_evaluation.csv','first_assignment_per_target_local_id')]:
        ct=Counter(); by=defaultdict(Counter); seen=set()
        with (evaluation/fname).open(encoding='utf-8-sig',newline='') as f:
            for r in csv.DictReader(f):
                n=int(r['log_line']); check(n not in seen and n in match_log,'invalid GT log line');seen.add(n)
                ml=match_log[n]; status=r['status']; c=r['camera']; eid=r['event_id']; lid=int(r['local_id'])
                check(c==ml['camera'] and lid==ml['local_id'] and int(r['frame_id'])==ml['frame_id'] and eid==(ml['result'].get('event_id') or ''),'GT match row/log mismatch')
                check(status in ('correct','wrong','unknown','unmatched') and (status!='unmatched')==ml['result']['matched'],'bad GT status')
                if section=='all_match_requests' and ml['result']['matched'] and (c,lid) not in first_seen:
                    first_seen.add((c,lid));first_rows.append(n)
                ct[status]+=1;by[c][status]+=1
                if status=='unmatched': continue
                if eid in events:
                    check(events[eid][0]==c or status=='unknown','verified camera mismatch')
                else: check(status=='unknown','verified match missing accepted event')
                if eid in excluded_events:
                    ct['excluded_'+status]+=1;by[c]['excluded_'+status]+=1
                    details.append(dict(scope=section,camera=c,local_id=lid,event_id=eid,status=status,source_frame=r['source_frame'],source_local_id=r['source_local_id']))
                elif eid not in events: ct['unlinked_'+status]+=1;by[c]['unlinked_'+status]+=1
        check(seen== (set(match_log) if section=='all_match_requests' else set(first_rows)), 'incomplete GT rows')
        for s in ('correct','wrong','unknown'): check(ct[s]==report[section][s],'GT count mismatch')
        risk[section]=dict(counts={k:ct[k] for k in ('correct','wrong','unknown','unmatched','excluded_correct','excluded_wrong','excluded_unknown','unlinked_unknown')},per_camera={c:dict(v) for c,v in by.items()},known_correct_exposure_fraction=ratio(ct['excluded_correct'],ct['correct']))
    return dict(run=run.name,model=start['camera_selection'],scope='shadow replay of logged attempts and accepted event IDs; not active outcome prediction',counts=dict(counts),per_target={c:dict(v) for c,v in per.items()},fallback_reasons=dict(fallback),recommendations=dict(recommendations),potential_attempt_reduction=ratio(counts['would_skip_attempts'],counts['attempts']),potential_http_body_reduction=ratio(counts['would_skip_http_body_bytes'],counts['http_body_bytes']),gt_risk=risk,notes=['HTTP request body bytes, not wire bytes; excludes headers, TCP and host RPC.','Excluded correct means the actual supporting event would have been omitted; alternate events could still match.','Unknown is not wrong; zero excluded correct does not prove safety.']),details


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--run-dir',type=Path,required=True);p.add_argument('--evaluation-dir',type=Path);p.add_argument('--output',type=Path);a=p.parse_args()
    r,rows=analyze(a.run_dir,a.evaluation_dir or a.run_dir/'handoff_evaluation');out=a.output or a.run_dir/'camera_selection_evaluation';out.mkdir(parents=True,exist_ok=False)
    (out/'shadow_summary.json').write_text(json.dumps(r,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    with (out/'excluded_match_exposure.csv').open('x',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=['scope','camera','local_id','event_id','status','source_frame','source_local_id']);w.writeheader();w.writerows(rows)
    print(json.dumps(r,indent=2,allow_nan=False));print('Saved:',out)
if __name__=='__main__':main()
