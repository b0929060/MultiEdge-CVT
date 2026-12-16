
from src.edge_timing import timed as edge_timed, span as edge_span, note_ms as edge_note_ms, EdgeTimingMiddleware
from pathlib import Path

import cv2
import numpy as np
import openvino as ov
from src.openvino_tuning import compile_cpu


class VehicleReID:

    def __init__(self, model_path):

        model_path = Path(model_path)

        if not model_path.exists():
            raise FileNotFoundError(model_path)

        self.core = ov.Core()

        self.model = self.core.read_model(
            str(model_path)
        )

        print(
            "Original input:",
            self.model.input(0).partial_shape
        )

        # Fix input shape before compilation
        self.model.reshape([1, 3, 208, 208])

        self.compiled = compile_cpu(self.core, self.model, model_path, ov.get_version())

        self.input = self.compiled.input(0)
        self.output = self.compiled.output(0)

        print("Re-ID input:", self.input.partial_shape)
        print("Re-ID output:", self.output.partial_shape)

    @edge_timed('preprocess')
    def preprocess(self, image):

        image = cv2.resize(image, (208, 208))

        # Original ONNX model expects RGB.
        image = cv2.cvtColor(
            image,
            cv2.COLOR_BGR2RGB
        )

        image = image.astype(np.float32)

        image = image.transpose(2, 0, 1)

        image = np.expand_dims(image, axis=0)

        return np.ascontiguousarray(image)

    @edge_timed('model_extract')
    def extract(self, image):

        if image is None or image.size == 0:
            raise ValueError("Invalid image")

        tensor = self.preprocess(image)

        with edge_span('model_inference'):
            result = self.compiled([tensor])

        with edge_span('postprocess'):
            embedding = result[self.output].flatten()

            norm = np.linalg.norm(embedding)

            if not np.isfinite(norm) or norm < 1e-8:
                raise ValueError("Invalid embedding")

            embedding = embedding / norm

            return embedding.astype(np.float32)

    @staticmethod
    def similarity(feature_a, feature_b):

        return float(
            np.dot(feature_a, feature_b)
            / (
                np.linalg.norm(feature_a)
                * np.linalg.norm(feature_b)
                + 1e-8
            )
        )

    @staticmethod
    def aggregate(features):

        feature = np.mean(features, axis=0)

        return feature / (
            np.linalg.norm(feature) + 1e-8
        )
