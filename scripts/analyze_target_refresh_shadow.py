"""Offline shadow analysis of a completed T2 development run; no Docker/GPU needed."""
import argparse
import csv
import json
import math
from pathlib import Path
import sys
import numpy as np
ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from src.target_refresh_shadow import TARGETS, Policy, replay, summarize, require
from analyze_performance import analyze, read_log, read_json
from analyze_edge_timing import event_keys, read_edge
from compare_openvino_tuning import timing_metrics
from src.openvino_tuning import configuration, validate_effective
from src.fixed_gt_opportunities import evaluate_fixed, load, sha, clock


def load_tracks(run):
    tracks={}
    with (run/'tracking_results.csv').open(encoding='utf-8-sig',newline='') as f:
        for r in csv.DictReader(f):
            c=r['camera']
            if c not in TARGETS: continue
            lid=int(r['local_id']); frame=int(r['frame_id']); box=tuple(float(r[k]) for k in ('x1','y1','x2','y2')); conf=float(r['confidence'])
            require(frame>0 and all(math.isfinite(v) for v in box) and box[2]>box[0] and box[3]>box[1] and 0<=conf<=1,'invalid track observation')
            track=tracks.setdefault((c,lid),{}); require(frame not in track,'duplicate track observation')
            track[frame]=dict(bbox=box,confidence=conf,class_id=int(r['class_id']))
    return tracks


def load_features(run,tracks,ctx):
    result={}
    with np.load(run/'feature_events.npz',allow_pickle=False) as z:
        cols=[z[k] for k in ('cameras','local_ids','frame_ids','global_times','bboxes','embeddings')]; n=len(cols[0])
        require(all(a.shape==(n,) for a in cols[:4]) and cols[4].shape==(n,4) and cols[5].shape==(n,512),'feature_events shape mismatch')
        for c,lid,f,t,box,emb in zip(*cols):
            c=str(c); lid=int(lid); f=int(f); key=(c,f,lid)
            require(c in TARGETS and key not in result,'unexpected or duplicate feature key')
            track=tracks.get((c,lid),{}); require(f in track,'feature has no tracking observation')
            require(abs(float(t)-clock(ctx,c,f))<.000001 and np.allclose(box,track[f]['bbox'],rtol=0,atol=.001),'feature time/box mismatch')
            require(np.isfinite(emb).all(),'nonfinite feature'); norm=float(np.linalg.norm(emb)); require(.999<norm<1.001,'feature not unit normalized')
            result[key]=np.asarray(emb,dtype=np.float64)/float(np.linalg.norm(np.asarray(emb,dtype=np.float64)))
    return result


def collect(run,fixed,gt_root):
    a=analyze(run); s=a['metadata']; counts=a['counts']
    require(s['source_reuse_enabled'] is True and s['camera_selection']['mode']=='active' and s['camera_selection']['model_compatible'] is True and s['benchmark'] is True and s['web_preview'] is False,'expected active + reuse benchmark without preview')
    require(a['modes']=={'float32':counts['attempts']} and a['outcomes']=={'accepted':counts['attempts']},'expected accepted Float32 run')
    r=read_json(run/'openvino_tuning.json'); require(r['schema']==1 and r['run']==run.name and r['profile']=='t2' and r['extra_warmups_per_camera']==5,'expected completed T2 tuning run')
    require(a['host_profile'] and a['host_profile']['tracking_args']==r['tracking_args'],'profile args mismatch')
    require(set(r['cameras'])=={'c007','c006','c009'},'missing config')
    for v in r['cameras'].values():
        require(v['profile']=='t2' and v['requested']==configuration('t2'),'wrong compiled profile');validate_effective('t2',v['effective'])
    require(len({v['model_sha256'] for v in r['cameras'].values()})==1,'different models')
    routes,normalized_matches=event_keys(run)
    edge=read_edge(run,a); metrics=timing_metrics(edge)
    matches={}
    for row in read_log(run/'adaptive_tracking.jsonl'):
        if row['kind']!='match':continue
        k=(row['camera'],int(row['frame_id']),int(row['local_id'])); require(k not in matches,'duplicate match')
        require(abs(float(row['global_time'])-clock(s['camera_context'],k[0],k[1]))<.000001,'match clock mismatch')
        require(row['result'].get('camera')==k[0] and row['result'].get('local_id')==k[2],'match identity mismatch')
        matches[k]=row['result']
    require(set(matches)==set(normalized_matches),'normalized match keys mismatch')
    tracks=load_tracks(run);features=load_features(run,tracks,s['camera_context'])
    require(len(features)==len(matches)==counts['target_local_reid_calls']==counts['match_attempts'],'target call count mismatch')
    for c in TARGETS:
        require(sum(k[0]==c for k in matches)==metrics[c]['inference']['count'],'per-camera inference count mismatch')
    rows=replay(tracks,features,matches,s['reid_interval'],s['adaptive_threshold']);summary=summarize(rows)
    n=summary['overall'];require(n['first_assignments']==s['unique_target_assignments'] and n['existing_identity_returns']+n['first_assignments']==counts['matched'] and n['unmatched']==counts['unmatched'],'registry reconciliation failed')
    # GT is evaluated only AFTER decisions, never supplied to policy.
    gt,_=evaluate_fixed(run,gt_root,load(fixed))
    estimate=0.
    for c in TARGETS:
        v=summary['per_camera'][c]; v['baseline_model_inference_ms']=metrics[c]['inference']['total_ms'];v['baseline_mean_model_inference_ms']=metrics[c]['inference']['mean_ms'];v['rough_candidate_model_ms_at_camera_mean']=v['would_reuse']*v['baseline_mean_model_inference_ms'];estimate+=v['rough_candidate_model_ms_at_camera_mean']
    paths=['adaptive_summary.json','adaptive_tracking.jsonl','performance.csv','tracking_results.csv','feature_events.npz','global_id_mapping.csv','host_profile.json','openvino_tuning.json','edge_timing/manifest.json',*[f'edge_timing/{c}.jsonl' for c in ('c007','c006','c009')]]
    summary.update(schema=1,run=run.name,mode='offline_shadow_only',profile='t2',baseline_counts=counts,baseline_adapter_wall_s=a['totals']['adapter_wall_s'],baseline_fixed_gt=gt['overall'],fixed_sha256=sha(fixed),input_sha256={name:sha(run/name) for name in paths},hypothetical_total_reid_calls=counts['total_reid_calls']-n['would_reuse'],rough_candidate_model_ms_at_camera_mean=estimate,
        notes=['No actual extraction or match is skipped. No active parity or latency improvement claim.','Existing identity responses reuse the registry assignment and original score, not independent similarity evidence.','Recommendations use prior replies and current/past boxes only; current reply and pooled feature are audit only.','Only shadow refresh age is simulated. Baseline pooled embeddings may include earlier hypothetical skips; cosine is a diagnostic, not active-cache replay.','No image appearance comparison or GT in recommendation. Geometry does not establish vehicle identity.','Hypothetical workload assumes same scheduled match queries with cached valid embedding; first/unmatched requests remain unchanged.','Model time estimate uses per-camera mean, not matched per-event durations or predicted wall time. CPU throttling is not measured here.'])
    return summary,rows


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--run-dir',type=Path,required=True);p.add_argument('--fixed',type=Path,required=True);p.add_argument('--gt-root',type=Path,default=ROOT/'datasets/CityFlowV2/validation/S02');p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    try:
        summary,rows=collect(a.run_dir.resolve(),a.fixed,a.gt_root)
        a.output.mkdir(parents=True,exist_ok=False)
        (a.output/'target_refresh_shadow_summary.json').write_text(json.dumps(summary,indent=2,allow_nan=False)+'\n',encoding='utf-8')
        with (a.output/'target_refresh_shadow_decisions.csv').open('x',encoding='utf-8',newline='') as f:
            w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
        print('Saved:',a.output);print(json.dumps(summary['overall'],indent=2));print('Shadow only; no active optimization performed.')
    except (ValueError,OSError,KeyError,TypeError,RuntimeError) as e:p.exit(1,f'Shadow analysis failed: {e}\n')

if __name__=='__main__':main()
