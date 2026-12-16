"""Enable Edge timing for exactly one warm, dedicated host-profiled tracking run."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid
ROOT=Path(__file__).resolve().parents[1]
COMPOSE=['docker','compose','-f','docker-compose.yml','-f','docker-compose.netem.yml','-f','docker-compose.monitor.yml','-f','docker-compose.reid.yml']
CAMERAS=('c007','c006','c009')


def docker(camera,*args):
    return subprocess.check_output(COMPOSE+['exec','-T','edge-'+camera,'python','-m','src.edge_timing',*args],cwd=ROOT,encoding='utf-8')


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('tracking_args',nargs=argparse.REMAINDER);a=p.parse_args();args=a.tracking_args
    if args and args[0]=='--':args=args[1:]
    if '--adaptive' not in args or '--benchmark' not in args or '--web-preview' in args or os.environ.get('MULTIEDGE_SOURCE_REUSE')!='1':p.error('requires adaptive benchmark without preview and MULTIEDGE_SOURCE_REUSE=1')
    runs=ROOT/'results/adaptive_tracking';before=set(runs.iterdir()) if runs.exists() else set()
    session=uuid.uuid4().hex;started=[];stopped=[];print('Edge timing session:',session,flush=True)
    try:
        for c in CAMERAS:
            docker(c,'start',session);started.append(c)
        subprocess.run([sys.executable,str(ROOT/'scripts/run_profiled_tracking.py'),'--',*args],cwd=ROOT,check=True)
    finally:
        for c in started:
            try:docker(c,'stop',session);stopped.append(c)
            except (OSError,subprocess.CalledProcessError) as e: print(f'Could not stop {c} session {session}: {e}',file=sys.stderr)
    if len(stopped)!=len(CAMERAS):raise RuntimeError('edge timing session cleanup incomplete; see session ID above')
    candidates=[x for x in set(runs.iterdir())-before if x.is_dir() and (x/'host_profile.json').is_file() and (x/'adaptive_summary.json').is_file()]
    if len(candidates)!=1:raise RuntimeError('expected exactly one new completed profiled run; no data attached')
    out=candidates[0];dest=out/'edge_timing';dest.mkdir(exist_ok=False)
    for c in CAMERAS:
        raw=docker(c,'read',session)
        (dest/(c+'.jsonl')).write_text(raw,encoding='utf-8')
    (dest/'manifest.json').write_text(json.dumps(dict(schema=1,session=session,run=out.name,completed=True,tracking_args=args),indent=2)+'\n',encoding='utf-8')
    print('[Edge timing] Saved:',dest,flush=True)

if __name__=='__main__':main()
