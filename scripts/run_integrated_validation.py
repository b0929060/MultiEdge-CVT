"""Run the four integrated development cases, then audit independently from raw logs.
No profile instrumentation, no changes to tracking policy, no automatic retries.
"""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from run_openvino_tuning import cmd, snapshots, warm, write
from src.tracking_integration import CAMERAS, COMPOSE
from src.fixed_gt_opportunities import evaluate_fixed, load, require, sha, gt_hashes
from src.predictive_handoff import CACHE_POLICY, active_policy_hash
from src.resource_snapshot_cache import summarize_handoffs
from analyze_predictive_handoff import load as load_log
from analyze_predictive_active import audit
from analyze_performance import analyze as perf_analyze
from compare_camera_selection import accounting

CASES=(('A','broadcast','fixed'),('B','active','fixed'),('C2','broadcast','predictive'),('D2','active','predictive'))
ENV={'MULTIEDGE_OV_PROFILE':'t2','MULTIEDGE_RESOURCE_CACHE':'1','MULTIEDGE_SOURCE_REUSE':'1','MULTIEDGE_RPC_KEEPALIVE':'0','MULTIEDGE_RPC_DIAGNOSTICS':'0'}


def verify_env():
    keys=[k for k in ENV if k!='MULTIEDGE_SOURCE_REUSE']
    for c in CAMERAS:
        actual=cmd(COMPOSE+['exec','-T','edge-'+c,'printenv',*keys],capture=True).splitlines()
        require(actual==[ENV[k] for k in keys], f'{c}: incorrect container environment; recreate before running')


def frame_keys(run):
    with (run/'performance.csv').open(encoding='utf-8-sig',newline='') as f:
        return sorted((r['camera'],int(r['frame_id'])) for r in csv.DictReader(f))


def examine(run, label, cm, sm, fixed, gt):
    rows,start,s=load_log(run); p=perf_analyze(run); a=audit(rows,start,s); sel=accounting(run)
    require(start['camera_selection']['mode']==cm and start['handoff_schedule']['mode']==sm,'wrong case mode '+label)
    require(start.get('source_reuse_enabled') is True and s.get('source_reuse_enabled') is True,'reuse must be ON')
    require(start.get('bandwidth_mbps') is None and start.get('benchmark') is True and start.get('web_preview') is False,'wrong experiment configuration')
    require(p['host_profile'] is None and not (run/'edge_timing').exists() and not (run/'rpc_http.json').exists(),'requires uninstrumented run')
    if sm=='predictive':
        m=start['handoff_schedule'];require(m['policy']==CACHE_POLICY and m['model_compatible'] is True and m['model_sha256']==fixed['model_sha256'] and m['policy_sha256']==active_policy_hash(m),'wrong predictive model/policy')
    cache=summarize_handoffs(rows,expected_enabled=True)
    cfg=load(run/'integration_config.json');require(cfg['run']==run.name and cfg['label']==label and cfg['env']==ENV and cfg['policy_sha256']==start['handoff_schedule'].get('policy_sha256'),'configuration report mismatch')
    require(set(cfg['cameras'])==set(CAMERAS),'missing camera config')
    for c,r in cfg['cameras'].items():
        require(r['profile']=='t2' and r['effective']['INFERENCE_NUM_THREADS']==2 and r['effective']['NUM_STREAMS']==1 and not r['property_errors'],'invalid compiled config '+c)
    for k in ('model_sha256','openvino_version'):
        require(len({r[k] for r in cfg['cameras'].values()})==1,'inconsistent edge '+k)
    for k in ('INFERENCE_PRECISION_HINT','PERFORMANCE_HINT'):
        require(len({r['effective'][k] for r in cfg['cameras'].values()})==1,'inconsistent edge '+k)
    g,detail=evaluate_fixed(run,gt,fixed)
    require(a['actual_costs']['attempts']==p['counts']['attempts']==sel['counts']['attempts'],'attempt accounting mismatch')
    require(a['actual_costs']['http_body_bytes']==p['counts']['http_body_bytes']==sel['counts']['http_body_bytes'],'byte accounting mismatch')
    require(a['actual_costs']['source_reid_calls']==p['counts']['source_reid_calls']==sel['counts']['source_reid_calls'],'source accounting mismatch')
    require(a['actual_costs']['source_embedding_reuse_hits']==s['source_embedding_reuse_hits'],'reuse accounting mismatch')
    return dict(label=label,run=run.name,counts=p['counts'],actual_costs=a['actual_costs'],schedule=a,selection=sel,
        resource_cache=cache,adapter_wall_s=p['totals']['adapter_wall_s'],adapter_fps=p['totals']['frames_per_adapter_second'],
        frames=p['totals']['processed_frames'],fixed_gt=g,config=cfg,tracking_sha256=sha(run/'tracking_results.csv'),
        frame_keys=frame_keys(run)),detail


def analyze(matrix, output, fixed_path, gt):
    fixed=load(fixed_path); m=load(matrix/'matrix.json'); require(m['completed'] is True and m['fixed_sha256']==sha(fixed_path),'incomplete matrix or fixed GT hash mismatch')
    require(len(m['runs'])==4 and [x['label'] for x in m['runs']]==[c[0] for c in CASES] and len({x['run'] for x in m['runs']})==4,'bad case mapping')
    results={};details={}
    for entry,(label,cm,sm) in zip(m['runs'],CASES):
        name=entry['run'];require(Path(name).name==name,'invalid run name')
        results[label],details[label]=examine(ROOT/'results/adaptive_tracking'/name,label,cm,sm,fixed,gt)
    a=results['A']; require(all(r['config']['cameras']==a['config']['cameras'] for r in results.values()),'container or compiled runtime changed')
    require(all(r['config']['source_fingerprint']==a['config']['source_fingerprint']==m['source_fingerprint'] for r in results.values()),'source fingerprint mismatch')
    gates=dict(same_tracking=all(r['tracking_sha256']==a['tracking_sha256'] for r in results.values()),
        same_frames=all(r['frame_keys']==a['frame_keys'] for r in results.values()),
        same_target_workload=all(r['counts']['target_local_reid_calls']==a['counts']['target_local_reid_calls'] and r['counts']['match_attempts']==a['counts']['match_attempts'] for r in results.values()),
        all_accepted_float32=all(r['schedule']['modes']=={'float32':r['counts']['attempts']} and r['schedule']['outcomes']=={'accepted':r['counts']['attempts']} for r in results.values()),
        same_predictive_policy=results['C2']['config']['policy_sha256']==results['D2']['config']['policy_sha256'])
    pairs={}
    for x,y in [('A','B'),('A','C2'),('B','D2'),('C2','D2'),('A','D2')]:
        before,after=results[x],results[y]; changes={}
        for k in ('correct_first','correct_any'):
            b={(r['camera'],r['gt_id']) for r in details[x] if r[k]}; n={(r['camera'],r['gt_id']) for r in details[y] if r[k]}
            changes[k]=dict(lost=sorted(b-n),gained=sorted(n-b),retained=sorted(b&n))
        costs={k:dict(before=v,after=after['actual_costs'][k],reduction_fraction=(v-after['actual_costs'][k])/v if v else None) for k,v in before['actual_costs'].items()}
        pairs[x+'_'+y]=dict(costs=costs,identity_changes=changes,observed_wall_reduction_fraction=1-after['adapter_wall_s']/before['adapter_wall_s'])
    # A/B/C/D are intentionally not required to have identical handoff or match events.
    quality=all(not c['lost'] for p in pairs.values() for c in p['identity_changes'].values())
    for r in results.values():r.pop('frame_keys')
    report=dict(schema=1,scope='integrated uninstrumented development cases; not independent holdout or final timing claim',fixed_sha256=sha(fixed_path),runs=results,pairs=pairs,gates=gates,
        workload_comparability_pass=all(gates.values()),verified_recovery_no_loss_all_pairs=quality,
        notes=['Each run passed raw schedule, ACK, route, source reuse, cache and fixed GT audits.', 'Identities are fixed GT lower bounds; loss/gain is observed, not MTMC IDF1.', 'Only one run per case; not a causal timing claim. HTTP body bytes are handoff payload only.'])
    output.mkdir(parents=True,exist_ok=False);write(output/'integration_summary.json',report)
    overview=[]
    for label,r in results.items():
        c=r['counts']; g=r['fixed_gt']['overall'];overview.append(dict(case=label,run=r['run'],groups=c['source_groups'],handoffs=c['attempts'],source_reid=c['source_reid_calls'],reuse_hits=r['actual_costs']['source_embedding_reuse_hits'],target_reid=c['target_local_reid_calls'],total_reid=c['total_reid_calls'],bytes=c['http_body_bytes'],resource_hits=r['resource_cache']['hits'],resource_fetches=r['resource_cache']['total_fetch_calls'],frames=r['frames'],wall_s=r['adapter_wall_s'],fps=r['adapter_fps'],fixed_opportunities=g['opportunities'],first=g['verified_correct_first'],any=g['verified_correct_any']))
    with (output/'integration_overview.csv').open('x',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(overview[0]));w.writeheader();w.writerows(overview)
    print('Workload comparability:',report['workload_comparability_pass']);print('Verified recovery no loss (all pairs):',quality);print('Saved:',output)
    return report


def fingerprint():
    # Includes all tracked source, not datasets/results or untracked installer.
    paths=cmd(['git','ls-files','src','scripts','dashboard','Dockerfile','docker-compose.yml','docker-compose.reid.yml','docker-compose.netem.yml','docker-compose.monitor.yml'],capture=True).splitlines()
    h=hashlib.sha256()
    for p in sorted(set(paths)):
        h.update(p.encode('utf-8')+b'\0'+bytes.fromhex(sha(ROOT/p)))
    return h.hexdigest()


def run(matrix, fixed_path, model, gt):
    require(cmd(['git','branch','--show-current'],capture=True).strip()=='integration/predictive-performance','wrong integration branch')
    require(not cmd(['git','diff','--name-only','--diff-filter=U'],capture=True).strip(),'unresolved merge')
    require(not cmd(['git','diff','--name-only'],capture=True).strip(),'stage resolved source before validation')
    fixed=load(fixed_path); require(sha(model)==fixed['model_sha256'] and gt_hashes(gt)==fixed['gt_sha256'],'fixed GT/model mismatch')
    stamp=fingerprint();matrix.mkdir(parents=True,exist_ok=False);m=dict(schema=1,completed=False,fixed_sha256=sha(fixed_path),model_sha256=sha(model),source_fingerprint=stamp,env=ENV,runs=[]);write(matrix/'matrix.json',m)
    old={k:os.environ.get(k) for k in ENV}
    try:
        os.environ.update(ENV);verify_env();cmd([sys.executable,'scripts/network_emulation.py','clear']);cmd([sys.executable,'scripts/network_emulation.py','show'])
        root=ROOT/'results/adaptive_tracking'; initial=None
        for label,cm,sm in CASES:
            require(fingerprint()==stamp,'source changed during matrix');verify_env();warm();before=snapshots('t2',None)
            if initial is None: initial=before
            require(before==initial,'container changed during matrix')
            existing=set(root.iterdir()) if root.exists() else set()
            args=['--adaptive','--benchmark','--start','145','--end','195','--offset7','0','--reid-interval','10','--camera-selection',cm,'--camera-model',str(model),'--handoff-schedule',sm]
            if sm=='predictive':args+=['--predictive-policy','v2']
            print('=== '+label+' ===',flush=True);cmd([sys.executable,'scripts/track_multicam_online.py',*args])
            new=[p for p in set(root.iterdir())-existing if p.is_dir()];require(len(new)==1,'expected exactly one fresh run')
            r=new[0];s=load(r/'adaptive_summary.json');after=snapshots('t2',None);require(before==after and fingerprint()==stamp,'runtime/source changed during run')
            write(r/'integration_config.json',dict(run=r.name,label=label,env=ENV,cameras=after,source_fingerprint=stamp,policy_sha256=s['handoff_schedule'].get('policy_sha256'),tracking_args=args))
            m['runs'].append(dict(label=label,run=r.name));write(matrix/'matrix.json',m)
        m['completed']=True;write(matrix/'matrix.json',m)
    finally:
        for k,v in old.items():
            if v is None:os.environ.pop(k,None)
            else:os.environ[k]=v


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--matrix',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--fixed',type=Path,required=True);p.add_argument('--model',type=Path,required=True);p.add_argument('--gt-root',type=Path,default=ROOT/'datasets/CityFlowV2/validation/S02');p.add_argument('--analyze-only',action='store_true');a=p.parse_args()
    if not a.analyze_only:run(a.matrix.resolve(),a.fixed.resolve(),a.model.resolve(),a.gt_root.resolve())
    report=analyze(a.matrix.resolve(),a.output.resolve(),a.fixed.resolve(),a.gt_root.resolve())
    if not report['workload_comparability_pass'] or not report['verified_recovery_no_loss_all_pairs']:raise SystemExit(2)
if __name__=='__main__':main()
