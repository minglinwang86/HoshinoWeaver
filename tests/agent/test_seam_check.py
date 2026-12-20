"""Regression examples for projected overlaps, independent of sky alignment."""
import json

import cv2
import numpy as np
import pytest

from hoshicore.agent.seam_check import measure


def pair(tmp_path, a, b):
    paths = []
    for i, image in enumerate((a, b)):
        path = tmp_path / f"地景{i}.png"
        ok, data = cv2.imencode(".png", image)
        assert ok
        data.tofile(path)
        paths.append(str(path))
    return paths


def landscape():
    source = np.random.default_rng(42).integers(20, 200, (320, 480), np.uint8)
    return cv2.GaussianBlur(source, (5, 5), .7)


def shift(src, x, y):
    return cv2.warpAffine(src, np.float32([[1, 0, x], [0, 1, y]]), src.shape[::-1])


@pytest.mark.parametrize("ref", [0, 1])
def test_shift_sign_and_read_only(tmp_path, ref):
    src = landscape()
    # Unequal exposure and color depth must not masquerade as displacement.
    dst = shift(src, 4, -3).astype(np.uint16) * 195 + 2000
    files = pair(tmp_path, cv2.cvtColor(src, cv2.COLOR_GRAY2BGR), dst)
    before = {p: p.read_bytes() for p in tmp_path.iterdir()}
    report = measure(files, {"reference_index": ref})
    json.dumps(report, allow_nan=False)
    assert report["status"] == "misaligned"
    assert report["counts"]["matched"] == 9
    assert report["median_shift_px"] == pytest.approx(5, abs=.05)
    assert report["p90_shift_px"] == pytest.approx(5, abs=.05)
    suggestion = report["adjustment"]
    assert suggestion["target_index"] == 1-ref
    assert suggestion["dx_px"] == pytest.approx(4 if ref else -4, abs=.05)
    assert suggestion["dy_px"] == pytest.approx(-3 if ref else 3, abs=.05)
    assert measure(files, {})["adjustment"] is None
    assert {p: p.read_bytes() for p in tmp_path.iterdir()} == before


def test_local_ground_roi_and_parallax(tmp_path):
    src = landscape()
    dst = shift(src, 3.25, 2)
    dst[:160] = src[:160]
    files = pair(tmp_path, src, dst)
    report = measure(files, {"roi_xywh": [0, 0, 480, 160]})
    assert report["status"] == "ok"
    assert report["p90_shift_px"] < .05
    report = measure(files, {"roi_xywh": [0, 160, 480, 160], "threshold_px": 2})
    assert report["status"] == "misaligned"
    assert report["median_shift_px"] == pytest.approx(np.hypot(3.25, 2), abs=.15)
    assert measure(files, {"roi_xywh": [0, 160, 480, 160], "threshold_px": 5})["status"] == "ok"
    mixed = measure(files, {"reference_index": 0})
    assert mixed["status"] == "misaligned"
    assert mixed["adjustment"] is None


@pytest.mark.parametrize("mode", ["flat", "dark", "ridge", "periodic", "transparent", "unrelated", "small"])
def test_insufficient_evidence_is_not_alignment(tmp_path, mode):
    a = landscape()
    if mode == "flat":
        a[:] = 128
    if mode == "dark":
        a[:] = 0
    if mode == "ridge":
        a[:160] = 190
        a[160:] = 10
    if mode == "periodic":
        a = np.tile(a[:10, :10], (32, 48))
    if mode == "transparent":
        a = cv2.cvtColor(a, cv2.COLOR_GRAY2BGRA)
        a[..., 3] = 0
    b = a[::-1] if mode == "unrelated" else a
    options = dict(roi_xywh=[10, 10, 63, 63]) if mode == "small" else {}
    report = measure(pair(tmp_path, a, b), options)
    assert report["status"] == "unknown"
    assert report["median_shift_px"] is None and report["adjustment"] is None


def test_invalid_inputs(tmp_path):
    src = landscape()
    with pytest.raises(ValueError):
        measure(pair(tmp_path, src, src[1:]), {})
    files = pair(tmp_path, src, src)
    for paths in (files[:1], files * 2, files[:1]*2):
        with pytest.raises(ValueError):
            measure(paths, {})
    for options in ({"reference_index": True}, {"other": True}, {"roi_xywh": [10, 10, 480, 20]},
                    {"roi_xywh": [0, 1, 2., 4]}, {"threshold_px": float("nan")}, {"threshold_px": 0}):
        with pytest.raises(ValueError):
            measure(files, options)
