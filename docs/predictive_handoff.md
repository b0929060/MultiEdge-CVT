# Predictive Handoff — Stage 5.1.4a

Base commit: `c5e3d2053c11f5efdfc339b06b7dc5a7805ef72c`.

This stage adds an independent causal motion estimator only. It does not modify the tracking loop, Camera Selection, Adaptive Sharing, Re-ID placement, cache semantics, or dispatch behavior. Fixed scheduling remains unchanged. Shadow/Active integration and real-video validation are subsequent stages.

## Motion model

Maintain a bounded deque per source Local ID of `(frame_id, event_time, x, y, width, height)`. Coordinates are normalized bounding-box bottom centers. Time is the official-offset video clock, in seconds, not wall clock. Use the component-wise median of consecutive velocities, then extrapolate with a constant velocity for a finite horizon. Direction follows the dominant image axis; zone uses the existing 3×3 naming convention. Predictions may extend outside the image; the boundary proxy is the first intersection with the unit image rectangle within the horizon, not a physical exit or cross-camera ETA.

| Parameter | Default |
|---|---:|
| history_size | 5 observations |
| min_observations | 3 |
| max_gap_frames | 2 |
| horizon_s | 1.0 |
| expiration_s | 10.0 |
| min_speed | 0.015 normalized image units/s |
| min_alignment | 0.7 cosine alignment |
| max_tracks | 4096 |

These are provisional engineering defaults, independent of the existing selector policy. Motion is considered reliable only when every recent velocity has sufficient magnitude and agrees with the median direction. Low speed, reversal, insufficient history and invalid observations cannot justify skipping a share. Duplicate/reverse observations are rejected without overwriting valid history; gaps and resolution changes restart history. Expired histories are removed; capacity is bounded. The caller must call `expire(event_time)` on source frames even when no tracks are detected. This estimator is intended for one source stream in chronological order.

## Test

```powershell
python scripts/smoke_test_predictive_handoff.py
```

Synthetic tests cover constant motion, reversal, stationary motion, gaps, invalid boxes, duplicate/reverse frames, identity isolation, expiration, bounded history/capacity, resolution change and boundary prediction. No GT, GPU or Docker is needed. Passing this test does not establish real-video prediction accuracy or communication savings.

## Next stage

Integrate observation independently of Camera Selection mode and before the fixed gate in `scripts/track_multicam_online.py`. Keep `TrackingIntegration.due()` and actual dispatch unchanged in Shadow. Distinguish actual last attempt from per-target accepted state and hypothetical Shadow state. Never infer cache success from Defer, failure or filtered targets. Historical signed transition gaps are not current-position ETA. Add Shadow accounting and regression tests before Active scheduling.

## Stage 5.1.4b — Shadow scheduling

The default `--handoff-schedule fixed` preserves the previous dispatch gate. `--handoff-schedule shadow` requires `--adaptive` and records recommendations before the actual fixed gate, on all source observations, including Broadcast Camera Selection. It does not implement Active Predictive dispatch; `predictive` is not a valid CLI mode yet. The Target feature extraction and matching paths are unchanged. No new inference or network call is made by the recommendation path. Active Camera Selection is evaluated locally to obtain candidate targets; its real dispatch is still determined by the original gate and selector. The observer is expired on every source frame, even without detections.

### Policy `predictive-shadow-v1`

The virtual state records its own last attempt and per-target feedback, separately from the original fixed scheduler and actual per-target outcomes. An off-grid virtual attempt has unknown delivery. Only a virtual attempt coinciding with a real attempt to the same target can acquire conditional acknowledged evidence. Actual ACKs at omitted frames cannot refresh virtual state. Even coincident ACKs are conditional because the adaptive runtime and receiver state might differ under a changed schedule. No remote cache inspection is performed. Actual and virtual last accepted times are retained separately from the latest attempt outcome; a failed/deferred/unknown latest virtual attempt cannot authorize skipping. Camera Selection filtering cannot create an ACK.

| Provisional parameter | Value |
|---|---:|
| Minimum predictive resend interval | 0.5 s |
| Maximum refresh interval in supported-motion branch | 2.0 s |
| Urgency lead proxy | 0.5 s |
| Freshness proxy | min(2.0 s, configured TTL) |
| Motion horizon | 1.0 s |

Use the existing validated historical model independently of Camera Selection mode. Timing evidence requires a reliable outward motion state, a compatible clock/geometry and supported current-zone/direction group. The current zone is only a proxy for eventual exit zone. For supported targets, urgency is true if the boundary-time proxy plus `min(0, historical signed-gap p10)` is at most the lead threshold. This heuristic accounts for possible overlap; it is not a target arrival ETA or a guaranteed deadline. It does not exclude cameras. Early recommendation is limited to one per contiguous urgent period and respects the minimum interval. Unsupported targets may still receive a recommended early group but prevent a skip unless the existing Active Camera Selection has filtered them. Initial valid crop is always recommended; unsupported motion/model uses the virtual fixed interval; a supported due refresh may be skipped only when all current candidates have conditional fresh evidence and no urgency; maximum interval triggers a refresh. Fallback uses the configured fixed interval even if it differs from the provisional predictive limits. No real transmission is skipped or added in Shadow. The policy parameters are engineering hypotheses, not tuned or validated on the development video.

### Run and audit

Use the same source data, official offsets, historical model, fixed opportunity set, hardware, netem and resource settings. Stop Dashboard/preview; run one experiment at a time. Save the actual run directories printed by the CLI.

```powershell
$model = 'results/spatiotemporal/S02_train_000_130_official/camera_model.json'
$fixed = 'results/camera_selection/S02_145_195_fixed.json'
python scripts/smoke_test_predictive_handoff.py
python scripts/smoke_test_predictive_shadow.py
python scripts/track_multicam_online.py --adaptive --start 145 --end 195 --offset7 0 --reid-interval 10 --benchmark --camera-selection broadcast --camera-model $model --handoff-schedule fixed
python scripts/track_multicam_online.py --adaptive --start 145 --end 195 --offset7 0 --reid-interval 10 --benchmark --camera-selection broadcast --camera-model $model --handoff-schedule shadow
python scripts/track_multicam_online.py --adaptive --start 145 --end 195 --offset7 0 --reid-interval 10 --benchmark --camera-selection active --camera-model $model --handoff-schedule fixed
python scripts/track_multicam_online.py --adaptive --start 145 --end 195 --offset7 0 --reid-interval 10 --benchmark --camera-selection active --camera-model $model --handoff-schedule shadow
```

For each Shadow run, run `evaluate_handoff_gt.py --run-dir` with IoU 0.5, then `analyze_predictive_handoff.py --run-dir` with that Shadow directory, `--fixed-run` with its matching Fixed run, and `--fixed-set $fixed`. The optional fixed-set evaluation reuses the existing strict GT evaluation, checks the predictive model hash, and reports actual first/any identity changes. The comparison checks matching run configuration and reports actual handoff signature equality rather than claiming deterministic real GPU/runtime behavior. Fixed/Shadow differences caused by nondeterministic detection or adaptive resource snapshots require investigation. The analyzer writes `predictive_shadow_analysis/summary.json` and `schedule_differences.json` into a new directory; use `--output` for repeat analysis. Schedule decisions are stored as `kind=predictive_handoff` in the existing JSONL; `handoff_schedule` records model hash, policy and motion settings in the run metadata. Actual gate represents a valid fixed crop; analyzer checks it against logged dispatch groups. Decision counts include all evaluated observations, not only actual sharing opportunities. Compare actual omitted groups and additional virtual groups separately. Omitted-event bytes are actual logged HTTP body bytes, not demonstrated net savings; costs, accuracy and delay of additional virtual events are unknown. Supporting GT events indicate exposure to potential loss, not actual lost identities. No claims of final generalization or latency gains are supported by these development runs.

### Acceptance

Run the new Shadow mock-transport test, the motion test and seven existing regression tests. The Shadow test checks fixed dispatch equality in all Camera Selection modes, off-grid early recommendations, independent virtual state, partial ACKs, missing model fallback, invalid crop and expiration. Real GPU/Docker/video and GT comparisons must be executed separately before enabling Active Predictive scheduling.

## Stage 5.1.4c — Active predictive scheduling

The CLI now supports `fixed` (default), `shadow` (recommendation only), and `predictive` (real Source dispatch). The latter requires `--adaptive`; it is independent of Camera Selection's mode. This supersedes the earlier Stage 5.1.4b CLI limitation. The shared v1 rule and all motion/urgency/freshness parameters above remain unchanged. No new Re-ID model, transport, Dashboard or Target schedule is introduced.

### State and guards

- Every Source observation is evaluated before sharing, with the same crop-size gate as the existing pipeline. Only `predictive` uses the returned gate to control dispatch. Fixed and Shadow continue to use the original fixed gate. Active Camera Selection is still responsible for the actual dispatch targets.
- Active freshness comes from the latest actual acknowledged per-target result and its video event time. A deferred/unconfirmed latest attempt does not authorize a skip, and filtered targets never receive synthetic ACKs. A previous ACK may be retained only as historical information. The scheduler checks feedback against the pending frame, time and target. The 2-second freshness proxy is bounded by the actual TTL; it is not a direct remote-cache query.
- First valid crops are shared. Unsupported motion/model falls back to the configured fixed interval measured from the scheduler's own last attempt. In the supported branch, the existing minimum interval (0.5 s), maximum refresh (2 s), and one-early-per-urgent-period guards apply. With the development configuration, fixed fallback is 1 s. RPC exceptions retain the original adapter failure behavior; no automatic retries or fabricated acceptance are introduced.
- Active logs distinguish the scheduler's actual attempt history from Shadow virtual history. `fixed_due` in a predictive run means the original interval would be due **relative to the latest actual attempt**, not the independent Fixed run's gate. `schedule_recommended_gate` and `schedule_actual_gate` must agree; their counts are group counts, not per-target transmissions. Diagnostic reasons separate model/clock, motion state, outward-zone evidence, and timing support. Per-target stale/unsupported lists are also recorded. `policy_sha256` fingerprints the active rule parameters, motion configuration and freshness semantics; it is not a Git code hash.

### Local acceptance and paired development runs

```powershell
python scripts/smoke_test_predictive_active.py
```

Run the motion, Shadow and seven existing regression tests as well. The new synthetic test covers actual early and skipped dispatch, independent ACK/Defer/filtered-target state, TTL, initial crop, maximum refresh, fixed fallback, JPEG source bypass and a paired fixed-GT evaluation. The real tracking loop requires local GPU/Docker/video acceptance.

Use the same code version, hardware, resource limits, normal network settings, historical model, and fixed opportunity set for all four development runs. Stop Dashboard/preview. Run sequentially and record the actual output directories under `results/adaptive_tracking/`.

```powershell
$model = 'results/spatiotemporal/S02_train_000_130_official/camera_model.json'
$fixed = 'results/camera_selection/S02_145_195_fixed.json'
# A, B, C, D respectively
python scripts/track_multicam_online.py --adaptive --start 145 --end 195 --offset7 0 --reid-interval 10 --benchmark --camera-selection broadcast --camera-model $model --handoff-schedule fixed
python scripts/track_multicam_online.py --adaptive --start 145 --end 195 --offset7 0 --reid-interval 10 --benchmark --camera-selection active --camera-model $model --handoff-schedule fixed
python scripts/track_multicam_online.py --adaptive --start 145 --end 195 --offset7 0 --reid-interval 10 --benchmark --camera-selection broadcast --camera-model $model --handoff-schedule predictive
python scripts/track_multicam_online.py --adaptive --start 145 --end 195 --offset7 0 --reid-interval 10 --benchmark --camera-selection active --camera-model $model --handoff-schedule predictive
```

Run `evaluate_handoff_gt.py --run-dir` on each completed run (IoU 0.5). For C vs A and D vs B, run `analyze_predictive_active.py --run-dir <predictive-dir> --fixed-run <matching-fixed-dir> --fixed-set $fixed`. This separate auditor checks gate/dispatch accounting, actual ACK provenance, configuration, policy fingerprint and model compatibility; it reuses the existing fixed-GT evaluator without relaxing its checks. It writes `predictive_active_analysis/summary.json`; use a new `--output` for repeat analysis. Actual cost, actual target dispatch, verified identity changes, and the risk identities GT 169/183 can be inspected. Early lead is relative to the fixed interval since the last actual attempt, not an ETA or demonstrated earlier recovery. Per-observation skip counts are not transmission savings. Host RPC round-trip and peer HTTP RTT are separately recorded wall-clock metrics, not video-clock recovery latency. The Stage 5.1.4d full four-way ablation, repeated runs, pressure conditions and identity recovery timing analysis remain separate. No claims of actual savings or accuracy improvements follow from mock tests.

## Stage 5.1.4e: cache-aware refresh suppression (v2)

`--predictive-policy v1` (default) preserves the previous policy and its
fingerprint. `--predictive-policy v2` is available with both `shadow` and
`predictive`. The version is recorded in `handoff_schedule.policy.version`
(`predictive-cache-v2`), and active runs have a distinct policy SHA-256.
No camera-selection, transport, target-Re-ID or motion-estimator settings
are changed.

V2 preserves the v1 early-sharing rule and adds a bounded refresh-suppression
branch before the insufficient-motion/timing fallback. A due refresh may
be deferred only when the model/clock/geometry are compatible, all currently
selected targets have fresh accepted evidence, there is no urgent proxy,
and the elapsed time since the last scheduled attempt is within [0.5, 2) s.
In addition, the motion must either be low-speed with the normalized bottom
center inside [0.05, 0.95] on both axes, or reliable non-outward motion with
no boundary-time proxy within the prediction horizon. Unstable motion,
insufficient history, invalid geometry, missing ACK, expired evidence,
and unsupported outward motion retain the v1 fallback. These are provisional
engineering safeguards, not fitted thresholds or a guarantee of feature
quality. The 2 s upper bound applies to suppression; an invalid crop or
missing detection cannot force a valid transmission.

Shadow still uses only conditional coincident ACK evidence; active uses
actual per-target feedback. Neither queries a remote cache. The latest failed
or deferred attempt cannot qualify as fresh. A newly eligible target without
recent accepted evidence prevents suppression. Early decisions may occur at
different frames because the preceding schedule changes.

New diagnostic fields: `cache_suppression_eligible`, `cache_low_risk_motion`;
new reason: `cache_aware_low_risk_freshness` (decision `skip_refresh`). Count
actual dispatch groups rather than per-frame skip observations. The active
analyzer accepts the two explicit policy configurations and validates the
policy hash, actual ACK provenance, suppression flags and interval bounds.
The fixed GT opportunity definition remains unchanged.

### Validation

Run `python scripts/smoke_test_predictive_cache.py` plus the previous ten
smoke-test scripts. First run v2 shadow in both broadcast and active camera
selection under N0 and compare against matching fixed runs using
`analyze_predictive_handoff.py`. Verify actual dispatch signatures before
active testing. Then run v2 predictive in both camera modes and use
`analyze_predictive_active.py` with the respective fixed baselines. The
recovery analyzer can be run with A/B fixed and C/D v2; use a separate output
folder from v1. Compare identity sets, not only counts, including GT 147,
169 and 183. Use the same fixed opportunity JSON and official clock offsets.
The development window is not an independent validation set. Real reductions
and identity preservation are empirical goals, not guaranteed by the policy.
