# Stage 5.1.3b-1 — Active Camera Selection and fixed GT comparison

Broadcast remains the default. Shadow still sends all candidates. Active uses the exact Stage 5.1.3a selector policy and actually filters the source handoff RPC targets. Target extraction and matching schedules are unchanged. Invalid recommendations and model incompatibility fall back to broadcast. The existing `shadow-v1` policy name identifies unchanged thresholds; active mode is recorded separately. Active is opt-in, for development evaluation only. The Dashboard UI remains unchanged until paired experiments are reviewed.

## Installation
Extract at repository root (no existing tracked files in this archive). Run `python scripts/install_active_camera_selection.py` then `python scripts/install_active_camera_selection.py --apply` only if dry run passes. The installer checks clean tracked state, branch, normalized content hashes and committed line endings. If base differs, do not force. Run existing shadow and GT smoke tests and `python scripts/smoke_test_active_camera_selection.py`. Remove temporary installer only after acceptance, do not commit results, models or ZIPs.

## Fixed GT opportunities (offline)
Build once from official clock metadata in the compatible Stage 5.1.3a Shadow run and the original three GT files. Use unique `(target camera, GT vehicle ID)` as denominator. Both source and target GT observations must be in the half-open interval `[start,end)`; at least one target observation must be at or after the first in-window source observation. Include overlap, exclude target-prior-only, no TTL filter; undetected vehicles remain eligible. One target GT ID observed in both target cameras contributes two opportunities. The GT files and model hash, policy, camera metadata and run parameters are recorded. This is a fixed GT identity opportunity recovery metric, not MTMC IDF1/HOTA or tracker recall. No GT is used at runtime.

```
python scripts/compare_camera_selection.py build --shadow-run results/adaptive_tracking/20261216_152827 --output results/camera_selection/S02_145_195_fixed.json
```

After clearing netem and stopping Dashboard/preview, run broadcast and active separately using same parameters, same model for active and same code. Use the exact run directory printed by each run. Both must finish normally. Do not reuse old baseline for this paired comparison.

```
python scripts/track_multicam_online.py --adaptive --start 145 --end 195 --offset7 0 --reid-interval 10 --benchmark --camera-selection broadcast
python scripts/track_multicam_online.py --adaptive --start 145 --end 195 --offset7 0 --reid-interval 10 --benchmark --camera-selection active --camera-model results/spatiotemporal/S02_train_000_130_official/camera_model.json
python scripts/compare_camera_selection.py compare --broadcast-run <broadcast-dir> --active-run <active-dir> --fixed results/camera_selection/S02_145_195_fixed.json --output results/camera_selection/S02_145_195_comparison
```

The comparison recomputes same-frame IoU=0.5 associations and existing event-based GT classification, validates log counts and registry, and reports fixed first/any recovery, lost/gained GT identities and actual handoff HTTP body bytes, not wire bytes. First recovery means at least one verified correct first assignment of a target local ID for the fixed camera/GT identity, deduplicated by GT identity; any recovery includes later requests. Unknown remains unverified, not wrong. Fixed denominator is independent of both modes' query counts and Local IDs. No output overwrite. The comparator rejects model/policy, GT hash and parameter mismatches. It cannot verify hardware state, Docker/netem settings or exact code revision from logs; operator must ensure they match. One paired run is not a timing benchmark or evidence of generalization. Development window already used for tuning. Dashboard UI and more extensive policy tuning are deferred until comparison results are reviewed.
