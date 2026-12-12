
import cv2
import numpy as np


class CameraSelector:

    def __init__(
        self,
        zones,
        min_displacement=15.0
    ):

        self.zones = {
            camera: np.asarray(
                points,
                dtype=np.float32
            )
            for camera, points in zones.items()
        }

        self.min_displacement = min_displacement

        self.neighbors = ["c006", "c009"]

    def select(self, history):

        if len(history) < 5:

            return self.neighbors.copy(), "uncertain"

        points = np.asarray(
            history,
            dtype=np.float32
        )

        old = points[:3].mean(axis=0)
        current = points[-3:].mean(axis=0)

        direction = current - old

        speed_proxy = np.linalg.norm(direction)

        if speed_proxy < self.min_displacement:

            return self.neighbors.copy(), "slow"

        selected = []

        for camera, polygon in self.zones.items():

            inside = cv2.pointPolygonTest(
                polygon,
                tuple(map(float, current)),
                False
            ) >= 0

            if not inside:
                continue

            # Moving approximately toward zone center.
            center = polygon.mean(axis=0)

            toward_zone = center - old

            if np.dot(direction, toward_zone) > 0:

                selected.append(camera)

        if len(selected) == 1:

            return selected, "confident"

        return self.neighbors.copy(), "uncertain"
