
import argparse
import time
import base64
import threading

import numpy as np
import uvicorn

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel


# ==================================================
# Configuration
# ==================================================

parser = argparse.ArgumentParser()

parser.add_argument(
    "--camera",
    required=True
)

parser.add_argument(
    "--port",
    type=int,
    required=True
)

parser.add_argument(
    "--host",
    default="127.0.0.1"
)

args = parser.parse_args()

app = FastAPI()


# ==================================================
# State
# ==================================================

# Received handoff messages
inbox = {}

# Local ID -> Global ID
identity_registry = {}

# Thread safety
lock = threading.Lock()


# ==================================================
# Request Models
# ==================================================

class HandoffMessage(BaseModel):

    event_id: str

    source_camera: str
    target_camera: str

    global_id: str

    event_time: float
    valid_until: float

    embedding_b64: str


class MatchRequest(BaseModel):

    local_id: int

    event_time: float

    embedding_b64: str

    threshold: float = 0.4


# ==================================================
# Utility Functions
# ==================================================

def decode_embedding(embedding_b64):

    try:

        raw = base64.b64decode(
            embedding_b64,
            validate=True
        )

        if len(raw) != 512 * 4:

            raise ValueError(
                "Invalid embedding size"
            )

        feature = np.frombuffer(
            raw,
            dtype="<f4"
        ).copy()

        if not np.isfinite(feature).all():

            raise ValueError(
                "Invalid embedding values"
            )

        norm = np.linalg.norm(feature)

        if not np.isfinite(norm) or norm < 1e-8:

            raise ValueError(
                "Invalid embedding norm"
            )

        return feature / norm

    except Exception as exc:

        raise HTTPException(
            status_code=400,
            detail=str(exc)
        )


def existing_identity_response(
    local_id,
    existing
):

    return {
        "matched": True,
        "camera": args.camera,
        "local_id": local_id,
        "global_id": existing["global_id"],
        "source_camera": existing["source_camera"],
        "event_id": existing["event_id"],
        "reason": "existing_identity",
        "similarity": existing["similarity"],
        "candidate_count": 0,
        "matching_ms": 0.0
    }


# ==================================================
# Health Check
# ==================================================

@app.get("/health")
def health():

    return {
        "camera": args.camera,
        "status": "ready"
    }


# ==================================================
# Receive Handoff Message
# ==================================================

@app.post("/handoff")
def receive(msg: HandoffMessage):

    if msg.target_camera != args.camera:

        raise HTTPException(
            status_code=400,
            detail="Wrong target camera"
        )

    if (
        not np.isfinite(msg.event_time)
        or not np.isfinite(msg.valid_until)
        or msg.valid_until < msg.event_time
    ):

        raise HTTPException(
            status_code=400,
            detail="Invalid event time range"
        )

    feature = decode_embedding(
        msg.embedding_b64
    )

    with lock:

        inbox[msg.event_id] = {
            **msg.model_dump(),
            "embedding": feature,
            "received_at": time.time()
        }

    print(
        f"[{args.camera}] Received "
        f"{msg.global_id} from "
        f"{msg.source_camera}"
    )

    return {
        "accepted": True,
        "event_id": msg.event_id,
        "camera": args.camera
    }


# ==================================================
# View Inbox
# ==================================================

@app.get("/inbox")
def get_inbox():

    with lock:

        return [
            {
                key: value
                for key, value in record.items()
                if key not in {
                    "embedding",
                    "embedding_b64"
                }
            }
            for record in inbox.values()
        ]


# ==================================================
# Vehicle Matching
# ==================================================

@app.post("/match")
def match_vehicle(msg: MatchRequest):

    if not np.isfinite(msg.event_time):

        raise HTTPException(
            status_code=400,
            detail="Invalid event time"
        )

    if not -1.0 <= msg.threshold <= 1.0:

        raise HTTPException(
            status_code=400,
            detail="Invalid similarity threshold"
        )

    # Decode target vehicle embedding
    feature = decode_embedding(
        msg.embedding_b64
    )

    start = time.perf_counter()

    with lock:

        # ------------------------------------------
        # Step 1: Check existing identity
        # ------------------------------------------

        existing = identity_registry.get(
            msg.local_id
        )

        if existing is not None:

            return existing_identity_response(
                msg.local_id,
                existing
            )

        # ------------------------------------------
        # Step 2: Temporal candidate filtering
        # ------------------------------------------

        candidates = {}

        for event_id, record in inbox.items():

            # Use video global time, not Unix time.
            if not (
                record["event_time"]
                <= msg.event_time
                <= record["valid_until"]
            ):

                continue

            # --------------------------------------
            # Step 3: Cosine similarity
            # --------------------------------------

            reference = record["embedding"]

            score = float(
                np.dot(feature, reference)
            )

            gid = record["global_id"]

            # Group candidates by Global ID.
            # Keep the highest similarity for each ID.
            if (
                gid not in candidates
                or score > candidates[gid]["score"]
            ):

                candidates[gid] = {
                    "global_id": gid,
                    "event_id": event_id,
                    "score": score,
                    "source_camera":
                        record["source_camera"]
                }

        ranked = sorted(
            candidates.values(),
            key=lambda item: item["score"],
            reverse=True
        )

        elapsed_ms = (
            time.perf_counter() - start
        ) * 1000

        # ------------------------------------------
        # Step 4: No valid candidate
        # ------------------------------------------

        if not ranked:

            return {
                "matched": False,
                "camera": args.camera,
                "local_id": msg.local_id,
                "reason": "no_valid_candidate",
                "candidate_count": 0,
                "matching_ms": elapsed_ms
            }

        best = ranked[0]

        # ------------------------------------------
        # Step 5: Similarity threshold
        # ------------------------------------------

        if best["score"] < msg.threshold:

            return {
                "matched": False,
                "camera": args.camera,
                "local_id": msg.local_id,
                "reason": "low_similarity",
                "similarity": best["score"],
                "candidate_count": len(ranked),
                "matching_ms": elapsed_ms
            }

        # ------------------------------------------
        # Step 6: Save Global ID assignment
        # ------------------------------------------

        identity_registry[msg.local_id] = {
            "camera": args.camera,

            "local_id": msg.local_id,

            "global_id": best["global_id"],

            "source_camera": best["source_camera"],

            "event_id": best["event_id"],

            "similarity": best["score"],

            "assigned_time": msg.event_time,

            "assigned_at": time.time()
        }

    # ----------------------------------------------
    # Step 7: Return successful match
    # ----------------------------------------------

    print(
        f"[{args.camera}] MATCH: "
        f"Local ID {msg.local_id} -> "
        f"{best['global_id']} "
        f"(similarity={best['score']:.4f})"
    )

    return {
        "matched": True,
        "camera": args.camera,
        "local_id": msg.local_id,
        "global_id": best["global_id"],
        "event_id": best["event_id"],
        "source_camera": best["source_camera"],
        "similarity": best["score"],
        "candidate_count": len(ranked),
        "matching_ms": elapsed_ms
    }


# ==================================================
# View Identity Registry
# ==================================================

@app.get("/identities")
def get_identities():

    with lock:

        return list(
            identity_registry.values()
        )


# ==================================================
# Reset State (Local Development Only)
# ==================================================

@app.post("/reset")
def reset_state():

    with lock:

        inbox.clear()

        identity_registry.clear()

    print(
        f"[{args.camera}] State reset"
    )

    return {
        "camera": args.camera,
        "status": "reset"
    }


# ==================================================
# Start Server
# ==================================================

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.resource_api import install_resource_api
from src.multi_mode_sharing import (
    ReceiverReID,
    install_multimode_route
)

# Shared Re-ID inference worker
reid_worker = ReceiverReID()

# Resource monitoring integration
install_resource_api(
    app,
    args.camera,
    workload=reid_worker
)

# Multi-mode sharing integration
install_multimode_route(
    app,
    receive,
    HandoffMessage,
    args.camera,
    receiver=reid_worker
)

# Adaptive sharing integration
from src.adaptive_api import install_adaptive_api

install_adaptive_api(
    app,
    args.camera,
    reid_worker,
    port=args.port
)
if __name__ == "__main__":

    uvicorn.run(
        app,
        host=args.host,
        port=args.port
    )
