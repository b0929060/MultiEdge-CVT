# Stage 5.2b — Source Embedding Reuse

## Goal and scope

Reduce duplicated Source Re-ID in one `TrackingIntegration.source()` call. Stage 5.2a found 319 source calls in 167 groups (152 candidates) and 917 target-local calls in the S02 development window. The previous result is a candidate upper bound, not a measured saving. Target extraction and RPC remain separate optimization tasks.

This implementation is opt-in: set the **host process** environment variable `MULTIEDGE_SOURCE_REUSE=1`; unset or `0` means OFF. It is captured when the adapter is created. No changes to CLI scheduling, Camera Selection, resource policy thresholds, transport encoding, target identity matching or Docker resource limits. Not exposed as a Dashboard setting; use CLI for controlled tests. Close Dashboard and all tracking jobs before building/testing.

## Data path and safeguards

1. Host `source()` continues to create its PNG body once and dispatch selected targets sequentially. With reuse enabled it attaches a new UUID (32 hex chars) to the body for that invocation only. No retry, no extra sharing.
2. `/handoff/adaptive` accepts the optional `reuse_group` field on the local-only API. Existing clients without the field remain OFF. The preflight capability endpoint is loopback-only, relayed through the existing path whitelist; ON rejects stale images before resetting experiment state or dispatching handoffs.
3. `GroupEmbedding` is owned by one `install_adaptive_api()` instance, serialized by its existing policy lock. Exactly one group's embedding is retained. A request key uses UUID, global ID, exact event time, SHA-256 of the PNG base64 string. Hit also requires an unchanged loaded worker model object, distinct target, and monotonic age <=30 s. This is a wall-clock safety bound, not the receiver feature TTL. Different groups, missing tokens, duplicate target (disables reuse in that group), mismatched inputs, exceptions or unconfirmed delivery prevent stale reuse. No cross-frame or cross-run cache; a new token is generated on every host source call. Same model object is the assumption of the existing immutable worker deployment; hot-swapping weights in place is not supported. No automatic delivery deduplication or retry.
4. Policy still receives the original capabilities; `cached_embedding` is deliberately **not** set from this internal cache. Only after Float32/Int8 is chosen does dispatch request the raw source embedding. A miss runs the real counted extractor; a hit returns a copy of the prior raw vector. JPEG and Defer do not invoke the provider. Int8 quantization and Float32 encoding are still separate for each target.
5. Host validates new response fields and actual extraction accounting. For accepted Float32/Int8, `source_reid_calls + source_embedding_reuse_hits == 1`; JPEG/Defer both zero. `source_reid_ms` is actual extraction time, zero for cache hits. Failed/unknown delivery is not retried. Counter semantics are **actual source extractor calls**, not handoff count. Legacy OFF replies are accepted; ON needs protocol support. Target-local/receiver JPEG inference semantics are unchanged.

Live resource snapshots may differ because fewer extractions affect resource load and timing. Independent decisions remain live; exact sharing mode or timing equivalence is not guaranteed by construction. Fixed GT and event parity are evaluated offline.

## Installation

Use branch `feature/performance-optimization`, clean tracked working tree after Stage 5.2a. Extract ZIP root into repo (new files only). `python scripts/install_source_embedding_reuse.py` dry run, then `python scripts/install_source_embedding_reuse.py --apply`. Installer checks branch, tracked state, HEAD content and unique anchors; all edits planned before writes. If mismatch, stop; provide actual source. Do not force. Remove installer only after acceptance. Modified files: `src/adaptive_runtime.py`, `src/adaptive_api.py`, `src/tracking_integration.py`, `scripts/tracking_rpc.py`, `Dockerfile`. New files: `src/source_embedding_reuse.py`, `scripts/compare_source_embedding_reuse.py`, `scripts/smoke_test_source_embedding_reuse.py`, this doc. No modification to `scripts/track_multicam_online.py` or scheduler.

```powershell
$env:MULTIEDGE_SOURCE_REUSE = '0'
python scripts/smoke_test_source_embedding_reuse.py
python scripts/smoke_test_tracking_integration.py
python scripts/smoke_test_camera_selection.py
python scripts/smoke_test_active_camera_selection.py
python scripts/smoke_test_performance_profiling.py
python scripts/smoke_test_handoff_gt.py
```

New smoke uses FastAPI/Pydantic (same API dependencies as Edge) and NumPy/OpenCV. If missing on host, install the corresponding FastAPI version from the project's `docker/requirements-edge.txt` (avoid changing unrelated packages); this is test-only. Synthetic fresh monitor and transport fixtures, not actual ONNX benchmarks. Full real validation follows.

Because Edge code is baked into Docker images, rebuild once and recreate all three containers with the **same** Compose files:

```powershell
$compose = @('-f','docker-compose.yml','-f','docker-compose.netem.yml','-f','docker-compose.monitor.yml','-f','docker-compose.reid.yml')
docker compose @compose up -d --build --force-recreate
if ($LASTEXITCODE -ne 0) { throw 'Docker build/start failed' }
docker compose @compose ps
python scripts/network_emulation.py clear
python scripts/network_emulation.py show
```

Check actual protocol in source container (not a public endpoint):

```powershell
docker compose @compose exec -T edge-c007 python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/handoff/reuse-capability').read().decode())"
```

Expected `{"camera":"c007","protocol":"source-group-v1"}`. Wait for health to be ready; verify all three health APIs. No image rebuild between OFF and ON.

## Paired development test

Both use same modified code/images, fixed interval, Active Selection, same S02 model/GT, netem clear, preview and dashboard OFF, benchmark ON. Do not start a concurrent CLI/Dashboard job; existing adapter resets identities on startup. Run at least one OFF/ON pair for functional acceptance, later alternate repeated runs for timing claims.

```powershell
$model = 'results/spatiotemporal/S02_train_000_130_official/camera_model.json'
$fixed = 'results/camera_selection/S02_145_195_fixed.json'
if (!(Test-Path $model) -or !(Test-Path $fixed)) { throw 'Missing model or fixed GT' }
$trackingArgs = @('--adaptive','--benchmark','--start','145','--end','195','--offset7','0','--reid-interval','10','--camera-selection','active','--camera-model',$model)
$env:MULTIEDGE_SOURCE_REUSE = '0'
python scripts/track_multicam_online.py @trackingArgs
if ($LASTEXITCODE -ne 0) { throw 'OFF run failed' }
$off = Get-ChildItem results/adaptive_tracking -Directory | Sort-Object Name -Descending | Select-Object -First 1
Get-Content (Join-Path $off.FullName 'adaptive_summary.json')
$env:MULTIEDGE_SOURCE_REUSE = '1'
try {
    python scripts/track_multicam_online.py @trackingArgs
    if ($LASTEXITCODE -ne 0) { throw 'ON run failed' }
} finally { Remove-Item Env:MULTIEDGE_SOURCE_REUSE -ErrorAction SilentlyContinue }
$on = Get-ChildItem results/adaptive_tracking -Directory | Sort-Object Name -Descending | Select-Object -First 1
Get-Content (Join-Path $on.FullName 'adaptive_summary.json')
```

Confirm selected directories are distinct and match terminal `Results saved to`. Expected OFF 319 source calls/0 hits, ON ideally 167 calls/152 hits, both 319 handoffs/917 target calls, 1,502 frames. These are predictions for unchanged dispatch and all-Float32 conditions. Actual values depend on decisions and eligibility.

```powershell
python scripts/compare_source_embedding_reuse.py --off-run $off.FullName --on-run $on.FullName --fixed $fixed --output results/performance_profiling/stage52b_comparison
```

Output directory must not exist. `comparison_summary.json` uses existing `analyze_performance`, `accounting`, and `evaluate_fixed`. Validates token provenance, actual hits/calls, GT hashes and same settings, compares normalized match-event source camera/frame/local identity instead of random event ID. Strict parity checks tracks CSV, frame counts, dispatch mode/outcomes, target counts, payload byte totals, match event identity and recovered fixed GT sets. No match similarity bitwise equivalence claim. Gate exit 2 writes report for investigation; exit 1 indicates invalid comparison. `development_parity_pass` is a development gate, not proof of generalization, exact embedding equality or full MTMC accuracy. If strict tracking/identity parity fails, inspect before committing; don't relax silently. Run `evaluate_handoff_gt.py` separately if detailed old GT CSV needed. Existing analyzer's candidate bound on ON reflects remaining extraction duplicates; the new comparator reports actual hits and reduction separately.

## Acceptance and collaboration

- All smoke tests pass; real capability checks pass; OFF/ON metadata match and real ON hits > 0, extraction reduction equals hits for unchanged mode/dispatch; no extra JPEG/Defer source inference.
- Preserve fixed GT first/any identities and normalized matches; compare per-route counts and bytes. If live modes differ, record and investigate rather than altering policy to match a target number.
- Timing pair is preliminary; no guaranteed wall-time improvement. HTTP body bytes describe edge-to-edge payload, not wire bytes or Host request overhead (new UUID adds Host request metadata).
- Remove temporary installer; stage only 9 formal files (five modified, four new); no `results/` or models/datasets. Commit on `feature/performance-optimization` only after actual acceptance. Coordinate the small Host adapter request/accounting changes with `feature/predictive-handoff`; do not merge or force push prematurely. Subsequent work: Edge-side timing, then Target Re-ID optimization.
