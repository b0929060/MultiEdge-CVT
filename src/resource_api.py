"""Read-only periodic metrics API for one Edge server (one worker)."""
from __future__ import annotations

import copy
import json
import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import HTTPException
from src.resource_monitor import ResourceMonitor, probe_peer, utc_now

LOG = logging.getLogger(__name__)


def cgroup_directory():
    """Linux cgroup v2, including private container cgroup namespaces."""
    root = Path('/sys/fs/cgroup')
    try:
        relative = next(s.split(':', 2)[2] for s in Path('/proc/self/cgroup').read_text().splitlines() if s.startswith('0::'))
        path = root / relative.lstrip('/')
        return path if (path / 'cpu.stat').is_file() else None
    except (OSError, StopIteration, IndexError):
        return None


def read_limits(path):
    cpu = memory = None
    if path is not None:
        try:
            quota, period = (path / 'cpu.max').read_text().split()
            if quota != 'max':
                cpu = int(quota) / int(period)
        except (OSError, ValueError, ZeroDivisionError):
            pass
        try:
            value = (path / 'memory.max').read_text().strip()
            if value != 'max':
                memory = int(value)
        except (OSError, ValueError):
            pass
    return cpu, memory


class CgroupSampler:
    def __init__(self, path):
        self.path = path
        self.previous = None

    def sample(self):
        if self.path is None:
            return None
        try:
            stats = dict(line.split() for line in (self.path / 'cpu.stat').read_text().splitlines())
            used = int(stats['usage_usec']) / 1e6
            mem = int((self.path / 'memory.current').read_text())
            now = time.monotonic()
            cpu, limit = read_limits(self.path)
            pct = None
            if self.previous is not None:
                t, u = self.previous
                if now > t and used >= u:
                    pct = 100 * (used - u) / (now - t)
            self.previous = now, used
            return {'scope': 'cgroup_v2', 'cpu_percent_one_core': pct,
                    'cpu_quota_cores': cpu, 'cpu_quota_percent': pct / cpu if pct is not None and cpu else None,
                    'memory_current_bytes': mem, 'memory_limit_bytes': limit,
                    'memory_limit_percent': 100 * mem / limit if limit else None}
        except (OSError, KeyError, ValueError):
            return None


class ResourceService:
    def __init__(self, camera, peers=None, *, interval=1.0, peer_interval=2.0, cgroup_path=None, workload=None):
        self.camera = camera
        self.workload = workload
        self.peers = dict(peers or {})
        self.interval, self.peer_interval = interval, peer_interval
        if interval <= 0 or peer_interval <= 0:
            raise ValueError('sampling intervals must be positive')
        path = cgroup_directory() if cgroup_path is None else cgroup_path
        cores, memory = read_limits(path)
        self.monitor = ResourceMonitor(camera, cpu_capacity_cores=cores, memory_budget_bytes=memory)
        self.cgroup = CgroupSampler(path)
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.threads = []
        self.local = None
        self.peer_data = {}

    def _sample(self):
        workload = self.workload.snapshot() if self.workload is not None else None
        queue_depth = workload['queue_depth'] if workload is not None else None
        data = {'process': self.monitor.sample(queue_depth=queue_depth), 'container': self.cgroup.sample(),
                'reid': workload}
        with self.lock:
            self.local = (time.monotonic(), data)

    def _peer(self, camera, base):
        data = probe_peer(camera, base.rstrip('/') + '/health', timeout_s=1.5)
        # Bandwidth is intentionally unknown; tc configuration is not a measurement.
        with self.lock:
            self.peer_data[camera] = (time.monotonic(), data)

    def _loop(self, action, interval):
        while not self.stop_event.is_set():
            try:
                action()
            except Exception:
                LOG.exception('Resource sampling failed')
            self.stop_event.wait(interval)

    def start(self):
        if self.threads:
            return
        self.stop_event.clear()
        self._sample()
        jobs = [(self._sample, self.interval)]
        jobs += [(lambda c=c, u=u: self._peer(c, u), self.peer_interval) for c, u in self.peers.items()]
        for action, interval in jobs:
            thread = threading.Thread(target=self._loop, args=(action, interval), daemon=True)
            self.threads.append(thread)
            thread.start()

    def stop(self):
        self.stop_event.set()
        for thread in self.threads:
            thread.join(timeout=3)
        self.threads.clear()

    def snapshot(self):
        with self.lock:
            if self.local is None:
                raise HTTPException(503, 'Resource sampling not ready')
            now = time.monotonic()
            t, data = self.local
            out = copy.deepcopy(data)
            out.update(camera=self.camera, served_at_utc=utc_now(), sample_age_s=now-t,
                       stale=now-t > 5, peers={})
            for camera in self.peers:
                record = self.peer_data.get(camera)
                if record is None:
                    out['peers'][camera] = {'camera': camera, 'http_healthy': None, 'stale': True}
                else:
                    t, data = record
                    out['peers'][camera] = dict(data, sample_age_s=now-t, stale=now-t > 5)
            return out


def install_resource_api(app, camera, workload=None):
    peers = json.loads(os.getenv('EDGE_PEERS_JSON', '{}'))
    if not isinstance(peers, dict) or any(not isinstance(k, str) or not isinstance(v, str) or not v.startswith(('http://','https://')) for k,v in peers.items()):
        raise ValueError('EDGE_PEERS_JSON must map camera names to HTTP URLs')
    peers.pop(camera, None)
    service = ResourceService(camera, peers, workload=workload)
    previous_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application):
        async with previous_lifespan(application) as state:
            service.start()
            try:
                yield state
            finally:
                service.stop()

    app.router.lifespan_context = lifespan
    app.add_api_route('/resources', service.snapshot, methods=['GET'])
    return service
