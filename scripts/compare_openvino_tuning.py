"""Compare actual compiled settings, Edge timings, tracking and fixed GT parity."""
import argparse
import csv
import json
from pathlib import Path
import statistics
import sys
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from src.openvino_tuning import PROFILES, configuration, validate_effective
from analyze_performance import analyze, require, read_json
from analyze_edge_timing import read_edge, event_keys, CAMERAS
from src.fixed_gt_opportunities import evaluate_fixed, load, sha


def config_gates(base, current):
    stable=('image_id','model_sha256','openvino_version','cpu_count','affinity','cgroup')
    required=('INFERENCE_PRECISION_HINT','PERFORMANCE_HINT')
    return dict(same_runtime=all(base[c][k]==current[c][k] for c in CAMERAS for k in stable),
                same_precision_and_hint=all(k in base[c]['effective'] and k in current[c]['effective'] and base[c]['effective'][k]==current[c]['effective'][k] for c in CAMERAS for k in required))


def timing_metrics(edge):
    result={}
    for c in CAMERAS:
        ep='/handoff/adaptive' if c=='c007' else '/reid/local'
        matches=[r['inclusive'] for r in edge['phases'] if r['camera']==c and r['endpoint']==ep and r['path'].split(' > ')[-1]=='model_inference']
        require(len(matches)==1,f'missing/ambiguous inference phase {c}')
        ends=[r for r in edge['endpoints'] if r['camera']==c and r['endpoint']==ep]
        require(len(ends)==1 and ends[0]['host'] is not None,f'missing RPC endpoint {c}')
        result[c]=dict(inference=matches[0],server=ends[0]['server'],host_rpc=ends[0]['host'])
    return result


def collect(run, profile, args, fixed, gt_root):
    a=analyze(run); r=read_json(run/'openvino_tuning.json')
    require(r['schema']==1 and r['run']==run.name and r['profile']==profile and r['tracking_args']==args and r['extra_warmups_per_camera']==5,'tuning report mismatch')
    require(a['host_profile'] and a['host_profile']['tracking_args']==args,'host profiling args mismatch')
    require(set(r['cameras'])==set(CAMERAS),'missing config reports')
    for c,v in r['cameras'].items():
        require(v['schema']==1 and v['profile']==profile and v['requested']==configuration(profile),'invalid config report')
        validate_effective(profile,v['effective'])
    require(len({v['model_sha256'] for v in r['cameras'].values()})==1,'different models across cameras')
    edge=read_edge(run,a); routes,matches=event_keys(run); gt,detail=evaluate_fixed(run,gt_root,fixed)
    sets={k:{(x['camera'],x['gt_id']) for x in detail if x[k]} for k in ('correct_first','correct_any')}
    metrics=timing_metrics(edge)
    return dict(run=run.name,profile=profile,configs=r['cameras'],metadata=a['metadata'],counts=a['counts'],frames={c:a['frames'][c]['frames'] for c in CAMERAS},tracking=(run/'tracking_results.csv').read_text(encoding='utf-8-sig'),routes=routes,matches=matches,gt=gt['overall'],sets=sets,wall_s=a['totals']['adapter_wall_s'],fps=a['totals']['frames_per_adapter_second'],metrics=metrics)


def compare(base, cur):
    gates=config_gates(base['configs'],cur['configs'])
    gates.update(summary_equal_except_wall={k:v for k,v in base['metadata'].items() if k!='adapter_wall_s'}=={k:v for k,v in cur['metadata'].items() if k!='adapter_wall_s'},counts_equal=base['counts']==cur['counts'],frames_equal=base['frames']==cur['frames'],tracking_equal=base['tracking']==cur['tracking'],routes_equal=base['routes']==cur['routes'],matches_equal=base['matches']==cur['matches'],fixed_first_equal=base['sets']['correct_first']==cur['sets']['correct_first'],fixed_any_equal=base['sets']['correct_any']==cur['sets']['correct_any'])
    return gates


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--matrix',type=Path,required=True);p.add_argument('--fixed',type=Path,required=True);p.add_argument('--gt-root',type=Path,default=ROOT/'datasets/CityFlowV2/validation/S02');p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    try:
        matrix=read_json(a.matrix/'matrix.json');require(matrix['schema']==1 and matrix['completed'] is True,'matrix incomplete');entries=matrix['runs'];require(entries and entries[0]['profile']=='auto' and [e['profile'] for e in entries]==matrix['profiles'] and len({e['run'] for e in entries})==len(entries),'invalid matrix entries')
        fixed=load(a.fixed);results=[];base=None
        for e in entries:
            require(e['profile'] in PROFILES and e['run'].isdigit() is False and Path(e['run']).name==e['run'] and len(e['run'])==15 and e['run'][:8].isdigit() and e['run'][8]=='_' and e['run'][9:].isdigit(),'invalid run ID/profile')
            cur=collect(ROOT/'results/adaptive_tracking'/e['run'],e['profile'],matrix['tracking_args'],fixed,a.gt_root)
            if base is None:base=cur
            gates=compare(base,cur);total=sum(x['inference']['total_ms'] for x in cur['metrics'].values());target=sum(cur['metrics'][c]['inference']['total_ms'] for c in ('c006','c009'))
            results.append(dict(run=cur['run'],profile=cur['profile'],adapter_wall_s=cur['wall_s'],adapter_fps=cur['fps'],target_inference_total_ms=target,all_inference_total_ms=total,c009_inference_p95_ms=cur['metrics']['c009']['inference']['p95_ms'],counts=cur['counts'],fixed_gt=cur['gt'],configs=cur['configs'],per_camera=cur['metrics'],gates=gates,development_parity_pass=all(gates.values())))
        groups=[]
        for profile in dict.fromkeys(matrix['profiles']):
            rs=[r for r in results if r['profile']==profile]
            groups.append(dict(profile=profile,runs=len(rs),median_wall_s=statistics.median(r['adapter_wall_s'] for r in rs),median_target_inference_ms=statistics.median(r['target_inference_total_ms'] for r in rs),median_c009_p95_ms=statistics.median(r['c009_inference_p95_ms'] for r in rs),all_parity_pass=all(r['development_parity_pass'] for r in rs)))
        valid=[g for g in groups if g['all_parity_pass']]
        fastest=min(valid,key=lambda g:g['median_wall_s'])['profile'] if valid else None
        summary=dict(schema=1,fixed_sha256=sha(a.fixed),runs=results,profiles=groups,screening_fastest_parity_profile=fastest,all_parity_pass=all(r['development_parity_pass'] for r in results),notes=['Same model and reported precision/performance hint required; thread and stream parameters intentionally differ.','P95 is per run; profile aggregate is median of per-run P95, not pooled percentile.','Instrumented development runs; screening winner is not a final performance claim.','Unknown property is not assumed equal; a failed gate disqualifies that candidate.','Compare selected profile against auto in repeated uninstrumented runs before deployment.'])
        a.output.mkdir(parents=True,exist_ok=False)
        (a.output/'openvino_tuning_summary.json').write_text(json.dumps(summary,indent=2,allow_nan=False)+'\n',encoding='utf-8')
        fields=['profile','run','adapter_wall_s','adapter_fps','target_inference_total_ms','all_inference_total_ms','c009_inference_p95_ms','development_parity_pass']
        with (a.output/'openvino_tuning_overview.csv').open('x',encoding='utf-8',newline='') as f:
            w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');w.writeheader();w.writerows(results)
        print('Saved:',a.output);print('Screening fastest parity profile:',fastest);print('All parity:',summary['all_parity_pass'])
        if not summary['all_parity_pass']:p.exit(2,'One or more parity gates failed; inspect saved results\n')
    except (OSError,ValueError,KeyError,TypeError) as e:p.exit(1,f'Analysis failed: {e}\n')

if __name__=='__main__':main()
