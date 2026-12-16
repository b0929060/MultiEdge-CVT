"""Compare fresh OFF/ON runs of the same active-selection experiment.
Uses actual accounting and fixed GT evaluator; compares normalized event identities.
"""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from src.source_embedding_reuse import validate_accounting
from src.fixed_gt_opportunities import evaluate_fixed, load, require, sha, ratio
from compare_camera_selection import accounting
from analyze_performance import analyze, read_log


def normalized(run, enabled):
    s=load(run/'adaptive_summary.json'); p=analyze(run); ac=accounting(run)
    require(s.get('source_reuse_enabled') is enabled,'wrong OFF/ON metadata; rerun with new adapter')
    require(s['camera_selection']['mode']=='active' and s['camera_selection']['model_compatible'] is True,'requires compatible active selection')
    require(s['benchmark'] is True and s['web_preview'] is False,'requires benchmark without preview')
    require(p['host_profile'] is None,'use uninstrumented runs for this comparison')
    start=None; groups={}; tokens={}; donors=set(); events={}; routes={}; matches={}; hits=0
    for row in read_log(run/'adaptive_tracking.jsonl'):
        kind=row['kind']
        if kind=='run_start':
            require(start is None and row.get('source_reuse_enabled') is enabled,'run start reuse mismatch'); start=row
        elif kind=='handoff':
            require(start is not None,'missing run start'); r=row['result']; mode=r['decision']['mode']; outcome=r['outcome']; key=(row['frame_id'],row['local_id']); target=row['target']; route=(*key,target)
            token=r.get('source_reuse_group'); calls,hit=validate_accounting(r,enabled,token if enabled else None)
            if enabled:
                require(isinstance(token,str) and len(token)==32 and all(c in '0123456789abcdef' for c in token),'invalid reuse group')
                require(groups.setdefault(key,token)==token and tokens.setdefault(token,key)==key,'group token reused across sharing groups')
                if hit: require(key in donors,'reuse without earlier successful extraction in same group')
                if calls and outcome=='accepted': donors.add(key)
                if outcome not in ('accepted','deferred'): donors.discard(key)
            require(r['global_id']==f"{start['run_id']}-c007-{row['local_id']}",'unexpected source global identity')
            hits+=hit; tx=r.get('transmission'); routes[route]=(mode,outcome,tx is not None,row['global_time'])
            if outcome=='accepted':
                eid=tx['event_id']; require(eid not in events,'duplicate accepted event ID'); events[eid]=route
        elif kind=='match':
            r=row['result']; key=(row['camera'],row['frame_id'],row['local_id']); require(key not in matches,'duplicate match')
            if r.get('matched'):
                event=events.get(r.get('event_id')); require(event is not None and event[2]==row['camera'],'unresolved accepted event')
                require(r.get('global_id')==f"{start['run_id']}-c007-{event[1]}",'match identity mismatch')
                matches[key]=(True,event[1],event)
            else: matches[key]=(False,None,None)
    require(start is not None and routes,'empty run')
    require(hits==s.get('source_embedding_reuse_hits'),'reuse summary/log mismatch')
    if not enabled: require(hits==0,'unexpected baseline reuse')
    return dict(summary=s,profile=p,accounting=ac,hits=hits,routes=routes,matches=matches)


def compare(off,on,gt_root,fixed):
    b=normalized(off,False); a=normalized(on,True)
    bs,as_=b['summary'],a['summary']; require(bs['camera_selection']==as_['camera_selection'],'selector metadata mismatch')
    br,bd=evaluate_fixed(off,gt_root,fixed); ar,ad=evaluate_fixed(on,gt_root,fixed)
    def diff(x,y):
        keys=set(x)|set(y); changed=sorted(k for k in keys if x.get(k)!=y.get(k))
        return dict(changed_count=len(changed),examples=[dict(key=list(k),off=x.get(k),on=y.get(k)) for k in changed[:20]])
    def recovery(key):
        x={(r['camera'],r['gt_id']) for r in bd if r[key]}; y={(r['camera'],r['gt_id']) for r in ad if r[key]}
        return dict(lost=sorted(x-y),gained=sorted(y-x),retained=len(x&y))
    def overview(d,gt):
        p=d['profile']; s=d['summary']; return dict(run=p['run'],counts=p['counts'],modes=p['modes'],outcomes=p['outcomes'],
            reuse_hits=d['hits'],adapter_wall_s=s['adapter_wall_s'],frames_per_adapter_second=p['totals']['frames_per_adapter_second'],
            source_reid_reported=p['totals']['source_reid_reported'],handoff_host_roundtrip=p['totals']['handoff_host_roundtrip'],fixed_gt=gt)
    route_diff=diff(b['routes'],a['routes']); match_diff=diff(b['matches'],a['matches']); first=recovery('correct_first'); any_=recovery('correct_any')
    frames_same=all(b['profile']['frames'][c]['frames']==a['profile']['frames'][c]['frames'] for c in ('c007','c006','c009'))
    tracks_same=(off/'tracking_results.csv').read_text(encoding='utf-8-sig')==(on/'tracking_results.csv').read_text(encoding='utf-8-sig')
    target_same=bs['target_local_reid_calls']==as_['target_local_reid_calls']; count_delta=bs['source_reid_calls']-as_['source_reid_calls']; candidate=b['profile']['source_reuse']['float32_int8_reuse_candidate_upper_bound']
    payload_same=b['profile']['counts']['http_body_bytes']==a['profile']['counts']['http_body_bytes']
    parity=frames_same and tracks_same and target_same and payload_same and not route_diff['changed_count'] and not match_diff['changed_count'] and not first['lost'] and not any_['lost'] and not first['gained'] and not any_['gained']
    return dict(scope='paired development runs; source-group reuse only; no causal timing or full MTMC accuracy claim',
        off=overview(b,br),on=overview(a,ar),baseline_candidate_upper_bound=candidate,actual_source_reid_reduction=count_delta,
        actual_source_reid_reduction_fraction=ratio(count_delta,bs['source_reid_calls']),actual_total_reid_reduction_fraction=ratio(count_delta+bs['target_local_reid_calls']-as_['target_local_reid_calls'],bs['source_reid_calls']+bs['target_local_reid_calls']),
        observed_wall_reduction_fraction=ratio(bs['adapter_wall_s']-as_['adapter_wall_s'],bs['adapter_wall_s']),
        count_delta_equals_hits=count_delta==a['hits'],same_frame_counts=frames_same,same_tracking_csv=tracks_same,same_target_calls=target_same,
        same_http_body_bytes=payload_same,dispatch_mode_outcome_changes=route_diff,match_event_identity_changes=match_diff,
        first_recovery_changes=first,any_recovery_changes=any_,
        development_parity_pass=bool(parity and count_delta==a['hits'] and 0<a['hits']<=candidate),
        notes=['Normalized event keys compare source frame/local ID/target, not random event IDs or per-run global ID prefix.',
            'Strict match-event parity is stronger than equal counts; a change is reported, not silently accepted.',
            'Live resource changes can change policy mode; investigate differences rather than disabling policy.',
            'HTTP body counts are edge-to-edge only. Compare timing over repeated paired runs.'])


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--off-run',type=Path,required=True); p.add_argument('--on-run',type=Path,required=True);p.add_argument('--fixed',type=Path,required=True)
    p.add_argument('--gt-root',type=Path,default=ROOT/'datasets/CityFlowV2/validation/S02');p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    try:
        r=compare(a.off_run,a.on_run,a.gt_root,load(a.fixed)); r['fixed_sha256']=sha(a.fixed)
        a.output.mkdir(parents=True,exist_ok=False)
        with (a.output/'comparison_summary.json').open('x',encoding='utf-8') as f: json.dump(r,f,indent=2,allow_nan=False);f.write('\n')
        print(json.dumps(r,indent=2,allow_nan=False));print('Saved:',a.output)
        if not r['development_parity_pass']: p.exit(2,'Parity gate did not pass; inspect comparison_summary.json\n')
    except (OSError,ValueError,KeyError,TypeError) as e: p.exit(1,f'Comparison failed: {e}\n')

if __name__=='__main__': main()
