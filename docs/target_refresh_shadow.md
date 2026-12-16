# Stage 5.2c-2b-1 — Target Re-ID refresh offline shadow

## Purpose

Use the completed T2 development run (20261216_191222) to screen target refresh opportunities without changing the tracking pipeline or performing new GPU/Edge inference. Existing `FeatureCache` refreshes every `reid_interval` frames and pools up to `reid_history` features. The Edge `/match` path decodes a valid embedding but returns the existing identity registry entry before similarity search if the local ID is already registered. The returned similarity is the original assignment score, not a new comparison. This is an optimization opportunity, not proof of correct identity. The registry is sticky until reset in the inspected implementation.

## Installation

Unzip into the repository root on `feature/performance-optimization`. Four new files; no installer, no modifications, no rebuild.

```powershell
python scripts/smoke_test_target_refresh_shadow.py
$run = 'results/adaptive_tracking/20261216_191222'
$fixed = 'results/camera_selection/S02_145_195_fixed.json'
$output = "results/performance_profiling/stage52c2b_shadow_$(Get-Date -Format yyyyMMdd_HHmmss)"
python scripts/analyze_target_refresh_shadow.py --run-dir $run --fixed $fixed --output $output
```

The input must be the original completed T2 tuning run, with `feature_events.npz`, tracking and performance CSV, adaptive JSONL/summary, registry, `host_profile.json`, `openvino_tuning.json`, and all Edge timing logs/manifest. Fixed GT and CityFlowV2 validation GT must be available. The script reads the original run only, validates existing counts, accepted Float32 mode, T2 compiled configuration and telemetry, normalized source-event identities, feature keys/time/bboxes and fixed GT. Missing or inconsistent inputs fail rather than silently yielding zero. Output directory must be new.

## Policy (initial conservative screening, not learned or calibrated)

At each recorded scheduled target extraction, use only prior matching replies and tracker observations through the current frame. Recommend retaining the previous pooled feature only if:

- At least two consecutive prior matched responses for this camera/local ID, with no missing tracked frames between those responses. They may be sticky registry replies and are NOT independent identity confirmations.
- Original registry assignment score >= configured threshold + 0.10.
- A shadow refresh was retained exactly one baseline interval earlier; force refresh otherwise (including next interval after a candidate). No consecutive recommendations to skip.
- Every frame from retained refresh to current observation has a tracked box, confidence >= 0.40, and consistent detection class.
- Adjacent boxes have IoU >= 0.50, width/height stay within [0.75, 4/3] of the retained refresh box.

First assignments, unmatched tracks, irregular refresh intervals, gaps, low confidence, class changes and abrupt geometry all keep actual refresh. No current embedding, current match result, GT or future observations are used to choose. Current baseline match response and current pooled feature are used only after the recommendation for auditing. Geometry is not an appearance check or evidence of correct identity. The next active design should add a crop-appearance guard if warranted and handle unexpected registry changes/reset conservatively (no blind retries). Do not use this offline script to modify the pipeline.

## Outputs

- `target_refresh_shadow_summary.json`: observed existing-identity upper bound, conservative candidates, per-camera counts, fallback reasons, hypothetical counts, post-decision pooled cosine statistics, original fixed GT and input hashes.
- `target_refresh_shadow_decisions.csv`: one record per actual target extraction/match; includes prior refresh age, policy reason, baseline outcome and optional audit cosine.

`candidate_existing_identity_audit_pass` means all candidates in the replay had sticky existing-identity replies and no first assignments. Zero candidates vacuously pass this audit and are not a useful optimization. `existing_identity_returns` is an upper bound from the actual baseline, not a count of safe skips. `would_reuse` is a conservative candidate count, not measured reduction. `rough_candidate_model_ms_at_camera_mean` is a rough model-scope estimate using per-camera means; not measured wall-time improvement. `candidate_pooled_cosine` compares retained baseline pooled features to current baseline pooled features after the decision; the baseline pooled history may contain earlier hypothetical skips. Thus this is not a faithful simulated active cache or counterfactual matching experiment. No claims of parity or accuracy improvement for active mode. The original GT metrics are baseline only.

## Next

Inspect candidate count and audit results before choosing active implementation. Keep `/match` at the same scheduled opportunities and pass a valid cached embedding on reuse; use a separate due-clock and never append fabricated observations to feature history. Real paired experiments must validate original first/any fixed GT opportunities, normalized match event identity, workload counts and actual timing. If candidates are too few, do not force a risky optimization. CPU quota/throttling instrumentation and repeated uninstrumented Auto/T2 comparisons remain separate final-evaluation tasks.
