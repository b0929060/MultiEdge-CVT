"""Portable process metrics and explicit peer health probes for Edge nodes.

CPU percent is relative to one logical core; it may exceed 100 for a
multithreaded process. Configured capacity is a budget, not a measured limit.
No host-wide or container-wide statistics are presented as process statistics.
"""
from __future__ import annotations

import math
import os
import threading
import time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

import psutil


def _positive(value, name):
    if value is not None and (not math.isfinite(value) or value <= 0):
        raise ValueError(f"{name} must be positive and finite")
    return value


def utc_now():
    return datetime.now(timezone.utc).isoformat()


class ResourceMonitor:
    """Sample one process. Call sample periodically; first CPU value is None."""

    def __init__(self, camera: str, pid: int | None = None, *,
                 cpu_capacity_cores: float | None = None,
                 memory_budget_bytes: int | None = None):
        self.camera = camera
        self.process = psutil.Process(os.getpid() if pid is None else pid)
        self.cpu_capacity_cores = _positive(cpu_capacity_cores, "cpu_capacity_cores")
        self.memory_budget_bytes = _positive(memory_budget_bytes, "memory_budget_bytes")
        self._previous = None
        self._lock = threading.Lock()

    def sample(self, *, queue_depth: int | None = None) -> dict:
        if queue_depth is not None and (type(queue_depth) is not int or queue_depth < 0):
            raise ValueError("queue_depth must be a nonnegative integer or None")
        with self._lock:
            with self.process.oneshot():
                times = self.process.cpu_times()
                rss = self.process.memory_info().rss
                threads = self.process.num_threads()
            now = time.monotonic()
            used = times.user + times.system
            percent = interval = None
            if self._previous is not None:
                prev_t, prev_cpu = self._previous
                interval = now - prev_t
                if interval > 0 and used >= prev_cpu:
                    percent = 100 * (used - prev_cpu) / interval
            self._previous = (now, used)
            return {
                "camera": self.camera, "sampled_at_utc": utc_now(),
                "scope": "process", "pid": self.process.pid,
                "sample_interval_s": interval,
                "process_cpu_percent_one_core": percent,
                "configured_cpu_capacity_cores": self.cpu_capacity_cores,
                "process_cpu_capacity_percent": (
                    percent / self.cpu_capacity_cores
                    if percent is not None and self.cpu_capacity_cores is not None else None),
                "process_rss_bytes": rss,
                "configured_memory_budget_bytes": self.memory_budget_bytes,
                "process_rss_budget_percent": (
                    100 * rss / self.memory_budget_bytes if self.memory_budget_bytes is not None else None),
                "process_threads": threads, "queue_depth": queue_depth,
            }


def probe_peer(camera: str, health_url: str, *, timeout_s: float = 2.0,
               configured_bandwidth_mbps: float | None = None) -> dict:
    """Measure HTTP request-to-response-header latency, not link bandwidth or ICMP RTT."""
    _positive(timeout_s, "timeout_s")
    _positive(configured_bandwidth_mbps, "configured_bandwidth_mbps")
    if not health_url.startswith(("http://", "https://")):
        raise ValueError("health_url must be http or https")
    opener = build_opener(ProxyHandler({}))
    started = time.perf_counter()
    status = latency = error = None
    try:
        with opener.open(Request(health_url, method="GET"), timeout=timeout_s) as response:
            status = response.status
            latency = (time.perf_counter() - started) * 1000
    except HTTPError as exc:
        status = exc.code
        latency = (time.perf_counter() - started) * 1000
        error = f"HTTP {status}"
        exc.close()
    except (URLError, OSError) as exc:
        error = str(exc)
    return {
        "camera": camera, "sampled_at_utc": utc_now(),
        "http_healthy": status is not None and 200 <= status < 300,
        "http_status": status, "http_probe_latency_ms": latency,
        "configured_bandwidth_mbps": configured_bandwidth_mbps,
        "error": error,
    }
