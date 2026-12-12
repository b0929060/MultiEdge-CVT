
import argparse
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.handoff_client import (
    send_handoff,
    match_vehicle
)


# ==================================================
# Configuration
# ==================================================

parser = argparse.ArgumentParser()

parser.add_argument(
    "--run-dir",
    type=Path,
    required=True
)

parser.add_argument(
    "--ttl",
    type=float,
    default=15.0
)

parser.add_argument(
    "--threshold",
    type=float,
    default=0.4
)

parser.add_argument(
    "--send-interval",
    type=float,
    default=5.0
)

args = parser.parse_args()

if args.ttl <= 0 or args.send_interval <= 0:
    parser.error("TTL and send interval must be positive")

if not -1 <= args.threshold <= 1:
    parser.error("Invalid threshold")

RUN = args.run_dir.resolve()

EVENT_FILE = RUN / "feature_events.npz"

OUTPUT = RUN / "distributed_handoff" / (
    f"ttl_{args.ttl:g}_"
    f"interval_{args.send_interval:g}_"
    f"threshold_{args.threshold:g}"
)

OUTPUT.mkdir(parents=True, exist_ok=True)

SOURCE = "c007"

TARGETS = ["c006", "c009"]

PEERS = {
    "c007": "http://127.0.0.1:8007",
    "c006": "http://127.0.0.1:8006",
    "c009": "http://127.0.0.1:8009"
}


# ==================================================
# Check servers and reset experiment state
# ==================================================

if not EVENT_FILE.exists():
    raise FileNotFoundError(EVENT_FILE)

for camera, url in PEERS.items():

    response = requests.get(
        url + "/health",
        timeout=3
    )

    response.raise_for_status()

    health = response.json()

    if health.get("camera") != camera:
        raise RuntimeError(
            f"Wrong server: {camera}"
        )

    response = requests.post(
        url + "/reset",
        timeout=3
    )

    response.raise_for_status()

    print(camera, "ready and reset")


# ==================================================
# Load chronological feature events
# ==================================================

with np.load(EVENT_FILE) as data:

    cameras = data["cameras"].astype(str)

    local_ids = data["local_ids"].astype(int)

    frame_ids = data["frame_ids"].astype(int)

    timestamps = data["global_times"].astype(float)

    embeddings = data["embeddings"].astype(
        np.float32
    )

if len(timestamps) == 0:
    raise RuntimeError("No feature events")

if not (
    len(cameras)
    == len(local_ids)
    == len(frame_ids)
    == len(timestamps)
    == len(embeddings)
):
    raise RuntimeError("Inconsistent event arrays")

if embeddings.shape != (len(timestamps), 512):
    raise RuntimeError("Invalid embedding shape")

if not np.isfinite(timestamps).all():
    raise RuntimeError("Invalid timestamps")

if not np.isfinite(embeddings).all():
    raise RuntimeError("Invalid embeddings")

order = np.argsort(
    timestamps,
    kind="stable"
)

print("\nFeature events:", len(order))

print(
    "Video time range:",
    timestamps.min(),
    timestamps.max()
)


# ==================================================
# Experiment state
# ==================================================

source_identities = {}

target_identities = {}

last_sent = {}

send_rows = []

match_rows = []

comparisons = 0

total_payload = 0

start = time.perf_counter()


# ==================================================
# Replay events
# ==================================================

for event_number, i in enumerate(order, 1):

    camera = str(cameras[i])

    local_id = int(local_ids[i])

    frame_id = int(frame_ids[i])

    timestamp = float(timestamps[i])

    feature = embeddings[i]

    key = (camera, local_id)

    # ----------------------------------------------
    # Source camera
    # ----------------------------------------------

    if camera == SOURCE:

        if key not in source_identities:

            source_identities[key] = (
                f"{camera}-L{local_id}"
            )

        global_id = source_identities[key]

        previous_send = last_sent.get(
            key,
            -float("inf")
        )

        if (
            timestamp - previous_send
            < args.send_interval
        ):
            continue

        # Broadcast baseline: send to both cameras.
        for target in TARGETS:

            result = send_handoff(
                source_camera=camera,

                target_camera=target,

                global_id=global_id,

                event_time=timestamp,

                embedding=feature,

                ttl=args.ttl
            )

            total_payload += result[
                "payload_bytes"
            ]

            send_rows.append({
                "source_camera": camera,

                "source_local_id": local_id,

                "target_camera": target,

                "global_id": global_id,

                "frame_id": frame_id,

                "global_time": timestamp,

                "event_id": result["event_id"],

                "payload_bytes":
                    result["payload_bytes"],

                "request_rtt_ms":
                    result["request_rtt_ms"]
            })

        last_sent[key] = timestamp

    # ----------------------------------------------
    # Target cameras
    # ----------------------------------------------

    elif camera in TARGETS:

        # Skip already confirmed local identities.
        if key in target_identities:
            continue

        result = match_vehicle(
            target_camera=camera,

            local_id=local_id,

            event_time=timestamp,

            embedding=feature,

            threshold=args.threshold
        )

        candidates = result.get(
            "candidate_count",
            0
        )

        comparisons += candidates

        matched = result.get(
            "matched",
            False
        )

        match_rows.append({
            "camera": camera,

            "local_id": local_id,

            "frame_id": frame_id,

            "global_time": timestamp,

            "matched": matched,

            "global_id":
                result.get("global_id"),

            "similarity":
                result.get("similarity"),

            "reason":
                result.get("reason", "matched"),

            "candidate_count": candidates,

            "matching_ms":
                result.get("matching_ms"),

            "request_rtt_ms":
                result.get("request_rtt_ms")
        })

        if matched:

            target_identities[key] = {
                "global_id": result["global_id"],

                "assigned_time": timestamp,

                "similarity":
                    result.get("similarity")
            }

            print(
                f"[{timestamp:.3f}s] "
                f"{camera} ID {local_id} -> "
                f"{result['global_id']}"
            )


# ==================================================
# Save assignments
# ==================================================

assignment_rows = []

for key, global_id in source_identities.items():

    camera, local_id = key

    assignment_rows.append({
        "camera": camera,

        "local_id": local_id,

        "global_id": global_id,

        "inherited": False,

        "assigned_time": None,

        "similarity": None
    })


# Include all target tracklets.
# Unmatched tracks get distinct local identities.

target_keys = {
    (str(camera), int(local_id))

    for camera, local_id in zip(
        cameras, local_ids
    )

    if camera in TARGETS
}

for key in sorted(target_keys):

    camera, local_id = key

    record = target_identities.get(key)

    if record is None:

        assignment_rows.append({
            "camera": camera,

            "local_id": local_id,

            "global_id":
                f"{camera}-L{local_id}",

            "inherited": False,

            "assigned_time": None,

            "similarity": None
        })

    else:

        assignment_rows.append({
            "camera": camera,

            "local_id": local_id,

            "global_id": record["global_id"],

            "inherited": True,

            "assigned_time":
                record["assigned_time"],

            "similarity":
                record["similarity"]
        })


# ==================================================
# Export experiment results
# ==================================================

sends = pd.DataFrame(send_rows)

matches = pd.DataFrame(match_rows)

assignments = pd.DataFrame(assignment_rows)

sends.to_csv(
    OUTPUT / "send_events.csv",
    index=False
)

matches.to_csv(
    OUTPUT / "match_events.csv",
    index=False
)

assignments.to_csv(
    OUTPUT / "global_assignments.csv",
    index=False
)

wall_time = time.perf_counter() - start

summary = {
    "feature_events": len(order),

    "source_local_ids":
        len(source_identities),

    "target_local_ids":
        len(target_keys),

    "handoff_messages":
        len(send_rows),

    "matching_requests":
        len(match_rows),

    "successful_handoffs":
        len(target_identities),

    "candidate_identity_count_sum":
        comparisons,

    "total_handoff_payload_bytes":
        total_payload,

    "replay_wall_time_s":
        wall_time
}

pd.DataFrame([summary]).to_csv(
    OUTPUT / "summary.csv",
    index=False
)


# ==================================================
# Print summary
# ==================================================

print("\n===== DISTRIBUTED HANDOFF SUMMARY =====")

for key, value in summary.items():

    print(f"{key}: {value}")

if not sends.empty:

    print(
        "Mean send RTT:",
        round(
            sends["request_rtt_ms"].mean(),
            3
        ),
        "ms"
    )

    print(
        "P95 send RTT:",
        round(
            sends["request_rtt_ms"].quantile(.95),
            3
        ),
        "ms"
    )

if not matches.empty:

    print(
        "Mean match RTT:",
        round(
            matches["request_rtt_ms"].mean(),
            3
        ),
        "ms"
    )

    print(
        "Mean matching time:",
        round(
            matches["matching_ms"].mean(),
            4
        ),
        "ms"
    )

    print("\nMatching outcomes:")

    print(
        matches["reason"].value_counts()
    )

print("\nSaved to:", OUTPUT)
