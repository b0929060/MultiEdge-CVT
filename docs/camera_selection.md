# Stage 5.1.3a — Shadow Camera Selection

This is an experimental recommendation policy, not active pruning. Broadcast remains default.
The adapter observes c007 detections before the existing Re-ID schedule, using only the last five observed boxes.
No runtime GT, training-pair CSV, target trajectory or future frame is accessed. The actual `self.targets` loop is unchanged.

## Install (PowerShell, from repository root)

Stop any running tracking job and Dashboard. On `feature/camera-selection`, with a clean tracked worktree, extract this ZIP directly into the repository root. It contains only new files, not replacement copies of existing code. If any of these new paths already exists (for example from an earlier Stage 5.1.3a package), stop and inspect before extracting. Run:

```powershell
python scripts/install_camera_selection.py
python scripts/install_camera_selection.py --apply
git diff --check
```

The first command is a dry run. Both commands check the branch, clean tracked files, exact anchors, Python syntax and integrity of the extracted new files. If a check fails, do not force installation. The installer edits only the five existing files in place, preserves newline style, and attempts rollback on write failure. It does not stage or commit. After successful installation, `scripts/install_camera_selection.py` is temporary and can be removed before committing.

## Run (PowerShell, from repository root)

```powershell
python scripts/smoke_test_camera_selection.py
python scripts/smoke_test_tracking_integration.py
python scripts/smoke_test_spatiotemporal_model.py
python scripts/smoke_test_dashboard_control.py
$model = 'results/spatiotemporal/S02_train_000_130_official/camera_model.json'
python scripts/track_multicam_online.py --adaptive --start 145 --end 195 --offset7 0 --reid-interval 10 --benchmark --camera-selection shadow --camera-model $model
# Set $run to the exact directory printed by tracking (not a stale/partial run).
python scripts/evaluate_handoff_gt.py --run-dir $run --iou 0.5
python scripts/analyze_camera_selection.py --run-dir $run
```

The default camera model is the official-clock file above. No model is rebuilt/overwritten. `--camera-selection broadcast` is the default; active mode is intentionally unavailable. The Dashboard controller accepts optional numeric `offset7` (default 0); its UI remains unchanged in this stage. Historical experiments that explicitly specify -8 are not comparable with official-clock runs. Keep earlier results intact.

## Recommendation policy (shadow-v1, fixed initial engineering thresholds)

- Model schema 1, S02, source/targets, clock convention, official/manual offsets, effective offsets, timestamp SHA-256, frame counts, FPS, dimensions, minimum training/evaluation guard (15 s) and route statistics are checked. Invalid/missing models fall back to broadcast and record the error. The validation checks compatibility, not training provenance or data integrity of the GT files; those are not opened online.
- Causal history: last 5 boxes, adjacent observed frame gap <=2, current sample required. Reset after gaps, invalid boxes or wrong source image resolution. Normalize bottom-centre; take median position; direction is dominant displacement with motion threshold .015, consistent with offline feature definition.
- Current and penultimate zones must match the tail median zone; the median must be in the outer third in the observed direction. This is a conservative exit-zone *proxy*, not a learned exit gate or guaranteed future exit. It may be inappropriate for interior or overlapping routes; fallback keeps both targets.
- At each level (route, exit zone, exit zone/direction), both destinations require >=5 eligible source IDs; winner requires >=max(5, model minimum arrival support) arrivals and observed fraction >=.60. Winner-minus-other observed fractions must be >=.25/.35/.50 respectively. The winner must agree across all levels. Any observed arrival for the alternative at either conditional level, including overlap, vetoes narrowing. Prior-only and not-observed are recorded, not true negatives. Prior-only may still be overlapping and relevant; this is precisely a risk to examine in shadow. No TTL gate or predicted arrival time is imposed. No thresholds were fitted to the 145–195 window.
- Fixed single-target configuration is left unchanged. Unknown direction, insufficient/contradictory support, clock mismatch and ambiguous geometry all cause fallback. Narrowing may be zero; do not loosen thresholds simply to manufacture savings. This is not a probabilistic confidence interval or safe exclusion proof.

## Outputs and interpretation

`adaptive_tracking.jsonl`: run_start includes metadata (model SHA-256, schema, policy, clock/geometry, settings); one `camera_selection` row per completed source sharing opportunity includes recommendation, candidate/actual attempted targets, recorded transmission and accepted targets, history frames, fallback and evidence. Decisions are computed before sharing and logged after all calls return; failed/incomplete runs must not be analyzed. `actual_targets` denotes the unchanged dispatch set, not guaranteed delivery. `adaptive_summary.json` also records model/clock metadata. Broadcast has no decision rows.

`camera_selection_evaluation/shadow_summary.json` cross-checks dispatch sets and summary counts, and joins GT CSV rows with accepted event IDs. `excluded_match_exposure.csv` lists correct/wrong/unknown matches whose supporting event would be removed, separately for all requests and first assignments. Unlinked unknowns are counted separately. This is exposure, not predicted lost matches; other events might remain and active cache/load/matching could change. Zero known correct exposures is not proof of safety, especially with poor GT coverage.

`potential_http_body_reduction` uses `transmission.payload_bytes` (prepared HTTP request body including JSON/base64, not raw vector bytes or network wire bytes; does not count headers, TCP, probes, or Host RPC). Defer has no recorded transmission; attempts and actual recorded transmissions are separately counted. Counterfactual source Re-ID savings count the existing per-target inference calls, not a future shared-embedding implementation. In shadow, actual savings due to selection are zero. Timing is not an active-speedup estimate.

## Acceptance

1. Existing tests plus new core and mocked-adapter smoke pass; actual JSON is compatible, no new dependency, no Docker rebuild required by this host-only change.
2. A complete real run has decision groups matching all source calls, unchanged configured dispatch targets, GT evaluation succeeds and offline analyzer succeeds. Compare with official baseline 20261215_212651; exact counts may vary. Benchmark window, offsets, model, TTL, threshold and reid interval must match. Check no unexplained major differences. A fresh broadcast run using this revision is advisable for a formal timing comparison.
3. Inspect recommendation/fallback counts, excluded correct/unknown (both request and first assignment), per-target risk and byte estimates before any active implementation. If recommendations are absent or known correct events are excluded, analyze why; do not automatically turn on active mode. Even zero known exclusions is insufficient on its own. The fixed GT opportunity set is a later prerequisite for fair active recall comparisons.
