"""Validate actual relay TCP connection accounting, timing and identity parity."""
import argparse
from collections import Counter, defaultdict
import csv
import json
import math
from pathlib import Path
import re
import sys
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from analyze_performance import analyze, read_json, read_log, require, stats
from analyze_edge_timing import read_edge
from compare_openvino_tuning import collect, compare, CAMERAS
from src.resource_snapshot_cache import summarize_handoffs
from src.fixed_gt_opportunities import load,sha


METHODS={'/handoff/adaptive':'POST','/reid/local':'POST','/match':'POST','/identities':'GET'}


def relay_metrics(report, host, expected, enabled):
    require(report['schema']==1 and report['run']==host['run'] and report['adapter_run_id']==host['adapter_run_id'],'diagnostic report/run mismatch')
    require(set(report['cameras'])==set(CAMERAS),'missing relay reports')
    endpoints=[];totals=Counter()
    for c in CAMERAS:
        r=report['cameras'][c]
        require(r['schema']==1 and r['enabled'] is enabled and r['reset_count']==1 and r['scope']=='after_reset_including_final_identities','invalid relay scope/configuration')
        groups=defaultdict(list)
        for row in r['rows']:
            path=row['path'];require(path in METHODS and row['method']==METHODS[path] and row['ok'] is True,'unexpected/failed relay request')
            n=row['connects'];reused=row['reused'];v=row['elapsed_ms']
            require(type(n) is int and n in (0,1) and type(reused) is bool and n+int(reused)==1,'inconsistent actual TCP accounting')
            require(enabled or (n==1 and not reused),'OFF must open one TCP connection per measured request')
            require(type(v) in (int,float) and math.isfinite(v) and v>=0,'invalid relay duration')
            groups[path].append(row)
        require(Counter({p:len(rows) for p,rows in groups.items()})==Counter({p:n for (cam,p),n in expected.items() if cam==c and n}),'relay request counts differ from Host/Edge logs: '+c)
        if r['rows']:require(r['rows'][0]['connects']==1,'first measured request did not create a new connection')
        for path,rows in sorted(groups.items()):
            n=sum(x['connects'] for x in rows);reuse=sum(x['reused'] for x in rows)
            metrics=stats([x['elapsed_ms'] for x in rows]);keys=[k for k in host['phases'] if k.endswith(f'rpc:{c}:{path}')]
            require(len(keys)==1,'missing/ambiguous host RPC scope')
            h=host['phases'][keys[0]]['inclusive'];require(h['count']==len(rows),'host RPC count mismatch')
            # Aggregate boundaries are nested; allow small differences due to separate clocks.
            require(metrics['total_ms']<=h['total_ms']+max(1.0,.01*h['total_ms']),'relay HTTP time exceeds Host RPC time')
            endpoints.append(dict(camera=c,endpoint=path,requests=len(rows),tcp_connects=n,reused_requests=reuse,relay_http=metrics,host_rpc=h,host_minus_relay_ms=h['total_ms']-metrics['total_ms']))
            if path!='/identities':totals.update(requests=len(rows),tcp_connects=n,reused_requests=reuse,relay_http_ms=metrics['total_ms'],host_rpc_ms=h['total_ms'])
    return dict(**totals,endpoints=endpoints)


def expected_requests(edge,host):
    expected={}
    for x in edge['endpoints']:
        if x['endpoint']!='/handoff/multi':expected[x['camera'],x['endpoint']]=x['server']['count']
    for c in CAMERAS:
        k=[k for k in host['phases'] if k.endswith(f'rpc:{c}:/identities')]
        require(len(k)<=1,'ambiguous final identities request')
        if k:expected[c,'/identities']=host['phases'][k[0]]['inclusive']['count']
    return expected


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--matrix',type=Path,required=True);p.add_argument('--fixed',type=Path,required=True);p.add_argument('--gt-root',type=Path,default=ROOT/'datasets/CityFlowV2/validation/S02');p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    try:
        m=read_json(a.matrix/'matrix.json');require(m['schema']==1 and m['completed'] is True and m['profile']=='t2' and m['resource_cache'] is True,'matrix incomplete/wrong profile')
        entries=m['runs'];require(len(entries)==2 and entries[0]['enabled'] is False and entries[1]['enabled'] is True and entries[0]['run']!=entries[1]['run'],'expected distinct OFF and ON runs')
        fixed=load(a.fixed);results=[];collected=[]
        for e in entries:
            require(re.fullmatch(r'\d{8}_\d{6}',e['run']) is not None,'invalid run ID');r=ROOT/'results/adaptive_tracking'/e['run']
            cur=collect(r,'t2',m['tracking_args'],fixed,a.gt_root);collected.append(cur)
            h=analyze(r);edge=read_edge(r,h);audit=summarize_handoffs(read_log(r/'adaptive_tracking.jsonl'),expected_enabled=True)
            require(audit['handoffs']==cur['counts']['attempts'],'resource cache audit mismatch')
            relay=relay_metrics(read_json(r/'rpc_http.json'),h['host_profile'],expected_requests(edge,h['host_profile']),e['enabled'])
            results.append(dict(run=r.name,enabled=e['enabled'],adapter_wall_s=cur['wall_s'],adapter_fps=cur['fps'],counts=cur['counts'],fixed_gt=cur['gt'],configs=cur['configs'],resource_cache=audit,relay=relay,edge_endpoints=edge['endpoints'],per_camera=cur['metrics']))
        b,c=results;gates=compare(*collected)
        gates['same_effective_properties']=all(b['configs'][cam]['effective']==c['configs'][cam]['effective'] for cam in CAMERAS)
        gates['same_accepted_float32']=all(x['metadata']['mode_float32']==x['metadata']['handoff_attempts']==x['metadata']['outcome_accepted'] for x in collected)
        gates['no_configured_bandwidth']=all(x['metadata']['adaptive_bandwidth_mbps'] is None for x in collected)
        gates['same_measured_rpc_requests']=b['relay']['requests']==c['relay']['requests']
        gates['same_resource_receiver_requests']=b['resource_cache']['receiver_fetch_calls']==c['resource_cache']['receiver_fetch_calls']==b['counts']['attempts']
        # Short-lived source cache hit count can legitimately vary with timing.
        delta=b['relay']['tcp_connects']-c['relay']['tcp_connects'];gates['connect_reduction_equals_reuses']=delta==c['relay']['reused_requests']
        summary=dict(schema=1,scope='paired instrumented normal-network runs; relay-to-loopback HTTP only; final identities excluded from aggregate RPC totals',fixed_sha256=sha(a.fixed),off=b,on=c,gates=gates,development_parity_pass=all(gates.values()),actual_tcp_connect_reduction=delta,actual_tcp_connect_reduction_fraction=delta/b['relay']['tcp_connects'],observed_wall_reduction_fraction=1-c['adapter_wall_s']/b['adapter_wall_s'],observed_relay_http_reduction_ms=b['relay']['relay_http_ms']-c['relay']['relay_http_ms'],notes=['Successful TCP connects counted in HTTPConnection.connect for both transports. No retry on ambiguous delivery.','HTTP timing includes Edge processing; Host minus relay is not pure network time.','Final identities requests are validated separately, not included in aggregate RPC totals.','Resource cache hit counts may differ due to TTL and timing; keep cache enabled in both, report actual counts.','One instrumented pair is observational; no measured improvement claim from zero hits or a failed parity gate.'])
        a.output.mkdir(parents=True,exist_ok=False)
        (a.output/'rpc_keepalive_summary.json').write_text(json.dumps(summary,indent=2,allow_nan=False)+'\n',encoding='utf-8')
        fields=['enabled','run','adapter_wall_s','adapter_fps','requests','tcp_connects','reused_requests','relay_http_ms','host_rpc_ms','resource_cache_hits']
        with (a.output/'rpc_keepalive_overview.csv').open('x',encoding='utf-8',newline='') as f:
            w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
            for x in results:w.writerow({k:x[k] for k in fields[:4]}|{k:x['relay'][k] for k in fields[4:-1]}|dict(resource_cache_hits=x['resource_cache']['hits']))
        print('Saved:',a.output);print('Development parity:',summary['development_parity_pass']);print('Actual TCP connect reduction:',delta)
        if not summary['development_parity_pass']:p.exit(2,'Parity failed; inspect output\n')
    except (OSError,ValueError,KeyError,TypeError) as exc:p.exit(1,f'Analysis failed: {exc}\n')

if __name__=='__main__':main()
