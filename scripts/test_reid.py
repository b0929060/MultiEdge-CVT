
from pathlib import Path
import sys
import time

import cv2
import numpy as np
import pandas as pd

from sklearn.metrics import roc_auc_score
from sklearn.metrics import roc_curve

ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(ROOT))

from src.reid import VehicleReID

CROP_ROOT = ROOT / "results" / "reid_crops"

OUTPUT = ROOT / "results" / "reid_evaluation"
OUTPUT.mkdir(parents=True, exist_ok=True)

model = VehicleReID(
    ROOT / "models" / "vehicle_reid.onnx"
)

manifest = pd.read_csv(
    CROP_ROOT / "manifest.csv"
)

groups = {}
inference_times = []

for row in manifest.itertuples():

    image = cv2.imread(
        str(CROP_ROOT / row.image_path)
    )

    if image is None:
        continue

    start = time.perf_counter()

    embedding = model.extract(image)

    elapsed = time.perf_counter() - start

    inference_times.append(elapsed * 1000)

    key = (
        int(row.vehicle_id),
        row.camera
    )

    groups.setdefault(key, []).append(
        embedding
    )

if not groups:
    raise RuntimeError("No features extracted")

single_features = {}
mean_features = {}

for key, features in groups.items():

    single_features[key] = features[
        len(features) // 2
    ]

    mean_features[key] = model.aggregate(
        features
    )

# Save extracted features for later analysis.
keys = list(mean_features)

np.savez_compressed(
    OUTPUT / "tracklet_embeddings.npz",
    vehicle_ids=np.array([k[0] for k in keys]),
    cameras=np.array([k[1] for k in keys]),
    single_embeddings=np.stack([
        single_features[k] for k in keys
    ]),
    mean_embeddings=np.stack([
        mean_features[k] for k in keys
    ])
)


def evaluate(features, mode):

    pair_rows = []
    ranking_rows = []

    for target_camera in ["c006", "c009"]:

        queries = {
            key: value
            for key, value in features.items()
            if key[1] == "c007"
        }

        gallery = {
            key: value
            for key, value in features.items()
            if key[1] == target_camera
        }

        gallery_ids = {
            key[0] for key in gallery
        }

        for query_key, query_feature in queries.items():

            query_id = query_key[0]

            scores = []

            for gallery_key, gallery_feature in gallery.items():

                gallery_id = gallery_key[0]

                score = model.similarity(
                    query_feature,
                    gallery_feature
                )

                label = int(
                    query_id == gallery_id
                )

                pair_rows.append({
                    "mode": mode,
                    "source_camera": "c007",
                    "target_camera": target_camera,
                    "query_id": query_id,
                    "gallery_id": gallery_id,
                    "similarity": score,
                    "same_vehicle": label
                })

                scores.append(
                    (gallery_id, score)
                )

            if not scores:
                continue

            scores.sort(
                key=lambda item: item[1],
                reverse=True
            )

            best_id, best_score = scores[0]

            has_match = query_id in gallery_ids

            ranking_rows.append({
                "mode": mode,
                "target_camera": target_camera,
                "query_id": query_id,
                "best_id": best_id,
                "best_score": best_score,
                "has_ground_truth_match": has_match,
                "correct": int(best_id == query_id)
            })

    pairs = pd.DataFrame(pair_rows)
    ranking = pd.DataFrame(ranking_rows)

    pairs.to_csv(
        OUTPUT / f"similarity_{mode}.csv",
        index=False
    )

    ranking.to_csv(
        OUTPUT / f"ranking_{mode}.csv",
        index=False
    )

    print(f"\n===== {mode} =====")

    for camera, group in pairs.groupby(
        "target_camera"
    ):

        positive = group[
            group["same_vehicle"] == 1
        ]["similarity"]

        negative = group[
            group["same_vehicle"] == 0
        ]["similarity"]

        if positive.empty or negative.empty:
            continue

        auc = roc_auc_score(
            group["same_vehicle"],
            group["similarity"]
        )

        fpr, tpr, thresholds = roc_curve(
            group["same_vehicle"],
            group["similarity"]
        )

        best_index = np.argmax(tpr - fpr)

        threshold = thresholds[best_index]

        valid_rank = ranking[
            (ranking["target_camera"] == camera)
            & ranking["has_ground_truth_match"]
        ]

        rank1 = valid_rank["correct"].mean()

        print(f"\nc007 -> {camera}")
        print(f"Positive pairs: {len(positive)}")
        print(f"Negative pairs: {len(negative)}")

        print(
            f"Same-car mean: "
            f"{positive.mean():.4f}"
        )

        print(
            f"Different-car mean: "
            f"{negative.mean():.4f}"
        )

        print(f"AUROC: {auc:.4f}")
        print(f"Rank-1: {rank1:.4f}")

        print(
            f"Exploratory threshold: "
            f"{threshold:.4f}"
        )


evaluate(
    single_features,
    "single"
)

evaluate(
    mean_features,
    "mean"
)

times = np.array(inference_times[10:])

if len(times) == 0:
    times = np.array(inference_times)

print("\n===== Re-ID Performance =====")

print("Embedding shape:", next(
    iter(mean_features.values())
).shape)

print("Processed images:", len(inference_times))
print("Tracklets:", len(groups))

print(
    f"Mean extraction time: "
    f"{times.mean():.2f} ms"
)

print(
    f"P95 extraction time: "
    f"{np.percentile(times, 95):.2f} ms"
)

print("\nResults saved to:", OUTPUT)
