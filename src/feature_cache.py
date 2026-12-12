
from collections import deque

import numpy as np


class FeatureCache:

    def __init__(
        self,
        interval=10,
        history_size=5
    ):

        self.interval = interval
        self.history_size = history_size

        self.features = {}
        self.last_frame = {}

        self.last_seen = {}
        self.last_bbox = {}

    def observe(
        self,
        local_id,
        frame_id,
        bbox
    ):

        self.last_seen[local_id] = frame_id

        self.last_bbox[local_id] = tuple(bbox)

    def should_extract(
        self,
        local_id,
        frame_id,
        interval=None
    ):

        if interval is None:
            interval = self.interval

        if local_id not in self.last_frame:
            return True

        return (
            frame_id
            - self.last_frame[local_id]
            >= interval
        )

    def update(
        self,
        local_id,
        frame_id,
        feature
    ):

        feature = np.asarray(
            feature,
            dtype=np.float32
        )

        if local_id not in self.features:

            self.features[local_id] = deque(
                maxlen=self.history_size
            )

        self.features[local_id].append(
            feature
        )

        self.last_frame[local_id] = frame_id

    def get_embedding(self, local_id):

        features = self.features.get(
            local_id
        )

        if not features:
            return None

        embedding = np.mean(
            features,
            axis=0
        )

        embedding /= (
            np.linalg.norm(embedding)
            + 1e-8
        )

        return embedding.astype(
            np.float32
        )

    def count(self, local_id):

        return len(
            self.features.get(
                local_id,
                []
            )
        )
