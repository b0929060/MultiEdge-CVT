"""Read-only predictive dashboard projection, not an evaluation/audit tool."""
from collections import Counter, deque
import math
import json
from pathlib import Path
from dashboard_camera_selection import DEFAULT_MODEL, model_path, selection_options

TARGETS=('c006','c009')
DECISIONS=('initial_share','wait','periodic_fallback','skip_refresh','predictive_share','keep_refresh','crop_rejected')
PERF=('attempts','transmissions','accepted','source_reid_calls','source_reuse_hits','resource_fetch_calls','resource_cache_hits','http_body_bytes')


def options(root,data):
    mode,model_id,argv=selection_options(root,data)
    schedule=data.get('handoff_schedule','fixed'); policy=data.get('predictive_policy','v1')
    if schedule not in ('fixed','shadow','predictive') or policy not in ('v1','v2'):
        raise ValueError('Invalid predictive schedule/policy')
    if schedule=='fixed' and policy!='v1': raise ValueError('Fixed schedule requires v1/default policy')
    if schedule!='fixed':
        if mode=='broadcast':
            model_id=data.get('camera_model',DEFAULT_MODEL)
            argv+=['--camera-model',str(model_path(root,model_id))]
        argv+=['--handoff-schedule',schedule,'--predictive-policy',policy]
    return mode,model_id,schedule,policy,argv


def finite(x): return type(x) in (int,float) and math.isfinite(x)
def count(x): return type(x) is int and x>=0
def key(row):
    k=(row['frame_id'],row['local_id'],row['global_time'])
    if not all(type(x) is int for x in k[:2]) or not finite(k[2]): raise ValueError('bad observation key')
    return k

class PredictiveView:
    def __init__(self):
        self.meta={};self.start={};self.decisions=Counter();self.reasons=Counter();self.counts=Counter();self.per={c:Counter() for c in TARGETS};self.pending=None
        self.recent={c:deque(maxlen=20) for c in ('all','share','skip','fallback')};self.invalid=0;self.fields=Counter();self.cache_modes=set();self.reuse_modes=set();self.groups=set();self.incomplete=0
    def add(self,row):
        try: self._add(row)
        except (KeyError,ValueError,TypeError,AttributeError):self.invalid+=1
    def close_pending(self):
        if self.pending and self.pending['actual_gate'] and set(self.pending['acks'])!=set(self.pending['candidate_targets']):self.incomplete+=1
        self.pending=None
    def _add(self,row):
        kind=row.get('kind')
        if kind=='run_start':
            self.start=row; self.meta=row.get('handoff_schedule') or {};return
        if kind=='predictive_handoff':
            k=key(row);d=row['decision'];cs=row['candidate_targets'];actual=row['actual_gate'];rec=row['recommended_gate']
            if d not in DECISIONS or not isinstance(cs,list) or not cs or len(set(cs))!=len(cs) or any(c not in TARGETS for c in cs) or type(actual) is not bool or type(rec) is not bool: raise ValueError('invalid decision')
            self.close_pending();self.decisions[d]+=1;self.reasons[str(row.get('reason'))]+=1;self.counts['evaluated']+=1;self.counts['actual_gates']+=actual;self.counts['recommended_gates']+=rec
            fresh={}
            for c in TARGETS:
                f=(row.get('freshness') or {}).get(c) or {};a=f.get('actual') or {};v=f.get('virtual') or {}
                fresh[c]=dict(fresh_proxy=f.get('fresh_proxy'),actual_accepted_time=a.get('accepted_time'),actual_outcome=a.get('outcome'),virtual_accepted_time=v.get('accepted_time'),virtual_outcome=v.get('outcome'))
            item=dict(frame_id=k[0],local_id=k[1],global_time=k[2],decision=d,reason=row.get('reason'),actual_gate=actual,recommended_gate=rec,candidate_targets=cs,freshness=fresh,acks={},motion_state=(row.get('motion') or {}).get('motion_state'))
            self.pending=item;self.recent['all'].append(item)
            if actual or rec:self.recent['share'].append(item)
            if d=='skip_refresh':self.recent['skip'].append(item)
            if d=='periodic_fallback':self.recent['fallback'].append(item)
            return
        if kind!='handoff':return
        k=key(row); c=row['target'];r=row['result'];tx=r.get('transmission');outcome=r.get('outcome');mode=(r.get('decision') or {}).get('mode')
        if c not in self.per or not isinstance(r,dict) or (tx is not None and not isinstance(tx,dict)):raise ValueError('invalid handoff')
        data=dict(attempts=1,transmissions=int(tx is not None),accepted=int(outcome=='accepted'))
        if tx is None:data['http_body_bytes']=0
        elif count(tx.get('payload_bytes')):data['http_body_bytes']=tx['payload_bytes']
        for field,logfield in [('source_reid_calls','source_reid_calls'),('source_reuse_hits','source_embedding_reuse_hits')]:
            if count(r.get(logfield)):data[field]=r[logfield]
        a=r.get('resource_cache')
        if isinstance(a,dict) and count(a.get('source_fetch_calls')) and count(a.get('receiver_fetch_calls')) and a.get('source_status') in ('hit','miss','bypass'):
            data['resource_fetch_calls']=a['source_fetch_calls']+a['receiver_fetch_calls'];data['resource_cache_hits']=int(a['source_status']=='hit')
            if type(a.get('enabled')) is bool:self.cache_modes.add(a['enabled'])
        if type(r.get('source_reuse_enabled')) is bool:self.reuse_modes.add(r['source_reuse_enabled'])
        self.counts.update(data);self.per[c].update(data);self.fields.update(data.keys());self.groups.add(k)
        if self.meta.get('mode') in ('predictive','shadow'):
            p=self.pending
            if p is None or k!=key(p) or not p['actual_gate'] or c not in p['candidate_targets'] or c in p['acks']:raise ValueError('handoff without matching decision')
            p['acks'][c]=dict(outcome=outcome,mode=mode,transmitted=tx is not None)
    def finish(self,summary,available,malformed):
        s=summary or {}; meta=self.meta or s.get('handoff_schedule') or {};mode=meta.get('mode','legacy/unknown');n=self.counts['attempts'];warnings=[]
        if not available:warnings.append('Log unavailable / over scan limit; log counters unavailable.')
        if self.invalid or malformed:warnings.append(f'{self.invalid+malformed} invalid records; counters may be incomplete.')
        pending=bool(self.pending and self.pending['actual_gate'] and set(self.pending['acks'])!=set(self.pending['candidate_targets']))
        if self.incomplete or (pending and summary is not None):warnings.append('Incomplete dispatch groups; inspect raw logs.')
        elif pending:warnings.append('Latest dispatch awaiting remaining ACK records.')
        if summary is not None and available and s.get('handoff_attempts',0)!=n:warnings.append('Summary/log handoff mismatch.')
        if summary is not None and available and mode in ('shadow','predictive') and s.get('schedule_evaluated',0)!=self.counts['evaluated']:warnings.append('Summary/log schedule mismatch.')
        perf={k:self.counts[k] if available and self.fields[k]==n and n else None for k in PERF}
        if available and (self.start or n):
            for k in ('attempts','transmissions','accepted'):perf[k]=self.counts[k]
        if available and not n and self.start:perf['http_body_bytes']=0
        def setting(vals,declared=None):return next(iter(vals)) if len(vals)==1 else declared if not vals and type(declared) is bool else None
        active=mode in ('shadow','predictive') and available
        return dict(mode=mode,policy=(meta.get('policy') or {}).get('version'),model_compatible=meta.get('model_compatible'),model_error=meta.get('model_error'),model_sha256=meta.get('model_sha256'),policy_sha256=meta.get('policy_sha256'),freshness_semantics=meta.get('freshness_semantics'),
            counts=dict(evaluated=self.counts['evaluated'],recommended_gates=self.counts['recommended_gates'],actual_gates=self.counts['actual_gates'],skip_refresh=self.decisions['skip_refresh'],predictive_share=self.decisions['predictive_share'],periodic_fallback=self.decisions['periodic_fallback']) if active else {},
            groups=len(self.groups) if available and (self.start or n) else None, decisions=dict(self.decisions) if active else {},reasons=dict(self.reasons) if active else {},recent={k:list(reversed(v)) for k,v in self.recent.items()} if active else {},
            performance=perf,source_reuse_enabled=setting(self.reuse_modes,self.start.get('source_reuse_enabled',s.get('source_reuse_enabled'))),resource_cache_enabled=setting(self.cache_modes),
            per_target={c:{k:self.per[c][k] if self.per[c]['attempts'] and self.fields[k]==n else None for k in PERF} for c in TARGETS} if available else {}, warnings=warnings,log_available=available)


def historical_config(folder):
    # Only run-associated, saved reports; never substitute current deployment.
    for filename in ('integration_config.json','openvino_tuning.json'):
        p=Path(folder)/filename
        try:
            if p.is_symlink() or p.stat().st_size>1024*1024:continue
            r=json.loads(p.read_text(encoding='utf-8-sig'))
            if r.get('run')!=Path(folder).name or set(r['cameras'])!={'c007','c006','c009'}:continue
            rows={c:compiled_fields(x) for c,x in r['cameras'].items()}
            if any(x is None for x in rows.values()):continue
            return dict(source=filename,cameras=rows)
        except (OSError,ValueError,TypeError,KeyError,AttributeError):continue
    return None


def compiled_fields(r):
    if not isinstance(r,dict) or r.get('schema')!=1 or r.get('profile') not in ('auto','t1','t2','t4'):return None
    e=r.get('effective') or {};t=e.get('INFERENCE_NUM_THREADS');s=e.get('NUM_STREAMS')
    if not all((count(x) and x>0) or (isinstance(x,str) and x.isdigit() and int(x)>0) for x in (t,s)):return None
    if r['profile']!='auto' and (int(t)!=int(r['profile'][1:]) or int(s)!=1):return None
    return dict(profile=r['profile'],threads=int(t),streams=int(s),precision=e.get('INFERENCE_PRECISION_HINT'),version=r.get('openvino_version'),model_sha256=r.get('model_sha256'))

# Manual, idle-only deployment readback. No warm-up, restart, or environment mutation.
COMPOSE=['docker','compose','-f','docker-compose.yml','-f','docker-compose.netem.yml','-f','docker-compose.monitor.yml','-f','docker-compose.reid.yml']
READBACK="""import json,os
from pathlib import Path
keys=('MULTIEDGE_OV_PROFILE','MULTIEDGE_RESOURCE_CACHE','MULTIEDGE_RPC_KEEPALIVE','MULTIEDGE_RPC_DIAGNOSTICS')
p=Path('/tmp/multiedge_ov_compiled.json')
try:
 r=json.loads(p.read_text()) if p.is_file() and p.stat().st_size<=1048576 else None
except (OSError,ValueError):r=None
print(json.dumps({'env':{k:os.environ.get(k) for k in keys},'compiled':r}))
"""
def deployment(control):
    import subprocess
    import os
    from concurrent.futures import ThreadPoolExecutor
    def one(c):
        try:
            r=control.run(COMPOSE+['exec','-T','edge-'+c,'python','-c',READBACK],cwd=control.root,stdout=subprocess.PIPE,stderr=subprocess.PIPE,encoding='utf-8',errors='replace',timeout=8)
            if r.returncode:raise ValueError('Docker readback failed')
            obj=json.loads(r.stdout);e=obj['env'];cfg=compiled_fields(obj['compiled'])
            if cfg and cfg['profile']!=e.get('MULTIEDGE_OV_PROFILE'):cfg=None
            return c,dict(env=e,compiled=cfg)
        except (OSError,ValueError,TypeError,KeyError,AttributeError,subprocess.TimeoutExpired) as exc:return c,dict(error=str(exc))
    with control.lock:
        control.idle()
        with ThreadPoolExecutor(max_workers=3) as pool:rows=dict(pool.map(one,('c007','c006','c009')))
    return dict(cameras=rows,host_source_reuse=os.environ.get('MULTIEDGE_SOURCE_REUSE','0'),scope='current containers; last compiled report, not historical run')
