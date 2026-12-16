"""Audit real predictive dispatch and compare it with a matching fixed run."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import math
from statistics import mean
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from analyze_predictive_handoff import load, key, costs, audit_source_reuse
from src.predictive_handoff import SHADOW_POLICY, CACHE_POLICY, active_policy_hash, MotionEstimator
from src.fixed_gt_opportunities import evaluate_fixed


def require(ok,msg):
    if not ok: raise ValueError(msg)


def audit(rows,start,summary):
    audit_source_reuse(rows,start,summary)
    mode=start['handoff_schedule']['mode']
    require(mode in ('fixed','predictive'),'expected fixed or predictive run')
    decisions={}; groups=defaultdict(list); latest={}
    for r in rows:
        if r['kind']=='predictive_handoff':
            k=key(r); require(k not in decisions,'duplicate schedule observation')
            require(mode=='predictive' and r['schedule_mode']=='predictive','wrong schedule record mode')
            require(r['actual_gate']==r['recommended_gate'] and (not r['actual_gate'] or r['crop_valid']), 'active gate mismatch')
            for target,f in r['freshness'].items():
                a=f['actual']; require(f['virtual'] is None,'active uses virtual feedback')
                if a is not None:
                    require(a==latest.get((r['local_id'],target)), 'actual ACK provenance mismatch')
                t=a.get('accepted_time') if a else None
                expected=(t is not None and a['outcome']=='accepted' and
                          0<=r['global_time']-t<min(start['ttl'],SHADOW_POLICY['freshness_s']))
                require(f['fresh_proxy']==expected,'freshness proxy mismatch')
            if r['reason']=='cache_aware_low_risk_freshness':
                require(start['handoff_schedule']['policy']==CACHE_POLICY and r['decision']=='skip_refresh'
                        and r['scheduler_due'] and not r['actual_gate'] and r['cache_suppression_eligible']
                        and r['cache_low_risk_motion'] and not r['urgent_proxy']
                        and all(r['freshness'][c]['fresh_proxy'] for c in r['candidate_targets']),
                        'invalid cache-aware suppression evidence')
                age=r['global_time']-r['scheduler_last_attempt_time']
                require(age+1e-9<CACHE_POLICY['max_refresh_s'] and age+1e-9>=CACHE_POLICY['min_interval_s'],
                        'cache-aware suppression outside interval bounds')
            decisions[k]=r
        elif r['kind']=='handoff':
            k=key(r); groups[k].append(r)
            if mode=='predictive':
                q=decisions.get(k); target=r['target']; result=r['result']; t=r['global_time']
                require(q is not None and q['actual_gate'] and target in q['candidate_targets'],'unscheduled handoff')
                # The pre-dispatch state may have been expired; use exactly the
                # recorded state for this scheduled attempt, not a stale audit entry.
                prev=q['freshness'][target]['actual'] or {}
                latest[(r['local_id'],target)]=dict(attempt_time=t,
                    accepted_time=t if result['outcome']=='accepted' else prev.get('accepted_time'),
                    outcome=result['outcome'],event_id=(result.get('transmission') or {}).get('event_id'))
    if mode=='predictive':
        require(set(groups)=={k for k,r in decisions.items() if r['actual_gate']},'actual gate/dispatch mismatch')
        require(len(decisions)==summary.get('schedule_evaluated',0),'evaluated count mismatch')
        require(len(groups)==summary.get('schedule_actual_gate',0)==summary.get('schedule_recommended_gate',0),'schedule count mismatch')
        for k,rs in groups.items():
            require(sorted(r['target'] for r in rs)==sorted(decisions[k]['candidate_targets']),'target dispatch mismatch')
    else: require(not decisions,'fixed contains predictive decisions')
    handoffs=[r for rs in groups.values() for r in rs]; c=costs(handoffs)
    for k,v in [('handoff_attempts',c['attempts']),('outcome_accepted',c['accepted']),('source_reid_calls',c['source_reid_calls'])]:
        require(summary.get(k,0)==v,'summary/log mismatch '+k)
    counts=Counter(r['decision'] for r in decisions.values()); reasons=Counter(r['reason'] for r in decisions.values())
    for name,n in counts.items(): require(summary.get('schedule_'+name,0)==n,'decision count mismatch')
    matches=[r for r in rows if r['kind']=='match']; matched=sum(r['result']['matched'] for r in matches)
    require(len(matches)==summary.get('match_attempts',0) and matched==summary.get('matched',0)
            and len(matches)-matched==summary.get('unmatched',0),'match count mismatch')
    def latency(vals):
        require(all(isinstance(v,(int,float)) and math.isfinite(v) and v>=0 for v in vals),'invalid latency')
        vals=sorted(vals)
        return dict(n=len(vals),mean_ms=mean(vals) if vals else None,
                    p95_ms=vals[math.ceil(.95*len(vals))-1] if vals else None)
    early=[r for r in decisions.values() if r['actual_gate'] and r['decision']=='predictive_share' and not r['fixed_due']]
    fps=start['camera_context']['cameras']['c007']['fps']
    leads=[(r['scheduler_last_attempt_frame']+start['reid_interval']-r['frame_id'])/fps for r in early]
    require(all(v>0 for v in leads),'invalid early lead relative to current attempt')
    return dict(actual_opportunities=len(groups),actual_costs=c,decisions=dict(counts),reasons=dict(reasons),
        motion_states=dict(Counter(r['motion']['motion_state'] for r in decisions.values())),
        unsupported_target_observations=dict(Counter(t for r in decisions.values() for t in r['unsupported_targets'])),
        stale_target_observations=dict(Counter(t for r in decisions.values() for t in r['stale_targets'])),
        evaluated=len(decisions),early_relative_to_last_actual_attempt=len(early),
        early_lead_relative_to_fixed_interval_s=dict(n=len(leads),mean=mean(leads) if leads else None,
                                                     min=min(leads) if leads else None,max=max(leads) if leads else None),
        skipped_due_observations=sum(r['decision']=='skip_refresh' and r['fixed_due'] and not r['actual_gate'] for r in decisions.values()),
        per_target={target:costs([r for r in handoffs if r['target']==target]) for target in start['targets']},
        outcomes=dict(Counter(r['result']['outcome'] for r in handoffs)),
        modes=dict(Counter(r['result']['decision']['mode'] for r in handoffs)),
        source_host_rpc_latency=latency([r['host_roundtrip_ms'] for r in handoffs]),
        peer_http_rtt=latency([r['result']['transmission']['request_rtt_ms'] for r in handoffs
                              if r['result'].get('transmission') and 'request_rtt_ms' in r['result']['transmission']]),
        target_reid_calls=summary.get('target_local_reid_calls',0),match_attempts=len(matches),matched=matched,
        unique_target_assignments=summary.get('unique_target_assignments',0),adapter_wall_s=summary['adapter_wall_s'])


def analyze(run,fixed_run,fixed_set,gt_root):
    rr,rs,rm=load(run); fr,fs,fm=load(fixed_run)
    require(rs['handoff_schedule']['mode']=='predictive' and fs['handoff_schedule']['mode']=='fixed','wrong paired modes')
    params=('targets','bandwidth_mbps','ttl','threshold','start_s','end_s','benchmark','web_preview','camera_selection','camera_context','reid_interval','reid_history','imgsz','conf','timing_scope','source_reuse_enabled')
    require(all(rs.get(k)==fs.get(k) for k in params),'fixed/predictive configuration mismatch')
    meta=rs['handoff_schedule']; require(meta['policy'] in (SHADOW_POLICY,CACHE_POLICY),'unexpected predictive policy')
    defaults=MotionEstimator()
    require(meta['motion_parameters']=={k:getattr(defaults,k) for k in (
        'history_size','min_observations','max_gap_frames','horizon_s','expiration_s','min_speed','min_alignment','max_tracks')},'unexpected motion configuration')
    require(meta['policy_sha256']==active_policy_hash(meta),'predictive policy fingerprint mismatch')
    require(meta['model_compatible'] is True and meta['model_sha256']==fixed_set['model_sha256'],'predictive model mismatch')
    base=audit(fr,fs,fm); active=audit(rr,rs,rm)
    bgt,bd=evaluate_fixed(fixed_run,gt_root,fixed_set); agt,ad=evaluate_fixed(run,gt_root,fixed_set)
    changes={}
    for metric in ('correct_first','correct_any'):
        a={(r['camera'],r['gt_id']) for r in bd if r[metric]}; b={(r['camera'],r['gt_id']) for r in ad if r[metric]}
        changes[metric]=dict(lost=sorted(a-b),gained=sorted(b-a),retained=sorted(a&b))
    deltas={k:dict(fixed=v,predictive=active['actual_costs'][k],change=active['actual_costs'][k]-v,
                  reduction_fraction=(v-active['actual_costs'][k])/v if v else None) for k,v in base['actual_costs'].items()}
    return dict(fixed_run=fixed_run.name,predictive_run=run.name,policy=meta,camera_selection=rs['camera_selection'],
        fixed=base,predictive=active,actual_cost_comparison=deltas,fixed_gt_baseline=bgt,fixed_gt_predictive=agt,
        identity_changes=changes,watch_gt=[dict(camera=r['camera'],gt_id=r['gt_id'],fixed_first=r['correct_first'],fixed_any=r['correct_any'],
        predictive_first=q['correct_first'],predictive_any=q['correct_any']) for r in bd for q in ad
        if (r['camera'],r['gt_id'])==(q['camera'],q['gt_id']) and r['gt_id'] in (169,183)],
        notes=['Actual paired costs, not shadow estimates. HTTP body bytes exclude transport overhead.',
        'Early/skip observations use the current real attempt history, not an independent fixed replay.',
        'RPC and peer HTTP RTT are wall-clock metrics, not target arrival or end-to-end identity recovery latency.',
        'Fixed GT recovery is a lower bound; unknown predictions are not wrong.',
        'Hardware/netem/code version must be held constant by the experiment operator; one run is not a significance test.'])


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run-dir',type=Path,required=True); p.add_argument('--fixed-run',type=Path,required=True)
    p.add_argument('--fixed-set',type=Path,required=True); p.add_argument('--gt-root',type=Path,default=ROOT/'datasets/CityFlowV2/validation/S02')
    p.add_argument('--output',type=Path)
    a=p.parse_args(); out=a.output or a.run_dir/'predictive_active_analysis'
    fixed=json.loads(a.fixed_set.read_text(encoding='utf-8-sig'))
    report=analyze(a.run_dir,a.fixed_run,fixed,a.gt_root)
    out.mkdir(parents=True,exist_ok=False)
    (out/'summary.json').write_text(json.dumps(report,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    print(json.dumps(report,indent=2,allow_nan=False)); print('Saved to:',out)
if __name__=='__main__': main()
