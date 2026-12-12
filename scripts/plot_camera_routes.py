
from pathlib import Path

import cv2
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]

CAM = (
    ROOT / "datasets" / "CityFlowV2"
    / "validation" / "S02" / "c007"
)

OUT = ROOT / "results" / "spatiotemporal"

routes = pd.read_csv(
    OUT / "source_camera_membership.csv"
)

gt = pd.read_csv(
    CAM / "gt" / "gt.txt",
    header=None,
    names=[
        "frame", "gt_id",
        "left", "top", "width", "height",
        "conf", "x", "y", "z"
    ]
)

cap = cv2.VideoCapture(
    str(CAM / "vdo.avi")
)

ok, background = cap.read()
cap.release()

if not ok:
    raise RuntimeError("Cannot load background")

gt["bx"] = gt["left"] + gt["width"] / 2
gt["by"] = gt["top"] + gt["height"]

COLORS = {
    "c006_only": (255, 100, 0),
    "c009_only": (0, 220, 0),
    "both": (0, 180, 255),
    "neither": (180, 180, 180)
}

for membership, color in COLORS.items():

    canvas = background.copy()

    subset = routes[
        routes["camera_membership"] == membership
    ]

    overlay = canvas.copy()

    for row in subset.itertuples():

        track = gt[
            gt["gt_id"] == row.gt_id
        ].sort_values("frame")

        points = track[
            ["bx", "by"]
        ].to_numpy().astype(np.int32)

        if len(points) < 2:
            continue

        cv2.polylines(
            overlay,
            [points],
            False,
            color,
            2
        )

        cv2.circle(
            overlay,
            tuple(points[-1]),
            6,
            color,
            -1
        )

        cv2.putText(
            overlay,
            str(row.gt_id),
            tuple(points[-1]),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            color,
            1
        )

    canvas = cv2.addWeighted(
        overlay, 0.85,
        canvas, 0.15, 0
    )

    cv2.putText(
        canvas,
        f"{membership}: {len(subset)} vehicles",
        (20, 40),
        cv2.FONT_HERSHEY_SIMPLEX,
        1,
        (255, 255, 255),
        2
    )

    cv2.imwrite(
        str(OUT / f"routes_{membership}.jpg"),
        canvas
    )

    print(membership, len(subset))

print("Saved to:", OUT)
