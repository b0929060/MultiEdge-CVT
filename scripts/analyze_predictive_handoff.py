"""Audit a completed Stage 5.1.4b Shadow run; never estimate unknown early-event costs."""
import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.source_embedding_reuse import validate_accounting
import re


def load(run):
    rows=[json.loads(l) for l in (run/'adaptive_tracking.jsonl').read_text(encoding='utf-8').splitlines() if l.strip()]
    starts=[r for r in rows if r['kind']=='run_start']
    if len(starts)!=1: raise ValueError('expected exactly one run_start')
    summary=json.loads((run/'adaptive_summary.json').read_text(encoding='utf-8'))
    if starts[0].get('handoff_schedule')!=summary.get('handoff_schedule'):
        raise ValueError('schedule metadata mismatch')
    audit_source_reuse(rows, starts[0], summary)
    return rows,starts[0],summary


def key(r): return (r['local_id'],r['frame_id'])


def audit_source_reuse(rows, start, summary):
    """Validate actual extractions separately from group-scoped reuse; legacy OFF supported."""
    enabled = start.get('source_reuse_enabled', False)
    if type(enabled) is not bool or summary.get('source_reuse_enabled', False) is not enabled:
        raise ValueError('source reuse metadata mismatch')
    groups = {}; tokens = {}; donors = set(); routes = set(); calls_total = hits_total = 0
    for r in rows:
        if r['kind'] != 'handoff': continue
        result = r['result']; k = key(r); route = (*k, r['target'])
        if route in routes or r['target'] not in start['targets']:
            raise ValueError('duplicate or invalid source route')
        routes.add(route)
        token = result.get('source_reuse_group')
        calls, hits = validate_accounting(result, enabled, token if enabled else None)
        if enabled:
            if not isinstance(token, str) or re.fullmatch(r'[0-9a-f]{32}', token) is None:
                raise ValueError('invalid source reuse group')
            if groups.setdefault(k, token) != token or tokens.setdefault(token, k) != k:
                raise ValueError('source reuse group scope mismatch')
            if result.get('global_id') != f"{start['run_id']}-c007-{r['local_id']}":
                raise ValueError('source reuse identity mismatch')
            if hits and k not in donors:
                raise ValueError('source reuse without accepted donor')
            if calls and result['outcome'] == 'accepted': donors.add(k)
            if result['outcome'] not in ('accepted', 'deferred'): donors.discard(k)
        calls_total += calls; hits_total += hits
    if calls_total != summary.get('source_reid_calls', 0) or hits_total != summary.get('source_embedding_reuse_hits', 0):
        raise ValueError('source reuse summary/log mismatch')
    return dict(enabled=enabled, source_reid_calls=calls_total, source_embedding_reuse_hits=hits_total)


def costs(rows):
    c=Counter(attempts=0,transmissions=0,accepted=0,source_reid_calls=0,source_embedding_reuse_hits=0,http_body_bytes=0)
    for r in rows:
        result=r['result']; tx=result.get('transmission')
        c['attempts']+=1; c['accepted']+=result['outcome']=='accepted'
        c['source_reid_calls']+=result['source_reid_calls']
        c['source_embedding_reuse_hits']+=result.get('source_embedding_reuse_hits',0)
        if tx is not None:
            size=tx['payload_bytes']
            if type(size) is not int or size<0: raise ValueError('invalid payload_bytes')
            c['transmissions']+=1; c['http_body_bytes']+=size
    return dict(c)


def analyze(run, fixed=None, fixed_set=None, gt_root=None):
    rows,start,summary=load(run)
    if start['handoff_schedule']['mode']!='shadow': raise ValueError('not a shadow run')
    decisions={}; groups=defaultdict(list)
    for r in rows:
        if r['kind']=='predictive_handoff':
            if key(r) in decisions: raise ValueError('duplicate schedule observation')
            decisions[key(r)]=r
        elif r['kind']=='handoff': groups[key(r)].append(r)
    if set(groups)!={k for k,r in decisions.items() if r['actual_gate']}:
        raise ValueError('actual gate/dispatch group mismatch')
    if len(decisions)!=summary.get('schedule_evaluated',0) or len(groups)!=summary.get('schedule_actual_gate',0):
        raise ValueError('schedule summary mismatch')
    if sum(map(len,groups.values()))!=summary.get('handoff_attempts',0): raise ValueError('handoff count mismatch')
    if sum(r['recommended_gate'] for r in decisions.values())!=summary.get('schedule_virtual_gate',0): raise ValueError('virtual gate summary mismatch')
    for k,rs in groups.items():
        if sorted(r['target'] for r in rs)!=sorted(decisions[k]['candidate_targets']): raise ValueError('target dispatch mismatch')
    counts=Counter(r['decision'] for r in decisions.values()); reasons=Counter(r['reason'] for r in decisions.values())
    omitted={k for k,r in decisions.items() if r['actual_gate'] and not r['recommended_gate']}
    added={k for k,r in decisions.items() if r['recommended_gate'] and not r['actual_gate']}
    # Only actual handoff events have known outcomes and costs. Omission is a
    # counterfactual schedule difference, not demonstrated savings or loss.
    omitted_rows=[r for k in omitted for r in groups[k]]
    event_ids={r['result']['transmission']['event_id'] for r in omitted_rows
               if r['result']['outcome']=='accepted' and r['result'].get('transmission')}
    risk={}; support_details=[]
    evdir=run/'handoff_evaluation'
    evsummary=evdir/'evaluation_summary.json'
    if evsummary.exists():
        report=json.loads(evsummary.read_text(encoding='utf-8-sig'))
        if report['run']!=run.name or report['run_parameters']!=start or report['iou_threshold']!=.5:
            raise ValueError('GT report does not match run or IoU threshold')
    match_log={i:r for i,r in enumerate(rows,1) if r['kind']=='match'}
    for name in ('match_evaluation','assignment_evaluation'):
        p=run/'handoff_evaluation'/f'{name}.csv'
        if not p.is_file(): risk[name]=None; continue
        if not evsummary.exists(): raise ValueError('GT CSV exists without evaluation summary')
        relevant=[]; seen=set()
        with p.open(encoding='utf-8-sig',newline='') as f:
            for r in csv.DictReader(f):
                n=int(r['log_line']); ml=match_log.get(n)
                if (n in seen or not ml or ml['camera']!=r['camera'] or ml['local_id']!=int(r['local_id'])
                    or ml['frame_id']!=int(r['frame_id']) or (ml['result'].get('event_id') or '')!=r['event_id']):
                    raise ValueError('GT CSV row/log mismatch')
                seen.add(n)
                if r['event_id'] in event_ids:
                    relevant.append(r); support_details.append(dict(scope=name,**r))
        expected=set(match_log)
        if name=='assignment_evaluation':
            first={}
            for n,ml in match_log.items():
                if ml['result']['matched']: first.setdefault((ml['camera'],ml['local_id']),n)
            expected=set(first.values())
        if seen!=expected: raise ValueError('incomplete GT CSV')
        ct=Counter(r['status'] for r in relevant)
        risk[name]={k:ct[k] for k in ('correct','wrong','unknown')}
    report=dict(actual_costs=costs([r for rs in groups.values() for r in rs]),omitted_event_actual_costs=costs(omitted_rows),policy=start['handoff_schedule'],evaluated=len(decisions),decisions=dict(counts),reasons=dict(reasons),
                actual_opportunities=len(groups),virtual_opportunities=sum(r['recommended_gate'] for r in decisions.values()),
                omitted_actual_groups=len(omitted),omitted_actual_attempts=len(omitted_rows),
                omitted_actual_accepted_events=len(event_ids),additional_virtual_groups=len(added),
                off_fixed_predictive_shares=sum(decisions[k]['decision']=='predictive_share' for k in added),
                supporting_gt_rows=risk,notes=['Actual costs of omitted events are not net savings.',
                'Added events have unknown delivery, bytes, matching and latency.',
                'Virtual coincident ACKs are conditional evidence, not simulated cache hits.',
                'GT support is event linkage, not identity loss. Null means evaluation CSV missing.'])
    if fixed_set is not None:
        from src.fixed_gt_opportunities import evaluate_fixed
        fset=json.loads(fixed_set.read_text(encoding='utf-8-sig'))
        if start['handoff_schedule']['model_sha256']!=fset['model_sha256'] or not start['handoff_schedule']['model_compatible']:
            raise ValueError('predictive model mismatch with fixed GT set')
        gt_root=gt_root or ROOT/'datasets/CityFlowV2/validation/S02'
        report['fixed_gt_shadow'], shadow_details=evaluate_fixed(run,gt_root,fset)
    if fixed is not None:
        fr,fs,sm=load(fixed)
        if fs.get('handoff_schedule',{}).get('mode')!='fixed': raise ValueError('comparison must be fixed')
        params=('targets','bandwidth_mbps','ttl','threshold','start_s','end_s','benchmark','web_preview','camera_selection','camera_context','reid_interval','reid_history','imgsz','conf','source_reuse_enabled')
        # model_path may differ only if runs are copied; keep strict here.
        if any(start.get(k)!=fs.get(k) for k in params): raise ValueError('fixed/shadow configuration mismatch')
        def signature(rs):
            return [(r['local_id'],r['frame_id'],r['target'],r['result']['decision']['mode'],r['result']['outcome'],r['result']['source_reid_calls']) for r in rs if r['kind']=='handoff']
        keys=('handoff_attempts','source_reid_calls','target_local_reid_calls','match_attempts','matched','unmatched','unique_target_assignments')
        report['fixed_comparison']=dict(handoff_signature_equal=signature(rows)==signature(fr),
            counters={k:dict(fixed=sm.get(k,0),shadow=summary.get(k,0)) for k in keys},
            fixed_actual_costs=costs([r for r in fr if r['kind']=='handoff']))
        if fixed_set is not None:
            report['fixed_gt_baseline'], base_details=evaluate_fixed(fixed,gt_root,fset)
            for metric in ('correct_first','correct_any'):
                a={(r['camera'],r['gt_id']) for r in base_details if r[metric]}
                b={(r['camera'],r['gt_id']) for r in shadow_details if r[metric]}
                report[metric+'_changes']=dict(lost=sorted(a-b),gained=sorted(b-a),retained=len(a&b))
    details=[dict(local_id=k[0],frame_id=k[1],decision=decisions[k]['decision'],reason=decisions[k]['reason'],
                  targets=decisions[k]['candidate_targets'],actual=decisions[k]['actual_gate'],virtual=decisions[k]['recommended_gate'],
                  actual_events=[(r['result'].get('transmission') or {}).get('event_id') for r in groups.get(k,[])]) for k in sorted(omitted|added)]
    report['supporting_gt_details']=support_details
    return report,details


def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--run-dir',type=Path,required=True); p.add_argument('--fixed-run',type=Path); p.add_argument('--fixed-set',type=Path); p.add_argument('--gt-root',type=Path); p.add_argument('--output',type=Path)
    a=p.parse_args(); out=a.output or a.run_dir/'predictive_shadow_analysis'
    report,details=analyze(a.run_dir,a.fixed_run,a.fixed_set,a.gt_root)
    out.mkdir(parents=True,exist_ok=False)
    for name,data in [('summary',report),('schedule_differences',details)]:
        (out/f'{name}.json').write_text(json.dumps(data,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2)); print('Saved to:',out)
if __name__=='__main__': main()
