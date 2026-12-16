"""Loopback-only experiment controls; no shell or arbitrary commands."""
from __future__ import annotations
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import threading
import time
import uuid

from dashboard_predictive import options as predictive_options

EDGES = ('c007', 'c006', 'c009')


def number(value, name, low, high, integer=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high or not math.isfinite(value):
        raise ValueError(f'{name}: expected {low}..{high}')
    if integer and int(value) != value:
        raise ValueError(f'{name}: expected integer')
    return int(value) if integer else float(value)


def source_bandwidth(text):
    lines = [s.strip() for s in text.splitlines() if s.startswith('qdisc ') and ' root ' in s]
    if len(lines) != 1:
        raise RuntimeError('Cannot verify c007 root qdisc')
    line = lines[0]
    if line.startswith('qdisc noqueue '):
        return None
    if not line.startswith('qdisc netem 10: '):
        raise RuntimeError('Unknown c007 qdisc; inspect it before starting')
    rate = re.search(r'\brate\s+(\d+(?:\.\d+)?)\s*([kmg]?bit)\b', line, re.I)
    if not rate:
        raise RuntimeError('Cannot read c007 netem rate')
    result = float(rate[1]) * {'bit':1e-6,'kbit':1e-3,'mbit':1,'gbit':1000}[rate[2].lower()]
    return number(result,'c007 rate',0.000001,10000)


class Controller:
    def __init__(self, root, run=subprocess.run, spawn=subprocess.Popen):
        self.root = Path(root)
        self.run, self.spawn = run, spawn
        self.lock = threading.RLock()
        self.proc = None
        self.job = None
        self.log = None

    def netem(self, *args):
        try:
            result = self.run([sys.executable, '-u', 'scripts/network_emulation.py', *args], cwd=self.root,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding='utf-8', errors='replace', timeout=35)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError('Network command timed out; inspect actual qdisc before retrying') from exc
        if result.returncode:
            raise RuntimeError((result.stdout or 'Network command failed')[-4000:])
        return result.stdout

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def idle(self):
        if self.running(): raise RuntimeError('Dashboard experiment is running; wait or request stop first')

    def network(self, data):
        action = data.get('action')
        edge = data.get('edge')
        with self.lock:
            if action == 'show':
                return {'output': self.netem('show', '--edge', 'all')}
            self.idle()
            if edge not in EDGES: raise ValueError('Invalid edge')
            if action == 'set':
                delay = number(data.get('delay_ms'), 'delay_ms', 0, 2000)
                rate = number(data.get('rate_mbps'), 'rate_mbps', 0.001, 10000)
                loss = number(data.get('loss_pct'), 'loss_pct', 0, 100)
                output = self.netem('set', '--edge', edge, '--delay-ms', str(delay), '--rate-mbps', str(rate), '--loss-pct', str(loss))
            elif action == 'clear': output = self.netem('clear', '--edge', edge)
            else: raise ValueError('Invalid network action')
            return {'output':output}

    def start(self, data):
        start=number(data.get('start'), 'start',145,195,True)
        end=number(data.get('end'), 'end',145,195,True)
        if end <= start: raise ValueError('End must be greater than start')
        interval=number(data.get('interval'), 'interval',1,120,True)
        target=data.get('target')
        if target not in ('both','c006','c009'): raise ValueError('Invalid target')
        benchmark=data.get('benchmark')
        if not isinstance(benchmark,bool): raise ValueError('Invalid benchmark setting')
        offset7=number(data.get('offset7',0), 'offset7',-60,60)
        preview=data.get('web_preview',False)
        if not isinstance(preview,bool): raise ValueError('Invalid preview setting')
        mode, model_id, schedule, policy, selection_argv = predictive_options(self.root, data)
        with self.lock:
            self.idle()
            bw=source_bandwidth(self.netem('show','--edge','c007'))
            argv=[sys.executable,'-u','scripts/track_multicam_online.py','--adaptive','--start',str(start),'--end',str(end),'--offset7',str(offset7),'--reid-interval',str(interval),'--adaptive-target',target]
            argv.extend(selection_argv)
            if benchmark: argv.append('--benchmark')
            if preview: argv.append('--web-preview')
            if bw is not None: argv.extend(['--adaptive-bandwidth-mbps',str(bw)])
            folder=self.root/'results'/'dashboard_control'; folder.mkdir(parents=True,exist_ok=True)
            job_id=time.strftime('%Y%m%d_%H%M%S')+'_'+uuid.uuid4().hex[:8]
            path=folder/(job_id+'.log')
            flags={'creationflags':subprocess.CREATE_NEW_PROCESS_GROUP} if os.name=='nt' else {'start_new_session':True}
            env=dict(os.environ,PYTHONIOENCODING='utf-8',PYTHONUNBUFFERED='1')
            env.pop('MULTIEDGE_DASHBOARD_PREVIEW_JOB', None)
            if preview: env['MULTIEDGE_DASHBOARD_PREVIEW_JOB'] = job_id
            with path.open('wb') as out:
                proc=self.spawn(argv,cwd=self.root,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,env=env,**flags)
            self.proc=proc; self.log=path
            self.job={'id':job_id,'start':start,'end':end,'interval':interval,'target':target,'benchmark':benchmark,'web_preview':preview,'offset7':offset7,'camera_selection':mode,'camera_model':model_id,'handoff_schedule':schedule,'predictive_policy':policy,'configured_bandwidth_mbps':bw,'stop_requested':False,'started_at':time.time()}
            return self.status()

    def stop(self):
        with self.lock:
            if not self.running(): raise RuntimeError('No running Dashboard experiment')
            if not self.job['stop_requested']:
                if os.name=='nt': self.proc.send_signal(signal.CTRL_BREAK_EVENT)
                else: os.killpg(self.proc.pid,signal.SIGINT)
                self.job['stop_requested']=True
            return self.status()

    def preview_job(self):
        # No log tail or directory scan; the child publishes its actual output ID.
        with self.lock:
            if self.job is None:
                return {'state':'idle','job_id':None,'enabled':False,'run_id':None}
            code = self.proc.poll()
            state = ('stopping' if self.job['stop_requested'] else 'running') if code is None else ('stopped' if self.job['stop_requested'] else 'exited_ok' if code == 0 else 'failed')
            job = self.job['id']
            enabled = self.job['web_preview']
            run_id = None
            if enabled and re.fullmatch(r'[0-9]{8}_[0-9]{6}_[0-9a-f]{8}', job):
                marker = self.root / 'results' / 'dashboard_control' / (job + '.preview-run')
                try:
                    if not marker.is_symlink() and marker.is_file() and marker.stat().st_size <= 32:
                        candidate = marker.read_text(encoding='ascii').strip()
                        if re.fullmatch(r'[0-9]{8}_[0-9]{6}', candidate):
                            run_id = candidate
                except (OSError, UnicodeError):
                    pass
            return dict(state=state, job_id=job, enabled=enabled, run_id=run_id)
    def status(self):
        with self.lock:
            if self.job is None: return {'state':'idle','job':None,'output':''}
            code=self.proc.poll()
            state=('stopping' if self.job['stop_requested'] else 'running') if code is None else ('stopped' if self.job['stop_requested'] else 'exited_ok' if code==0 else 'failed')
            output=''
            try:
                with self.log.open('rb') as f:
                    f.seek(max(0,self.log.stat().st_size-24000)); output=f.read(24000).decode('utf-8','replace')
            except OSError: pass
            return {'state':state,'job':dict(self.job),'exit_code':code,'output':output}
