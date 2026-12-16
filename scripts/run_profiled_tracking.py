"""Opt-in synchronous host timing wrapper. No changes to existing tracking files."""
import argparse
from collections import defaultdict
from contextlib import contextmanager
from functools import wraps
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import time
from analyze_performance import stats, write_json, require, read_json

ROOT=Path(__file__).resolve().parents[1]

class Recorder:
    def __init__(self):
        self.stack=[]; self.samples=defaultdict(list); self.exclusive=defaultdict(list); self.errors=defaultdict(int); self.ready=False
    def measure(self,label,fn,*args,**kwargs):
        if not self.ready: return fn(*args,**kwargs)
        parent=self.stack[-1] if self.stack else None
        path=(parent[0]+' > ' if parent else '')+label
        node=[path,0]; self.stack.append(node); start=time.perf_counter_ns()
        try: return fn(*args,**kwargs)
        except BaseException:
            self.errors[path]+=1; raise
        finally:
            elapsed=time.perf_counter_ns()-start
            self.stack.pop()
            if parent is not None: parent[1]+=elapsed
            self.samples[path].append(elapsed/1e6); self.exclusive[path].append(max(0,elapsed-node[1])/1e6)
    def report(self):
        require(not self.stack,'unclosed measurement scope')
        return {k:dict(inclusive=stats(v),exclusive_of_instrumented_children=stats(self.exclusive[k]),errors=self.errors[k]) for k,v in sorted(self.samples.items())}

@contextmanager
def instrument(mod,rec,selector_cls=None):
    """Patch the imported module only for this process. Restore even on exceptions."""
    saved=[]; cls=mod.TrackingIntegration
    def patch(obj,name,replacement):
        old=getattr(obj,name); saved.append((obj,name,old));setattr(obj,name,replacement)
    def wrap(obj,name,label):
        old=getattr(obj,name)
        @wraps(old)
        def timed(*a,**kw):
            return rec.measure(label(*a,**kw) if callable(label) else label,old,*a,**kw)
        patch(obj,name,timed)
    old_init=cls.__init__
    @wraps(old_init)
    def init(*a,**kw):
        # Preflight/reset and warmup deliberately excluded.
        old_init(*a,**kw); rec.ready=True
    try:
        patch(cls,'__init__',init)
        for name in ('due','observe_source','source','record'):
            wrap(cls,name,name)
        old_finish=cls.finish
        @wraps(old_finish)
        def finish(self,*a,**kw):
            result=rec.measure('finish',old_finish,self,*a,**kw)
            if os.environ.get('MULTIEDGE_RPC_DIAGNOSTICS','0')=='1':
                # Outside adapter wall and timed finish; direct relay-local command, no HTTP.
                if hasattr(rec,'rpc_reports'):raise RuntimeError('duplicate finish diagnostics')
                rec.rpc_reports={c:self.relays[c].call('/__rpc/stats') for c in self.relays}
            return result
        patch(cls,'finish',finish)
        wrap(cls,'extract',lambda self,c,*a,**kw:f'extract:{c}')
        wrap(cls,'match',lambda self,c,*a,**kw:f'match:{c}')
        wrap(cls,'call',lambda self,c,path,*a,**kw:f'rpc:{c}:{path}')
        wrap(mod,'png_body','png_body')
        if selector_cls is not None: wrap(selector_cls,'decide','selector_decide')
        yield
    finally:
        rec.ready=False
        for obj,name,old in reversed(saved): setattr(obj,name,old)


def git(*args):
    return subprocess.check_output(['git','-C',str(ROOT),*args],text=True).strip()


def main():
    p=argparse.ArgumentParser(description=__doc__,epilog='Example: python scripts/run_profiled_tracking.py -- --adaptive --benchmark --start 145 --end 195 --camera-selection active')
    p.add_argument('tracking_args',nargs=argparse.REMAINDER);a=p.parse_args();args=a.tracking_args
    if args and args[0]=='--': args=args[1:]
    if '--adaptive' not in args or '--benchmark' not in args or '--web-preview' in args:
        p.error('requires -- --adaptive --benchmark ... with preview disabled')
    sys.path.insert(0,str(ROOT))
    from src import tracking_integration as mod
    from src.camera_selection import ShadowSelector
    rec=Recorder(); oldargv=sys.argv[:]; script=ROOT/'scripts/track_multicam_online.py'
    commit=git('rev-parse','HEAD');dirty=bool(git('status','--porcelain','--untracked-files=no'))
    try:
        sys.argv=[str(script),*args]
        with instrument(mod,rec,ShadowSelector): result=runpy.run_path(str(script),run_name='__main__')
    finally: sys.argv=oldargv
    require(rec.ready is False and result.get('integration') is not None,'tracking did not use adaptive adapter')
    out=Path(result['OUTPUT']); summary=read_json(out/'adaptive_summary.json'); integration=result['integration']
    require(summary['benchmark'] and not summary['web_preview'],'unexpected run settings')
    phases=rec.report()
    # Check actual hook usage, not just successful Python exit.
    require('finish' in phases,'finish hook not executed')
    handoff_calls=phases.get('source > rpc:c007:/handoff/adaptive',{}).get('inclusive',{}).get('count',0)
    target_calls=sum(v['inclusive']['count'] for k,v in phases.items() if k.startswith('extract:') and ' > ' not in k)
    require(handoff_calls==summary.get('handoff_attempts',0),'handoff hook count mismatch')
    require(target_calls==summary.get('target_local_reid_calls',0),'target extract hook count mismatch')
    # Match() is also called for a non-target; count actual match RPCs only.
    require(sum(v['inclusive']['count'] for k,v in phases.items() if k.startswith('match:') and k.endswith(':/match'))==summary.get('match_attempts',0),'match RPC count mismatch')
    root_ms=sum(v['inclusive']['total_ms'] for k,v in phases.items() if ' > ' not in k and k!='finish')
    report=dict(schema_version=1,completed=True,run=out.name,adapter_run_id=integration.run_id,git_commit=commit,tracked_dirty=dirty,tracking_args=args,
        phases=phases,root_measured_ms_excluding_finish=root_ms,printed_tracking_wall_s=result.get('wall_elapsed'),
        processed_frames=result.get('total_frames'),notes=['Instrumentation adds overhead. Compare uninstrumented runs for final timing.',
        'Inclusive phases overlap their children; exclusive only subtracts instrumented direct children, not a pure CPU stage.',
        'Host RPC includes serialization, relay, transport, edge processing and wait; does not isolate wire latency, queue or model inference.',
        'Preflight/reset excluded. finish measured separately. PNG encode includes base64 and body construction.',
        'No model, policy, cache or dispatch changes. Only synchronous host call paths instrumented.'])
    if os.environ.get('MULTIEDGE_RPC_DIAGNOSTICS','0')=='1':
        require(hasattr(rec,'rpc_reports'),'missing relay diagnostics')
        write_json(out/'rpc_http.json',dict(schema=1,run=out.name,adapter_run_id=integration.run_id,cameras=rec.rpc_reports))
    write_json(out/'host_profile.json',report); print('[Profiling] Saved:',out/'host_profile.json')

if __name__=='__main__': main()
