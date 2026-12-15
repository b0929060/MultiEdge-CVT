# Stage 4.1.1 — startup reliability and operations console

## Installation

Commit/push the validated Stage 4.1 checkpoint first on `feature/dashboard`. Stop the dashboard with Ctrl+C and finish any active tracking experiment. From the repository root extract the release ZIP. Run `git apply --check dashboard_startup_fix.patch`, then `git apply dashboard_startup_fix.patch` if the check succeeds. Run `python scripts/install_startup_fix.py --check` and then `python scripts/install_startup_fix.py` once. Review the Git diff. The guarded installer expects the Stage 3.4 tracking integration anchors and stops on mismatch. No Docker image change or new dependencies. No model weights or datasets in this package.

## Startup lifecycle

The host tracking script creates YOLO/video streams before creating adaptive output. The adapter checks all three Docker relay health endpoints; waits for fresh, idle resource snapshots; runs one local Re-ID warm-up only on cold workers using the existing real fixture if available (otherwise a deterministic probe image); checks valid 512D output and fresh model readiness, and rechecks all nodes. Only then resets the dedicated experiment's identity registries and creates the run directory and log. A failed startup closes relays and exits with a readable error; it does not create an empty run. Warm-up requests use the existing local-only endpoint and are not Handoff or tracking events. Resource counters include warm-ups; per-run counters do not. Warm-up is on tracking startup, not automatic at container boot; cold state is intentionally still available for Stage 3.3 tests. Offline Docker nodes and missing/broken model mounts are not automatically repaired. Snapshot polling is bounded, but HTTP relay calls have their own existing timeout (up to 165s per call); no blind retry on failed/ambiguous inference. Use a dedicated idle experiment environment; do not launch two tracking runs concurrently. Runtime failures after successful initialization may still leave useful partial data, which is retained. Baseline execution remains unchanged.

New adaptive logs record start/end/benchmark and `timing_scope=after_preflight`; elapsed time excludes startup warm-up, reset and the earlier tracker initialization. Do not directly compare with older timing scopes. Measure full wall time separately if needed.

## UI

Graphite operations console, fixed desktop navigation, compact tables, status colors, and responsive layouts. Live resources remain separate from historical run data. Online/ready counts and COLD/STALE/OFFLINE/UNKNOWN labels. Old empty runs are preserved but not selected by default if a usable run exists. Follow latest can be disabled by choosing a historical run. No synthetic data fallback. No network/tracking control or live video yet; these remain Stage 4.2/4.3.

## Tests

`python scripts/smoke_test_startup_fix.py`, `python scripts/smoke_test_tracking_integration.py`, `python scripts/smoke_test_dashboard.py`, and `python -m py_compile scripts/track_multicam_online.py`. The new smoke test uses mock relays and an installer fixture. On the real Windows Docker environment, restart c009, run the original adaptive tracking command without manually warming, and confirm `[Preflight] c009: warming ...` and a final summary. Then stop c009, run again, confirm a readable failure and no new run directory; start c009 and repeat without warming manually. Use `--benchmark` for functionality checks and omit for OpenCV display. Stop Dashboard during controlled performance runs.
