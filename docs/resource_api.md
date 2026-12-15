# Resource Monitoring Stage 2

`GET /resources` returns periodic process metrics, Linux cgroup v2 metrics (or null when unavailable), and per-peer HTTP health probe results. Local CPU/memory sampling is nominally 1 s; each peer has its own worker, with a 2 s wait between probes and 1.5 s HTTP timeout. Ages are computed locally using monotonic time. Samples older than 5 s are marked stale; CPU needs two samples. The existing Handoff API remains unchanged.

`process` is the server PID, not the whole container. `container.memory_current_bytes` includes cgroup-charged memory (not necessarily identical to docker stats working set). `cpu_quota_cores` and `memory_limit_bytes` describe the current cgroup limits, not physical capacity or inherited ancestor limits. The smoke test expects the existing Compose quotas and a Linux cgroup v2 environment.

No real inference task queue exists yet: `queue_depth` is null. HTTP probe latency is not bandwidth. `configured_bandwidth_mbps` remains null until explicit experiment configuration is connected. For a later adaptive controller, query each receiver's own `/resources` for its local resource snapshot; peer fields currently report only health and latency, not remote CPU or memory. Model readiness is not inferred from HTTP health. Do not treat null/stale values as zero.

## Run (PowerShell, project root)

```
docker compose -f docker-compose.yml -f docker-compose.netem.yml -f docker-compose.monitor.yml up -d --build
python scripts/smoke_test_resource_api.py
Invoke-RestMethod http://127.0.0.1:8007/resources | ConvertTo-Json -Depth 6
docker compose -f docker-compose.yml -f docker-compose.netem.yml -f docker-compose.monitor.yml exec -T edge-c007 python scripts/smoke_test_handoff.py --mode compose
```

Do not expose this development API to the public Internet. Compose binds the ports to Windows localhost. No Docker socket or additional privileges are needed for monitoring; NET_ADMIN is for the optional existing network emulation only.
