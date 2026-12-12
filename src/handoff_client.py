
import base64
import time
import uuid

import numpy as np
import requests


PEERS = {
    "c006": "http://127.0.0.1:8006",
    "c007": "http://127.0.0.1:8007",
    "c009": "http://127.0.0.1:8009"
}


def send_handoff(
    source_camera,
    target_camera,
    global_id,
    event_time,
    embedding,
    ttl=15.0
):

    feature = np.asarray(
        embedding,
        dtype="<f4"
    ).reshape(-1)

    if feature.size != 512:
        raise ValueError("Expected 512D embedding")

    payload = {
        "event_id": str(uuid.uuid4()),
        "source_camera": source_camera,
        "target_camera": target_camera,
        "global_id": global_id,
        "event_time": float(event_time),
        "valid_until": float(event_time + ttl),

        "embedding_b64": base64.b64encode(
            feature.tobytes()
        ).decode("ascii")
    }

    request = requests.Request(
        "POST",
        PEERS[target_camera] + "/handoff",
        json=payload
    ).prepare()

    start = time.perf_counter()

    with requests.Session() as session:

        response = session.send(
            request,
            timeout=2.0
        )

    elapsed = time.perf_counter() - start

    response.raise_for_status()

    return {
        "event_id": payload["event_id"],
        "target_camera": target_camera,
        "payload_bytes": len(request.body),
        "request_rtt_ms": elapsed * 1000,
        "response": response.json()
    }

def match_vehicle(
    target_camera,
    local_id,
    event_time,
    embedding,
    threshold=0.4
):

    feature = np.asarray(
        embedding,
        dtype="<f4"
    ).reshape(-1)

    if feature.size != 512:
        raise ValueError("Expected 512D embedding")

    payload = {
        "local_id": int(local_id),

        "event_time": float(event_time),

        "threshold": float(threshold),

        "embedding_b64": base64.b64encode(
            feature.tobytes()
        ).decode("ascii")
    }

    start = time.perf_counter()

    response = requests.post(
        PEERS[target_camera] + "/match",
        json=payload,
        timeout=2.0
    )

    elapsed_ms = (
        time.perf_counter() - start
    ) * 1000

    response.raise_for_status()

    result = response.json()

    result["request_rtt_ms"] = elapsed_ms

    return result