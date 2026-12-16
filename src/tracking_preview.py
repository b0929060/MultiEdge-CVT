"""Optional, bounded latest-frame snapshots; not part of matching or timing metrics."""
import base64
import os
import re
import json
import time
from pathlib import Path
import cv2

CAMERAS = ('c007','c006','c009')

class TrackingPreview:
    def __init__(self, output, run_id, fps=3):
        self.folder = Path(output) / 'preview'
        self.folder.mkdir(exist_ok=True)
        self.run_id = run_id
        self.ids = {}
        self.last = {}
        self.interval = 1 / fps
        self.seq = 0
        self.last_warning = {}
        self.publish_dashboard_run(output)
    def publish_dashboard_run(self, output):
        # An explicit job token is inherited only from the Dashboard controller.
        job = os.environ.get('MULTIEDGE_DASHBOARD_PREVIEW_JOB', '')
        if not job:
            return
        path = Path(output).resolve()
        if (not re.fullmatch(r'[0-9]{8}_[0-9]{6}_[0-9a-f]{8}', job)
                or not re.fullmatch(r'[0-9]{8}_[0-9]{6}', path.name)
                or path.parent.name != 'adaptive_tracking'):
            self.warn('job binding', ValueError('invalid preview job or run ID'))
            return
        folder = path.parent.parent / 'dashboard_control'
        marker = folder / (job + '.preview-run')
        tmp = marker.with_suffix('.preview-run.tmp')
        try:
            if not folder.is_dir() or folder.is_symlink():
                raise OSError('dashboard control directory unavailable')
            tmp.write_text(path.name + '\n', encoding='ascii')
            tmp.replace(marker)
        except OSError as exc:
            self.warn('job binding', exc)
        finally:
            try: tmp.unlink(missing_ok=True)
            except OSError: pass
    def write(self, name, data):
        path = self.folder / name
        tmp = path.with_suffix('.tmp')
        try:
            tmp.write_text(json.dumps(data, ensure_ascii=True, allow_nan=False), encoding='utf-8')
            # Windows readers may briefly prevent atomic replacement. Bound the retry
            # time and leave the last good snapshot intact if all attempts fail.
            for attempt in range(3):
                try:
                    tmp.replace(path)
                    return
                except PermissionError:
                    if attempt == 2: raise
                    time.sleep(0.01 * (attempt + 1))
        finally:
            try: tmp.unlink(missing_ok=True)
            except OSError: pass

    def warn(self, channel, exc):
        now = time.monotonic()
        if now - self.last_warning.get(channel, -1e9) >= 5:
            print(f'[Preview] {channel}: update skipped; will retry: {type(exc).__name__}: {exc}', flush=True)
            self.last_warning[channel] = now

    def record(self, kind, row):
        try:
            result = row.get('result', {})
            camera = row.get('camera')
            lid = row.get('local_id')
            if kind == 'match' and result.get('matched') and result.get('global_id'):
                self.ids[(camera, int(lid))] = str(result['global_id'])
            elif kind == 'handoff':
                decision = result.get('decision') or {}
                tx = result.get('transmission') or {}
                mode = decision.get('mode')
                outcome = result.get('outcome')
                gid = f'{self.run_id}-c007-{lid}'
                if outcome == 'accepted': self.ids[(camera, int(lid))] = gid
                self.seq += 1
                calls = result.get('source_reid_calls')
                placement = []
                if calls == 1: placement.append(camera)
                if mode == 'jpeg' and outcome == 'accepted': placement.append(row.get('target'))
                self.write('event.json', dict(seq=self.seq, at=time.time(), source=camera,
                    target=row.get('target'), local_id=lid, global_id=gid, video_time=row.get('global_time'),
                    mode=mode, outcome=outcome, reason=decision.get('reason'), placement=placement,
                    source_reid_calls=calls, receiver_reid_ms=(tx.get('response') or {}).get('receiver_reid_ms'),
                    payload_bytes=tx.get('payload_bytes'), rtt_ms=tx.get('request_rtt_ms')))
        except Exception as exc: self.warn("event", exc)

    def frame(self, camera, frame_id, video_time, image, ids, boxes):
        if camera not in CAMERAS: return
        now = time.monotonic()
        if now - self.last.get(camera, -1e9) < self.interval: return
        self.last[camera] = now
        try:
            h,w = image.shape[:2]
            scale = min(1, 800/w, 450/h)
            out = cv2.resize(image, (max(1,int(w*scale)), max(1,int(h*scale))))
            oh,ow = out.shape[:2]
            mapped = 0
            for lid, box in zip(ids, boxes):
                lid = int(lid)
                gid = self.ids.get((camera,lid))
                if gid: mapped += 1
                x1,y1,x2,y2 = [int(float(v)*scale) for v in box]
                x1,x2 = max(0,min(ow-1,x1)),max(0,min(ow-1,x2))
                y1,y2 = max(0,min(oh-1,y1)),max(0,min(oh-1,y2))
                color = (90,205,140) if gid else (190,170,90)
                cv2.rectangle(out,(x1,y1),(x2,y2),color,2)
                short = gid.removeprefix(self.run_id + "-") if gid else None
                label = f"L:{lid}" + (f" G:{short}" if short else "")
                label = label[:65]
                (tw,th),base = cv2.getTextSize(label,cv2.FONT_HERSHEY_SIMPLEX,.43,1)
                yy = max(th+base+3,y1)
                xx = min(x1,max(0,ow-tw-5))
                cv2.rectangle(out,(xx,yy-th-base-3),(min(ow-1,xx+tw+5),yy),(20,25,28),-1)
                cv2.putText(out,label,(xx+2,yy-base-1),cv2.FONT_HERSHEY_SIMPLEX,.43,color,1,cv2.LINE_AA)
            ok, encoded = cv2.imencode('.jpg',out,[cv2.IMWRITE_JPEG_QUALITY,72])
            if not ok: raise RuntimeError('JPEG encode failed')
            self.write(camera+'.json',dict(camera=camera,frame_id=int(frame_id),video_time=float(video_time),at=time.time(),
                tracked=len(ids),mapped=mapped,jpeg_b64=base64.b64encode(encoded.tobytes()).decode('ascii')))
        except Exception as exc: self.warn(camera, exc)
