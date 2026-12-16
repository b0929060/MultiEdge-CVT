"""Build fixed GT opportunities and compare actual Broadcast / Active runs (offline only)."""
import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from src.fixed_gt_opportunities import build,evaluate_fixed,load,require,ratio,sha,TARGETS
from src.handoff_evaluation import read_log

def accounting(run):
    s=load(run/'adaptive_summary.json'); mode=s['camera_selection']['mode']; groups=defaultdict(dict); ds={}; counts=Counter(); per=defaultdict(Counter); start=None
    for _,r in read_log(run/'adaptive_tracking.jsonl'):
        kind=r['kind']
        if kind=='run_start': require(start is None,'duplicate run_start'); start=r
        elif kind=='handoff':
            k=(r['frame_id'],r['local_id']); c=r['target']; require(c in TARGETS and c not in groups[k],'bad/duplicate target'); groups[k][c]=r
        elif kind=='camera_selection':
            k=(r['frame_id'],r['local_id']); require(k not in ds,'duplicate selection'); ds[k]=r
    require(start and start['targets']==list(TARGETS) and start['camera_selection']==s['camera_selection'],'bad run metadata')
    require(mode in ('broadcast','active'),'comparison requires broadcast/active')
    require((not ds) if mode=='broadcast' else ds.keys()==groups.keys(),'missing or extra selection groups')
    fallback=Counter(); recommendations=Counter()
    for k,rr in groups.items():
        expected=list(TARGETS)
        if mode=='active':
            d=ds[k]; expected=d['recommended_targets']; require(d['candidate_targets']==list(TARGETS) and expected and len(set(expected))==len(expected) and set(expected)<=set(TARGETS),'invalid recommendation')
            require(d['actual_targets']==d['attempted_targets']==expected and list(rr)==expected and d['excluded_targets']==[c for c in TARGETS if c not in expected],'active dispatch mismatch')
            require(d['transmitted_targets']==[c for c in expected if rr[c]['result'].get('transmission') is not None] and d['accepted_targets']==[c for c in expected if rr[c]['result']['outcome']=='accepted'],'active outcome list mismatch')
            if d['fallback_reason']: require(expected==list(TARGETS),'fallback filtered targets'); fallback[d['fallback_reason']]+=1
            else: require(len(expected)==1 and d['exit_proxy'],'non-fallback lacks narrowing evidence')
            recommendations['+'.join(expected)]+=1
            require(all(r['global_time']==d['global_time'] for r in rr.values()),'selection clock mismatch')
        else: require(list(rr)==expected,'incomplete broadcast')
        counts['decisions']+=1; counts['candidate_attempts']+=len(TARGETS); counts['filtered_attempts']+=len(TARGETS)-len(expected)
        for c in TARGETS:
            per[c]['candidate_attempts']+=1; per[c]['filtered_attempts']+=c not in rr
        for c,r in rr.items():
            result=r['result']; tx=result.get('transmission'); calls=result['source_reid_calls']; sharing=result['decision']['mode']; require(calls in (0,1) and (sharing!='jpeg' or calls==0),'bad source reid count')
            for ct in (counts,per[c]):
                ct['attempts']+=1; ct['source_reid_calls']+=calls; ct['accepted']+=result['outcome']=='accepted'; ct['mode_'+sharing]+=1
                if tx is not None:
                    size=tx['payload_bytes']; require(type(size) is int and size>=0,'invalid payload size');ct['transmissions']+=1;ct['http_body_bytes']+=size
    for k,sk in [('attempts','handoff_attempts'),('source_reid_calls','source_reid_calls'),('accepted','outcome_accepted')]: require(counts[k]==s.get(sk,0),'summary count mismatch '+sk)
    require(counts['candidate_attempts']==counts['attempts']+counts['filtered_attempts'],'dispatch conservation failed')
    for k in ('attempts','source_reid_calls','accepted','transmissions','http_body_bytes','filtered_attempts'): counts[k]+=0
    return dict(run=run.name,mode=mode,counts=dict(counts),per_target={c:dict(per[c]) for c in TARGETS},fallback_reasons=dict(fallback),recommendations=dict(recommendations),adapter_wall_s=s['adapter_wall_s'],target_local_reid_calls=s.get('target_local_reid_calls',0),match_attempts=s.get('match_attempts',0),matched=s.get('matched',0),unique_target_assignments=s.get('unique_target_assignments',0))

def compare(broadcast,active,gt_root,fixed):
    b,bd=evaluate_fixed(broadcast,gt_root,fixed);a,ad=evaluate_fixed(active,gt_root,fixed)
    bc=accounting(broadcast); ac=accounting(active)
    require(bc['mode']=='broadcast' and ac['mode']=='active','wrong comparison order')
    def good(rows,key): return {(r['camera'],r['gt_id']) for r in rows if r[key]}
    def changes(key):
        bb=good(bd,key);aa=good(ad,key)
        return dict(lost=[dict(camera=c,gt_id=g) for c,g in sorted(bb-aa)],gained=[dict(camera=c,gt_id=g) for c,g in sorted(aa-bb)],retained=len(bb&aa))
    reductions={k:ratio(bc['counts'][k]-ac['counts'][k],bc['counts'][k]) for k in ('attempts','source_reid_calls','transmissions','http_body_bytes')}
    return dict(scope='actual paired runs, fixed GT identity opportunities; not full MTMC IDF1/HOTA or final generalization test',broadcast=dict(accounting=bc,fixed_gt=b),active=dict(accounting=ac,fixed_gt=a),actual_reduction_fraction=reductions,first_recovery_changes=changes('correct_first'),any_recovery_changes=changes('correct_any'),same_candidate_decision_count=bc['counts']['decisions']==ac['counts']['decisions'],notes=['HTTP request body, not wire bytes. Unknown is not wrong.','Fixed GT opportunity includes undetected targets and does not enforce TTL.','A single paired run cannot isolate timing overhead or demonstrate generalization.']),bd,ad

def save_json(path,obj):
    with path.open('x',encoding='utf-8') as f: json.dump(obj,f,indent=2,allow_nan=False);f.write('\n')
def main():
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest='cmd',required=True)
    for name in ('build','compare'):
        q=sub.add_parser(name);q.add_argument('--gt-root',type=Path,default=ROOT/'datasets/CityFlowV2/validation/S02');q.add_argument('--output',type=Path,required=True)
        if name=='build': q.add_argument('--shadow-run',type=Path,required=True)
        else:
            q.add_argument('--broadcast-run',type=Path,required=True);q.add_argument('--active-run',type=Path,required=True);q.add_argument('--fixed',type=Path,required=True)
    a=p.parse_args()
    try:
        if a.cmd=='build':
            f=build(a.shadow_run,a.gt_root);a.output.parent.mkdir(parents=True,exist_ok=True);save_json(a.output,f);print('Fixed opportunities:',len(f['opportunities']));print('Per camera:',dict(Counter(r['camera'] for r in f['opportunities'])));print('Saved:',a.output)
        else:
            f=load(a.fixed); report,bd,ad=compare(a.broadcast_run,a.active_run,a.gt_root,f);report['fixed_sha256']=sha(a.fixed);a.output.mkdir(parents=True,exist_ok=False);save_json(a.output/'comparison_summary.json',report)
            for name,rows in [('broadcast_opportunities.csv',bd),('active_opportunities.csv',ad)]:
                with (a.output/name).open('x',encoding='utf-8',newline='') as file:
                    w=csv.DictWriter(file,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
            print(json.dumps(report,indent=2,allow_nan=False));print('Saved:',a.output)
    except (OSError,ValueError,KeyError,TypeError) as e: p.exit(1,f'Comparison failed: {e}\n')
if __name__=='__main__':main()
