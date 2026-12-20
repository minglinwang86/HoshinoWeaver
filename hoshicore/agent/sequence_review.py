"""Sequence-level review hints. No project edits, no auto-rejection and no path dereferencing from JSON."""
from collections import Counter, defaultdict
from datetime import datetime
import math
from pathlib import Path
import statistics

_REFERENCE = math.hypot(4000, 2670)
_OPTIONS = {"detections", "geometry", "window", "radius_px", "max_gap_seconds",
            "offset", "limit", "pixel_budget", "detail", "flagged_only"}


def _require(ok, key):
    if not ok:
        raise ValueError(f"Invalid sequence review {key}")


def _number(value):
    return type(value) in (float, int) and -1e12 <= value <= 1e12


def _identifier(value):
    return isinstance(value, str) and 0 < len(value) <= 256


def _grid(frame):
    return frame.get("width"), frame.get("height"), frame.get("compute_turns", 0)


def _time(frame):
    try:
        return datetime.strptime(frame["exif"]["Exif.Photo.DateTimeOriginal"], "%Y:%m:%d %H:%M:%S")
    except (ValueError, KeyError, TypeError):
        return None


def _segments(frames, max_gap):
    times = [_time(f) for f in frames]
    gaps = [(b-a).total_seconds() if a and b else None for a, b in zip(times, times[1:])]
    valid = [g for g in gaps if g and g > 0]
    if max_gap is None:
        max_gap = 2*statistics.median(valid) if valid else math.inf
    ids = [0]
    for a, b, dt in zip(frames, frames[1:], gaps):
        split = (_grid(a) != _grid(b) or a.get("group_id") != b.get("group_id")
                 or (dt is not None and (dt <= 0 or dt > max_gap)))
        ids.append(ids[-1]+int(split))
    return ids


def _catalog(paths, doc):
    _require(isinstance(doc, dict) and doc.get("format") == "meteor.detections.v1", "detections")
    frames, rows = doc.get("frames"), doc.get("candidates")
    _require(isinstance(frames, list) and 0 < len(frames) <= 100000, "frames")
    _require(isinstance(rows, list) and len(rows) <= 100000, "candidates")
    _require(not paths or len(paths) == len(frames), "path count")
    ids = {}
    for i, frame in enumerate(frames):
        _require(isinstance(frame, dict) and _identifier(frame.get("id")) and frame["id"] not in ids, "frame id")
        ids[frame["id"]] = i
        w, h, k = _grid(frame)
        _require(all(type(s) is int and 0 < s <= 100000 for s in (w, h))
                 and type(k) is int and 0 <= k < 4, "compute grid")
        if paths:
            name = frame.get("path")
            _require(isinstance(name, str) and name.replace("\\", "/").split("/")[-1] == Path(paths[i]).name,
                     "ordered filenames")
    seen, groups, centers = set(), defaultdict(list), []
    for i, row in enumerate(rows):
        _require(isinstance(row, dict) and _identifier(row.get("id")) and row["id"] not in seen,
                 "candidate id")
        seen.add(row["id"])
        _require(_identifier(row.get("frame_id")) and row["frame_id"] in ids, "frame reference")
        n = ids[row["frame_id"]]
        groups[n].append(i)
        _require(len(groups[n]) <= 256, "candidates per frame")
        box = row.get("xywh")
        _require(isinstance(box, list) and len(box) == 4 and all(map(_number, box)), "xywh")
        x, y, w, h = box
        W, H, _ = _grid(frames[n])
        _require(min(x, y) >= 0 and min(w, h) > 0 and x+w <= W+1e-3 and y+h <= H+1e-3, "bounds")
        score = row.get("confidence")
        _require(score is None or (_number(score) and 0 <= score <= 1), "confidence")
        _require(row.get("decision") in (None, "keep", "weak_reject", "reject"), "decision")
        centers.append((x+w/2, y+h/2))
    # Bound work for degenerate same-area/large-cluster inputs as well as output size.
    triples = sum(len(items)*len(groups.get(i-1, ()))*len(groups.get(i+1, ()))
                  for i, items in groups.items())
    _require(triples <= 3000000, "motion density (split the document)")
    return frames, rows, ids, groups, centers


def _calibration(geo, frames, groups, centers):
    """Express calibrated centers in the common reference plane. Skip rays behind the projection."""
    if geo is None:
        return None, {}
    import numpy as np
    from ..component.norma.types import CameraModel, FisheyeCameraModel, Distortion, FisheyeDistortion, Intrinsics
    _require(isinstance(geo, dict) and geo.get("format") == "meteor.geometry.v1", "geometry")
    gf = geo.get("frames")
    _require(isinstance(gf, list) and len(gf) == len(frames) and all(
        isinstance(b, dict) and b.get("id") == a["id"] and _grid(b) == _grid(a) and
        str(a.get("path")).replace("\\", "/").split("/")[-1] == str(b.get("path")).replace("\\", "/").split("/")[-1]
        for a, b in zip(frames, gf)), "geometry order")
    cam, rotations = geo.get("camera"), geo.get("rotations")
    _require(isinstance(cam, dict) and isinstance(rotations, dict), "geometry fields")
    keys = ("focal_length_mm", "sensor_width_mm", "sensor_height_mm", "image_width_px", "image_height_px")
    center, dist = cam.get("principal_point_px"), cam.get("distortion_cv2")
    _require(all(_number(cam.get(k)) and cam[k] > 0 for k in keys)
             and isinstance(center, list) and len(center) == 2 and all(map(_number, center))
             and isinstance(dist, list) and all(map(_number, dist)), "intrinsics")
    _require(all(_grid(f)[:2] == (cam["image_width_px"], cam["image_height_px"]) for f in frames),
             "geometry dimensions")
    intr = Intrinsics(**{key: cam[key] for key in keys}, cx_px=center[0], cy_px=center[1])
    if cam.get("model_type") == "FisheyeCameraModel":
        _require(len(dist) == 4, "fisheye distortion")
        model = FisheyeCameraModel(intr, FisheyeDistortion.from_array(dist))
    else:
        _require(cam.get("model_type") == "CameraModel" and len(dist) in (2, 4, 5), "camera model")
        model = CameraModel(intr, Distortion.from_cv2(dist))
    sky = {}
    for n, indices in groups.items():
        rotation = rotations.get(frames[n]["id"])
        if rotation is None:
            continue
        _require(isinstance(rotation, list) and len(rotation) == 3 and
                 all(isinstance(row, list) and len(row) == 3 and all(map(_number, row))
                     for row in rotation), "rotation")
        r = np.asarray(rotation, dtype=float)
        _require(r.shape == (3, 3) and np.allclose(r.T@r, np.eye(3), atol=1e-4)
                 and np.linalg.det(r)>0, "rotation")
        pts = np.array([centers[j] for j in indices], dtype=float)
        rays = model.unproject(pts) @ r
        projected = model.project(rays)
        for j, ray, point in zip(indices, rays, projected):
            if ray[2]>0 and np.isfinite(point).all() and np.max(np.abs(point)) < 1e9:
                sky[j] = tuple(point)
    return model, sky


def _repeats(indices, points, segments, row_frames, radius, window):
    """Count distinct other frames, not same-frame duplicate boxes."""
    buckets = defaultdict(list)
    result = defaultdict(set)
    comparisons = 0
    for i in indices:
        if i not in points:
            continue
        n = row_frames[i]
        x, y = points[i]
        a, b = math.floor(x / radius[n]), math.floor(y / radius[n])
        for u in range(a-1, a+2):
            for v in range(b-1, b+2):
                neighbors = buckets[(segments[n], u, v)]
                for j in reversed(neighbors):
                    m = row_frames[j]
                    if n-m > window:
                        break
                    comparisons += 1
                    _require(comparisons <= 3000000, "density (split the document or reduce window)")
                    if m != n and math.dist(points[i], points[j]) <= radius[n]:
                        result[i].add(m)
                        result[j].add(n)
        buckets[(segments[n], a, b)].append(i)
    return result


def _motion(i, n, groups, centers, segments, radius):
    """Compare successive vectors on contiguous frames only."""
    if n == 0 or n+1 >= len(segments) or segments[n-1] != segments[n+1]:
        return False
    x, y = centers[i]
    for j in groups.get(n-1, ()):
        u, v = centers[j]
        step = math.hypot(x-u, y-v)
        if not radius < step < 20*radius:
            continue
        predicted = (2*x-u, 2*y-v)
        if any(math.dist(predicted, centers[k]) <= step*.2 for k in groups.get(n+1, ())):
            return True
    return False


class _PixelUnavailable(Exception):
    """Stable local error code. Do not copy native codec diagnostics into replies."""


def _read_crop(path, expected, crop):
    from PIL import Image
    from ..component.utils import RAW_SUFFIX
    if Path(path).suffix[1:].lower() in RAW_SUFFIX:
        import rawpy
        from ..component.image_io import open_raw, raw_rendered_size
        try:
            with open_raw(path) as raw:
                if raw_rendered_size(raw.sizes) != expected:
                    raise _PixelUnavailable("grid_mismatch")
                # LibRaw renders in display orientation. Use the same preview
                # convention as the detector, then apply compute_turns once.
                rgb = raw.postprocess(output_color=rawpy.ColorSpace(4), output_bps=8,
                                      use_camera_wb=True, no_auto_bright=True)
        except rawpy.LibRawFileUnsupportedError as exc:
            raise _PixelUnavailable("unsupported_raw") from exc
        except rawpy.LibRawError as exc:
            raise _PixelUnavailable("raw_decode_failed") from exc
        if rgb.shape[:2] != expected[::-1]:
            raise _PixelUnavailable("grid_mismatch")
        left, top, right, bottom = crop
        return Image.fromarray(rgb[top:bottom, left:right])
    with Image.open(path, formats=("JPEG", "PNG", "TIFF", "WEBP")) as im:
        if im.size != expected:
            raise _PixelUnavailable("grid_mismatch")
        return im.crop(crop)


def _crop(path, frame, box):
    """Materialize only one image at a time; cap the analysis grid at 640 pixels."""
    from PIL import Image
    import numpy as np
    w, h, k = _grid(frame)
    if w*h > 80000000:
        raise _PixelUnavailable("pixel_limit")
    x, y, a, b = box
    # Map the compute box back to its unrotated source before cropping.
    x0, y0 = max(0, int(x)-8), max(0, int(y)-8)
    x1, y1 = min(w, math.ceil(x+a)+8), min(h, math.ceil(y+b)+8)
    crop = x0, y0, x1, y1
    for _ in range(k):
        left, top, right, bottom = crop
        crop = h-bottom, left, h-top, right
        w, h = h, w
    try:
        roi = _read_crop(path, (w, h), crop)
        roi.thumbnail((640, 640))
        image = np.ascontiguousarray(np.rot90(np.asarray(roi.convert("L")), k))
    except (OSError, EOFError, ValueError, Image.DecompressionBombError) as exc:
        raise _PixelUnavailable("decode_failed") from exc
    return image, ((x0, y0), ((x1-x0)/image.shape[1], (y1-y0)/image.shape[0]))


def _curved_ridge(image):
    """Trace locally coherent peaks with capped intensities to reduce star bias."""
    import numpy as np
    import cv2
    transposed = image.shape[0] > image.shape[1]
    if transposed:
        image = image.T
    h, w = image.shape
    if w < 220 or h < 32:
        return None
    high = image.astype(float) - cv2.GaussianBlur(image, (0, 0), 3)
    signal = np.clip(high, 0, max(10, np.percentile(high, 93)))
    half = min(27, w//14)
    u = np.arange(-half, half+1)
    offsets = np.rint(np.linspace(-1.3, 1.3, 43)[:, None]*u).astype(int)
    padded = np.pad(signal, ((40, 40), (0, 0)))
    y = np.arange(h)[:, None, None] + 40 + offsets
    rows = []
    for cx in range(half+1, w-half-1, max(16, w//15)):
        sums = padded[y, cx+u].mean(axis=-1)
        if sums.max() > sums.mean() + 5.3*sums.std():
            rows.append((cx, sums.argmax()//sums.shape[1]))
    if len(rows) < 8:
        return None
    points = np.array(rows, dtype=float)
    tx, ty = points.T
    if np.ptp(tx) < .6*w:
        return None
    quad = np.polyfit(tx/w, ty, 2)
    err = np.mean(abs(np.polyval(quad, tx/w)-ty))
    linear_err = np.mean(abs(np.polyval(np.polyfit(tx/w, ty, 1), tx/w)-ty))
    if (err < max(2, .006*w) and linear_err > max(2, 2*err) and abs(quad[0])/4 > max(6, .02*w)):
        return points[:, ::-1] if transposed else points
    return None


def _curve_hint(points, model, bounds):
    """A straight celestial track follows a great circle even in fisheye images."""
    if model is not None:
        import numpy as np
        origin, scales = bounds
        rays = model.unproject((points + .5)*scales + origin - .5)
        if np.isfinite(rays).all():
            normal = np.linalg.svd(rays, full_matrices=False)[2][-1]
            if np.median(np.abs(rays @ normal)) < .003:
                return "projection_curve"
    return "curved_ridge"


def _shape(image, bounds, model):
    """Measure separate parallel ridges and coherent quadratic curvature in sensor space."""
    import numpy as np
    import cv2
    h, w = image.shape
    scale = max(w, h)
    if min(h, w)<8 or scale<32:
        return []
    noise = cv2.morphologyEx(image, cv2.MORPH_TOPHAT, np.ones((11, 11), np.uint8))
    threshold = max(10, float(np.median(noise)) + 4*float(np.median(abs(noise.astype(float)-np.median(noise)))))
    binary = (noise>threshold).astype(np.uint8)*255
    lines = cv2.HoughLinesP(binary, 1, np.pi/180, threshold=max(18, int(.17*scale)),
                            minLineLength=.26*scale, maxLineGap=max(3, .035*scale))
    hints = []
    if lines is not None:
        segments = []
        for x, y, u, v in lines.reshape(-1, 4)[:48].astype(float):
            length = math.hypot(u-x, v-y)
            dx, dy = (u-x)/length, (v-y)/length
            for ax, ay, bx, by in segments:
                if abs((bx-ax)*dy-(by-ay)*dx) > .075*math.hypot(bx-ax, by-ay):
                    continue
                mid_x, mid_y = (ax+bx)/2-x, (ay+by)/2-y
                distance = abs(mid_x*dy - mid_y*dx)
                lo, hi = sorted(((px-x)*dx+(py-y)*dy for px, py in ((ax, ay), (bx, by))))
                if max(5, .04*scale) < distance < .52*scale and min(hi, length)-max(lo, 0) > .2*scale:
                    hints.append("parallel_ridges")
                    break
            if hints:
                break
            segments.append((x, y, u, v))
    points = _curved_ridge(image)
    if points is not None:
        hints.append(_curve_hint(points, model, bounds))
    return hints


def review(paths: list[str], options: dict) -> dict:
    """Rank evidence, never rewrite decisions. Only caller-authorized paths may reach the decoder."""
    _require(isinstance(options, dict) and set(options)<=_OPTIONS, "options")
    window, radius = options.get("window", 12), options.get("radius_px", 36)
    offset, limit = options.get("offset", 0), options.get("limit", 20)
    budget, gap = options.get("pixel_budget", 0), options.get("max_gap_seconds")
    detail, flagged = options.get("detail", "items"), options.get("flagged_only", False)
    for value, lower, upper, name in ((window, 1, 120, "window"), (offset, 0, 100000, "offset"),
                                   (limit, 1, 100, "limit"), (budget, 0, 64, "pixel_budget")):
        _require(type(value) is int and lower <= value <= upper, name)
    _require(_number(radius) and 1 <= radius <= 480, "radius_px")
    _require(gap is None or (_number(gap) and gap>0), "max_gap_seconds")
    _require(detail in ("summary", "items") and type(flagged) is bool, "detail")
    _require(not budget or paths, "images for pixel evidence")
    frames, rows, ids, groups, centers = _catalog(paths, options.get("detections"))
    segments = _segments(frames, gap)
    row_frames = [ids[c["frame_id"]] for c in rows]
    ordered = [i for n in sorted(groups) for i in groups[n]]
    radii = [radius*math.hypot(*_grid(f)[:2])/_REFERENCE for f in frames]
    model, sky = _calibration(options.get("geometry"), frames, groups, centers)
    sensor_near = _repeats(ordered, dict(enumerate(centers)), segments, row_frames, radii, window)
    sky_near = _repeats(ordered, sky, segments, row_frames, radii, window)
    # Check long candidates first so bright, split beams receive evidence
    # even when the caller sets a small budget. Keep bounded ordering stable.
    by_extent = sorted(ordered, key=lambda i:-math.hypot(*rows[i]["xywh"][2:]))
    local, pixel_errors = {}, {}
    for i in by_extent[:budget]:
        n = row_frames[i]
        try:
            local[i] = _shape(*_crop(paths[n], frames[n], rows[i]["xywh"]), model)
        except _PixelUnavailable as exc:
            pixel_errors[i] = str(exc)
            local[i] = ["pixel_unavailable"]
    items, counts = [], Counter()
    for i, row in enumerate(rows):
        n = row_frames[i]
        sensor, stellar = sensor_near[i], sky_near[i]
        reasons = []
        if len(sensor)>=2:
            reasons.append("repeated_position")
            if i in sky and len(stellar)<2 and all(m in groups and
                    any(j in sky for j in groups[m]) for m in sensor):
                reasons.append("sensor_fixed_suspect")
        if len(stellar)>=2:
            reasons.append("sky_repeat")
        if _motion(i, n, groups, centers, segments, radii[n]):
            reasons.append("consistent_motion")
        if math.hypot(*row["xywh"][2:]) > .28*math.hypot(*_grid(frames[n])[:2]):
            reasons.append("long_span")
        reasons.extend(local.get(i, ()))
        protected = (row.get("kind")=="manual" or row.get("decision_source") in ("manual", "explicit")
                     or row.get("frame_status")=="reviewed" or
                     (row.get("decision") is not None and row.get("decision_source")!="threshold"))
        high = {"parallel_ridges", "curved_ridge", "consistent_motion", "sensor_fixed_suspect"}
        priority = "high" if high.intersection(reasons) else "review" if reasons else "normal"
        evidence = sorted(sensor|stellar, key=lambda j:(abs(j-n), j))[:6]
        if "consistent_motion" in reasons:
            evidence = sorted({*evidence, n-1, n+1})
        checked = i in local and "pixel_unavailable" not in reasons
        items.append(dict(candidate_id=row["id"], frame_id=row["frame_id"], confidence=row.get("confidence"),
                          decision=row.get("decision"), protected=protected, priority=priority, reasons=reasons,
                          repeat_frames=len(sensor), sky_repeat_frames=len(stellar),
                          evidence_frame_ids=[frames[m]["id"] for m in evidence], pixel_checked=checked,
                          pixel_error=pixel_errors.get(i)))
        counts.update(reasons)
    summary = dict(frames=len(frames), segments=segments[-1]+1, candidates=len(items),
                   flagged=sum(bool(x["reasons"]) for x in items),
                   protected=sum(x["protected"] for x in items), reasons=dict(counts),
                   pixel_checked=sum(x["pixel_checked"] for x in items), sky_mapped=len(sky),
                   pixel_unavailable=len(pixel_errors), calibrated=model is not None)
    if flagged:
        items = [x for x in items if x["reasons"]]
    items.sort(key=lambda x: ({"high":0, "review":1, "normal":2}[x["priority"]], -len(x["reasons"]),
                              -x["repeat_frames"], ids[x["frame_id"]], x["candidate_id"]))
    end = offset+limit
    return dict(summary=summary, total=len(items), offset=offset,
                next_offset=end if detail=="items" and end<len(items) else None,
                items=items[offset:end] if detail=="items" else [])
