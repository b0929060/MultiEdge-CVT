
from pathlib import Path
from itertools import combinations

import cv2
import pandas as pd


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATASET_ROOT = PROJECT_ROOT / "datasets" / "CityFlowV2"
OUTPUT_ROOT = PROJECT_ROOT / "results" / "dataset_analysis"

OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)

GT_COLUMNS = [
    "frame", "vehicle_id",
    "left", "top", "width", "height",
    "conf", "x", "y", "z"
]


def read_gt(path):
    return pd.read_csv(
        path,
        header=None,
        names=GT_COLUMNS
    )


def get_video_info(path):
    cap = cv2.VideoCapture(str(path))

    info = {
        "fps": cap.get(cv2.CAP_PROP_FPS),
        "frame_count": int(
            cap.get(cv2.CAP_PROP_FRAME_COUNT)
        ),
        "width": int(
            cap.get(cv2.CAP_PROP_FRAME_WIDTH)
        ),
        "height": int(
            cap.get(cv2.CAP_PROP_FRAME_HEIGHT)
        ),
        "video_readable": cap.isOpened()
    }

    cap.release()

    fps = info["fps"]

    info["duration_sec"] = (
        info["frame_count"] / fps
        if fps > 0 else 0
    )

    return info


camera_rows = []
pair_rows = []
triple_rows = []
vehicle_rows = []

if not DATASET_ROOT.exists():
    raise FileNotFoundError(DATASET_ROOT)


for split in ["train", "validation", "test"]:

    split_dir = DATASET_ROOT / split

    if not split_dir.exists():
        continue

    for scenario_dir in sorted(split_dir.iterdir()):

        if not scenario_dir.is_dir():
            continue

        scenario = scenario_dir.name
        camera_ids = {}

        print(f"\n{'=' * 60}")
        print(f"{split} / {scenario}")
        print("=" * 60)

        for camera_dir in sorted(scenario_dir.iterdir()):

            if not camera_dir.is_dir():
                continue

            video_path = camera_dir / "vdo.avi"
            gt_path = camera_dir / "gt" / "gt.txt"

            if not video_path.exists():
                continue

            camera = camera_dir.name

            info = get_video_info(video_path)

            row = {
                "split": split,
                "scenario": scenario,
                "camera": camera,
                **info,
                "has_gt": gt_path.exists(),
                "vehicle_count": None,
                "bbox_count": None
            }

            if gt_path.exists():

                gt = read_gt(gt_path)

                ids = set(
                    gt["vehicle_id"].astype(int).unique()
                )

                camera_ids[camera] = ids

                row["vehicle_count"] = len(ids)
                row["bbox_count"] = len(gt)

                for vehicle_id, group in gt.groupby("vehicle_id"):

                    vehicle_rows.append({
                        "split": split,
                        "scenario": scenario,
                        "camera": camera,
                        "vehicle_id": int(vehicle_id),
                        "first_frame": int(group["frame"].min()),
                        "last_frame": int(group["frame"].max()),
                        "bbox_count": len(group)
                    })

            camera_rows.append(row)

            print(
                f"{camera}: "
                f"FPS={info['fps']:.2f}, "
                f"duration={info['duration_sec']:.1f}s, "
                f"vehicles={row['vehicle_count']}"
            )

        # Analyze camera pairs
        for a, b in combinations(camera_ids, 2):

            shared = camera_ids[a] & camera_ids[b]

            pair_rows.append({
                "split": split,
                "scenario": scenario,
                "camera_a": a,
                "camera_b": b,
                "shared_vehicle_count": len(shared),
                "shared_vehicle_ids": " ".join(
                    map(str, sorted(shared))
                )
            })

        # Analyze camera triples
        for a, b, c in combinations(camera_ids, 3):

            ab = camera_ids[a] & camera_ids[b]
            ac = camera_ids[a] & camera_ids[c]
            bc = camera_ids[b] & camera_ids[c]

            shared_all = (
                camera_ids[a]
                & camera_ids[b]
                & camera_ids[c]
            )

            shared_any_pair = ab | ac | bc

            triple_rows.append({
                "split": split,
                "scenario": scenario,
                "camera_a": a,
                "camera_b": b,
                "camera_c": c,
                "shared_ab": len(ab),
                "shared_ac": len(ac),
                "shared_bc": len(bc),
                "shared_all_three": len(shared_all),
                "shared_at_least_two": len(shared_any_pair),
                "pairwise_score": len(ab) + len(ac) + len(bc)
            })


camera_df = pd.DataFrame(camera_rows)
pair_df = pd.DataFrame(pair_rows)
triple_df = pd.DataFrame(triple_rows)
vehicle_df = pd.DataFrame(vehicle_rows)

if not pair_df.empty:
    pair_df = pair_df.sort_values(
        "shared_vehicle_count",
        ascending=False
    )

if not triple_df.empty:
    triple_df = triple_df.sort_values(
        ["shared_at_least_two", "pairwise_score"],
        ascending=False
    )

camera_df.to_csv(
    OUTPUT_ROOT / "camera_summary.csv",
    index=False
)

pair_df.to_csv(
    OUTPUT_ROOT / "camera_pairs.csv",
    index=False
)

triple_df.to_csv(
    OUTPUT_ROOT / "camera_triples.csv",
    index=False
)

vehicle_df.to_csv(
    OUTPUT_ROOT / "vehicle_tracks.csv",
    index=False
)

print("\n" + "=" * 60)
print("TOP 10 TRAIN CAMERA PAIRS")
print("=" * 60)

if not pair_df.empty:
    print(
        pair_df[pair_df["split"] == "train"]
        .drop(columns=["shared_vehicle_ids"])
        .head(10)
        .to_string(index=False)
    )

print("\n" + "=" * 60)
print("TOP 10 TRAIN CAMERA TRIPLES")
print("=" * 60)

if not triple_df.empty:
    print(
        triple_df[triple_df["split"] == "train"]
        .head(10)
        .to_string(index=False)
    )

print(f"\nResults saved to: {OUTPUT_ROOT}")
