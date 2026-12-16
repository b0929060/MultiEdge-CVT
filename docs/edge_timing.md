# Stage 5.2c-1 — Edge-side Re-ID Timing

## Scope

Measurement only. Keep `MULTIEDGE_SOURCE_REUSE=1`, Active selection, 145–195 s, interval 10, benchmark, preview off, clear netem. Both runs use the existing Host profiler; only second run enables Edge request-local spans. The first also warms the workers. The profiler refuses unexpected cold calls or extra traffic instead of silently subtracting them. Use dedicated containers; no Dashboard/parallel tracking during the pair. Do not rebuild/restart between runs. Source/target model, policies, scheduling, matching and payloads are unchanged.

The new ASGI middleware captures POST `/reid/local`, `/handoff/adaptive`, `/handoff/multi`, `/match`. No request payload, image, feature, global ID or raw vehicle data is recorded. Each request has its own context (including synchronous FastAPI thread execution). Logs use a unique session token, stored inside each container in `/tmp/multiedge-edge-timing-v1`. Marker absent means no samples. The controller removes its marker in `finally`, never takes over another marker. If forcibly killed, stop only the known session using `docker compose ... exec -T edge-c007 python -m src.edge_timing stop <session>` (repeat for each camera); don't delete another experiment's marker. Raw JSONL remains in container until recreation. Copy results before rebuild.

## Timing boundaries

- ASGI total: middleware entry to application return, not socket-to-socket network RTT. Response-start time includes body parsing, validation, framework scheduling, handler and encoding before start. ASGI unattributed = total minus root instrumented spans, not isolated JSON or serialization time.
- `worker_queue_wait`: existing TrackedReID queue wait until admission (includes state bookkeeping), not FastAPI thread pool wait. `worker_extract` contains it and model extraction/validation. `model_load` should be absent in warm runs.
- `model_extract` contains `preprocess`, `model_inference` (synchronous OpenVINO compiled callable), and `postprocess` (flatten, norm, validation, output conversion). `worker_model_and_validation` also includes existing outer validation.
- `png_decode` includes base64, PNG checks and OpenCV decode. `payload_decode` covers receiver payload work, including JPEG inference if applicable. Acceptance analyzer currently validates accepted Float32 only; other modes are logged but require separately designed accounting.
- `runtime_handoff` contains two `resource_fetch` calls, `policy_decision`, `dispatch`, `decision_log`; resource fetch means HTTP request + parsing, not isolated sampling. `reuse_prepare` covers group/crop checks; `reuse_provider` is inclusive of the actual extraction on misses. Its exclusive timing subtracts instrumented extraction children.
- `peer_send` includes payload encoding and remote receiver processing; `/handoff/multi` runs in another container and is nested in this path. Never sum all Edge endpoint totals as wall time.
- Host RPC minus server ASGI total compares same endpoint/camera/count, not per-request clock alignment or pure network latency. Includes relay, scheduling, transport and measurement scope differences; retain signed residual.

## Install and run

Extract at repository root on `feature/performance-optimization`; dry run `python scripts/install_edge_timing.py`, then `--apply` if successful. New files are added, existing files patched only if clean and expected AST anchors present. Do not commit installer. Run `python scripts/smoke_test_edge_timing.py --analyzer-only` and the existing source reuse and profiling smoke tests on Host. Rebuild all three containers, then run `docker compose ... exec -T edge-c007 python scripts/smoke_test_edge_timing.py` (the installer copies the smoke test into the image); this uses a fake compiled model, not real weights. Clear netem. Both runs set `MULTIEDGE_SOURCE_REUSE=1`.

```
python scripts/run_profiled_tracking.py -- --adaptive --benchmark --start 145 --end 195 --offset7 0 --reid-interval 10 --camera-selection active --camera-model results/spatiotemporal/S02_train_000_130_official/camera_model.json
python scripts/run_edge_profiled_tracking.py -- --adaptive --benchmark --start 145 --end 195 --offset7 0 --reid-interval 10 --camera-selection active --camera-model results/spatiotemporal/S02_train_000_130_official/camera_model.json
python scripts/analyze_edge_timing.py --baseline <first run> --profiled <second run> --fixed results/camera_selection/S02_145_195_fixed.json --output results/performance_profiling/stage52c1_pair
```

Use exact successful directories printed by tracking. `host_profile.json` in both; `edge_timing/manifest.json` + three camera JSONL in second. Analyzer produces `edge_timing_summary.json`, `edge_phases.csv`; verifies endpoint counts, worker/model stages, matching events and fixed GT. Expected under current development baseline: 319 source adaptive requests, 167 source model calls, 152 reuse hits, 328/589 target local and match requests, 152/167 receiver multi requests, 638 resource fetches on c007, 1084 actual model invocations overall. Actual results may differ due to live policy/resource behavior; investigate, don't force counts. No claim of causal timing gains; no full MTMC accuracy claim. `ASGI_unattributed` is residual. Timing overhead exists. Final performance tests use profiling off and repeated runs.
