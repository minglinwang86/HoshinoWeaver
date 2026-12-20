"""Identify sky, ground and unsupported pixels on an authorized rendered canvas."""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np


GROUND, SKY, UNKNOWN = 0, 1, 2


def _read(path):
    if not Path(path).is_file():
        raise ValueError("Expected a readable local image")
    try:
        pixels = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_UNCHANGED)
    except cv2.error as exc:
        raise ValueError("Cannot decode sky-region image") from exc
    if (pixels is None or pixels.dtype not in (np.uint8, np.uint16)
            or (pixels.ndim == 3 and pixels.shape[2] not in (3, 4))):
        raise ValueError("Expected an 8/16-bit gray, RGB or RGBA image")
    return pixels


def model_path():
    from ..services.segmentation import segmentation_settings
    return segmentation_settings({})["model_path"]


def _predict(image):
    # Use the same metadata, model and predictor as the app's segmentation
    # service. This synchronous path also runs inside an active MCP event loop.
    from ..component.model_metadata import load_model_metadata
    from ..component.onnx_backend import OnnxBackend
    from ..component.sky_segmentation import SkySegPredictor
    from ..services.segmentation import segmentation_settings

    settings = segmentation_settings({})
    backend = OnnxBackend(settings)
    try:
        predictor = SkySegPredictor(backend, load_model_metadata(settings["model_path"]))
        return predictor.predict(image, color_order="BGR").probability
    finally:
        backend.close()


def _automatic(image):
    height, width = image.shape[:2]
    # Bound full-pyramid memory. Restore probabilities before thresholding.
    scale = min(1., 1536 / max(height, width))
    if scale < 1:
        image = cv2.resize(image, (max(1, round(width*scale)), max(1, round(height*scale))),
                           interpolation=cv2.INTER_AREA)
    if image.ndim == 2:
        image = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    elif image.shape[2] == 4:
        image = cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)
    try:
        probability = _predict(image)
    except Exception as exc:
        raise ValueError("SkySeg unavailable. Provide a same-size sky mask.") from exc
    if (probability.shape != image.shape[:2] or not np.isfinite(probability).all()
            or np.min(probability) < 0 or np.max(probability) > 1):
        raise ValueError("Invalid SkySeg probabilities")
    if scale < 1:
        probability = cv2.resize(probability, (width, height), interpolation=cv2.INTER_LINEAR)
    labels = np.full((height, width), UNKNOWN, np.uint8)
    labels[probability <= .2] = GROUND
    labels[probability >= .8] = SKY
    return labels


def _explicit(path, shape):
    mask = _read(path)
    if mask.shape[:2] != shape:
        raise ValueError("Sky mask must match the canvas dimensions")
    maximum = np.iinfo(mask.dtype).max
    if mask.ndim == 3:
        if not (np.array_equal(mask[..., 0], mask[..., 1]) and np.array_equal(mask[..., 0], mask[..., 2])):
            raise ValueError("Sky mask must be grayscale")
        gray = mask[..., 0]
    else:
        gray = mask
    labels = np.full(shape, UNKNOWN, np.uint8)
    labels[gray == 0] = GROUND
    labels[gray == (1 if gray.max() <= 1 else maximum)] = SKY
    if mask.ndim == 3 and mask.shape[2] == 4:
        labels[mask[..., 3] < maximum] = UNKNOWN
    return labels


def identify(image_path: str, mask_path: str | None = None) -> tuple[np.ndarray, dict]:
    """Return full-size uint8 labels (0 ground, 1 sky, 2 unknown) and compact counts."""
    image = _read(image_path)
    height, width = image.shape[:2]
    # A bright isolated streak in an otherwise empty wedge does not give that
    # wedge valid sky coverage. Avoid treating black padding as negative evidence.
    black = cv2.inRange(image, (0, 0, 0, 0), (0, 0, 0, int(np.iinfo(image.dtype).max)))
    invalid = (black != 0) | (cv2.blur(black, (9, 9)) >= 192)
    if image.ndim == 3 and image.shape[2] == 4:
        invalid |= image[..., 3] < np.iinfo(image.dtype).max
    if mask_path is not None:
        labels = _explicit(mask_path, (height, width))
    elif invalid.all():
        labels = np.full((height, width), UNKNOWN, np.uint8)
    else:
        labels = _automatic(image)
    labels[invalid] = UNKNOWN
    counts = dict(sky=int(np.count_nonzero(labels == SKY)), ground=int(np.count_nonzero(labels == GROUND)),
                  unknown=int(np.count_nonzero(labels == UNKNOWN)), invalid=int(np.count_nonzero(invalid)))
    return labels, dict(method="mask" if mask_path is not None else "skyseg", width=width,
                        height=height, counts=counts)
