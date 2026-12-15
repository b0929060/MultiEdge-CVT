# Adaptive sharing — Stage 2 (Docker integration)

Merge the reviewed or pending `feature/multi-mode-sharing` branch into `feature/adaptive-sharing`. The Stage 1 policy is unchanged. Add the following immediately before `USER edgeuser` in Dockerfile:

```dockerfile
COPY src/sharing_policy.py src/adaptive_runtime.py /app/src/
COPY configs/sharing_policy.json /app/configs/
COPY scripts/smoke_test_adaptive_compose.py /app/scripts/
```

Append to `.dockerignore`:

```
!src/sharing_policy.py
!src/adaptive_runtime.py
!configs/
!configs/sharing_policy.json
!scripts/smoke_test_adaptive_compose.py
```

No new dependency or edit to edge_server.py is necessary. Use the existing three Compose files (base, netem, monitor). Run the host fixture test `python scripts/smoke_test_adaptive_runtime.py` and original `python scripts/smoke_test_sharing_policy.py`. Run the Docker smoke test inside edge-c007 after all containers are healthy and periodic peer probes have populated.

```powershell
$compose = @('-f','docker-compose.yml','-f','docker-compose.netem.yml','-f','docker-compose.monitor.yml')
docker compose @compose config --quiet
docker compose @compose up -d --build
python scripts/network_emulation.py clear
docker compose @compose exec -T edge-c007 python scripts/smoke_test_adaptive_compose.py --expect-mode float32
python scripts/network_emulation.py set --edge c007 --delay-ms 20 --rate-mbps 2
docker compose @compose exec -T edge-c007 python scripts/smoke_test_adaptive_compose.py --bandwidth-mbps 2 --expect-mode int8
python scripts/network_emulation.py clear
docker compose @compose stop edge-c009
docker compose @compose exec -T edge-c007 python scripts/smoke_test_adaptive_compose.py --target c009 --expect-mode defer
docker compose @compose start edge-c009
```

Always clear shaping and restore stopped peers even if a test fails. Wait for health and peer sampling after restart. Verify normal Float32 again and run resource API, multi-mode compose and legacy handoff regression tests. Save logs before down/rebuild if needed:

```powershell
docker compose @compose cp edge-c007:/tmp/adaptive_decisions.jsonl ./adaptive_decisions.jsonl
```

Keep logs out of commits. Each JSONL row includes decision inputs, thresholds, reason, bandwidth provenance, outcome, and actual transmitted body bytes and HTTP RTT for sends. HTTP RTT excludes monitoring requests; do not claim end-to-end tracking latency. `--bandwidth-mbps` is the configured c007 egress rate, not independently measured throughput. Always match it to the applied netem setting; omit for unknown rate. Each invocation resets previous-mode state; hysteresis across calls is covered by the host fixture test. Synthetic embeddings validate delivery and identity matching, not real vehicle tracking accuracy.

## Runtime contract

`AdaptiveRuntime.handoff()` obtains the source and receiver `/resources` snapshots and the source's cached directed peer probe. Invalid or unavailable receiver snapshots force defer even if cached health is positive. The existing policy owns freshness and hysteresis. A confirmed accepted response updates per-target previous mode. No automatic retry; a transport exception may mean ambiguous delivery. The caller owns retry/expiry, model readiness, queue data, logging path, and runtime instance lifetime. Use one caller per instance/log; thread safety is not implemented. Model readiness must be supplied by a real inference caller, not derived from a health endpoint.

The Stage 2 driver runs in a separate process inside c007. Process metrics are from the API server, not the driver's inference process. Actual tracking integration needs resource measurements from the inference worker or a calibrated container-wide budget, true queue depth, real model readiness, and a persistent runtime per source. JPEG remains unavailable in the model-free image; the Stage 1 policy verifies callback ordering synthetically. The model-free runtime does not claim actual computation offloading. No new API or real tracking integration in this stage.
