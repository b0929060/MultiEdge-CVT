"""Sequential, dedicated CPU profile screening. Build updated images once before use."""
import argparse
import base64
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.openvino_tuning import PROFILES, ENV, REPORT, configuration, validate_effective
from src.tracking_integration import CAMERAS, COMPOSE, Relay, ensure_ready, warmup_body
import numpy as np


def cmd(args, env=None, capture=False):
    return subprocess.run(args,cwd=ROOT,env=env,check=True,text=True,encoding='utf-8',stdout=subprocess.PIPE if capture else None).stdout


def snapshots(profile, env):
    result={}
    for c in CAMERAS:
        service='edge-'+c
        cid=cmd(COMPOSE+['ps','-q',service],env,True).strip()
        if not cid or '\n' in cid:raise RuntimeError(f'{c}: missing or multiple containers')
        inspect=json.loads(cmd(['docker','inspect',cid],env,True))[0]
        if not inspect['State']['Running']:raise RuntimeError(f'{c}: container not running')
        data=json.loads(cmd(COMPOSE+['exec','-T',service,'cat',REPORT],env,True))
        if data.get('schema')!=1 or data.get('profile')!=profile or data.get('requested')!=configuration(profile):raise RuntimeError(f'{c}: stale or wrong profile report')
        validate_effective(profile,data['effective'])
        data.update(container_id=inspect['Id'],image_id=inspect['Image'])
        result[c]=data
        print(c,profile,{k:data['effective'].get(k) for k in ('INFERENCE_NUM_THREADS','NUM_STREAMS','PERFORMANCE_HINT','INFERENCE_PRECISION_HINT')},flush=True)
    return result


def warm():
    relays={}
    try:
        for c in CAMERAS:relays[c]=Relay(c)
        ensure_ready(relays)
        body=warmup_body()
        for c in CAMERAS:
            for _ in range(5):
                r=relays[c].call('/reid/local',body)
                a=np.frombuffer(base64.b64decode(r['embedding_b64'],validate=True),dtype='<f4')
                if r.get('camera')!=c or a.shape!=(512,) or not np.isfinite(a).all() or np.linalg.norm(a)<1e-8:raise RuntimeError(f'{c}: invalid warmup embedding')
        ensure_ready(relays)
    finally:
        for r in relays.values():r.close()


def write(path, data):
    path.write_text(json.dumps(data,indent=2,allow_nan=False)+'\n',encoding='utf-8')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--profiles',nargs='+',choices=PROFILES,default=list(PROFILES));p.add_argument('--output',type=Path,required=True)
    p.add_argument('tracking_args',nargs=argparse.REMAINDER);a=p.parse_args();args=a.tracking_args
    if args and args[0]=='--':args=args[1:]
    if not all(k in args for k in ('--adaptive','--benchmark','--camera-selection','--camera-model')) or '--web-preview' in args:p.error('requires adaptive benchmark, camera model, no preview')
    if args[args.index('--camera-selection')+1]!='active':p.error('requires active camera selection')
    if a.profiles[0]!='auto':p.error('first profile must be auto')
    out=a.output.resolve();out.mkdir(parents=True,exist_ok=False)
    matrix=dict(schema=1,profiles=a.profiles,tracking_args=args,completed=False,runs=[])
    write(out/'matrix.json',matrix)
    runs=ROOT/'results/adaptive_tracking'
    # Relay uses the current environment internally. Restore host variables on exit;
    # actual containers remain in the last attempted profile for inspection.
    old={k:os.environ.get(k) for k in (ENV,'MULTIEDGE_SOURCE_REUSE')}
    try:
        os.environ['MULTIEDGE_SOURCE_REUSE']='1'
        for profile in a.profiles:
            os.environ[ENV]=profile
            print(f'\n=== {profile}: recreate, clear netem, warm ===',flush=True)
            cmd(COMPOSE+['up','-d','--no-build','--force-recreate','--wait'])
            cmd([sys.executable,'scripts/network_emulation.py','clear'])
            cmd([sys.executable,'scripts/network_emulation.py','show'])
            warm();before=snapshots(profile,None)
            existing=set(runs.iterdir()) if runs.exists() else set()
            cmd([sys.executable,'scripts/run_edge_profiled_tracking.py','--',*args])
            candidates=[r for r in set(runs.iterdir())-existing if r.is_dir() and all((r/n).is_file() for n in ('adaptive_summary.json','host_profile.json','edge_timing/manifest.json'))]
            if len(candidates)!=1:raise RuntimeError('expected exactly one new completed run')
            run=candidates[0];after=snapshots(profile,None)
            if before!=after:raise RuntimeError('compiled configuration or container changed during run')
            report=dict(schema=1,run=run.name,profile=profile,tracking_args=args,extra_warmups_per_camera=5,cameras=after)
            write(run/'openvino_tuning.json',report)
            matrix['runs'].append(dict(profile=profile,run=run.name));write(out/'matrix.json',matrix)
            print('Saved:',run,flush=True)
        matrix['completed']=True;write(out/'matrix.json',matrix)
        print('Matrix saved:',out,flush=True)
    finally:
        for k,v in old.items():
            if v is None:os.environ.pop(k,None)
            else:os.environ[k]=v
        print('Host environment restored; containers remain at last attempted profile. Recreate auto after inspection.',flush=True)

if __name__=='__main__':main()
