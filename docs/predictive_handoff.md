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
