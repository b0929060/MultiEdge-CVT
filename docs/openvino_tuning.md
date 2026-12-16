# Stage 5.2c-2a — OpenVINO CPU inference tuning

The previous instrumented S02 development run measured 35.925 s in target model inference (77.47% of target RPC); c009 inference p50 12.44 ms and p95 171.00 ms. This stage tests scheduling configuration, not a new Re-ID algorithm. Keep the original model, FP32 sharing, tracking settings, camera selection, source reuse, and fixed handoff schedule. No host scheduler changes.

## Profiles

`MULTIEDGE_OV_PROFILE` accepts `auto`, `t1`, `t2`, `t4`. Auto uses the original two-argument `compile_model(model, 'CPU')`. Others pass `INFERENCE_NUM_THREADS=1/2/4` and `NUM_STREAMS=1`. No explicit precision/hint change. This compares a thread/stream configuration bundle against auto; comparison among t1/t2/t4 isolates requested thread limit with streams fixed. Threads are not dedicated cores. Readback from the actual server compiled model must agree with requested explicit values. A property error is recorded, not silently replaced. Precision and performance hint must be readable and equal for strict parity. The report also stores ONNX SHA-256, OpenVINO version, visible CPUs, affinity and cgroup CPU limits. A report is written once at model compilation, outside tracking timing, in `/tmp/multiedge_ov_compiled.json` in the Compose real-model profile. Default non-Compose users have no report side effect unless explicitly enabled.

## Install

Stop Dashboard/Tracking; clean `feature/performance-optimization` after Stage 5.2c-1. Unpack at repo root. `python scripts/install_openvino_tuning.py` then `python scripts/install_openvino_tuning.py --apply`. Installer touches only reid.py, Dockerfile, docker-compose.reid.yml, checks HEAD and anchors, preserves original Git line endings. Never apply twice. Run `python scripts/smoke_test_openvino_tuning.py`, `python scripts/smoke_test_edge_timing.py --analyzer-only`, and previous reuse/host regression. Build once using the existing four-file compose stack. Set `$env:MULTIEDGE_OV_PROFILE='auto'` before build. Run `docker compose @compose exec -T edge-c007 python scripts/smoke_test_openvino_tuning.py --real` for actual mounted ONNX compilation on the real CPU plugin; runs all profiles on a deterministic synthetic input, checks effective properties, output cosine >= .99999 and precision readback. It is not a dataset accuracy test. Does not overwrite the live server report. Do not run any other tracking while screening.

## Screening

Use the same CLI as Stage 5.2c-1. Example PowerShell:

```powershell
$model = 'results/spatiotemporal/S02_train_000_130_official/camera_model.json'
$fixed = 'results/camera_selection/S02_145_195_fixed.json'
$trackingArgs = @('--adaptive','--benchmark','--start','145','--end','195','--offset7','0','--reid-interval','10','--camera-selection','active','--camera-model',$model)
$matrix = "results/performance_profiling/stage52c2a_matrix_$(Get-Date -Format yyyyMMdd_HHmmss)"
python scripts/run_openvino_tuning.py --profiles auto t1 t2 t4 --output $matrix -- @trackingArgs
$comparison = "${matrix}_analysis"
python scripts/compare_openvino_tuning.py --matrix $matrix --fixed $fixed --output $comparison
```

Each configuration recreates all three containers with the same built images (no rebuild), clears netem, runs existing readiness warm-up and five extra fixed warm-up requests per camera before profiling starts. It records actual compiled config before/after and container/image identity; the prior host+edge profiler handles session cleanup. Uses the same existing host preflight reset. The matrix manifest is updated after each success and marked complete only at the end. Failed runs are preserved, no blind retry. Host environment is restored, but the containers remain at last attempted profile. For recovery and final restore, explicitly use `$env:MULTIEDGE_OV_PROFILE='auto'; docker compose @compose up -d --no-build --force-recreate --wait; python scripts/network_emulation.py clear` then remove env variable if desired. Default remains auto; do not deploy a winner yet.

Outputs: matrix.json; each run/openvino_tuning.json, host_profile.json and edge_timing; analysis/openvino_tuning_summary.json and openvino_tuning_overview.csv. Comparison reuses Stage 5.2c-1 telemetry validation, fixed GT and normalized route/match keys. It checks same runtime/precision/hint, all prior parity gates and model count. Only accepted Float32 runs currently supported; do not force a policy mode if resource changes. If comparison exits 2, output is saved, inspect failing gates. If it exits 1, a structural/telemetry/config error prevented analysis. Do not select a failed profile. A profile with identical event outcomes can still have numerical embedding differences. P95 is per run, median across runs for repeated screens. A screening winner is only a candidate; verify with repeated alternating Auto/candidate measurements and uninstrumented final benchmark later. Single pair time differences do not establish causality. Three containers share one workstation, and thread count does not establish actual core occupancy. Restore auto when finished. Keep results untracked; remove installer only after acceptance.
