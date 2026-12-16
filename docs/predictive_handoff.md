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
