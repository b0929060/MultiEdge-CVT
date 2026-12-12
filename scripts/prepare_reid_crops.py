
from pathlib import Path

import cv2
import pandas as pd
import numpy as np

ROOT = Path(__file__).resolve().parents[1]

DATASET = ROOT / "datasets" / "CityFlowV2"
OUTPUT = ROOT / "results" / "reid_crops"

OUTPUT.mkdir(parents=True, exist_ok=True)

CAMERAS = ["c007", "c006", "c009"]
SPLIT = "validation"
SCENARIO = "S02"

SAMPLES_PER_TRACK = 5
MIN_WIDTH = 40
MIN_HEIGHT = 30

GT_COLUMNS = [
    "frame", "vehicle_id",
    "left", "top", "width", "height",
    "conf", "x", "y", "z"
]

manifest = []

for camera in CAMERAS:

    camera_dir = (
        DATASET / SPLIT / SCENARIO / camera
    )

    gt = pd.read_csv(
        camera_dir / "gt" / "gt.txt",
        header=None,
        names=GT_COLUMNS
    )

    gt = gt[
        (gt["width"] >= MIN_WIDTH)
        & (gt["height"] >= MIN_HEIGHT)
    ].copy()

    gt["area"] = gt["width"] * gt["height"]

    selected = []

    for vehicle_id, group in gt.groupby("vehicle_id"):

        # Keep relatively large vehicle crops.
        group = group.sort_values(
            "area",
            ascending=False
        )

        pool_size = max(
            SAMPLES_PER_TRACK,
            int(len(group) * 0.3)
        )

        pool = group.head(pool_size)

        # Sample across different frames.
        pool = pool.sort_values("frame")

        indices = np.linspace(
            0,
            len(pool) - 1,
            min(SAMPLES_PER_TRACK, len(pool)),
            dtype=int
        )

        selected.append(pool.iloc[indices])

    if not selected:
        continue

    selected = pd.concat(selected)
    selected = selected.sort_values("frame")

    targets = {
        int(frame): rows
        for frame, rows in selected.groupby("frame")
    }

    cap = cv2.VideoCapture(
        str(camera_dir / "vdo.avi")
    )

    if not cap.isOpened():
        raise RuntimeError(f"Cannot open {camera}")

    frame_id = 0
    saved = 0
    last_target = max(targets)

    while frame_id < last_target:

        ret, frame = cap.read()

        if not ret:
            break

        frame_id += 1

        if frame_id not in targets:
            continue

        H, W = frame.shape[:2]

        for _, row in targets[frame_id].iterrows():

            vehicle_id = int(row["vehicle_id"])

            x1 = max(0, int(row["left"]))
            y1 = max(0, int(row["top"]))

            x2 = min(
                W,
                int(row["left"] + row["width"])
            )

            y2 = min(
                H,
                int(row["top"] + row["height"])
            )

            if x2 <= x1 or y2 <= y1:
                continue

            crop = frame[y1:y2, x1:x2]

            if (
                crop.shape[1] < MIN_WIDTH
                or crop.shape[0] < MIN_HEIGHT
            ):
                continue

            save_dir = (
                OUTPUT / str(vehicle_id) / camera
            )

            save_dir.mkdir(
                parents=True,
                exist_ok=True
            )

            path = save_dir / f"{frame_id:06d}.jpg"

            if not cv2.imwrite(str(path), crop):
                continue

            manifest.append({
                "vehicle_id": vehicle_id,
                "camera": camera,
                "frame_id": frame_id,
                "width": crop.shape[1],
                "height": crop.shape[0],
                "image_path": str(
                    path.relative_to(OUTPUT)
                )
            })

            saved += 1

    cap.release()

    print(f"{camera}: saved {saved} crops")

manifest = pd.DataFrame(manifest)

if manifest.empty:
    raise RuntimeError("No vehicle crops saved")

manifest.to_csv(
    OUTPUT / "manifest.csv",
    index=False
)

print("\n===== Re-ID Crop Summary =====")
print("Images:", len(manifest))
print("Vehicles:", manifest["vehicle_id"].nunique())

print("\nImages per camera:")
print(manifest.groupby("camera").size())

print("\nSaved to:", OUTPUT)
