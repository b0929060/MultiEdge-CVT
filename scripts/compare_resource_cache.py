"""Compare paired Resource Cache runs: strict identity parity and observed fetch accounting."""
import argparse
import csv
import json
from pathlib import Path
import re
import sys
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from analyze_performance import analyze, read_json, read_log, require
from analyze_edge_timing import read_edge
from compare_openvino_tuning import collect, compare, CAMERAS
from src.resource_snapshot_cache import summarize_handoffs
from src.fixed_gt_opportunities import load,sha


def fetch_metrics(edge, audit):
    phases=[x['inclusive'] for x in edge['phases'] if x['camera']=='c007' and x['endpoint']=='/handoff/adaptive' and x['path'].split(' > ')[-1]=='resource_fetch']
    # A single path is expected: fetch_source/fetch_receiver do not create a span around HTTP.
    require(len(phases)==1,'missing or ambiguous resource fetch timing')
    require(phases[0]['count']==audit['total_fetch_calls'],'actual fetch span count differs from host audit')
    cache=[x['exclusive'] for x in edge['phases'] if x['camera']=='c007' and x['path'].split(' > ')[-1] in ('resource_cache_lookup','resource_cache_store')]
    require(audit['enabled'] or not cache,'cache timing scopes present while disabled')
    require(not audit['enabled'] or bool(cache),'cache enabled without cache timing scopes')
    return dict(fetch=phases[0],cache_scope_ms=sum(x['total_ms'] for x in cache))


def compare_pair(base, current, off, on):
    gates=compare(base,current)
    gates['same_effective_properties']=all(base['configs'][c]['effective']==current['configs'][c]['effective'] for c in CAMERAS)
    gates['same_profile']=base['profile']==current['profile']=='t2'
    gates['same_accepted_float32']=all(x['metadata']['mode_float32']==x['metadata']['handoff_attempts']==x['metadata']['outcome_accepted'] for x in (base,current))
    gates['no_configured_bandwidth']=all(x['metadata']['adaptive_bandwidth_mbps'] is None for x in (base,current))
    gates['cache_flags_correct']=off['enabled'] is False and on['enabled'] is True and off['hits']==0
    gates['receiver_fetches_equal']=off['receiver_fetch_calls']==on['receiver_fetch_calls']==base['counts']['attempts']==current['counts']['attempts']
    gates['fetch_reduction_equals_hits']=off['total_fetch_calls']-on['total_fetch_calls']==on['hits']
    gates['one_hit_per_two_target_group_bound']=0<=on['hits']<=base['counts']['attempts']-base['counts']['source_groups']
    return gates


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--matrix',type=Path,required=True);p.add_argument('--fixed',type=Path,required=True);p.add_argument('--gt-root',type=Path,default=ROOT/'datasets/CityFlowV2/validation/S02');p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    try:
        m=read_json(a.matrix/'matrix.json');require(m['schema']==1 and m['completed'] is True and m['profile']=='t2','matrix incomplete or wrong profile')
        entries=m['runs'];require(len(entries)==2 and entries[0]['enabled'] is False and entries[1]['enabled'] is True and entries[0]['run']!=entries[1]['run'],'expected distinct OFF then ON runs')
        fixed=load(a.fixed);results=[];collected=[];audits=[]
        for e in entries:
            require(re.fullmatch(r'\d{8}_\d{6}',e['run']) is not None,'invalid run ID');run=ROOT/'results/adaptive_tracking'/e['run']
            cur=collect(run,'t2',m['tracking_args'],fixed,a.gt_root);collected.append(cur)
            audit=summarize_handoffs(read_log(run/'adaptive_tracking.jsonl'),expected_enabled=e['enabled']);audits.append(audit)
            report=read_json(run/'resource_cache_run.json');require(report==dict(schema=1,run=run.name,enabled=e['enabled'],profile='t2',accounting=audit),'cache run report mismatch')
            edge=read_edge(run,analyze(run));metrics=fetch_metrics(edge,audit)
            results.append(dict(run=run.name,enabled=e['enabled'],counts=cur['counts'],adapter_wall_s=cur['wall_s'],adapter_fps=cur['fps'],fixed_gt=cur['gt'],configs=cur['configs'],resource_cache=audit,resource_fetch=metrics['fetch'],cache_scope_ms=metrics['cache_scope_ms'],source_handoff_host_rpc=cur['metrics']['c007']['host_rpc'],source_handoff_server=cur['metrics']['c007']['server'],per_camera=cur['metrics']))
        gates=compare_pair(*collected,*audits);b,c=results;delta=audits[0]['total_fetch_calls']-audits[1]['total_fetch_calls']
        summary=dict(schema=1,scope='paired instrumented development runs, normal network, T2, source-group source snapshot only',fixed_sha256=sha(a.fixed),off=b,on=c,gates=gates,development_parity_pass=all(gates.values()),actual_fetch_reduction=delta,actual_fetch_reduction_fraction=delta/audits[0]['total_fetch_calls'],observed_wall_reduction_fraction=1-c['adapter_wall_s']/b['adapter_wall_s'],observed_fetch_time_reduction_ms=b['resource_fetch']['total_ms']-c['resource_fetch']['total_ms'],notes=['No receiver request is cached. Cache never crosses a sharing group, TTL is measured from donor fetch start.','A hit can still miss a more recent resource sample; not a proof of identical monitoring state.','No cache hit is a valid functional result, not a demonstrated optimization.','Timing is observational; keep disabled by default until benefit and parity are confirmed.','Configured-bandwidth handoffs bypass cache. This experiment does not validate mixed-mode active caching.'])
        a.output.mkdir(parents=True,exist_ok=False)
        (a.output/'resource_cache_summary.json').write_text(json.dumps(summary,indent=2,allow_nan=False)+'\n',encoding='utf-8')
        fields=['enabled','run','adapter_wall_s','adapter_fps','fetch_calls','source_fetch_calls','receiver_fetch_calls','hits','fetch_total_ms','fetch_p95_ms','cache_scope_ms','source_handoff_host_rpc_ms','source_handoff_server_ms']
        with (a.output/'resource_cache_overview.csv').open('x',encoding='utf-8',newline='') as f:
            w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
            for r in results:
                z=r['resource_cache'];w.writerow({k:r[k] for k in fields[:4]}|dict(fetch_calls=z['total_fetch_calls'],source_fetch_calls=z['source_fetch_calls'],receiver_fetch_calls=z['receiver_fetch_calls'],hits=z['hits'],fetch_total_ms=r['resource_fetch']['total_ms'],fetch_p95_ms=r['resource_fetch']['p95_ms'],cache_scope_ms=r['cache_scope_ms'],source_handoff_host_rpc_ms=r['source_handoff_host_rpc']['total_ms'],source_handoff_server_ms=r['source_handoff_server']['total_ms']))
        print('Saved:',a.output);print('Development parity:',summary['development_parity_pass']);print('Actual resource fetch reduction:',delta)
        if not summary['development_parity_pass']:p.exit(2,'Parity failed; inspect output\n')
    except (OSError,ValueError,KeyError,TypeError) as exc:p.exit(1,f'Analysis failed: {exc}\n')

if __name__=='__main__':main()
