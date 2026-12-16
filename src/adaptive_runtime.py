"""Live /resources -> policy -> multi-mode transport adapter (single caller).
Bandwidth is supplied by experiment controller, never inferred from RTT.
"""
from __future__ import annotations

from src.edge_timing import timed as edge_timed, span as edge_span, note_ms as edge_note_ms, EdgeTimingMiddleware
from src.resource_snapshot_cache import SourceResourceCache, resource_handoff
import json
import math
from pathlib import Path
from datetime import datetime, timezone
import time
from urllib.request import build_opener, ProxyHandler

from src.sharing_policy import Capabilities, PolicyConfig, decide_sharing, dispatch_decision, _fresh


class AdaptiveRuntime:
    def __init__(self, source_camera, source_url, peers, *, config=None, log_path=None, timeout=3.0, send=None):
        self.source_camera = source_camera
        self.source_url = source_url.rstrip('/')
        self.peers = dict(peers)
        self.config = config or PolicyConfig()
        self.log_path = Path(log_path) if log_path else None
        self.timeout = timeout
        self.send = send
        self.previous = {}
        self.opener = build_opener(ProxyHandler({}))
        self.resource_cache = SourceResourceCache()

    @edge_timed('resource_fetch')
    def _fetch(self, url, camera):
        with self.opener.open(url.rstrip('/') + '/resources', timeout=self.timeout) as response:
            data = json.load(response)
        if not isinstance(data, dict) or data.get('camera') != camera or data.get('stale') is not False:
            raise ValueError('wrong camera or stale resource snapshot')
        process = data.get('process')
        if not isinstance(process, dict) or process.get('camera') != camera:
            raise ValueError('invalid process snapshot')
        return data

    @edge_timed('decision_log')
    def _record(self, row):
        if self.log_path is not None:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open('a', encoding='utf-8') as f:
                f.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + '\n')

    @edge_timed('runtime_handoff')
    @resource_handoff
    def handoff(self, target_camera, global_id, event_time, *, bandwidth_mbps=None,
                crop=None, cached_embedding=None, extract_embedding=None,
                receiver_reid_ready=False, require_float32=False, quality=75, ttl=15.0,
                live_readiness=False, reuse_embedding=None, reuse_group=None):
        if target_camera not in self.peers or target_camera == self.source_camera:
            raise ValueError('unknown target camera')
        if bandwidth_mbps is not None and (isinstance(bandwidth_mbps, bool) or not isinstance(bandwidth_mbps, (int, float)) or not math.isfinite(bandwidth_mbps) or bandwidth_mbps <= 0):
            raise ValueError('bandwidth_mbps must be positive or None')
        source = receiver = link = None
        source_ready = extract_embedding is not None
        if live_readiness:
            source_ready = receiver_reid_ready = False
        errors = []
        try:
            local = self.resource_cache.fetch_source(self._fetch, self.source_url, self.source_camera, target_camera, self.config.max_age_s)
            source = local['process']
            if live_readiness:
                source_ready = extract_embedding is not None and (local.get('reid') or {}).get('model_ready') is True
            probe = local.get('peers', {}).get(target_camera)
            if isinstance(probe, dict) and probe.get('camera') == target_camera and probe.get('stale') is False:
                link = dict(probe, configured_bandwidth_mbps=bandwidth_mbps)
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            errors.append('source: ' + str(exc))
        try:
            remote = self.resource_cache.fetch_receiver(self._fetch, self.peers[target_camera], target_camera)
            receiver = remote['process']
            if live_readiness:
                receiver_reid_ready = (remote.get('reid') or {}).get('model_ready') is True
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            errors.append('receiver: ' + str(exc))
            # A failed direct request overrides a previously successful cached health probe.
            link = None
        if live_readiness:
            now = datetime.now(timezone.utc)
            source_ready = source_ready and _fresh(source, now, self.config.max_age_s)
            receiver_reid_ready = receiver_reid_ready and _fresh(receiver, now, self.config.max_age_s)
        caps = Capabilities(source_ready, receiver_reid_ready,
                            crop is not None, cached_embedding is not None, require_float32)
        with edge_span('policy_decision'):
            decision = decide_sharing(source, receiver, link, capabilities=caps, config=self.config,
                                      previous_mode=self.previous.get(target_camera))
        row = dict(global_id=global_id, event_time=event_time, source_camera=self.source_camera,
                   target_camera=target_camera, bandwidth_source='configured_source_egress' if bandwidth_mbps is not None else 'unknown',
                   decision=decision.as_dict(), monitoring_errors=errors, outcome='deferred', transmission=None,
                   readiness_source='resource_api' if live_readiness else 'caller',
                   source_reid_calls=0, source_reid_ms=0.0,
                    source_reuse_enabled=reuse_embedding is not None, source_reuse_group=reuse_group,
                    source_embedding_reuse_hits=0)
        row["resource_cache"] = self.resource_cache.audit()
        def counted_extract(image):
            row['source_reid_calls'] += 1
            start = time.perf_counter()
            try:
                return extract_embedding(image)
            finally:
                row['source_reid_ms'] += (time.perf_counter() - start) * 1000
        def provide_embedding(image):
            if reuse_embedding is None:
                return counted_extract(image)
            embedding, hit = reuse_embedding(image, counted_extract)
            row['source_embedding_reuse_hits'] += int(hit)
            return embedding
        if decision.mode == 'defer':
            self._record(row)
            return row
        try:
            with edge_span('dispatch'):
                result = dispatch_decision(decision, source_camera=self.source_camera, target_camera=target_camera,
                    global_id=global_id, event_time=event_time, peer_url=self.peers[target_camera], crop=crop,
                    cached_embedding=cached_embedding, extract_embedding=provide_embedding if extract_embedding is not None else None, send=self.send, quality=quality, ttl=ttl)
            row['transmission'] = result
            ack = result.get('response', {})
            if ack.get('accepted') is True and ack.get('event_id') == result.get('event_id') and ack.get('mode') == decision.mode and ack.get('camera') == target_camera:
                self.previous[target_camera] = decision.mode
                row['outcome'] = 'accepted'
            else:
                row['outcome'] = 'unconfirmed'
        except Exception as exc:
            # No automatic retry: the receiver may already have accepted the request.
            row['outcome'] = 'error_or_unknown_delivery'
            row['error'] = str(exc)
            self._record(row)
            raise
        self._record(row)
        return row
