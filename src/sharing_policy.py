"""Rule-based sharing policy using ResourceMonitor/probe_peer snapshot schemas.

No network, model, or mutable global state. The caller owns per-peer previous
mode (last successful transmission), readiness and retry scheduling.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import math
from pathlib import Path
from typing import Mapping


@dataclass(frozen=True)
class PolicyConfig:
    max_age_s: float = 5.0
    low_bandwidth_enter_mbps: float = 5.0
    low_bandwidth_exit_mbps: float = 7.0
    jpeg_bandwidth_enter_mbps: float = 20.0
    jpeg_bandwidth_exit_mbps: float = 15.0
    source_cpu_enter_pct: float = 80.0
    source_cpu_exit_pct: float = 65.0
    source_queue_high: int = 3
    receiver_cpu_max_pct: float = 50.0
    receiver_memory_max_pct: float = 75.0
    receiver_queue_max: int = 1
    jpeg_probe_max_ms: float = 50.0

    def __post_init__(self):
        for k, v in asdict(self).items():
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
                raise ValueError(f'invalid threshold: {k}')
        if not (0 < self.low_bandwidth_enter_mbps < self.low_bandwidth_exit_mbps < self.jpeg_bandwidth_exit_mbps <= self.jpeg_bandwidth_enter_mbps):
            raise ValueError('invalid bandwidth hysteresis')
        if not (0 <= self.source_cpu_exit_pct < self.source_cpu_enter_pct <= 100):
            raise ValueError('invalid source CPU hysteresis')
        if not (0 <= self.receiver_cpu_max_pct <= 100 and 0 <= self.receiver_memory_max_pct <= 100):
            raise ValueError('invalid receiver budget thresholds')
        if self.max_age_s <= 0 or self.jpeg_probe_max_ms <= 0 or self.source_queue_high < 1:
            raise ValueError('invalid age, probe or queue threshold')
        for v in (self.source_queue_high, self.receiver_queue_max):
            if type(v) is not int:
                raise ValueError('queue thresholds must be integers')

    @classmethod
    def from_json(cls, path):
        return cls(**json.loads(Path(path).read_text(encoding='utf-8')))


@dataclass(frozen=True)
class Capabilities:
    # Readiness is explicit: neither HTTP 200 nor presence of a crop proves
    # the real model is ready. Caller must supply trustworthy readiness.
    source_reid_ready: bool
    receiver_reid_ready: bool
    crop_available: bool
    embedding_cached: bool = False
    require_float32: bool = False

    def __post_init__(self):
        if any(type(v) is not bool for v in asdict(self).values()):
            raise ValueError('capabilities must be boolean')


@dataclass(frozen=True)
class Decision:
    mode: str  # float32, int8, jpeg, defer
    reason: str
    decided_at_utc: str
    metrics: dict
    thresholds: dict
    capabilities: dict
    previous_mode: str | None

    def as_dict(self):
        return asdict(self)


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


def _fresh(snapshot, now, max_age):
    if not isinstance(snapshot, Mapping):
        return False
    try:
        stamp = datetime.fromisoformat(str(snapshot['sampled_at_utc']).replace('Z', '+00:00'))
        if stamp.tzinfo is None:
            return False
        age = (now - stamp).total_seconds()
        return 0 <= age <= max_age
    except (ValueError, TypeError, KeyError, OverflowError):
        return False


def decide_sharing(source, receiver, link, *, capabilities: Capabilities,
                   config: PolicyConfig | None = None, previous_mode: str | None = None,
                   now: datetime | None = None) -> Decision:
    """Read monitor snapshots; never interpret unknown metrics as zero load.

    Source and receiver percentages are relative to configured process budgets,
    not whole-container utilization. Bandwidth is a configured link profile.
    A fresh successful health probe is required for any transmission.
    """
    cfg = config or PolicyConfig()
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('now must be timezone-aware')
    if previous_mode not in (None, 'float32', 'int8', 'jpeg'):
        raise ValueError('invalid previous successful mode')
    sf, rf, lf = (_fresh(x, now, cfg.max_age_s) for x in (source, receiver, link))
    s, r, l = (x if ok else {} for x, ok in ((source, sf), (receiver, rf), (link, lf)))
    cpu_s = _number(s.get('process_cpu_capacity_percent'))
    cpu_r = _number(r.get('process_cpu_capacity_percent'))
    mem_r = _number(r.get('process_rss_budget_percent'))
    q_s = _number(s.get('queue_depth'))
    q_r = _number(r.get('queue_depth'))
    bw = _number(l.get('configured_bandwidth_mbps'))
    if bw == 0:
        bw = None
    rtt = _number(l.get('http_probe_latency_ms'))
    metrics = dict(source_camera=source.get('camera') if isinstance(source, Mapping) else None,
                   receiver_camera=receiver.get('camera') if isinstance(receiver, Mapping) else None,
                   link_camera=link.get('camera') if isinstance(link, Mapping) else None,
                   source_fresh=sf, receiver_fresh=rf, link_fresh=lf,
                   source_cpu_capacity_pct=cpu_s, receiver_cpu_capacity_pct=cpu_r,
                   receiver_memory_budget_pct=mem_r, source_queue_depth=q_s,
                   receiver_queue_depth=q_r, configured_bandwidth_mbps=bw,
                   http_probe_latency_ms=rtt, http_healthy=l.get('http_healthy') is True)
    def result(mode, reason):
        return Decision(mode, reason, now.isoformat(), metrics, asdict(cfg), asdict(capabilities), previous_mode)
    if not lf or l.get('http_healthy') is not True:
        return result('defer', 'peer_health_unknown_or_unhealthy')
    if metrics['receiver_camera'] and metrics['link_camera'] and metrics['receiver_camera'] != metrics['link_camera']:
        return result('defer', 'peer_snapshot_mismatch')
    can_embed = capabilities.embedding_cached or (capabilities.source_reid_ready and capabilities.crop_available)
    if capabilities.require_float32:
        return result('float32', 'full_precision_required') if can_embed else result('defer', 'full_precision_unavailable')
    low_cut = cfg.low_bandwidth_exit_mbps if previous_mode == 'int8' else cfg.low_bandwidth_enter_mbps
    if bw is not None and bw <= low_cut:
        return result('int8', 'low_bandwidth') if can_embed else result('defer', 'low_bandwidth_embedding_unavailable')
    jpeg_cut = cfg.jpeg_bandwidth_exit_mbps if previous_mode == 'jpeg' else cfg.jpeg_bandwidth_enter_mbps
    source_cut = cfg.source_cpu_exit_pct if previous_mode == 'jpeg' else cfg.source_cpu_enter_pct
    source_busy = (cpu_s is not None and cpu_s >= source_cut) or (q_s is not None and q_s >= cfg.source_queue_high)
    receiver_ok = (cpu_r is not None and cpu_r <= cfg.receiver_cpu_max_pct and
                   mem_r is not None and mem_r <= cfg.receiver_memory_max_pct and
                   q_r is not None and q_r <= cfg.receiver_queue_max)
    jpeg_ok = (not capabilities.embedding_cached and capabilities.crop_available and
               capabilities.receiver_reid_ready and receiver_ok and
               bw is not None and bw >= jpeg_cut and rtt is not None and rtt <= cfg.jpeg_probe_max_ms)
    if jpeg_ok and (source_busy or not can_embed):
        return result('jpeg', 'source_overloaded_offload' if source_busy else 'source_reid_unavailable_offload')
    if not can_embed:
        return result('defer', 'no_safe_representation_available')
    if not sf or not rf or bw is None or cpu_s is None or cpu_r is None or mem_r is None or q_r is None or rtt is None:
        return result('float32', 'conservative_missing_metrics')
    return result('float32', 'cached_embedding' if capabilities.embedding_cached else 'default_full_precision')


def append_decision(path, decision: Decision):
    """Append one JSONL record. Use a single writer per file in experiments."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as f:
        f.write(json.dumps(decision.as_dict(), ensure_ascii=False, allow_nan=False) + '\n')


def dispatch_decision(decision: Decision, *, source_camera, target_camera, global_id,
                      event_time, peer_url, crop=None, cached_embedding=None,
                      extract_embedding=None, send=None, quality=75, ttl=15.0):
    """Optional caller adapter; chooses before inference. No automatic retries.

    `send` defaults to the Stage 1 multi-mode transport, imported lazily so
    this branch is independently testable. An ambiguous HTTP failure is left
    to the caller; blind retries can create duplicate handoffs.
    """
    if decision.mode == 'defer':
        return None
    if decision.mode not in ('float32', 'int8', 'jpeg'):
        raise ValueError('invalid decision mode')
    if decision.metrics.get('source_camera') not in (None, source_camera) or decision.metrics.get('receiver_camera') not in (None, target_camera) or decision.metrics.get('link_camera') not in (None, target_camera):
        raise ValueError('decision cameras do not match dispatch cameras')
    if send is None:
        from src.multi_mode_sharing import send_multimode_handoff
        send = send_multimode_handoff
    kwargs = dict(mode=decision.mode, peer_url=peer_url, quality=quality, ttl=ttl)
    if decision.mode == 'jpeg':
        if crop is None:
            raise ValueError('JPEG requires crop')
        kwargs['crop'] = crop
    else:
        if cached_embedding is None:
            if extract_embedding is None or crop is None:
                raise ValueError('embedding or source extractor and crop required')
            cached_embedding = extract_embedding(crop)
        kwargs['embedding'] = cached_embedding
    return send(source_camera, target_camera, global_id, event_time, **kwargs)
