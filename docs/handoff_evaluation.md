# Stage 5.1.1 — GT Handoff Evaluation

Offline evaluator for the current S02, c007 -> c006/c009 adaptive tracking prototype.
Requires Python, NumPy and SciPy. No GPU, Docker, feature NPZ, or new model inference.

## Run

```powershell
python scripts/smoke_test_handoff_gt.py
python scripts/evaluate_handoff_gt.py --run-dir results/adaptive_tracking/20261215_151342
```

Input files: `tracking_results.csv`, `adaptive_tracking.jsonl`, `adaptive_summary.json`, `global_id_mapping.csv`, and all three cameras' `gt/gt.txt` under `datasets/CityFlowV2/validation/S02`. Override the latter root using `--gt-root` if necessary. Use completed adaptive runs only. The evaluator checks that summary counts and final registry agree with the log before writing results. Source inputs are read-only. The default output is `<run>/handoff_evaluation`; it refuses to overwrite an existing directory. For a second evaluation specify `--output <new-directory>`.

## Method

1. Use the exact local 1-based frame number from `tracking_results.csv` (not the synchronized global video time). Compare tracked xyxy boxes to GT xywh boxes from that camera and frame. Ignore negative GT IDs and rows with confidence 0. At IoU >= 0.5 by default, use Hungarian assignment to maximize the number of valid one-to-one pairs, then their summed IoU. Unassociated boxes remain unknown.
2. Join each successful match response to its actual accepted handoff by `event_id`; verify source/target cameras, global ID and event order. Compare GT IDs at the source handoff frame and target matching frame. Classify correct, wrong, or unknown. Unmatched requests are recorded separately. No embeddings or similarity threshold changes are needed.
3. Report both all match requests (including existing-identity responses) and first predicted assignment per (target camera, local ID), and cross-check the latter against the final identity registry. Unknown links are not silently treated as correct or wrong.
4. For an observed-opportunity metric, a target local track is eligible if at least one of its GT-associated queries has a GT identity already observed in a GT-associated tracked box of c007 at or before that query in the same run. This denominator is independent of whether a handoff was accepted. It is conditional on tracked/queried observations, includes simultaneous views, does not apply TTL, and is not a measurement of all actual vehicle transitions. Global time comparisons allow 0.51 ms for tracking CSV rounding. Do not use GT to make runtime decisions or tune on the final test run.

## Outputs

- `frame_matches.csv`: one-to-one associations used for scoring.
- `match_evaluation.csv`: per-query decisions and joined source/target GT IDs.
- `assignment_evaluation.csv`: first predicted link per target local ID.
- `observed_opportunities.csv`: eligible target local IDs.
- `evaluation_summary.json`: log counts, GT association coverage, verified precision, verified prediction coverage, conservative precision, conditional observed-opportunity recall and F1, per receiver results.

Precision (verified) = correct / (correct + wrong); coverage = (correct + wrong) / predicted; precision lower bound = correct / predicted (unknown links receive no credit). Conditional observed-opportunity recall lower bound = verified correct first assignments among eligible target local IDs / eligible target local IDs. F1 lower bound uses those conservative precision and conditional recall values. Undefined denominators produce JSON null. These are protocol-specific metrics, not full MTMC IDF1, HOTA, detector accuracy, or overall vehicle-level recall. Low GT association coverage or unknown predictions must be disclosed when comparing experiments. Multiple local IDs may belong to one physical vehicle; count of assignments is not count of distinct vehicles. The evaluator assumes GT vehicle IDs are shared across cameras in S02 and the provided videos/GT align with the recorded frame indices.

Keep output under ignored `results/`. Do not commit dataset, videos, weights or generated evaluation outputs.
