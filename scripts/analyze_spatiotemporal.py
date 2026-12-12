
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]

DATASET = (
    ROOT / "datasets" / "CityFlowV2"
    / "validation" / "S02"
)

OUTPUT = ROOT / "results" / "spatiotemporal"
OUTPUT.mkdir(parents=True, exist_ok=True)

CAMERAS = ["c007", "c006", "c009"]

FPS = 10.0

OFFSETS = {
    "c007": 8.061,
    "c006": 0.000,
    "c009": 0.660
}

COLUMNS = [
    "frame_id", "gt_id",
    "left", "top", "width", "height",
    "conf", "x", "y", "z"
]

records = []

for camera in CAMERAS:

    gt = pd.read_csv(
        DATASET / camera / "gt" / "gt.txt",
        header=None,
        names=COLUMNS
    )

    gt["global_time"] = (
        (gt["frame_id"] - 1) / FPS
        + OFFSETS[camera]
    )

    # Bounding box bottom center
    gt["bx"] = gt["left"] + gt["width"] / 2
    gt["by"] = gt["top"] + gt["height"]

    for gt_id, group in gt.groupby("gt_id"):

        group = group.sort_values("frame_id")

        first = group.iloc[0]
        last = group.iloc[-1]

        # Smooth start/end positions using 5 frames
        start_pos = group.head(5)[
            ["bx", "by"]
        ].mean().to_numpy()

        end_pos = group.tail(5)[
            ["bx", "by"]
        ].mean().to_numpy()

        dx, dy = end_pos - start_pos

        records.append({
            "camera": camera,
            "gt_id": int(gt_id),
            "first_frame": int(first["frame_id"]),
            "last_frame": int(last["frame_id"]),
            "first_time": first["global_time"],
            "last_time": last["global_time"],
            "duration": (
                last["global_time"]
                - first["global_time"]
            ),
            "frames": len(group),
            "start_x": start_pos[0],
            "start_y": start_pos[1],
            "end_x": end_pos[0],
            "end_y": end_pos[1],
            "dx": dx,
            "dy": dy,
            "direction_deg": np.degrees(
                np.arctan2(dy, dx)
            )
        })

tracks = pd.DataFrame(records)

tracks.to_csv(
    OUTPUT / "corrected_gt_tracks.csv",
    index=False
)

source = tracks[
    tracks["camera"] == "c007"
]

pair_rows = []
window_rows = []

WINDOWS = [
    (-5, 5),
    (-10, 5),
    (-15, 10),
    (-20, 15),
    (-30, 20),
    (-60, 30)
]

for target in ["c006", "c009"]:

    gallery = tracks[
        tracks["camera"] == target
    ]

    pairs = source.merge(
        gallery,
        on="gt_id",
        suffixes=("_src", "_dst")
    )

    pairs["delta_time"] = (
        pairs["first_time_dst"]
        - pairs["last_time_src"]
    )

    pairs["overlap_seconds"] = np.maximum(
        0,
        np.minimum(
            pairs["last_time_src"],
            pairs["last_time_dst"]
        )
        - np.maximum(
            pairs["first_time_src"],
            pairs["first_time_dst"]
        )
    )

    pairs["interval_gap"] = np.maximum(
        0,
        np.maximum(
            pairs["first_time_src"],
            pairs["first_time_dst"]
        )
        - np.minimum(
            pairs["last_time_src"],
            pairs["last_time_dst"]
        )
    )

    pairs["target_camera"] = target

    pair_rows.append(pairs)

    dt = pairs["delta_time"]

    print(f"\n===== c007 -> {target} =====")
    print("Shared vehicles:", len(pairs))

    print(
        "Overlapping intervals:",
        (pairs["overlap_seconds"] > 0).sum()
    )

    print(
        "Target begins after source ends:",
        (dt > 0).sum()
    )

    print(
        "Target ends before source starts:",
        (
            pairs["last_time_dst"]
            < pairs["first_time_src"]
        ).sum()
    )

    print("\nDelta-time percentiles:")
    print(
        dt.quantile([
            0, .05, .10, .25, .5,
            .75, .90, .95, 1
        ]).round(3)
    )

    print("\nWindow sensitivity:")

    for low, high in WINDOWS:

        retained = dt.between(low, high)

        recall = retained.mean()

        window_rows.append({
            "target_camera": target,
            "low": low,
            "high": high,
            "total_positive_pairs": len(pairs),
            "retained_positive_pairs": retained.sum(),
            "candidate_recall": recall
        })

        print(
            f"[{low}, {high}] s: "
            f"{retained.sum()}/{len(pairs)} "
            f"({recall:.2%})"
        )

pairs = pd.concat(
    pair_rows,
    ignore_index=True
)

pairs.to_csv(
    OUTPUT / "corrected_camera_pairs.csv",
    index=False
)

pd.DataFrame(window_rows).to_csv(
    OUTPUT / "window_sensitivity.csv",
    index=False
)

# Compare camera membership.
# This is NOT a next-camera direction label.

ids6 = set(
    tracks.loc[
        tracks["camera"] == "c006",
        "gt_id"
    ]
)

ids9 = set(
    tracks.loc[
        tracks["camera"] == "c009",
        "gt_id"
    ]
)

routes = source.copy()

routes["seen_in_c006"] = routes["gt_id"].isin(ids6)
routes["seen_in_c009"] = routes["gt_id"].isin(ids9)

routes["camera_membership"] = np.select(
    [
        routes["seen_in_c006"]
        & routes["seen_in_c009"],

        routes["seen_in_c006"],

        routes["seen_in_c009"]
    ],
    [
        "both",
        "c006_only",
        "c009_only"
    ],
    default="neither"
)

routes.to_csv(
    OUTPUT / "source_camera_membership.csv",
    index=False
)

print("\n===== Camera membership =====")
print(
    routes["camera_membership"].value_counts()
)

print("\nSaved to:", OUTPUT)
