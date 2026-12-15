# Resource monitoring — stage 1

Run from repository root in the existing Python environment:

```powershell
python -m pip install -r requirements-monitor.txt
python scripts/smoke_test_resource_monitor.py
```

`ResourceMonitor(camera, pid=None, cpu_capacity_cores=None, memory_budget_bytes=None)`
measures the current process by default. Keep one instance per monitored process
and call `sample()` periodically (e.g. once per second). First CPU observation
is null; subsequent values are based on CPU-time deltas. A value of 100 means one
logical CPU fully occupied, not the whole host. Budget percentages are derived
from explicitly configured values and may exceed 100. RSS is resident process
memory, not container memory. Process exit/access errors must be handled by the
caller. Pass actual queue depth when available; otherwise it remains null.

`probe_peer(camera, health_url, timeout_s=2, configured_bandwidth_mbps=None)`
measures HTTP request-to-response-header latency, including connection overhead;
it is not ICMP RTT, end-to-end handoff delay or a throughput measurement. HTTP
health represents a successful status code, not application identity validation.
Bandwidth is explicit configuration only. Failed connections give null latency.
Use trusted, configured peer endpoints. Both functions return UTC sample times
for later freshness checks; no background sampling or API endpoint is started.

Next: integrate process sampling in the actual Edge API, track actual queue when
implemented, add container-wide cgroup CPU and memory usage, peer status cache
and staleness, measured throughput or configured network profiles, then integrate
with sharing policy. Windows smoke tests cannot validate container metrics.
