"""Live /resources -> policy -> multi-mode transport adapter (single caller).
Bandwidth is supplied by experiment controller, never inferred from RTT.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from datetime import datetime, timezone
from urllib.request import build_opener, ProxyHandler

from src.sharing_policy import Capabilities, PolicyConfig, decide_sharing, dispatch_decision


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

    def _fetch(self, url, camera):
        with self.opener.open(url.rstrip('/') + '/resources', timeout=self.timeout) as response:
            data = json.load(response)
        if not isinstance(data, dict) or data.get('camera') != camera or data.get('stale') is not False:
            raise ValueError('wrong camera or stale resource snapshot')
        process = data.get('process')
        if not isinstance(process, dict) or process.get('camera') != camera:
            raise ValueError('invalid process snapshot')
        return data

    def _record(self, row):
        if self.log_path is not None:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open('a', encoding='utf-8') as f:
                f.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + '\n')

    def handoff(self, target_camera, global_id, event_time, *, bandwidth_mbps=None,
                crop=None, cached_embedding=None, extract_embedding=None,
                receiver_reid_ready=False, require_float32=False, quality=75, ttl=15.0):
        if target_camera not in self.peers or target_camera == self.source_camera:
            raise ValueError('unknown target camera')
        if bandwidth_mbps is not None and (isinstance(bandwidth_mbps, bool) or not isinstance(bandwidth_mbps, (int, float)) or not math.isfinite(bandwidth_mbps) or bandwidth_mbps <= 0):
            raise ValueError('bandwidth_mbps must be positive or None')
        source = receiver = link = None
        errors = []
        try:
            local = self._fetch(self.source_url, self.source_camera)
            source = local['process']
            probe = local.get('peers', {}).get(target_camera)
            if isinstance(probe, dict) and probe.get('camera') == target_camera and probe.get('stale') is False:
                link = dict(probe, configured_bandwidth_mbps=bandwidth_mbps)
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            errors.append('source: ' + str(exc))
        try:
            receiver = self._fetch(self.peers[target_camera], target_camera)['process']
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            errors.append('receiver: ' + str(exc))
            # A failed direct request overrides a previously successful cached health probe.
            link = None
        caps = Capabilities(extract_embedding is not None, receiver_reid_ready,
                            crop is not None, cached_embedding is not None, require_float32)
        decision = decide_sharing(source, receiver, link, capabilities=caps, config=self.config,
                                  previous_mode=self.previous.get(target_camera))
        row = dict(global_id=global_id, event_time=event_time, source_camera=self.source_camera,
                   target_camera=target_camera, bandwidth_source='configured_source_egress' if bandwidth_mbps is not None else 'unknown',
                   decision=decision.as_dict(), monitoring_errors=errors, outcome='deferred', transmission=None)
        if decision.mode == 'defer':
            self._record(row)
            return row
        try:
            result = dispatch_decision(decision, source_camera=self.source_camera, target_camera=target_camera,
                global_id=global_id, event_time=event_time, peer_url=self.peers[target_camera], crop=crop,
                cached_embedding=cached_embedding, extract_embedding=extract_embedding, send=self.send, quality=quality, ttl=ttl)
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
