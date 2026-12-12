
import argparse
from pathlib import Path

import numpy as np
import pandas as pd


parser = argparse.ArgumentParser()
parser.add_argument("--run-dir", type=Path, required=True)
args = parser.parse_args()

RUN = args.run_dir.resolve()

OUTPUT = RUN / "distributed_evaluation"
OUTPUT.mkdir(parents=True, exist_ok=True)

mapping = pd.read_csv(
    RUN / "mapping_evaluation" / "local_to_gt.csv"
)

mapping = mapping[mapping["status"] == "mapped"]

gt_lookup = {
    (row.camera, int(row.local_id)): int(row.gt_id)
    for row in mapping.itertuples()
}


def ratio(a, b):
    return a / b if b else np.nan


summary_rows = []
detail_rows = []

experiments = sorted(
    (RUN / "distributed_handoff").glob(
        "*/global_assignments.csv"
    )
)

if not experiments:
    raise FileNotFoundError("No experiment results")


for path in experiments:

    experiment = path.parent.name

    assignments = pd.read_csv(path)

    communication = pd.read_csv(
        path.parent / "summary.csv"
    ).iloc[0]

    if assignments.duplicated(
        ["camera", "local_id"]
    ).any():
        raise ValueError("Duplicate Local IDs")

    source = assignments[
        assignments["camera"] == "c007"
    ]

    source_lookup = {
        str(row.global_id): gt_lookup.get(
            ("c007", int(row.local_id)), -1
        )
        for row in source.itertuples()
    }

    known_source_gt = {
        gt for gt in source_lookup.values()
        if gt >= 0
    }

    targets = assignments[
        assignments["camera"].isin(["c006", "c009"])
    ]

    rows = []

    for row in targets.itertuples():

        target_gt = gt_lookup.get(
            (row.camera, int(row.local_id)), -1
        )

        source_gt = source_lookup.get(
            str(row.global_id), -1
        )

        inherited = str(row.inherited).lower() in {
            "true", "1"
        }

        eligible = (
            target_gt >= 0
            and target_gt in known_source_gt
        )

        if inherited:

            if target_gt < 0 or source_gt < 0:
                outcome = "unknown"

            elif target_gt == source_gt:
                outcome = "correct"

            else:
                outcome = "wrong"

        elif eligible:
            outcome = "missed"

        else:
            outcome = "not_eligible"

        rows.append({
            "experiment": experiment,
            "camera": row.camera,
            "local_id": int(row.local_id),
            "global_id": row.global_id,
            "source_gt": source_gt,
            "target_gt": target_gt,
            "eligible": eligible,
            "inherited": inherited,
            "similarity": row.similarity,
            "assigned_time": row.assigned_time,
            "outcome": outcome
        })

    details = pd.DataFrame(rows)
    detail_rows.extend(rows)

    for camera in ["c006", "c009", "ALL"]:

        subset = (
            details if camera == "ALL"
            else details[details["camera"] == camera]
        )

        correct = int(
            (subset["outcome"] == "correct").sum()
        )

        wrong = int(
            (subset["outcome"] == "wrong").sum()
        )

        unknown = int(
            (subset["outcome"] == "unknown").sum()
        )

        missed = int(
            (subset["outcome"] == "missed").sum()
        )

        eligible = int(subset["eligible"].sum())
        accepted = int(subset["inherited"].sum())

        precision = ratio(correct, correct + wrong)
        recall = ratio(correct, eligible)

        if np.isfinite(precision) and np.isfinite(recall):

            f1 = (
                2 * precision * recall / (precision + recall)
                if precision + recall > 0
                else 0.0
            )

        else:
            f1 = np.nan

        summary_rows.append({
            "experiment": experiment,
            "camera": camera,
            "target_tracks": len(subset),
            "eligible_tracks": eligible,
            "accepted_handoffs": accepted,
            "correct": correct,
            "wrong": wrong,
            "unknown": unknown,
            "missed": missed,
            "eligible_not_correct": int(
                (
                    subset["eligible"]
                    & (subset["outcome"] != "correct")
                ).sum()
            ),
            "known_precision": precision,
            "verified_precision_lower_bound":
                ratio(correct, accepted),
            "verified_recall": recall,
            "conditional_f1": f1,
            "unknown_rate": ratio(unknown, accepted),
            "handoff_messages":
                communication["handoff_messages"]
                if camera == "ALL" else np.nan,
            "payload_bytes":
                communication["total_handoff_payload_bytes"]
                if camera == "ALL" else np.nan
        })


summary = pd.DataFrame(summary_rows)
details = pd.DataFrame(detail_rows)

summary.to_csv(
    OUTPUT / "accuracy_summary.csv",
    index=False
)

details.to_csv(
    OUTPUT / "accuracy_details.csv",
    index=False
)

details[
    details["outcome"] == "wrong"
].to_csv(
    OUTPUT / "wrong_matches.csv",
    index=False
)

details[
    details["eligible"]
    & (details["outcome"] != "correct")
].to_csv(
    OUTPUT / "missed_or_wrong.csv",
    index=False
)

print("\n===== OVERALL COMPARISON =====")

print(
    summary[summary["camera"] == "ALL"]
    .round(4)
    .to_string(index=False)
)

print("\n===== PER-CAMERA COMPARISON =====")

print(
    summary[
        [
            "experiment", "camera",
            "correct", "wrong", "unknown",
            "known_precision", "verified_recall"
        ]
    ]
    .round(4)
    .to_string(index=False)
)

print("\nSaved to:", OUTPUT)
