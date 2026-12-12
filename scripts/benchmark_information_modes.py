
import argparse
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.reid import VehicleReID

from src.embedding_codec import (
    normalize,
    encode_float32,
    decode_float32,
    encode_int8,
    decode_int8,
    encode_jpeg,
    decode_jpeg
)


parser = argparse.ArgumentParser()

parser.add_argument(
    "--manifest",
    type=Path,
    default=ROOT / "results/reid_crops/manifest.csv"
)

parser.add_argument(
    "--limit",
    type=int,
    default=0
)

args = parser.parse_args()

OUTPUT = ROOT / "results/information_modes"
OUTPUT.mkdir(parents=True, exist_ok=True)

model = VehicleReID(
    ROOT / "models/vehicle_reid.onnx"
)

manifest = pd.read_csv(args.manifest)

if args.limit > 0:
    manifest = manifest.sample(
        min(args.limit, len(manifest)),
        random_state=42
    )

rows = []
features = []


def timed(function, *args):

    start = time.perf_counter()

    result = function(*args)

    elapsed = (
        time.perf_counter() - start
    ) * 1000

    return result, elapsed


def json_size(payload):

    return len(
        json.dumps(
            payload,
            separators=(",", ":")
        ).encode("utf-8")
    )


# Warm up CPU inference
warmup = np.zeros(
    (208, 208, 3),
    dtype=np.uint8
)

for _ in range(10):
    model.extract(warmup)


for number, row in enumerate(
    manifest.itertuples(), 1
):

    image_path = args.manifest.resolve().parent / str(row.image_path)

    image = cv2.imread(str(image_path))

    if image is None:

        print("Cannot read:", image_path)
        continue

    original, original_ms = timed(
        model.extract,
        image
    )

    original = normalize(original)

    modes = [
        ("float32", None),
        ("int8", None),
        ("jpeg", 50),
        ("jpeg", 75),
        ("jpeg", 95)
    ]

    for mode, quality in modes:

        source_reid_ms = 0.0
        target_reid_ms = 0.0

        if mode == "float32":

            payload, encode_ms = timed(
                encode_float32,
                original
            )

            recovered, decode_ms = timed(
                decode_float32,
                payload
            )

            source_reid_ms = original_ms

        elif mode == "int8":

            payload, encode_ms = timed(
                encode_int8,
                original
            )

            recovered, decode_ms = timed(
                decode_int8,
                payload
            )

            source_reid_ms = original_ms

        else:

            payload, encode_ms = timed(
                encode_jpeg,
                image,
                quality
            )

            decoded, decode_ms = timed(
                decode_jpeg,
                payload
            )

            recovered, target_reid_ms = timed(
                model.extract,
                decoded
            )

            recovered = normalize(recovered)

        label = (
            mode if quality is None
            else f"jpeg_{quality}"
        )

        similarity = float(
            np.dot(original, recovered)
        )

        rows.append({
            "vehicle_id": int(row.vehicle_id),
            "camera": row.camera,
            "frame_id": int(row.frame_id),
            "mode": label,
            "payload_bytes": json_size(payload),
            "encode_ms": encode_ms,
            "decode_ms": decode_ms,
            "source_reid_ms": source_reid_ms,
            "target_reid_ms": target_reid_ms,
            "compute_ms": (
                encode_ms
                + decode_ms
                + source_reid_ms
                + target_reid_ms
            ),
            "similarity_to_original": similarity
        })

        features.append({
            "vehicle_id": int(row.vehicle_id),
            "camera": row.camera,
            "frame_id": int(row.frame_id),
            "mode": label,
            "embedding": recovered
        })

    if number % 100 == 0:
        print(
            f"Processed {number}/{len(manifest)}"
        )


result = pd.DataFrame(rows)

if result.empty:
    raise RuntimeError("No valid crops")


result.to_csv(
    OUTPUT / "mode_details.csv",
    index=False
)

summary = result.groupby("mode").agg(

    samples=("payload_bytes", "size"),

    mean_payload_bytes=(
        "payload_bytes", "mean"
    ),

    p95_payload_bytes=(
        "payload_bytes",
        lambda x: x.quantile(.95)
    ),

    mean_encode_ms=("encode_ms", "mean"),

    mean_decode_ms=("decode_ms", "mean"),

    mean_source_reid_ms=(
        "source_reid_ms", "mean"
    ),

    mean_target_reid_ms=(
        "target_reid_ms", "mean"
    ),

    mean_compute_ms=("compute_ms", "mean"),

    mean_feature_similarity=(
        "similarity_to_original", "mean"
    ),

    min_feature_similarity=(
        "similarity_to_original", "min"
    )

).reset_index()

summary.to_csv(
    OUTPUT / "mode_summary.csv",
    index=False
)

np.savez_compressed(
    OUTPUT / "mode_embeddings.npz",

    vehicle_ids=np.array([
        x["vehicle_id"] for x in features
    ]),

    cameras=np.array([
        x["camera"] for x in features
    ]),

    frame_ids=np.array([
        x["frame_id"] for x in features
    ]),

    modes=np.array([
        x["mode"] for x in features
    ]),

    embeddings=np.stack([
        x["embedding"] for x in features
    ])
)

print("\n===== INFORMATION MODE SUMMARY =====")

print(
    summary.round(5).to_string(index=False)
)

print("\nSaved to:", OUTPUT)
