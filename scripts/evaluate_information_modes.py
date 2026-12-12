
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score


# ==================================================
# Configuration
# ==================================================

ROOT = Path(__file__).resolve().parents[1]

RUN = ROOT / "results" / "information_modes"

FEATURE_FILE = RUN / "mode_embeddings.npz"

if not FEATURE_FILE.exists():
    raise FileNotFoundError(FEATURE_FILE)


# ==================================================
# Load embeddings
# ==================================================

with np.load(FEATURE_FILE) as data:

    embeddings = data["embeddings"]
    vehicle_ids = data["vehicle_ids"]
    cameras = data["cameras"]
    modes = data["modes"]


print("Loaded embeddings:", len(embeddings))

print("Embedding shape:", embeddings.shape)

print("\nAvailable modes:")

for mode in np.unique(modes):

    print(
        mode,
        int((modes == mode).sum())
    )


# ==================================================
# Aggregate tracklet embeddings
# ==================================================

def aggregate(mode, camera):

    mask = (
        (modes == mode)
        & (cameras == camera)
    )

    ids = vehicle_ids[mask]
    vectors = embeddings[mask]

    unique_ids = np.unique(ids)

    output = []

    for vehicle_id in unique_ids:

        vector = vectors[
            ids == vehicle_id
        ].mean(axis=0)

        vector /= max(
            np.linalg.norm(vector),
            1e-8
        )

        output.append(vector)

    if not output:

        return unique_ids, np.empty(
            (0, embeddings.shape[1])
        )

    return unique_ids, np.stack(output)


# ==================================================
# Cross-camera evaluation
# ==================================================

rows = []

for mode in np.unique(modes):

    # Change only the source representation.
    source_ids, source_vectors = aggregate(
        mode,
        "c007"
    )

    for target in ["c006", "c009"]:

        # Target local features remain Float32.
        target_ids, target_vectors = aggregate(
            "float32",
            target
        )

        if not len(source_ids) or not len(target_ids):
            continue

        # Cosine similarity
        scores = (
            source_vectors @ target_vectors.T
        )

        # GT labels for evaluation only
        labels = (
            source_ids[:, None]
            == target_ids[None, :]
        )

        # Queries with a known positive gallery
        eligible = labels.any(axis=1)

        predicted = target_ids[
            scores.argmax(axis=1)
        ]

        correct = (
            predicted == source_ids
        ) & eligible

        rank1 = (
            correct.sum() / eligible.sum()
            if eligible.sum()
            else np.nan
        )

        auc = (
            roc_auc_score(
                labels.ravel(),
                scores.ravel()
            )
            if np.unique(labels).size == 2
            else np.nan
        )

        rows.append({
            "mode": mode,
            "source_camera": "c007",
            "target_camera": target,
            "source_tracklets": len(source_ids),
            "target_tracklets": len(target_ids),
            "eligible_queries": int(
                eligible.sum()
            ),
            "correct": int(correct.sum()),
            "rank1": rank1,
            "auroc": auc,
            "same_vehicle_similarity":
                float(scores[labels].mean())
                if labels.any()
                else np.nan,
            "different_vehicle_similarity":
                float(scores[~labels].mean())
                if (~labels).any()
                else np.nan
        })


# ==================================================
# Export per-camera results
# ==================================================

result = pd.DataFrame(rows)

if result.empty:
    raise RuntimeError("No valid camera pairs")

result.to_csv(
    RUN / "mode_accuracy.csv",
    index=False
)


# ==================================================
# Overall comparison
# ==================================================

overall = result.groupby("mode").agg(
    eligible_queries=("eligible_queries", "sum"),
    correct=("correct", "sum"),
    mean_auroc=("auroc", "mean")
).reset_index()

overall["overall_rank1"] = (
    overall["correct"]
    / overall["eligible_queries"]
)

# Compare against Float32 baseline.
baseline = overall[
    overall["mode"] == "float32"
]

if not baseline.empty:

    baseline_rank1 = baseline.iloc[0][
        "overall_rank1"
    ]

    overall["rank1_change_pp"] = (
        overall["overall_rank1"]
        - baseline_rank1
    ) * 100


overall.to_csv(
    RUN / "mode_accuracy_overall.csv",
    index=False
)


# ==================================================
# Print results
# ==================================================

print("\n===== PER-CAMERA ACCURACY =====")

print(
    result.round(5).to_string(index=False)
)

print("\n===== OVERALL ACCURACY =====")

print(
    overall.round(5).to_string(index=False)
)

print("\nSaved to:", RUN)
