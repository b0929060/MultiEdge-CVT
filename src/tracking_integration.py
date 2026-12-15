"""Host tracking adapter; Re-ID and adaptive handoff execute in Edge containers."""
from __future__ import annotations
import atexit
import base64
import csv
import json
import math
from pathlib import Path
import queue
import subprocess
import threading
import time
import uuid
from collections import Counter
import cv2
import numpy as np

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

class TrackingIntegration:
    def __init__(self, output, args, relay_factory=Relay):
        self.output = Path(output)
        self.args = args
        self.targets = ('c006','c009') if args.adaptive_target=='both' else (args.adaptive_target,)
        self.run_id = uuid.uuid4().hex[:12]
        self.relays = {}; self.last = {}; self.counts = Counter(); self.closed = False
        self.started = time.perf_counter()
        self.log = (self.output/'adaptive_tracking.jsonl').open('x',encoding='utf-8')
        atexit.register(self.close)
        try:
            for c in CAMERAS: self.relays[c] = relay_factory(c)
            # Dedicated experiment environment only; removes previous test identities.
            for c in CAMERAS:
                if self.call(c,'/health').get('camera')!=c: raise RuntimeError('wrong camera')
                snap=self.call(c,'/resources')
                if snap.get('stale') is not False or not (snap.get('reid') or {}).get('model_ready'):
                    raise RuntimeError(f'{c}: warm all three models and wait for fresh /resources before run')
            for c in CAMERAS: self.call(c,'/reset',{})
            self.record('run_start',targets=list(self.targets),bandwidth_mbps=args.adaptive_bandwidth_mbps,
                        ttl=args.adaptive_ttl, threshold=args.adaptive_threshold, run_id=self.run_id)
        except BaseException:
            self.close(); raise
    def call(self,c,path,body=None): return self.relays[c].call(path,body)
    def record(self,kind,**row):
        self.log.write(json.dumps({'kind':kind,**row},allow_nan=False)+'\n'); self.log.flush()
    def due(self,local_id,frame_id):
        return frame_id-self.last.get(local_id,-10**12)>=self.args.reid_interval
    def source(self,local_id,frame_id,event_time,crop):
        self.last[local_id]=frame_id # independent scheduling, not a fabricated feature cache
        body=png_body(crop)
        times=[]
        for target in self.targets:
            start=time.perf_counter()
            row=self.call('c007','/handoff/adaptive',dict(body,target_camera=target,
                global_id=f'{self.run_id}-c007-{local_id}',event_time=event_time,
                bandwidth_mbps=self.args.adaptive_bandwidth_mbps,ttl=self.args.adaptive_ttl))
            mode=row['decision']['mode']; outcome=row['outcome']; calls=row['source_reid_calls']
            if calls not in (0,1) or (mode=='jpeg' and calls!=0): raise RuntimeError('invalid source Re-ID count')
            if outcome=='accepted' and (mode not in ('float32','int8','jpeg') or calls!=(0 if mode=='jpeg' else 1)):
                raise RuntimeError('unexpected accepted decision')
            if calls: times.append(float(row['source_reid_ms'])/1000)
            self.counts['handoff_attempts']+=1; self.counts['mode_'+mode]+=1; self.counts['outcome_'+outcome]+=1
            self.counts['source_reid_calls']+=calls
            self.record('handoff',camera='c007',target=target,local_id=local_id,frame_id=frame_id,
                        global_time=event_time,host_roundtrip_ms=(time.perf_counter()-start)*1000,result=row)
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
        self.log.close()
    def finish(self):
        # Snapshot before closing the relays. Existing matches are predictions, not GT accuracy.
        identities=[]
        for c in self.targets: identities.extend(self.call(c,'/identities'))
        with (self.output/'global_id_mapping.csv').open('w',newline='',encoding='utf-8') as f:
            fields=['camera','local_id','global_id','source_camera','event_id','similarity','assigned_time']
            writer=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore'); writer.writeheader(); writer.writerows(identities)
        summary=dict(self.counts,unique_target_assignments=len(identities),adapter_wall_s=time.perf_counter()-self.started)
        (self.output/'adaptive_summary.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
        print('Adaptive summary:',summary,flush=True)
