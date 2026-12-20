"""Replay a bounded edit history with the same original-pixel brush as the GUI."""
import numpy as np
from hoshicore.component.mask_document import MaskDocument
from .ai_protocol import ServiceError


def _check(valid, field):
    if not valid:
        raise ServiceError("INVALID_VALUE", "无效的蒙版笔画、坐标或撤销历史", field=field)


def edit_pixels(pixels, actions):
    _check(isinstance(actions, list) and 1 <= len(actions) <= 256, "actions")
    document = MaskDocument(pixels)
    weighted = np.issubdtype(pixels.dtype, np.floating)
    height, width = pixels.shape
    points_used = 0
    for i, item in enumerate(actions):
        field = f"actions.{i}"
        _check(isinstance(item, dict), field)
        op = item.get("op")
        if op in ("undo", "redo", "invert"):
            _check(len(item) == 1, field)
            if op == "undo":
                _check(document.undo_stack, field)
                document.undo()
            elif op == "redo":
                _check(document.redo_stack, field)
                document.redo()
            else:
                document.invert()
            continue
        required = {"op", "value", "points", "diameter"}
        _check(op == "paint" and (item.keys() == required or
                                  (weighted and item.keys() == required | {"hardness"})), field)
        diameter, points, value = item["diameter"], item["points"], item["value"]
        _check(type(diameter) in (float, int) and 1 <= diameter <= 2048, field)
        options = {}
        if weighted:
            hardness = item.get("hardness", 1.)
            _check(all(type(v) in (float, int) and 0 <= v <= 1 for v in (value, hardness)), field)
            options["hardness"] = hardness
        else:
            _check(type(value) is bool, field)
        _check(isinstance(points, list) and points, field)
        points_used += len(points)
        _check(points_used <= 8192, field)
        document.begin_stroke()
        previous = None
        for point in points:
            _check(isinstance(point, list) and len(point) == 2 and
                   all(type(v) in (float, int) and 0 <= v < bound
                       for v, bound in zip(point, (width, height))), field)
            x, y = point
            ax, ay = point if previous is None else previous
            # Split long diagonals so the rasterizer never allocates a full
            # frame of float temporaries for one narrow brush stroke.
            steps = max(1, int(max(abs(x-ax), abs(y-ay)) // 512) + 1)
            start = (ax, ay)
            for k in range(1, steps + 1):
                end = (ax+(x-ax)*k/steps, ay+(y-ay)*k/steps)
                document.paint_segment(start, end, diameter, value, **options)
                start = end
            previous = point
        document.end_stroke()
    mask = document.mask
    stats = dict(width=width, height=height, changed_pixels=int(np.count_nonzero(mask != pixels)),
                 undo=len(document.undo_stack), redo=len(document.redo_stack))
    stats["mean_alpha" if weighted else "sky_ratio"] = float(mask.mean())
    return mask, stats
