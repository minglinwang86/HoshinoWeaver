"""Translate independent meteor layers in output pixels, without wrapping edges."""
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Placement:
    offsets: dict
    clip_to_coverage: bool = True


def resolve_placement(value, size, ids):
    if not isinstance(value, dict) or value.keys() - {"reference_size", "offsets", "clip_to_coverage"}:
        raise ValueError("placement requires reference_size, optional offsets and clip_to_coverage")
    ref = value.get("reference_size")
    if (not isinstance(ref, list) or len(ref) != 2 or
            any(type(n) is not int or not 1 <= n <= 30000 for n in ref)):
        raise ValueError("reference_size must be [width, height] in pixels")
    w, h = map(int, size)
    if abs(w * ref[1] - h * ref[0]) > max(w, h, *ref):
        raise ValueError("placement reference aspect ratio differs from output")
    clip = value.get("clip_to_coverage", True)
    offsets = value.get("offsets", {})
    if type(clip) is not bool or not isinstance(offsets, dict) or offsets.keys() - set(ids):
        raise ValueError("Invalid coverage switch or unknown meteor ID")
    scaled = {}
    for key, pair in offsets.items():
        if (not isinstance(pair, list) or len(pair) != 2 or
                any(type(d) not in (int, float) or not -n <= d <= n for d, n in zip(pair, ref))):
            raise ValueError("Offsets must be finite [dx,dy] within the reference dimensions")
        scaled[key] = (round(pair[0] * w / ref[0]), round(pair[1] * h / ref[1]))
    return Placement(scaled, clip)


def add_layer(canvas, pixels, origin, key, placement, *, coverage=None, ground=None, check_cancel=lambda: None):
    """Apply masks at the destination. Preserve signed linear data and saturate integer outputs."""
    dx, dy = placement.offsets.get(key, (0, 0))
    x, y = int(origin[0]) + dx, int(origin[1]) + dy
    height, width = canvas.shape[:2]
    source_count = kept = uncovered = 0
    left, top, right, bottom = pixels.shape[1], pixels.shape[0], 0, 0
    for row in range(0, pixels.shape[0], 128):
        check_cancel()
        block = pixels[row:row+128]
        active = np.any(block != 0, axis=-1) if block.ndim == 3 else block != 0
        rows, cols = np.where(active)
        if not len(rows):
            continue
        source_count += len(rows)
        left, right = min(left, int(cols.min())), max(right, int(cols.max()) + 1)
        top, bottom = min(top, row + int(rows.min())), max(bottom, row + int(rows.max()) + 1)
        a, b = max(0, -x), min(block.shape[1], width-x)
        c, d = max(0, -y-row), min(len(block), height-y-row)
        if a >= b or c >= d:
            continue
        tile = np.s_[y+row+c:y+row+d, x+a:x+b]
        valid = active[c:d, a:b]
        if coverage is not None:
            covered = coverage[tile] != 0
            uncovered += int(np.count_nonzero(valid & ~covered))
            if placement.clip_to_coverage:
                valid &= covered
        if ground is not None:
            valid &= ~ground[tile].astype(bool)
        kept += int(np.count_nonzero(valid))
        target = canvas[tile]
        values = block[c:d, a:b][valid]
        if canvas.dtype.kind == "u":
            target[valid] = np.minimum(target[valid].astype(np.uint32) + values, np.iinfo(canvas.dtype).max)
        else:
            target[valid] += values
    bounds = [x+left, y+top, right-left, bottom-top] if source_count else None
    return dict(candidate_id=key, offset=[dx, dy], bounds=bounds, pixels=source_count,
                visible=kept, uncovered=uncovered, clipped=source_count-kept)
