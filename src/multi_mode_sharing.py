"""Backward-compatible multi-mode handoff transport for MultiEdge-CVT."""
from src.edge_timing import timed as edge_timed, span as edge_span, note_ms as edge_note_ms, EdgeTimingMiddleware
import base64
import math
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Literal

import cv2
import numpy as np
import requests
from fastapi import HTTPException
from pydantic import BaseModel, Field
from src import embedding_codec as codec

ROOT = Path(__file__).resolve().parents[1]
MAX_DATA = 2_000_000  # base64 characters; local experiment service


class SharingPayload(BaseModel):
    mode: Literal['float32', 'int8', 'jpeg']
    data: str = Field(min_length=1, max_length=MAX_DATA)
    scale: float | None = None
    quality: int | None = None


class MultiHandoffMessage(BaseModel):
    event_id: str
    source_camera: str
    target_camera: str
    global_id: str
    event_time: float
    valid_until: float
    payload: SharingPayload


def normalize512(feature):
    f = np.asarray(feature, dtype=np.float32).reshape(-1)
    if f.size != 512 or not np.isfinite(f).all():
        raise ValueError('Expected finite 512D embedding')
    norm = float(np.linalg.norm(f))
    if not math.isfinite(norm) or norm < 1e-8:
        raise ValueError('Invalid embedding norm')
    return f / norm


@edge_timed('payload_encode')
def make_payload(mode, *, embedding=None, crop=None, quality=75):
    if mode in ('float32', 'int8'):
        if embedding is None or crop is not None:
            raise ValueError('Embedding required, no crop allowed')
        f = normalize512(embedding)
        return (codec.encode_float32 if mode == 'float32' else codec.encode_int8)(f)
    if mode == 'jpeg':
        if embedding is not None or crop is None:
            raise ValueError('JPEG requires only a BGR crop')
        if not isinstance(quality, int) or not 1 <= quality <= 100:
            raise ValueError('JPEG quality must be 1..100')
        if not isinstance(crop, np.ndarray) or crop.dtype != np.uint8 or crop.ndim != 3 or crop.shape[2] != 3 or not crop.size:
            raise ValueError('Expected nonempty uint8 BGR crop')
        payload = codec.encode_jpeg(crop, quality)
        if len(payload['data']) > MAX_DATA:
            raise ValueError('JPEG payload too large')
        return payload
    raise ValueError('Unknown mode')


def make_reid(path):
    from src.reid import VehicleReID
    return VehicleReID(path)


class ReidUnavailable(RuntimeError):
    pass


class ReceiverReID:
    """Lazy load once per receiving process; track serialized inference work."""
    def __init__(self, model_path=None):
        from src.reid_workload import TrackedReID
        self.model_path = Path(model_path or os.environ.get('MULTIEDGE_REID_MODEL', str(ROOT / 'models/vehicle_reid.onnx')))
        self.engine = TrackedReID(lambda: make_reid(self.model_path), normalize512)

    def snapshot(self):
        return self.engine.snapshot()

    def extract(self, image):
        try:
            return self.engine.extract(image)
        except Exception as exc:
            raise ReidUnavailable('Receiver Re-ID model unavailable or inference failed; check model and OpenVINO') from exc


@edge_timed('payload_decode')
def decode_payload(payload, receiver):
    p = payload.model_dump(exclude_none=True) if isinstance(payload, SharingPayload) else SharingPayload(**payload).model_dump(exclude_none=True)
    raw = base64.b64decode(p['data'], validate=True)
    mode = p['mode']
    reid_ms = 0.0
    if mode == 'float32':
        if len(raw) != 2048:
            raise ValueError('Invalid Float32 byte length')
        # Validate before existing codec normalization.
        normalize512(np.frombuffer(raw, dtype='<f4'))
        feature = codec.decode_float32(p)
    elif mode == 'int8':
        scale = p.get('scale')
        if len(raw) != 512 or scale is None or not math.isfinite(scale) or not 0 < scale <= 1:
            raise ValueError('Invalid Int8 length or scale')
        feature = codec.decode_int8(p)
    else:
        if not raw.startswith(b'\xff\xd8'):
            raise ValueError('Invalid JPEG signature')
        if 'quality' in p and not 1 <= p['quality'] <= 100:
            raise ValueError('Invalid JPEG quality')
        image = codec.decode_jpeg(p)
        if image.size > 12_000_000:
            raise ValueError('Decoded crop too large')
        start = time.perf_counter()
        feature = receiver.extract(image)
        reid_ms = (time.perf_counter() - start) * 1000
    return normalize512(feature), reid_ms


def install_multimode_route(app, legacy_receive, legacy_message, camera, receiver=None):
    """Register an additional endpoint; existing matching and registry stay unchanged."""
    receiver = receiver or ReceiverReID()

    @app.post('/handoff/multi')
    @edge_timed('receiver_endpoint')
    def receive_multi(msg: MultiHandoffMessage):
        if msg.target_camera != camera:
            raise HTTPException(400, 'Wrong target camera')
        if not math.isfinite(msg.event_time) or not math.isfinite(msg.valid_until) or msg.valid_until < msg.event_time:
            raise HTTPException(400, 'Invalid event time range')
        start = time.perf_counter()
        try:
            feature, reid_ms = decode_payload(msg.payload, receiver)
        except ReidUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        except (ValueError, TypeError, OverflowError, cv2.error) as exc:
            raise HTTPException(400, 'Invalid sharing payload') from exc
        # Internal conversion only: no Float32 bytes are sent over the network here.
        legacy = legacy_message(**msg.model_dump(exclude={'payload'}), embedding_b64=base64.b64encode(feature.astype('<f4').tobytes()).decode('ascii'))
        result = legacy_receive(legacy)
        return {**result, 'mode': msg.payload.mode, 'receiver_reid_ms': reid_ms,
                'receiver_processing_ms': (time.perf_counter() - start) * 1000}


@edge_timed('peer_send')
def send_multimode_handoff(source_camera, target_camera, global_id, event_time, *, mode, peer_url, embedding=None, crop=None, quality=75, ttl=15.0, timeout=30.0):
    """Send one chosen representation; JPEG never invokes source Re-ID here."""
    if not math.isfinite(event_time) or not math.isfinite(ttl) or ttl < 0:
        raise ValueError('Invalid event time/TTL')
    start = time.perf_counter()
    payload = make_payload(mode, embedding=embedding, crop=crop, quality=quality)
    encode_ms = (time.perf_counter() - start) * 1000
    message = dict(event_id=str(uuid.uuid4()), source_camera=source_camera, target_camera=target_camera, global_id=global_id, event_time=float(event_time), valid_until=float(event_time + ttl), payload=payload)
    request = requests.Request('POST', peer_url.rstrip('/') + '/handoff/multi', json=message).prepare()
    start = time.perf_counter()
    with requests.Session() as session:
        response = session.send(request, timeout=timeout)
    elapsed = (time.perf_counter() - start) * 1000
    response.raise_for_status()
    return dict(event_id=message['event_id'], target_camera=target_camera, mode=mode,
                payload_bytes=len(request.body), encode_ms=encode_ms,
                request_rtt_ms=elapsed, response=response.json())
