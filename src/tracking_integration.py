"""Host tracking adapter; Re-ID and adaptive handoff execute in Edge containers."""
from __future__ import annotations
import atexit
import base64
import csv
import json
import math
import os
from pathlib import Path
import queue
import subprocess
import threading
import time
import uuid
from collections import Counter
import cv2
import numpy as np
from src.source_embedding_reuse import ENV, PROTOCOL, validate_accounting

CAMERAS = ('c007', 'c006', 'c009')
ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ['docker','compose','-f','docker-compose.yml','-f','docker-compose.netem.yml',
           '-f','docker-compose.monitor.yml','-f','docker-compose.reid.yml']

class Relay:
    def __init__(self, camera):
        self.p = subprocess.Popen(COMPOSE + ['exec','-T','edge-'+camera,'python','-u','scripts/tracking_rpc.py'],
                                  cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  text=True, encoding='utf-8', bufsize=1)
        self.q = queue.Queue()
        def reader():
            try:
                for line in self.p.stdout: self.q.put(line)
            finally: self.q.put(None)
        threading.Thread(target=reader, daemon=True).start()
    def call(self, path, body=None):
        try:
            self.p.stdin.write(json.dumps({'path':path,'body':body}, allow_nan=False)+'\n')
            self.p.stdin.flush()
            line = self.q.get(timeout=165)
            if line is None: raise RuntimeError('relay exited')
            reply = json.loads(line)
        except Exception as e:
            self.close()
            raise RuntimeError(f'{path}: relay failure; delivery unknown, no retry') from e
        if not reply.get('ok'): raise RuntimeError(f'{path}: {reply.get("error")}')
        return reply['data']
    def close(self):
        if self.p.poll() is None:
            self.p.terminate()
            try: self.p.wait(timeout=3)
            except subprocess.TimeoutExpired: self.p.kill(); self.p.wait()
        for pipe in (self.p.stdin,self.p.stdout):
            if pipe and not pipe.closed: pipe.close()


def png_body(crop):
    # Keep original crop pixels. Refuse oversized requests instead of silently changing inputs.
    h,w = crop.shape[:2]
    if w > 4096 or h > 4096 or w*h > 4_000_000: raise ValueError('crop exceeds API dimensions')
    ok, buf = cv2.imencode('.png',crop)
    if not ok: raise ValueError('PNG encode failed')
    data = base64.b64encode(buf.tobytes()).decode('ascii')
    if len(data)>2_000_000: raise ValueError('crop exceeds API body limit')
    return {'png_b64':data}

def warmup_body():
    # Prefer the real validation crop. A deterministic image is only a startup probe,
    # never a tracking sample, handoff, or accuracy measurement.
    fixture = ROOT/'results/reid_validation/c007_fixture.png'
    crop = cv2.imread(str(fixture)) if fixture.is_file() else None
    if crop is None or crop.size == 0:
        y,x = np.indices((208,208))
        crop = np.stack(((x*2)%256,(y*2)%256,(x+y)%256),axis=-1).astype(np.uint8)
    return png_body(crop)


def ensure_ready(relays, *, wait_s=15.0, poll_s=0.5, body_factory=warmup_body):
    """Warm cold workers once, then wait for fresh, idle resource snapshots."""
    def fresh(c, ready=False):
        deadline = time.monotonic()+wait_s
        while True:
            snap=relays[c].call('/resources')
            worker=snap.get('reid') or {}
            if (snap.get('camera',c)==c and snap.get('stale') is False
                and isinstance(worker.get('model_ready'),bool)
                and (not ready or worker['model_ready'])
                and worker.get('queue_depth',0)==0 and worker.get('active_inference',0)==0):
                return worker
            if time.monotonic()>=deadline:
                raise RuntimeError('resource snapshot stale, worker busy or model not ready')
            time.sleep(poll_s)
    # Check every node before issuing any warm-up, and never reset on a failed preflight.
    for c in CAMERAS:
        try:
            if relays[c].call('/health').get('camera')!=c: raise RuntimeError('wrong camera')
        except Exception as exc: raise RuntimeError(f'{c}: health check failed: {exc}') from exc
    for c in CAMERAS:
        try:
            worker=fresh(c)
            if not worker['model_ready']:
                print(f'[Preflight] {c}: warming Re-ID model...',flush=True)
                reply=relays[c].call('/reid/local',body_factory())
                f=np.frombuffer(base64.b64decode(reply['embedding_b64'],validate=True),dtype='<f4')
                if reply.get('camera')!=c or f.shape!=(512,) or not np.isfinite(f).all() or np.linalg.norm(f)<1e-8:
                    raise RuntimeError('invalid warm-up embedding')
                fresh(c,ready=True)
            print(f'[Preflight] {c}: model ready',flush=True)
        except Exception as exc:
            raise RuntimeError(f'{c}: Re-ID preflight failed: {exc}') from exc
    # Recheck after sequential warm-up; do not blindly proceed with stale state.
    for c in CAMERAS:
        try: fresh(c,ready=True)
        except Exception as exc: raise RuntimeError(f'{c}: final readiness check failed: {exc}') from exc


class TrackingIntegration:
    def __init__(self, output, args, relay_factory=Relay, *, preflight=ensure_ready):
        self.output = Path(output)
        self.args = args
        self.targets = ('c006','c009') if args.adaptive_target=='both' else (args.adaptive_target,)
        self.selector = None
        self.selection_metadata = {"mode": "broadcast"}
        selection_mode = getattr(args, "camera_selection", "broadcast")
        if selection_mode not in ("broadcast", "shadow", "active"):
            raise ValueError("invalid camera selection mode")
        if selection_mode != "broadcast":
            from src.camera_selection import ShadowSelector
            self.selector = ShadowSelector(args.camera_model, args.camera_context)
            self.selection_metadata = self.selector.metadata()
            self.selection_metadata["mode"] = selection_mode
            if self.selector.error:
                print(f"[{selection_mode}] broadcast fallback:", self.selector.error, flush=True)
        reuse_setting = os.environ.get(ENV, '0')
        if reuse_setting not in ('0', '1'):
            raise ValueError(f'{ENV} must be 0 or 1')
        self.source_reuse_enabled = reuse_setting == '1'
        self.predictive = None
        self.predictive_dispatch = None
        schedule = getattr(args, 'handoff_schedule', 'fixed')
        if schedule not in ('fixed', 'shadow', 'predictive'):
            raise ValueError('invalid handoff schedule')
        if schedule in ('shadow', 'predictive'):
            from src.predictive_handoff import PredictiveShadow
            self.predictive = PredictiveShadow(args, self.targets)
        self.schedule_metadata = (self.predictive.metadata() if self.predictive else {'mode':'fixed'})
        self.run_id = uuid.uuid4().hex[:12]
        self.relays = {}; self.last = {}; self.counts = Counter(); self.closed = False
        self.log = None
        self.preview = None
        self.created_output = False
        try:
            if (self.output/'adaptive_tracking.jsonl').exists():
                raise RuntimeError('Run output already exists; start a new run')
            for c in CAMERAS:
                try: self.relays[c] = relay_factory(c)
                except Exception as exc: raise RuntimeError(f'{c}: could not start Docker relay: {exc}') from exc
            preflight(self.relays)
            if self.source_reuse_enabled:
                capability = self.call('c007', '/handoff/reuse-capability')
                if capability != {'camera': 'c007', 'protocol': PROTOCOL}:
                    raise RuntimeError('source reuse capability mismatch; rebuild Edge image')
            # Dedicated experiment environment only. Reset only after all models pass preflight.
            for c in CAMERAS: self.call(c,'/reset',{})
            self.created_output = not self.output.exists()
            self.output.mkdir(parents=True,exist_ok=True)
            self.log = (self.output/'adaptive_tracking.jsonl').open('x',encoding='utf-8')
            self.started = time.perf_counter()  # excludes startup warm-up/reset
            if getattr(args,'web_preview',False):
                from src.tracking_preview import TrackingPreview
                try: self.preview = TrackingPreview(self.output,self.run_id)
                except OSError as exc: print(f'[Preview] disabled: {exc}',flush=True)
            self.record('run_start',source_reuse_enabled=self.source_reuse_enabled,targets=list(self.targets),bandwidth_mbps=args.adaptive_bandwidth_mbps,
                        ttl=args.adaptive_ttl, threshold=args.adaptive_threshold, run_id=self.run_id,
                        start_s=getattr(args,'start',None),end_s=getattr(args,'end',None),benchmark=getattr(args,'benchmark',None),
                        timing_scope='after_preflight',web_preview=bool(getattr(args,'web_preview',False)),
                        handoff_schedule=self.schedule_metadata, camera_selection=self.selection_metadata, camera_context=getattr(args,'camera_context',None),
                        reid_interval=args.reid_interval, reid_history=getattr(args,'reid_history',None),
                        imgsz=getattr(args,'imgsz',None), conf=getattr(args,'conf',None))
        except BaseException:
            self.close()
            if self.created_output:
                # Only remove our newly created empty log/directory, never existing results.
                try:
                    log_path=self.output/'adaptive_tracking.jsonl'
                    if log_path.is_file() and log_path.stat().st_size==0: log_path.unlink()
                    self.output.rmdir()
                except OSError: pass
            raise
        atexit.register(self.close)
    def call(self,c,path,body=None): return self.relays[c].call(path,body)
    def record(self,kind,**row):
        self.log.write(json.dumps({'kind':kind,**row},allow_nan=False)+'\n'); self.log.flush()
        if self.preview is not None: self.preview.record(kind,row)
    def preview_frame(self,*args):
        if self.preview is not None: self.preview.frame(*args)
    def due(self,local_id,frame_id):
        return frame_id-self.last.get(local_id,-10**12)>=self.args.reid_interval
    def observe_source(self,local_id,frame_id,bbox,width,height):
        if self.selector is not None:
            self.selector.observe(local_id,frame_id,bbox,width,height)
    def observe_predictive(self,local_id,frame_id,event_time,bbox,width,height,crop_valid):
        if self.predictive is None: return
        if self.predictive_dispatch is not None:
            raise RuntimeError('previous predictive gate was not dispatched')
        candidates=list(self.targets)
        if self.selection_metadata['mode']=='active':
            from src.active_camera_selection import active_dispatch
            candidates=active_dispatch(self.selector.decide(local_id,frame_id,event_time,self.targets), self.targets)
        row=self.predictive.observe(local_id,frame_id,event_time,bbox,width,height,crop_valid,
                                    self.due(local_id,frame_id),candidates)
        if row['actual_gate']:
            self.predictive_dispatch = (local_id, frame_id, event_time, tuple(row['candidate_targets']))
        self.record('predictive_handoff',camera='c007',**row)
        self.counts['schedule_evaluated']+=1
        self.counts['schedule_'+row['decision']]+=1
        self.counts['schedule_recommended_gate' if self.predictive.active else 'schedule_virtual_gate']+=int(row['recommended_gate'])
        self.counts['schedule_actual_gate']+=int(row['actual_gate'])
        return row['actual_gate']
    def source(self,local_id,frame_id,event_time,crop):
        shadow = (self.selector.decide(local_id,frame_id,event_time,self.targets)
                  if self.selector is not None else None)
        dispatch = list(self.targets)
        if shadow is not None:
            if self.selection_metadata["mode"] == "active":
                from src.active_camera_selection import active_dispatch
                dispatch = active_dispatch(shadow, self.targets)
            shadow["actual_targets"] = dispatch.copy()
            shadow['attempted_targets'] = []
            shadow['transmitted_targets'] = []
            shadow['accepted_targets'] = []
        if self.predictive is not None and self.predictive_dispatch != (local_id, frame_id, event_time, tuple(dispatch)):
            raise RuntimeError('predictive gate/target mismatch before dispatch; no delivery attempted')
        self.last[local_id]=frame_id # independent scheduling, not a fabricated feature cache
        body=png_body(crop)
        reuse_group = uuid.uuid4().hex if self.source_reuse_enabled else None
        if reuse_group is not None:
            body['reuse_group'] = reuse_group
        times=[]
        for target in dispatch:
            start=time.perf_counter()
            row=self.call('c007','/handoff/adaptive',dict(body,target_camera=target,
                global_id=f'{self.run_id}-c007-{local_id}',event_time=event_time,
                bandwidth_mbps=self.args.adaptive_bandwidth_mbps,ttl=self.args.adaptive_ttl))
            mode=row['decision']['mode']; outcome=row['outcome']
            calls, hits = validate_accounting(row, self.source_reuse_enabled, reuse_group)
            if self.predictive is not None:
                self.predictive.feedback(local_id,frame_id,event_time,target,row)
            if shadow is not None:
                shadow['attempted_targets'].append(target)
                if row.get('transmission') is not None: shadow['transmitted_targets'].append(target)
                if outcome == 'accepted': shadow['accepted_targets'].append(target)
            self.counts['source_embedding_reuse_hits'] += hits
            if calls: times.append(float(row['source_reid_ms'])/1000)
            self.counts['handoff_attempts']+=1; self.counts['mode_'+mode]+=1; self.counts['outcome_'+outcome]+=1
            self.counts['source_reid_calls']+=calls
            self.record('handoff',camera='c007',target=target,local_id=local_id,frame_id=frame_id,
                        global_time=event_time,host_roundtrip_ms=(time.perf_counter()-start)*1000,result=row)
        if shadow is not None:
            self.record('camera_selection',camera='c007',local_id=local_id,frame_id=frame_id,
                        global_time=event_time,**shadow)
        self.predictive_dispatch = None
        return times
    def extract(self,c,crop):
        reply=self.call(c,'/reid/local',png_body(crop))
        if reply['camera']!=c: raise RuntimeError('wrong inference camera')
        f=np.frombuffer(base64.b64decode(reply['embedding_b64'],validate=True),dtype='<f4').copy()
        if f.shape!=(512,) or not np.isfinite(f).all() or np.linalg.norm(f)<1e-8: raise RuntimeError('invalid embedding')
        self.counts['target_local_reid_calls']+=1
        return f
    def match(self,c,local_id,frame_id,event_time,embedding):
        if c not in self.targets: return
        row=self.call(c,'/match',{'local_id':local_id,'event_time':event_time,
            'embedding_b64':base64.b64encode(np.asarray(embedding,dtype='<f4').tobytes()).decode('ascii'),
            'threshold':self.args.adaptive_threshold})
        if row.get('camera')!=c or row.get('local_id')!=local_id: raise RuntimeError('invalid match reply')
        self.counts['match_attempts']+=1; self.counts['matched' if row.get('matched') else 'unmatched']+=1
        self.record('match',camera=c,local_id=local_id,frame_id=frame_id,global_time=event_time,result=row)
    def close(self):
        if self.closed: return
        self.closed=True
        for relay in self.relays.values():
            try: relay.close()
            except Exception: pass
        if self.log is not None: self.log.close()
    def finish(self):
        if self.predictive_dispatch is not None:
            raise RuntimeError('unfinished predictive dispatch')
        # Snapshot before closing the relays. Existing matches are predictions, not GT accuracy.
        identities=[]
        for c in self.targets: identities.extend(self.call(c,'/identities'))
        with (self.output/'global_id_mapping.csv').open('w',newline='',encoding='utf-8') as f:
            fields=['camera','local_id','global_id','source_camera','event_id','similarity','assigned_time']
            writer=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore'); writer.writeheader(); writer.writerows(identities)
        summary=dict(self.counts,unique_target_assignments=len(identities),adapter_wall_s=time.perf_counter()-self.started,timing_scope="after_preflight")
        summary.update(source_reuse_enabled=self.source_reuse_enabled,
                        source_embedding_reuse_hits=self.counts['source_embedding_reuse_hits'],
                        handoff_schedule=self.schedule_metadata, camera_selection=self.selection_metadata,
                       camera_context=getattr(self.args,'camera_context',None),
                       reid_interval=self.args.reid_interval, reid_history=getattr(self.args,'reid_history',None),
                       adaptive_ttl=self.args.adaptive_ttl, adaptive_threshold=self.args.adaptive_threshold,
                       adaptive_bandwidth_mbps=self.args.adaptive_bandwidth_mbps,
                       benchmark=getattr(self.args,'benchmark',None), web_preview=bool(getattr(self.args,'web_preview',False)),
                       imgsz=getattr(self.args,'imgsz',None),conf=getattr(self.args,'conf',None))
        (self.output/'adaptive_summary.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
        print('Adaptive summary:',summary,flush=True)
