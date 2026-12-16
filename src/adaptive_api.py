"""Local-only source API. Both local extraction and JPEG receive use one worker."""
from src.edge_timing import timed as edge_timed, span as edge_span, note_ms as edge_note_ms, EdgeTimingMiddleware
import base64
import binascii
import ipaddress
import json
import math
import os
import threading
import time
from pathlib import Path

import cv2
import numpy as np
from fastapi import HTTPException, Request
from pydantic import BaseModel, Field
from src.adaptive_runtime import AdaptiveRuntime
from src.source_embedding_reuse import GroupEmbedding, PROTOCOL
from src.sharing_policy import PolicyConfig

ROOT = Path(__file__).resolve().parents[1]

class LocalCrop(BaseModel):
    png_b64: str = Field(min_length=1, max_length=2_000_000)

class AdaptiveRequest(LocalCrop):
    target_camera: str
    reuse_group: str | None = Field(default=None, min_length=32, max_length=32)
    global_id: str = Field(min_length=1, max_length=128)
    event_time: float
    bandwidth_mbps: float | None = None
    quality: int = Field(default=75, ge=1, le=100)
    ttl: float = Field(default=15.0, gt=0, le=3600)


def require_loopback(request):
    try:
        allowed = request.client is not None and ipaddress.ip_address(request.client.host).is_loopback
    except ValueError:
        allowed = False
    if not allowed:
        raise HTTPException(403, 'Local caller only; use docker compose exec')


@edge_timed('png_decode')
def decode_crop(data):
    try:
        raw = base64.b64decode(data, validate=True)
        # Check PNG IHDR dimensions before decompression.
        if len(raw) < 33 or raw[:8] != b'\x89PNG\r\n\x1a\n' or raw[12:16] != b'IHDR':
            raise ValueError('PNG required')
        w, h = int.from_bytes(raw[16:20], 'big'), int.from_bytes(raw[20:24], 'big')
        if not (0 < w <= 4096 and 0 < h <= 4096 and w*h <= 4_000_000):
            raise ValueError('crop dimensions exceed limit')
        crop = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)
        if crop is None or crop.shape != (h,w,3):
            raise ValueError('invalid crop')
        return crop
    except (ValueError, binascii.Error, cv2.error) as exc:
        raise HTTPException(400, 'Invalid PNG crop') from exc


def install_adaptive_api(app, camera, worker, port=8000, *, runtime=None):
    if runtime is None:
        peers = json.loads(os.environ.get('EDGE_PEERS_JSON', '{}'))
        peers.pop(camera, None)
        runtime = AdaptiveRuntime(camera, f'http://127.0.0.1:{port}', peers,
            config=PolicyConfig.from_json(ROOT/'configs/sharing_policy.json'),
            log_path=os.getenv('EDGE_ADAPTIVE_LOG', '/tmp/adaptive_live_decisions.jsonl'))
    # Persistent per-peer history; serialize policy decisions and JSONL writes.
    app.add_middleware(EdgeTimingMiddleware, camera=camera)
    lock = threading.Lock()
    reuse = GroupEmbedding()
    @app.get('/handoff/reuse-capability')
    def reuse_capability(request: Request):
        require_loopback(request)
        return {'camera': camera, 'protocol': PROTOCOL}

    @app.post('/reid/local')
    @edge_timed('local_endpoint')
    def local_reid(msg: LocalCrop, request: Request):
        require_loopback(request)
        crop = decode_crop(msg.png_b64)
        start = time.perf_counter()
        try:
            embedding = worker.extract(crop)
        except Exception as exc:
            raise HTTPException(503, 'Local Re-ID inference failed') from exc
        return {'camera':camera, 'embedding_b64':base64.b64encode(np.asarray(embedding,dtype='<f4').tobytes()).decode('ascii'),
                'elapsed_ms':(time.perf_counter()-start)*1000}

    @app.post('/handoff/adaptive')
    @edge_timed('adaptive_endpoint')
    def adaptive_handoff(msg: AdaptiveRequest, request: Request):
        require_loopback(request)
        if msg.target_camera not in runtime.peers or msg.target_camera == camera:
            raise HTTPException(400,'Unknown target camera')
        if not math.isfinite(msg.event_time) or not math.isfinite(msg.ttl) or (msg.bandwidth_mbps is not None and (not math.isfinite(msg.bandwidth_mbps) or msg.bandwidth_mbps <= 0)):
            raise HTTPException(400,'Invalid event time or bandwidth')
        crop = decode_crop(msg.png_b64)
        # No source extraction prior to policy decision.
        try:
            with lock:
                try:
                    provider = reuse.prepare(msg.reuse_group, msg.global_id, msg.event_time,
                        msg.png_b64, msg.target_camera, lambda: worker.engine.model)
                    row = runtime.handoff(msg.target_camera,msg.global_id,msg.event_time,
                        bandwidth_mbps=msg.bandwidth_mbps,crop=crop,extract_embedding=worker.extract,
                        live_readiness=True,quality=msg.quality,ttl=msg.ttl,
                        reuse_embedding=provider,reuse_group=msg.reuse_group)
                    if row['outcome'] not in ('accepted', 'deferred'):
                        reuse.clear()
                    return row
                except BaseException:
                    reuse.clear()
                    raise
        except Exception as exc:
            raise HTTPException(502,'Adaptive handoff failed or delivery unknown; inspect decision log, do not blindly retry') from exc
    return runtime
