
class AdaptivePolicy:

    def reid_interval(
        self,
        frame_lag_ms,
        queue_length,
        priority=False
    ):

        # Prioritize vehicles near handoff zones.
        if priority:
            return 5

        if (
            frame_lag_ms >= 200
            or queue_length >= 12
        ):

            return 20

        if (
            frame_lag_ms >= 100
            or queue_length >= 6
        ):

            return 10

        return 5

    def sharing_mode(
        self,
        bandwidth_mbps,
        match_confidence,
        has_remote_feature=False
    ):

        # Metadata is sufficient only if the
        # receiving node already has the feature.
        if (
            has_remote_feature
            and match_confidence >= 0.7
        ):

            return "metadata"

        if bandwidth_mbps < 1.0:

            return "embedding_int8"

        return "embedding_float32"
