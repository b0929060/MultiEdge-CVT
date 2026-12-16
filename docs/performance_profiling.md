# Stage 5.2a — Performance Profiling

Scope: read-only offline analysis and opt-in, process-local synchronous host timings. No changes to existing tracking, Docker, selection, Re-ID, cache or sharing implementation. No dependencies added (offline analysis is stdlib; live wrapper uses the existing tracking environment). Predictive Handoff is developed in parallel; this package is for the pre-predictive Stage 5.1.3 baseline only.

## Setup

Start from clean, pushed `feature/camera-selection`, create `feature/performance-optimization` (if it already exists, switch to it instead of recreating it). Extract files at repo root. No installer required. Run `python scripts/smoke_test_performance_profiling.py`.

## 5.2a-1: existing runs

PowerShell, from repo root:

```powershell
python scripts/analyze_performance.py --run-dir `
    results/adaptive_tracking/20261216_154640 `
    results/adaptive_tracking/20261216_154932 `
    results/adaptive_tracking/20261216_161427 `
    --output results/performance_profiling/stage52a_existing
```

Run IDs: CLI Broadcast, CLI Active, Dashboard Active with Web Preview, respectively. Do not compare the preview run as an equivalent benchmark. The analyzer requires completed runs with `adaptive_summary.json`, `adaptive_tracking.jsonl`, `performance.csv`, checks frame keys, source/match counts, modes and outcomes, and does not edit them. An output directory must be new. `run_overview.csv` is a descriptive overview, not an automatic controlled experiment comparison. It does not validate hardware, netem, host load, or prove identical identity assignments. Existing GT evaluation remains the accuracy authority.

## 5.2a-2: host phase timing

Stop Dashboard, preview, and any other tracking or container workload. Start existing Compose services, clear netem, check configuration. Run the ordinary uninstrumented CLI then opt-in wrapper with identical arguments. The wrapper loads the original script using `runpy`, temporarily instruments the imported host adapter functions in that one Python process, restores hooks even on exceptions, and writes `host_profile.json` into the completed run only. Do not run concurrently with another tracking job (shared reset/state).

```powershell
$model = 'results/spatiotemporal/S02_train_000_130_official/camera_model.json'
python scripts/track_multicam_online.py --adaptive --benchmark --start 145 --end 195 --offset7 0 --reid-interval 10 --camera-selection active --camera-model $model
# Record exact completed run ID from console.
python scripts/run_profiled_tracking.py -- --adaptive --benchmark --start 145 --end 195 --offset7 0 --reid-interval 10 --camera-selection active --camera-model $model
# Record exact completed run ID from console. Verify host_profile.json exists.
```

The wrapper checks that actual handoff, target extract and match RPC hook counts match the run summary. It requires benchmark adaptive mode, no web preview. If an exception occurs or hooks fail validation, no successful host profile is written. Original run results may still exist. This is diagnostic instrumentation with overhead; do not treat the instrumented timings as official benchmark measurements. The offline analyzer may read the optional host profile and validates its run identity. Compare the original and profiled logs/summary; equal counts alone are not proof of equal accuracy. For final performance tests repeat controlled uninstrumented runs (at least three, preferably five, alternate order) and retain individual values; no need to repeat all runs now.

### Timing scopes

- `tracking_ms`: combined `model.track()` and CUDA synchronization, not individually measured YOLO/ByteTrack time. All frame sums include the initial frames. The separate `tracking_exclude_first20` matches the per-camera warm-up exclusion in the original summary (all if <=20).
- `decode_ms`: `cap.read()`, not every video preprocessing step.
- `host_roundtrip_ms`: host source Handoff call scope, includes relay/RPC, Edge processing, transport, wait and response, excludes preceding crop PNG creation and subsequent log write. Source server-reported `source_reid_ms` is inside that scope; never add both. Subtraction is not pure network latency or pure overhead. Only nonnegative per-event differences are summarized, with their sample counts.
- `adapter_wall_s`: after preflight (including initial frames and adapter finalization up to summary construction). The printed playback/benchmark wall clock starts after the first frame of each camera. `frames_per_adapter_second` is not the printed Aggregate FPS. `arithmetic_remaining_ms` is only an accounting residual, can be affected by clock boundaries and is not a measured stage.
- `source`, `extract:c006`, `extract:c009`, `match:*`, `due`, `observe_source`, `finish`: inclusive host method time. `source > selector_decide` measures the selector call, `source > png_body` and `extract:* > png_body` include PNG/base64 construction. `... > rpc:*` includes synchronous call; target extract additionally includes result validation/decoding. `... > record` includes log writing. `finish` includes final identities RPC and summary bookkeeping; not part of per-frame loop. Preflight/reset excluded. `exclusive_of_instrumented_children` subtracts measured direct children only, not all descendants separately, and is not CPU time. Never sum inclusive parent and child values. `root_measured_ms_excluding_finish` sums disjoint root-level measured scopes, not all frame processing.
- No server instrumentation in this package. Cannot isolate server inference/queue, network transfer, Resource API or adaptive policy inside one RPC from host time. Need targeted later measurements of those components.
- `http_body_bytes` counts actual logged edge handoff transmission body, not Ethernet traffic or host relay PNG request size.
- Reuse bound counts additional source calls in same `(frame_id,local_id)` group with Float32/Int8 source extraction. This uses the known adapter implementation sharing a crop across targets. It is a candidate upper bound, not proven equivalence or guaranteed savings. JPEG and Defer must not trigger unnecessary source extraction in a later optimization. Failed calls, model/version/placement differences and resource decisions must be checked in the next stage. Do not use this result to modify policy thresholds.

## Outputs and acceptance

`--output` directory contains one `<run>_profile.json` per run, `run_overview.csv`, and `host_phases.csv` (header only if no instrumented runs). Inspect `source_reuse`, `totals`, `route_timing`, `host_profile.phases`. Preserve these files under ignored `results`; commit only scripts and docs. Report run IDs and output files, original and instrumented summary counters, and any failures before committing. Real local Windows/Docker/GPU profiling has not been run by the package author.
