
import numpy as np


class GlobalIDManager:

    def __init__(
        self,
        threshold=0.4,
        ttl=15.0,
        use_temporal=True
    ):

        self.threshold = threshold
        self.ttl = ttl
        self.use_temporal = use_temporal

        self.next_id = 1

        self.local_to_global = {}
        self.records = {}

        self.comparisons = 0

    def update(
        self,
        camera,
        local_id,
        timestamp,
        embedding,
        allowed_cameras=None
    ):

        key = (camera, int(local_id))

        timestamp = float(timestamp)

        embedding = np.asarray(
            embedding,
            dtype=np.float32
        ).copy()

        embedding /= max(
            np.linalg.norm(embedding),
            1e-8
        )

        # Existing local track keeps its identity.
        if key in self.local_to_global:

            gid = self.local_to_global[key]

            self.records[key] = {
                "gid": gid,
                "camera": camera,
                "time": timestamp,
                "embedding": embedding
            }

            return gid, "update", None

        if allowed_cameras is None:

            allowed_cameras = {
                "c007", "c006", "c009"
            } - {camera}

        # Group candidate tracklets by Global ID.
        # Multiple tracklets belonging to one identity
        # should not be counted as competing identities.
        candidates = {}

        for other_key, record in self.records.items():

            if record["camera"] not in allowed_cameras:
                continue

            age = timestamp - record["time"]

            if age < 0:
                continue

            if self.use_temporal and age > self.ttl:
                continue

            gid = record["gid"]

            # Conservative conflict prevention:
            # avoid assigning one GID to two local tracks
            # that have recently appeared in the same camera.
            conflict = any(
                other["gid"] == gid
                and other["camera"] == camera
                and 0 <= timestamp - other["time"] <= 2.0

                for other in self.records.values()
            )

            if conflict:
                continue

            score = float(
                np.dot(
                    embedding,
                    record["embedding"]
                )
            )

            self.comparisons += 1

            if (
                gid not in candidates
                or score > candidates[gid]
            ):

                candidates[gid] = score

        ranked = sorted(
            candidates.items(),
            key=lambda item: item[1],
            reverse=True
        )

        if ranked and ranked[0][1] >= self.threshold:

            gid, score = ranked[0]

            action = "matched"

        else:

            gid = f"G{self.next_id:04d}"

            self.next_id += 1

            action = "new"

            score = ranked[0][1] if ranked else None

        self.local_to_global[key] = gid

        self.records[key] = {
            "gid": gid,
            "camera": camera,
            "time": timestamp,
            "embedding": embedding
        }

        return gid, action, score
