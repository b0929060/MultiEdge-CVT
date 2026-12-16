# Stage 5.1.2: Offline spatio-temporal camera-pair modeling

Build descriptive priors before integrating camera selection. This stage does not change
tracking, Re-ID, adaptive policy, Docker, or the dashboard.

## Run from repository root

```powershell
python scripts/smoke_test_spatiotemporal_model.py
python scripts/build_spatiotemporal_model.py
```

The tests require existing OpenCV and NumPy; the CLI requires OpenCV only for AVI metadata.
Synthetic CLI tests create temporary MJPG AVIs and known MOT annotations; no real dataset or GPU needed.
The default dataset root is `datasets/CityFlowV2`; required paths are `cam_timestamp/S02.txt` and
`validation/S02/{c007,c006,c009}/{vdo.avi,gt/gt.txt}`. Override `--dataset-root` if necessary.
Default output `results/spatiotemporal/S02_train_000_130` must not exist. Use a new `--output`
for repeated builds. Do not commit the generated model or annotated training pairs in this stage.

## Clock and split

Global time = official camera start offset - manual camera offset + (frame_id - 1) / video FPS.
This matches `track_multicam_online.py`; default manual offsets: c006=0, c007=0, c009=0.
FPS, resolution, and frame count are taken from each AVI. The former c007=-8 adjustment is not independently validated; use the official
time base (manual offset 0) for new comparisons.
Training is [0,130) global seconds. Reserve [145,195) for subsequent development comparisons;
there is a 15-second guard. The existing 145–195 baseline has already been inspected, so it is not
an untouched final test. Before formal experiments, predeclare a different untouched final window
and lock the model and policy. If such a window is unavailable, report this as a same-scene study.
For identity isolation among the three cameras, exclude an entire source GT ID from the training
cohort if any of its labels in the three cameras falls outside the training window. Outside-window
labels are used only to exclude IDs; no outside-window position or timing estimates enter the priors.
This is an offline group split, not an online selection rule; do not use held-out identities at runtime.
No claims of isolation across cameras not modeled here.

## Pair semantics

Use one continuous observed visit per camera/ID: at least 3 boxes, no adjacent observation gap >2 s,
not within 1 s of the observable train/video boundaries. These are initial engineering settings,
not tuned against the reserved window. Ambiguous source visits are excluded entirely. Ambiguous target
visits are excluded from that pair's denominator. An observed destination entry at or after the source
entry is an `arrival`. Signed exit-to-entry time = target first time - source last time; negative values
represent overlap in observation intervals, not negative driving time. An earlier destination entry is
`prior_only`, even if observations overlap. No destination GT is `not_observed`, not a confirmed negative.
Pairwise observed arrival fraction = observed arrivals / (arrivals + prior_only + not_observed).
Both destinations can be observed for one source ID; fractions are independent and need not sum to 1.
This is not proof of direct road adjacency, next-camera order, or the true all-vehicle transition probability.

Spatial features: normalized box bottom-centre, median of up to five tail/head boxes, coarse 3x3 image grid;
tail direction uses dominant normalized displacement, or unknown for displacement <0.015. No world-space
speed or true geometric entry/exit gate is inferred. Historical *final* tail position is not yet known during
an online track; online integration must use currently observed position/direction as a proxy, with fallback,
and should be shadow-tested before enabling route pruning. The five-arrival support flag concerns timing
statistics only, not statistical confidence or sufficient evidence to exclude a route. The model does not prune.

## Outputs

- `camera_model.json`: metadata, split, hashes, audit counts, pairwise rates and signed timing quantiles,
  source zones/directions, and route statistics conditional on zone or zone/direction. No GT identity records.
- `training_pairs.csv`: auditable per-source-ID and destination training examples, including absent, prior-only,
  and ambiguous observations. Keep offline and out of runtime inference.

If support is small or absent, leave broadcast enabled. Do not relax split, change offsets, or tune on the
reserved window to obtain favorable results. Report counts and missing data. No runtime savings or accuracy
improvements are established by this stage.
