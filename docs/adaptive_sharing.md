# Adaptive information sharing — Stage 1

Run from the repository root:

```powershell
python scripts/smoke_test_sharing_policy.py
```

No external dependency, Docker, dataset, or model is needed for the standalone policy tests. The synthetic snapshots use the existing ResourceMonitor.sample() and probe_peer() keys. The dispatch tests use injected callbacks, not a real server.

## Policy

`src/sharing_policy.py` accepts source/receiver process snapshots and a peer probe; load `configs/sharing_policy.json` using `PolicyConfig.from_json`. Defaults are initial experiment parameters, **not calibrated optimum thresholds**. Process CPU percentages are relative to explicitly configured core budgets, not whole-container utilization. Memory is receiver process RSS as a percentage of configured budget. Queue values must be supplied by the caller. Bandwidth is a configured Mbps profile, not measured throughput. Probe latency is HTTP request-to-response-header time. Use UTC wall-clock timestamps for freshness, not video event time. Clocks should be synchronized for distributed deployments.

A fresh healthy peer is required; otherwise defer. A requested full-precision override takes precedence over bandwidth. Low bandwidth favors Int8; JPEG requires a crop, known receiver-model readiness, low receiver CPU/memory/queue, sufficient bandwidth and low probe delay, and either source overload or unavailable source inference. If an embedding is already cached, avoid redundant JPEG offload. Unknown metrics do not count as idle. Fall back to Float32 when source embedding can be produced, otherwise defer. Threshold hysteresis uses the last **successful** mode per directed peer, kept by the caller (not global state). No automatic retry or reroute is implemented.

| Mode | Initial rules |
| --- | --- |
| Int8 | bandwidth <= 5 Mbps; hold until > 7 Mbps |
| JPEG | bandwidth >= 20 Mbps (hold >= 15); source CPU >= 80% (hold >= 65%) or source queue >= 3; receiver CPU <= 50%, memory <= 75%, queue <= 1; probe <= 50 ms; model ready |
| Float32 | default or explicit precision requirement |
| Defer | stale/unhealthy peer or no eligible representation |

## Integration contract (after feature branches are merged)

```python
from src.sharing_policy import (Capabilities, PolicyConfig, decide_sharing,
                                append_decision, dispatch_decision)

cfg = PolicyConfig.from_json('configs/sharing_policy.json')
# source_snapshot, receiver_snapshot, peer_probe: actual monitor dicts
# readiness flags, crop, event metadata, peer_url: supplied by tracking caller
# previous_successful_mode: caller maintains per (source, receiver)
decision = decide_sharing(source_snapshot, receiver_snapshot, peer_probe,
    capabilities=Capabilities(source_reid_ready, receiver_reid_ready,
                              crop is not None, cached_embedding is not None),
    config=cfg, previous_mode=previous_successful_mode)
append_decision('results/adaptive/decisions.jsonl', decision)
result = dispatch_decision(decision, source_camera='c007', target_camera='c006',
    global_id=global_id, event_time=video_time, peer_url=peer_url,
    crop=crop, cached_embedding=cached_embedding, extract_embedding=source_reid.extract)
# If source_reid is absent, pass extract_embedding=None; JPEG needs no source extractor.
# After a confirmed successful handoff, update the previous-mode state.
# If result is None, handle deferral/expiry; do not count it as successful delivery.
```

`dispatch_decision` calls the Stage 1 `send_multimode_handoff` by default. The policy can be tested on an independent branch without that module installed. Call before source Re-ID, not after. Receiver readiness must mean actual availability of the intended Re-ID model, not just HTTP 200. A deferred or failed handoff requires caller-side deadline/expiry handling and event accounting. JSONL contains decisions, thresholds and metrics, not images or embeddings; log separately actual successful sends, bytes, latency, failures and ground-truth metrics. Use a single writer per file.

## Remaining work

Merge reviewed feature branches; integrate periodic monitoring and receiver status API, actual queue/readiness and directed peer state, tracking/handoff caller, and real model. Test Docker limits and network profiles. Compare fixed Float32, Int8, JPEG and adaptive using identical video events, accuracy/precision/recall/F1, actual serialized bytes, inference time per node, end-to-end handoff delay, deferrals/failures and resource use. Calibrate thresholds on separate data before final evaluation. This stage is not a live adaptive tracking system and synthetic decision tests are not performance results.
