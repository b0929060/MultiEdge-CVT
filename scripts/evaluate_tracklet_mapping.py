
from pathlib import Path
import argparse

import numpy as np
import pandas as pd

from scipy.optimize import linear_sum_assignment


ROOT = Path(__file__).resolve().parents[1]

DATASET = (
    ROOT / "datasets" / "CityFlowV2"
    / "validation" / "S02"
)

CAMERAS = ["c007", "c006", "c009"]

parser = argparse.ArgumentParser()

parser.add_argument(
    "--run-dir",
    type=Path,
    required=True
)

parser.add_argument(
    "--iou",
    type=float,
    default=0.5
)

parser.add_argument(
    "--min-votes",
    type=int,
    default=3
)

parser.add_argument(
    "--purity",
    type=float,
    default=0.8
)

args = parser.parse_args()

RUN = args.run_dir.resolve()

OUTPUT = RUN / "mapping_evaluation"
OUTPUT.mkdir(parents=True, exist_ok=True)

tracks = pd.read_csv(
    RUN / "tracking_results.csv"
)


def iou_matrix(a, b):

    left_top = np.maximum(
        a[:, None, :2],
        b[None, :, :2]
    )

    right_bottom = np.minimum(
        a[:, None, 2:],
        b[None, :, 2:]
    )

    wh = np.maximum(
        right_bottom - left_top,
        0
    )

    intersection = wh[..., 0] * wh[..., 1]

    area_a = np.prod(
        np.maximum(a[:, 2:] - a[:, :2], 0),
        axis=1
    )

    area_b = np.prod(
        np.maximum(b[:, 2:] - b[:, :2], 0),
        axis=1
    )

    union = (
        area_a[:, None]
        + area_b[None, :]
        - intersection
    )

    return intersection / np.maximum(
        union, 1e-8
    )


mapping_rows = []
frame_rows = []
fragment_rows = []

for camera in CAMERAS:

    pred = tracks[
        tracks["camera"] == camera
    ].copy()

    gt = pd.read_csv(
        DATASET / camera / "gt" / "gt.txt",
        header=None,
        names=[
            "frame_id", "gt_id",
            "left", "top", "width", "height",
            "conf", "x", "y", "z"
        ]
    )

    gt["x1"] = gt["left"]
    gt["y1"] = gt["top"]
    gt["x2"] = gt["left"] + gt["width"]
    gt["y2"] = gt["top"] + gt["height"]

    gt = gt[
        gt["frame_id"].isin(pred["frame_id"])
    ].copy()

    gt_groups = {
        int(fid): group
        for fid, group in gt.groupby("frame_id")
    }

    votes = []

    for frame_id, p in pred.groupby("frame_id"):

        g = gt_groups.get(int(frame_id))

        if g is None or g.empty:
            continue

        p_boxes = p[
            ["x1", "y1", "x2", "y2"]
        ].to_numpy()

        g_boxes = g[
            ["x1", "y1", "x2", "y2"]
        ].to_numpy()

        matrix = iou_matrix(
            p_boxes,
            g_boxes
        )

        # Prefer valid matches above IoU threshold.
        valid = matrix >= args.iou

        bonus = min(matrix.shape) + 1

        weights = np.where(
            valid,
            bonus + matrix,
            0.0
        )

        pi, gi = linear_sum_assignment(
            -weights
        )

        for i, j in zip(pi, gi):

            score = matrix[i, j]

            if score < args.iou:
                continue

            record = {
                "camera": camera,
                "frame_id": int(frame_id),
                "local_id": int(
                    p.iloc[i]["local_id"]
                ),
                "gt_id": int(
                    g.iloc[j]["gt_id"]
                ),
                "iou": float(score)
            }

            votes.append(record)
            frame_rows.append(record)

    votes = pd.DataFrame(
        votes,
        columns=[
            "camera", "frame_id",
            "local_id", "gt_id", "iou"
        ]
    )

    with np.load(
        RUN / "features" / f"{camera}.npz"
    ) as data:

        cached_ids = set(
            data["local_ids"].astype(int)
        )

    camera_mapping = []

    for local_id, group in pred.groupby("local_id"):

        local_id = int(local_id)

        matches = votes[
            votes["local_id"] == local_id
        ]

        total_frames = group["frame_id"].nunique()

        gt_id = -1
        matched_frames = len(matches)
        best_votes = 0
        purity = 0.0
        mean_iou = 0.0
        status = "unmatched"

        if not matches.empty:

            counts = matches[
                "gt_id"
            ].value_counts()

            gt_id = int(counts.index[0])
            best_votes = int(counts.iloc[0])

            purity = (
                best_votes / matched_frames
            )

            mean_iou = matches[
                matches["gt_id"] == gt_id
            ]["iou"].mean()

            if best_votes < args.min_votes:

                status = "insufficient_votes"

            elif purity < args.purity:

                status = "ambiguous"

            else:

                status = "mapped"

        record = {
            "camera": camera,
            "local_id": local_id,
            "gt_id": gt_id,
            "status": status,

            "has_embedding":
                local_id in cached_ids,

            "total_frames": total_frames,
            "matched_frames": matched_frames,
            "best_votes": best_votes,
            "vote_purity": purity,
            "mean_iou": mean_iou,

            "gt_match_coverage":
                matched_frames / total_frames,

            "first_time":
                group["global_time"].min(),

            "last_time":
                group["global_time"].max()
        }

        camera_mapping.append(record)
        mapping_rows.append(record)

    camera_mapping = pd.DataFrame(
        camera_mapping
    )

    mapped = camera_mapping[
        camera_mapping["status"] == "mapped"
    ]

    mapped_with_feature = mapped[
        mapped["has_embedding"]
    ]

    for gt_id, group in mapped.groupby("gt_id"):

        if len(group) > 1:

            fragment_rows.append({
                "camera": camera,
                "gt_id": int(gt_id),
                "local_id_count": len(group),
                "local_ids": ",".join(
                    map(str, group["local_id"])
                )
            })

    print(f"\n===== {camera} =====")

    print("Local IDs:", len(camera_mapping))

    print(
        "Cached IDs:",
        len(cached_ids)
    )

    print(
        "Reliable GT mappings:",
        len(mapped)
    )

    print(
        "Mapped with embedding:",
        len(mapped_with_feature)
    )

    print(
        "Unique mapped GT vehicles:",
        mapped["gt_id"].nunique()
    )

    print(
        "Mapped without embedding:",
        len(mapped) - len(mapped_with_feature)
    )

    print("\nMapping status:")

    print(
        camera_mapping["status"].value_counts()
    )

    print(
        "\nGT vehicles with multiple Local IDs:",
        sum(
            mapped.groupby("gt_id").size() > 1
        )
    )


mapping = pd.DataFrame(mapping_rows)

mapping.to_csv(
    OUTPUT / "local_to_gt.csv",
    index=False
)

pd.DataFrame(
    frame_rows,
    columns=[
        "camera", "frame_id",
        "local_id", "gt_id", "iou"
    ]
).to_csv(
    OUTPUT / "frame_matches.csv",
    index=False
)

pd.DataFrame(
    fragment_rows,
    columns=[
        "camera", "gt_id",
        "local_id_count", "local_ids"
    ]
).to_csv(
    OUTPUT / "fragmentation_candidates.csv",
    index=False
)

print("\nSaved to:", OUTPUT)
