
import base64

import cv2
import numpy as np


def normalize(feature):

    feature = np.asarray(
        feature, dtype=np.float32
    ).reshape(-1)

    norm = np.linalg.norm(feature)

    if not np.isfinite(feature).all() or norm < 1e-8:
        raise ValueError("Invalid embedding")

    return feature / norm


def encode_float32(feature):

    feature = normalize(feature).astype("<f4")

    return {
        "mode": "float32",
        "data": base64.b64encode(
            feature.tobytes()
        ).decode("ascii")
    }


def decode_float32(payload):

    raw = base64.b64decode(payload["data"])

    feature = np.frombuffer(
        raw, dtype="<f4"
    ).copy()

    if feature.size != 512:
        raise ValueError("Invalid embedding size")

    return normalize(feature)


def encode_int8(feature):

    feature = normalize(feature)

    scale = np.float32(
        max(
            np.max(np.abs(feature)) / 127,
            1e-8
        )
    )

    quantized = np.clip(
        np.round(feature / scale),
        -127, 127
    ).astype(np.int8)

    return {
        "mode": "int8",
        "scale": float(scale),
        "data": base64.b64encode(
            quantized.tobytes()
        ).decode("ascii")
    }


def decode_int8(payload):

    raw = base64.b64decode(payload["data"])

    quantized = np.frombuffer(
        raw, dtype=np.int8
    )

    if quantized.size != 512:
        raise ValueError("Invalid embedding size")

    feature = (
        quantized.astype(np.float32)
        * float(payload["scale"])
    )

    return normalize(feature)


def encode_jpeg(image, quality=75):

    success, encoded = cv2.imencode(
        ".jpg",
        image,
        [
            cv2.IMWRITE_JPEG_QUALITY,
            int(quality)
        ]
    )

    if not success:
        raise ValueError("JPEG encoding failed")

    return {
        "mode": "jpeg",
        "quality": quality,
        "data": base64.b64encode(
            encoded.tobytes()
        ).decode("ascii")
    }


def decode_jpeg(payload):

    raw = base64.b64decode(payload["data"])

    image = cv2.imdecode(
        np.frombuffer(raw, dtype=np.uint8),
        cv2.IMREAD_COLOR
    )

    if image is None:
        raise ValueError("JPEG decoding failed")

    return image

