"""Read-only local registration checks for two already projected layers."""
from __future__ import annotations

import math
from pathlib import Path

import cv2
import numpy as np
from PIL import Image


def _header(path):
    if path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".tif", ".tiff"}:
        raise ValueError("Expected a PNG, JPEG or TIFF layer")
    try:
        with Image.open(path) as header:
            if header.format not in {"PNG", "JPEG", "TIFF"} or getattr(header, "n_frames", 1) != 1:
                raise ValueError("Expected a single image per layer")
            return header.size
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("Unreadable or oversized layer") from exc


def _settings(options, size):
    if not isinstance(options, dict) or set(options) - {"roi_xywh", "threshold_px", "reference_index"}:
        raise ValueError("Invalid seam-check options")
    threshold = options.get("threshold_px", 1.)
    if type(threshold) not in (int, float) or not .1 <= threshold <= 32:
        raise ValueError("Expected threshold_px in 0.1..32")
    ref = options.get("reference_index", 0)
    if type(ref) is not int or ref not in (0, 1):
        raise ValueError("Expected reference_index 0 or 1")
    roi = options.get("roi_xywh", [0, 0, *size])
    if not isinstance(roi, list) or len(roi) != 4 or any(type(v) is not int for v in roi):
        raise ValueError("Expected integer roi_xywh")
    x, y, w, h = roi
    if min(x, y) < 0 or min(w, h) <= 0 or x+w > size[0] or y+h > size[1]:
        raise ValueError("ROI is outside the layer")
    return roi, threshold, ref


def _grid(roi, radius, side):
    x, y, w, h = roi
    # Reserve a filter halo so the ROI boundary never becomes a matching edge.
    margin = radius + 4
    for top in np.linspace(y+margin, y+h-margin-side, 3, dtype=int):
        for left in np.linspace(x+margin, x+w-margin-side, 3, dtype=int):
            yield int(left), int(top)


def _windows(path, size, grid, radius, side):
    # Decode just one layer at a time. Only small native-resolution windows
    # survive this call, regardless of panorama size.
    try:
        pixels = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_UNCHANGED)
    except cv2.error as exc:
        raise ValueError("Cannot decode layer") from exc
    if (pixels is None or pixels.shape[:2] != size[::-1] or pixels.dtype not in (np.uint8, np.uint16)
            or (pixels.ndim == 3 and pixels.shape[2] not in (3, 4))):
        raise ValueError("Expected 8/16-bit gray, RGB or RGBA layers on the same grid")
    maximum = np.iinfo(pixels.dtype).max
    windows = []
    m = radius + 4
    for x, y in grid:
        crop = pixels[y-m:y+side+m, x-m:x+side+m]
        luma = crop if crop.ndim == 2 else cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        luma = luma.astype(np.float32) / maximum
        # Reject transparent coverage boundaries. For flattened files mask
        # solid black padding but tolerate isolated zero samples in shadows.
        if crop.ndim == 3 and crop.shape[2] == 4:
            valid = (crop[..., 3] == maximum).astype(np.uint8)
        else:
            valid = cv2.dilate((luma > 0).astype(np.uint8), np.ones((5, 5), np.uint8))
        valid = cv2.erode(valid, np.ones((9, 9), np.uint8))
        signal = cv2.GaussianBlur(luma, (5, 5), .8) - cv2.GaussianBlur(luma, (9, 9), 2.)
        windows.append((signal[4:-4, 4:-4], valid[4:-4, 4:-4]))
    return windows


def _fraction(a, b, c):
    curvature = 2 * (2 * b - a - c)
    return float((c - a) / curvature) if curvature > 1e-6 else 0.


def _match(reference, target, center, radius, side):
    image, support = reference
    search, available = target
    region = np.s_[radius:-radius, radius:-radius]
    row = dict(xy=list(center), matched=False)
    if not support[region].all():
        return dict(row, reason="insufficient_overlap")
    template = image[region]
    if template.std() < .001:
        return dict(row, reason="low_texture")
    # A single straight ridge leaves tangential displacement unconstrained.
    gradients = np.stack(np.gradient(template)).reshape(2, -1)
    small, large = np.linalg.eigvalsh(gradients @ gradients.T)
    if small < .02 * large or large <= 0:
        return dict(row, reason="ambiguous_edge")
    integral = cv2.integral(available)
    full = (integral[side:, side:] - integral[:-side, side:]
            - integral[side:, :-side] + integral[:-side, :-side]) == side * side
    if not full.any():
        return dict(row, reason="insufficient_overlap")
    result = cv2.matchTemplate(search, template, cv2.TM_CCOEFF_NORMED)
    result[~full] = -1
    _, peak, _, (x, y) = cv2.minMaxLoc(result)
    if peak < .65:
        return dict(row, reason="weak_match")
    if min(x, y, 2*radius-x, 2*radius-y) < 1 or not full[y-1:y+2, x-1:x+2].all():
        return dict(row, reason="search_boundary")
    dx = x - radius + _fraction(*result[y, x-1:x+2])
    dy = y - radius + _fraction(*result[y-1:y+2, x])
    result[max(0, y-2):y+3, max(0, x-2):x+3] = -1
    if peak - float(result.max()) < .06:
        return dict(row, reason="ambiguous_peak")
    return dict(xy=list(center), matched=True, dx_px=round(dx, 3), dy_px=round(dy, 3),
                shift_px=round(math.hypot(dx, dy), 3), correlation=round(peak, 4))


def measure(paths, options):
    """Report target-minus-reference displacement; never modify a source or a project."""
    if len(paths) != 2:
        raise ValueError("Expected two projected image layers")
    layers = [Path(p) for p in paths]
    if not all(p.is_file() for p in layers) or layers[0].samefile(layers[1]):
        raise ValueError("Expected two distinct files")
    size = _header(layers[0])
    if size != _header(layers[1]):
        raise ValueError("Projected layers must have the same size")
    roi, threshold, ref = _settings(options, size)
    short = min(roi[2:])
    radius, side = min(48, short // 5), min(96, short // 3)
    items = []
    if short >= 64:
        grid = list(_grid(roi, radius, side))
        a, b = [_windows(layers[index], size, grid, radius, side) for index in (ref, 1-ref)]
        items = [_match(u, v, (x + side//2, y + side//2), radius, side)
                 for u, v, (x, y) in zip(a, b, grid, strict=True)]
    hits = [item for item in items if item["matched"]]
    report = dict(status="unknown", reason="insufficient_evidence",
                  advice="请框选两层均可见、含多处固定地物细节的重叠区，避开天空和黑边。",
                  roi_xywh=roi, threshold_px=threshold, reference_index=ref, target_index=1-ref,
                  search_radius_px=radius, patch_size_px=side,
                  counts=dict(sampled=len(items), matched=len(hits), rejected=len(items)-len(hits)),
                  median_shift_px=None, p90_shift_px=None, adjustment=None, items=items)
    if not items:
        return dict(report, reason="small_roi", advice="请将重叠区的宽高均扩大至至少 64 像素。")
    if len(hits) < 3:
        if not hits and len({row["reason"] for row in items}) == 1:
            report["reason"] = items[0]["reason"]
        return report
    shifts = np.array([hit["shift_px"] for hit in hits])
    median, p90 = np.percentile(shifts, (50, 90))
    report.update(median_shift_px=round(float(median), 3), p90_shift_px=round(float(p90), 3))
    if p90 <= threshold:
        return dict(report, status="ok", reason="within_threshold",
                    advice="抽样位移在阈值内。请在其他接缝和不同景深处重复检查。")
    report.update(status="misaligned", reason="above_threshold",
                  advice="核对镜头参数、旋转与近景视差，分区域复查。局部错位不宜整层平移。")
    vectors = np.array([[h["dx_px"], h["dy_px"]] for h in hits])
    offset = np.median(vectors, axis=0)
    # A local inverse translation is meaningful only if the shift is coherent.
    if ("reference_index" in options and len(hits) >= 5 and np.linalg.norm(offset) > threshold
            and np.max(np.linalg.norm(vectors - offset, axis=1)) <= .5):
        report.update(adjustment=dict(target_index=1-ref, roi_xywh=roi,
                                      dx_px=round(float(-offset[0]), 3), dy_px=round(float(-offset[1]), 3)),
                      advice="仅在副本的测量区域试用建议偏移，复查接缝与天空。未修改文件。")
    return report
