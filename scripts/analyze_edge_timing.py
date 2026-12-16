"""Validate per-request Edge timing and compare a host-profiled baseline with Edge profiling."""
import argparse
from collections import Counter,defaultdict
import csv
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from analyze_performance import analyze, stats, require, read_json, read_log, number
from src.fixed_gt_opportunities import evaluate_fixed, load, sha
from src.resource_snapshot_cache import summarize_handoffs
CAMERAS=('c007','c006','c009')


def event_keys(run):
    routes={};matches={};accepted={};start=None
    for row in read_log(run/'adaptive_tracking.jsonl'):
        kind=row['kind']
        if kind=='run_start':start=row
        elif kind=='handoff':
            r=row['result'];key=(row['frame_id'],row['local_id'],row['target']);require(key not in routes,'duplicate route')
            routes[key]=(r['decision']['mode'],r['outcome'],r['source_reid_calls'],r.get('source_embedding_reuse_hits',0),row['global_time'])
            if r['outcome']=='accepted':
                eid=r['transmission']['event_id'];require(eid not in accepted,'duplicate event');accepted[eid]=key
                require(r['global_id']==f"{start['run_id']}-c007-{row['local_id']}",'unexpected source ID')
        elif kind=='match':
            r=row['result'];key=(row['camera'],row['frame_id'],row['local_id']);require(key not in matches,'duplicate match')
            if r.get('matched'):
                k=accepted.get(r.get('event_id'));require(k is not None and k[2]==row['camera'],'unresolved match')
                require(r.get('global_id')==f"{start['run_id']}-c007-{k[1]}",'unexpected matched identity');matches[key]=k
            else:matches[key]=None
    require(start is not None,'no run start');return routes,matches


def read_edge(run,p):
    d=run/'edge_timing';m=read_json(d/'manifest.json');require(m['schema']==1 and m['completed'] is True and m['run']==run.name,'manifest mismatch')
    log=run/'adaptive_tracking.jsonl'
    cache=summarize_handoffs(read_log(log),allow_legacy=True) if log.is_file() else None
    fetch_hist=Counter()
    rows=defaultdict(list); samples=defaultdict(list); ex=defaultdict(list); errs=Counter();ids=set();count_by=Counter();leaf_by=Counter(); totals={}
    for c in CAMERAS:
        for r in read_log(d/(c+'.jsonl')):
            require(r['schema']==1 and r['session']==m['session'] and r['camera']==c,'foreign timing row')
            rid=r['request_id'];require(rid not in ids,'duplicate request');ids.add(rid)
            ep=r['endpoint'];require(ep in ('/handoff/adaptive','/reid/local','/handoff/multi','/match'),'unexpected endpoint')
            require(r['status']==200 and not r['error'] and r['open_scopes']==0,'failed or incomplete Edge request')
            wall=number(r['total_ms']);require(number(r['response_start_ms'])<=wall,'invalid response boundary')
            count_by[c,ep]+=1;rows[c,ep].append(wall)
            roots=0
            if c=="c007" and ep=="/handoff/adaptive":
                fetch_hist[sum(s["path"].split(" > ")[-1]=="resource_fetch" for s in r["spans"])]+=1
            for s in r['spans']:
                path=s['path'];v=number(s['inclusive_ms']);x=number(s['exclusive_ms']);require(x<=v and v<=wall+0.01,'invalid span duration')
                require(not s['error'],'span error');k=(c,ep,path);samples[k].append(v);ex[k].append(x);leaf_by[c,ep,path.split(' > ')[-1]]+=1
                if ' > ' not in path:roots+=v
            require(roots<=wall+0.01,'overlapping root spans')
            k=(c,ep,'ASGI_unattributed');samples[k].append(max(0,wall-roots));ex[k].append(max(0,wall-roots))
    s=p['metadata'];require(s['source_reuse_enabled'] is True,'requires reuse ON');require(s['mode_float32']==s['handoff_attempts'] and s['outcome_accepted']==s['handoff_attempts'],'this acceptance run requires all accepted Float32; inspect mode changes')
    hits=cache['hits'] if cache is not None else 0
    if cache is not None:require(cache['handoffs']==s['handoff_attempts'],'resource cache handoff count mismatch')
    require(fetch_hist==Counter({n:v for n,v in ((1,hits),(2,s['handoff_attempts']-hits)) if v}),'per-request resource fetch histogram mismatch')
    for c in CAMERAS:
        target=p['matches'].get(c,{}).get('attempts',0);tx=p['route_counts'].get(c,{}).get('transmissions',0)
        expected={'/reid/local':target,'/match':target,'/handoff/multi':tx,'/handoff/adaptive':s['handoff_attempts'] if c=='c007' else 0}
        for ep,n in expected.items():require(count_by[c,ep]==n,f'{c} {ep}: expected {n} got {count_by[c,ep]}; warmup/extra traffic/missing logs')
        for ep,n in [('/reid/local',target),('/handoff/adaptive',s['source_reid_calls'] if c=='c007' else 0),('/handoff/multi',0)]:
            for label in ('worker_extract','worker_queue_wait','model_extract','preprocess','model_inference','postprocess'):
                require(leaf_by[c,ep,label]==n,f'{c} {ep} {label} count mismatch')
            require(leaf_by[c,ep,'model_load']==0,'cold model inside timed requests')
        if c=='c007':
            for label,n in [('runtime_handoff',s['handoff_attempts']),('resource_fetch',2*s['handoff_attempts']-hits),('policy_decision',s['handoff_attempts']),('reuse_prepare',s['handoff_attempts']),('reuse_provider',s['handoff_attempts']),('dispatch',s['handoff_attempts'])]:
                require(leaf_by[c,'/handoff/adaptive',label]==n,f'{label} count mismatch')
    require(sum(count_by[c,'/reid/local'] for c in CAMERAS)==s['target_local_reid_calls'],'target local count differs from tracking summary')
    # Match Host RPC paths to server scopes by camera/endpoint and count, not cross-host timestamps.
    phases=p['host_profile']['phases'];table=[]; endpoints=[]
    for (c,ep),v in sorted(rows.items()):
        server=stats(v);keys=[k for k in phases if k.endswith(f'rpc:{c}:{ep}')]
        host=None;residual=None
        if ep!='/handoff/multi':
            require(len(keys)==1,f'host phase missing/ambiguous {c} {ep}')
            host=phases[keys[0]]['inclusive'];require(host['count']==server['count'],'host/server count mismatch')
            residual=host['total_ms']-server['total_ms']
        endpoints.append(dict(camera=c,endpoint=ep,server=server,host=host,host_minus_server_total_ms=residual))
    for (c,ep,path),v in sorted(samples.items()):table.append(dict(camera=c,endpoint=ep,path=path,inclusive=stats(v),exclusive=stats(ex[c,ep,path])))
    return dict(session=m['session'],request_counts={f'{c} {ep}':n for (c,ep),n in sorted(count_by.items()) if n},endpoints=endpoints,phases=table)


def compare(base,run,fixed,gt_root):
    b=analyze(base);a=analyze(run);require(b['host_profile'] is not None and a['host_profile'] is not None,'both runs require host profiling')
    require(not (base/'edge_timing').exists(),'baseline must not have edge timing')
    s=b['metadata'];t=a['metadata'];require(s['source_reuse_enabled'] is True and t['source_reuse_enabled'] is True,'reuse ON in both runs')
    skip={'adapter_wall_s'};metadata_equal={k:v for k,v in s.items() if k not in skip}=={k:v for k,v in t.items() if k not in skip}
    require(b['host_profile']['tracking_args']==a['host_profile']['tracking_args'],'different CLI args')
    edge=read_edge(run,a);br,bm=event_keys(base);ar,am=event_keys(run)
    bg,bd=evaluate_fixed(base,gt_root,load(fixed));ag,ad=evaluate_fixed(run,gt_root,load(fixed))
    def recovery(key):return {(x['camera'],x['gt_id']) for x in bd if x[key]}=={(x['camera'],x['gt_id']) for x in ad if x[key]}
    gates=dict(summary_equal_except_wall=metadata_equal,counts_equal=b['counts']==a['counts'],frame_counts_equal=all(b['frames'][c]['frames']==a['frames'][c]['frames'] for c in CAMERAS),tracking_csv_equal=(base/'tracking_results.csv').read_text(encoding='utf-8-sig')==(run/'tracking_results.csv').read_text(encoding='utf-8-sig'),routes_equal=br==ar,matches_equal=bm==am,fixed_first_equal=recovery('correct_first'),fixed_any_equal=recovery('correct_any'))
    return dict(baseline=base.name,profiled=run.name,baseline_adapter_wall_s=s['adapter_wall_s'],profiled_adapter_wall_s=t['adapter_wall_s'],baseline_counts=b['counts'],profiled_counts=a['counts'],fixed_sha256=sha(fixed),baseline_fixed_gt=bg['overall'],profiled_fixed_gt=ag['overall'],gates=gates,development_parity_pass=all(gates.values()),edge=edge,notes=['Nested timing: do not add parent and child scopes. Receiver /handoff/multi is nested in source dispatch across processes.','ASGI total is request arrival at application to return from app, not full network RTT; residual includes relay/transport/scheduling/measurement and is not pure network time.','ASGI unattributed is not isolated JSON parsing or serialization. Queue wait is existing TrackedReID measured wait, not HTTP pool wait.','Only accepted Float32 development runs validated here; warm-up must not occur in the profiled run.','Timing comparison is observational, not causal.'])


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--baseline',type=Path,required=True);p.add_argument('--profiled',type=Path,required=True);p.add_argument('--fixed',type=Path,required=True);p.add_argument('--gt-root',type=Path,default=ROOT/'datasets/CityFlowV2/validation/S02');p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    try:
        r=compare(a.baseline,a.profiled,a.fixed,a.gt_root);a.output.mkdir(parents=True,exist_ok=False)
        (a.output/'edge_timing_summary.json').write_text(json.dumps(r,indent=2,allow_nan=False)+'\n',encoding='utf-8')
        fields=['camera','endpoint','path','scope','count','total_ms','mean_ms','p50_ms','p95_ms','max_ms']
        with (a.output/'edge_phases.csv').open('x',encoding='utf-8',newline='') as f:
            w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
            for x in r['edge']['phases']:
                for scope in ('inclusive','exclusive'):w.writerow({k:x[k] for k in ('camera','endpoint','path')}|{'scope':scope}|x[scope])
        print('Saved:',a.output);print('Development parity:',r['development_parity_pass'])
        if not r['development_parity_pass']:p.exit(2,'Parity failed; inspect output\n')
    except (OSError,ValueError,KeyError,TypeError) as e:p.exit(1,f'Analysis failed: {e}\n')

if __name__=='__main__':main()
