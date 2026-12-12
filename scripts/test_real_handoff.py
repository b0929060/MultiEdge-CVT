
from pathlib import Path
import sys
import json

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.handoff_client import (
    send_handoff,
    match_vehicle
)

RUN = (
    ROOT / "results"
    / "multicam_tracking"
    / "20261211_111517"
)

FEATURE_DIR = RUN / "features"

OUTPUT = RUN / "handoff_evaluation"
OUTPUT.mkdir(parents=True, exist_ok=True)

CAMERAS = ["c007", "c006", "c009"]

features = {}

# Load real tracklet embeddings.
for camera in CAMERAS:

    with np.load(
        FEATURE_DIR / f"{camera}.npz"
    ) as data:

        features[camera] = {
            int(local_id): embedding.copy()

            for local_id, embedding in zip(
                data["local_ids"],
                data["embeddings"]
            )
        }

    print(
        camera,
        "Loaded embeddings:",
        len(features[camera])
    )

mapping = pd.read_csv(
    RUN / "mapping_evaluation"
    / "local_to_gt.csv"
)

mapping = mapping[
    mapping["status"] == "mapped"
]

gt_lookup = {
    (row.camera, int(row.local_id)):
        int(row.gt_id)

    for row in mapping.itertuples()
}


def cosine(a, b):

    return float(
        np.dot(a, b)
        / max(
            np.linalg.norm(a)
            * np.linalg.norm(b),
            1e-8
        )
    )


CASES = [
    {
        "source": "c007",
        "source_id": 75,
        "target": "c006",
        "target_id": 514
    },
    {
        "source": "c007",
        "source_id": 170,
        "target": "c009",
        "target_id": 372
    }
]

results = []

for case in CASES:

    source = case["source"]
    source_id = case["source_id"]

    target = case["target"]
    target_id = case["target_id"]

    source_feature = features[source][source_id]
    target_feature = features[target][target_id]

    source_gt = gt_lookup.get(
        (source, source_id)
    )

    target_gt = gt_lookup.get(
        (target, target_id)
    )

    if (
        source_gt is None
        or source_gt != target_gt
    ):

        raise ValueError(
            f"Invalid test pair: {case}"
        )

    global_id = f"{source}-L{source_id}"

    offline_score = cosine(
        source_feature,
        target_feature
    )

    # Synthetic video times for communication
    # testing only, not real handoff latency.
    send_time = 170.0
    match_time = 172.0

    print("\n" + "=" * 45)

    print(
        f"{source} ID {source_id} -> "
        f"{target} ID {target_id}"
    )

    print("Evaluation GT:", source_gt)
    print("Offline similarity:", offline_score)

    # Step 1: Send real source embedding.
    sent = send_handoff(
        source_camera=source,
        target_camera=target,
        global_id=global_id,
        event_time=send_time,
        embedding=source_feature,
        ttl=15.0
    )

    print("\nSend result:")
    print(sent)

    # Step 2: Match real positive embedding.
    positive = match_vehicle(
        target_camera=target,
        local_id=target_id,
        event_time=match_time,
        embedding=target_feature,
        threshold=0.4
    )

    print("\nPositive match:")
    print(positive)

    online_score = positive.get(
        "similarity",
        float("nan")
    )

    score_error = abs(
        offline_score - online_score
    )

    passed = (
        positive.get("matched", False)
        and positive.get("global_id") == global_id
        and score_error < 1e-5
    )

    results.append({
        "source_camera": source,
        "source_id": source_id,
        "target_camera": target,
        "target_id": target_id,
        "gt_id": source_gt,
        "test_type": "positive",
        "offline_similarity": offline_score,
        "online_similarity": online_score,
        "similarity_error": score_error,
        "matched": positive.get("matched"),
        "payload_bytes": sent["payload_bytes"],
        "send_rtt_ms": sent["request_rtt_ms"],
        "match_rtt_ms": positive.get(
            "request_rtt_ms"
        ),
        "matching_ms": positive.get(
            "matching_ms"
        ),
        "passed": passed
    })

    print("Positive test passed:", passed)

    # Step 3: Select the most similar known
    # different vehicle as a hard negative.
    negatives = []

    for local_id, embedding in features[target].items():

        candidate_gt = gt_lookup.get(
            (target, local_id)
        )

        if candidate_gt is None:
            continue

        if candidate_gt == source_gt:
            continue

        score = cosine(
            source_feature,
            embedding
        )

        negatives.append((
            local_id,
            candidate_gt,
            score
        ))

    if not negatives:
        continue

    negative_id, negative_gt, negative_score = max(
        negatives,
        key=lambda item: item[2]
    )

    negative = match_vehicle(
        target_camera=target,
        local_id=negative_id,
        event_time=match_time,
        embedding=features[target][negative_id],
        threshold=0.4
    )

    print("\nHard negative match:")
    print("Negative Local ID:", negative_id)
    print("Negative GT:", negative_gt)
    print("Offline similarity:", negative_score)
    print(negative)

    negative_passed = not negative.get(
        "matched", False
    )

    negative_online_score = negative.get(
        "similarity",
        float("nan")
    )

    results.append({
        "source_camera": source,
        "source_id": source_id,
        "target_camera": target,
        "target_id": negative_id,
        "gt_id": negative_gt,
        "test_type": "hard_negative",
        "offline_similarity": negative_score,
        "online_similarity": negative_online_score,
        "similarity_error": abs(
            negative_score - negative_online_score
        ),
        "matched": negative.get("matched"),
        "payload_bytes": None,
        "send_rtt_ms": None,
        "match_rtt_ms": negative.get(
            "request_rtt_ms"
        ),
        "matching_ms": negative.get(
            "matching_ms"
        ),
        "passed": negative_passed
    })

    print(
        "Hard negative rejected:",
        negative_passed
    )

result = pd.DataFrame(results)

result.to_csv(
    OUTPUT / "real_handoff_results.csv",
    index=False
)

print("\n===== REAL HANDOFF SUMMARY =====")

print(
    result[
        [
            "source_camera",
            "target_camera",
            "test_type",
            "offline_similarity",
            "online_similarity",
            "matched",
            "passed"
        ]
    ].to_string(index=False)
)

print("\nSaved to:", OUTPUT)

