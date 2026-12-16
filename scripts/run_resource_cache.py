"""Run OFF/ON Resource Snapshot Cache pair with fixed T2 and existing Edge profiler."""
import argparse
import os
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from run_openvino_tuning import cmd, snapshots, warm, write
from src.tracking_integration import CAMERAS, COMPOSE
from src.openvino_tuning import ENV as OV_ENV
from src.resource_snapshot_cache import ENV, summarize_handoffs
from analyze_performance import read_log, read_json


def verify_env(enabled):
    for c in CAMERAS:
        value=cmd(COMPOSE+['exec','-T','edge-'+c,'printenv',ENV],capture=True).strip()
        if value!=str(int(enabled)):raise RuntimeError(f'{c}: cache environment mismatch')


def run(out,args):
    out=out.resolve();out.mkdir(parents=True,exist_ok=False)
    matrix=dict(schema=1,profile='t2',tracking_args=args,completed=False,runs=[])
    write(out/'matrix.json',matrix)
    keys=(ENV,OV_ENV,'MULTIEDGE_SOURCE_REUSE');old={k:os.environ.get(k) for k in keys}
    try:
        os.environ[OV_ENV]='t2';os.environ['MULTIEDGE_SOURCE_REUSE']='1'
        runs=ROOT/'results/adaptive_tracking'
        for enabled in (False,True):
            os.environ[ENV]=str(int(enabled));print(f'\n=== Resource cache {"ON" if enabled else "OFF"} ===',flush=True)
            cmd(COMPOSE+['up','-d','--no-build','--force-recreate','--wait'])
            verify_env(enabled)
            cmd([sys.executable,'scripts/network_emulation.py','clear']);cmd([sys.executable,'scripts/network_emulation.py','show'])
            warm();before=snapshots('t2',None)
            existing=set(runs.iterdir()) if runs.exists() else set()
            cmd([sys.executable,'scripts/run_edge_profiled_tracking.py','--',*args])
            new=[r for r in set(runs.iterdir())-existing if r.is_dir()]
            if len(new)!=1 or not all((new[0]/n).is_file() for n in ('adaptive_summary.json','host_profile.json','edge_timing/manifest.json','adaptive_tracking.jsonl')):raise RuntimeError('expected exactly one new completed run')
            r=new[0];after=snapshots('t2',None);verify_env(enabled)
            if before!=after:raise RuntimeError('compiled configuration or container changed during run')
            audit=summarize_handoffs(read_log(r/'adaptive_tracking.jsonl'),expected_enabled=enabled)
            s=read_json(r/'adaptive_summary.json')
            if audit['handoffs']!=s['handoff_attempts']:raise RuntimeError('cache accounting count mismatch')
            write(r/'openvino_tuning.json',dict(schema=1,run=r.name,profile='t2',tracking_args=args,extra_warmups_per_camera=5,cameras=after))
            write(r/'resource_cache_run.json',dict(schema=1,run=r.name,enabled=enabled,profile='t2',accounting=audit))
            matrix['runs'].append(dict(enabled=enabled,run=r.name));write(out/'matrix.json',matrix)
            print('Saved:',r,'resource fetches:',audit['total_fetch_calls'],'hits:',audit['hits'],flush=True)
        matrix['completed']=True;write(out/'matrix.json',matrix);print('Matrix saved:',out,flush=True)
    finally:
        for k,v in old.items():
            if v is None:os.environ.pop(k,None)
            else:os.environ[k]=v
        print('Host environment restored. Containers retain last attempted cache setting; restore OFF after inspection.',flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True);p.add_argument('tracking_args',nargs=argparse.REMAINDER);a=p.parse_args();args=a.tracking_args
    if args and args[0]=='--':args=args[1:]
    if not all(k in args for k in ('--adaptive','--benchmark','--camera-selection','--camera-model')) or '--web-preview' in args:p.error('requires adaptive benchmark, active camera selection, no preview')
    if args[args.index('--camera-selection')+1]!='active':p.error('requires active camera selection')
    # Cache deliberately bypasses configured bandwidth. This pair tests normal network only.
    if any(x=='--adaptive-bandwidth-mbps' or x.startswith('--adaptive-bandwidth-mbps=') for x in args):p.error('normal-network experiment only; omit configured bandwidth')
    run(a.output,args)

if __name__=='__main__':main()
