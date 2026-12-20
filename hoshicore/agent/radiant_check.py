"""Cross-track angular residuals. A box or a confidence score alone has no direction."""
import math
from collections import Counter

import numpy as np

from .track_coordinates import adapt_views, background_visibility, locate
from .sequence_review import (_PixelUnavailable, _calibration, _catalog, _crop, _grid, _identifier,
                              _number, _require)


def _point(point, width, height):
    return (isinstance(point, list) and len(point) == 2 and all(map(_number, point))
            and 0 <= point[0] < width and 0 <= point[1] < height)


def _line(image, mapping):
    """Use only a dominant bright ridge. Reject ambiguous directions rather than guessing."""
    import cv2
    if min(image.shape) < 8 or max(image.shape) < 32:
        return None
    signal = cv2.morphologyEx(image, cv2.MORPH_TOPHAT, np.ones((11, 11), np.uint8))
    floor = max(12., float(np.median(signal)) + 4*float(np.median(np.abs(
        signal.astype(float)-np.median(signal)))))
    lines = cv2.HoughLinesP((signal > floor).astype(np.uint8), 1, np.pi/360, 18,
                            minLineLength=max(24, .35*max(image.shape)), maxLineGap=4)
    if lines is None or not len(lines):
        return None
    pairs = lines.reshape(-1, 2, 2).astype(float)
    vectors = pairs[:, 1] - pairs[:, 0]
    lengths = np.linalg.norm(vectors, axis=1)
    best = lengths.argmax()
    directions = vectors / lengths[:, None]
    if np.any((lengths >= .65*lengths[best]) &
              (np.abs(directions @ directions[best]) < math.cos(math.radians(4)))):
        return None
    origin, scales = mapping
    return ((pairs[best] + .5)*scales + origin - .5).tolist()


def _residual(model, rotation, points, radiant):
    # Both vectors are in the reference camera's coordinates. The normal is
    # insensitive to endpoint order, as is the angular distance to the great circle.
    rays = model.unproject(np.asarray(points, dtype=float))
    if (not np.isfinite(rays).all() or not np.allclose(
            model.project(rays), points, atol=.5, rtol=0)):
        return None
    a, b = rays @ np.asarray(rotation)
    normal = np.cross(a, b)
    length = np.linalg.norm(normal)
    if length <= .001*np.linalg.norm(a)*np.linalg.norm(b):
        return None
    sine = abs(float(np.dot(normal, radiant))) / length
    return round(math.degrees(math.asin(min(sine, 1.))), 5)


def measure(paths, options):
    frames, rows, ids, groups, centers = _catalog(paths, options.get("detections"))
    model, _ = _calibration(options.get("geometry"), frames, groups, centers)
    view = adapt_views(options, model, frames)
    _require(isinstance(view["overrides"], dict) and
             set(view["overrides"]) <= {row["id"] for row in rows}, "main_tracks")
    if view["grid"] is not None:
        _require(set(view["grid"]["offsets"]) <= {row["id"] for row in rows},
                 "composition candidate_ids")
    radiant = options.get("reference_xy")
    tracks = options.get("tracks", {})
    threshold = options.get("threshold_deg", 3.)
    budget = options.get("pixel_budget", 0)
    offset, limit = options.get("offset", 0), options.get("limit", 20)
    _require(_number(threshold) and 0 < threshold <= 90, "threshold_deg")
    _require(type(budget) is int and 0 <= budget <= 64 and (not budget or paths), "pixel_budget")
    _require(type(offset) is int and 0 <= offset <= 100000 and
             type(limit) is int and 1 <= limit <= 100, "pagination")
    _require(isinstance(tracks, dict) and set(tracks) <= {c["id"] for c in rows}, "track IDs")
    if "candidate_ids" in options:
        selected = options["candidate_ids"]
        _require(isinstance(selected, list) and 1 <= len(selected) <= 100 and
                 all(isinstance(key, str) for key in selected) and
                 len(set(selected)) == len(selected), "candidate_ids")
        wanted = set(selected)
        rows = [row for row in rows if row["id"] in wanted]
        _require(len(rows) == len(wanted), "candidate_ids")
    if radiant is not None:
        _require(_point(radiant, *_grid(frames[0])[:2]), "reference_xy")
    direction = None
    if model is not None and radiant is not None:
        ray = model.unproject(np.asarray([radiant], dtype=float))[0]
        _require(np.isfinite(ray).all() and np.linalg.norm(ray) > 0 and
                 np.allclose(model.project(ray[None]), [radiant], atol=.5, rtol=0), "reference projection")
        direction = ray / np.linalg.norm(ray)
    suggested, protected = [], []
    recorded = set(options.get("recorded_tracks", ()))
    result, counts, candidates = [], Counter(), []
    for row in rows[offset:offset+limit]:
        n = ids[row["frame_id"]]
        # Explicit caller tracks take precedence over a recorded detector axis.
        observed = row["id"] in recorded
        points = tracks.get(row["id"])
        if points is None and row.get("observation_endpoints") is not None:
            _require(_identifier(row.get("observation_id")), "observation id")
            points = row["observation_endpoints"]
            observed = True
        source, residual, reason = None, None, None
        if points is not None:
            _require(isinstance(points, list) and len(points) == 2 and
                     all(_point(p, *_grid(frames[n])[:2]) for p in points), "track endpoints")
            x, y, w, h = row["xywh"]
            _require(all(x <= u <= x+w and y <= v <= y+h for u, v in points), "track outside box")
            source = "observation" if observed else "provided"
        pixel_checked, pixel_error = False, None
        if source is None and budget:
            budget -= 1
            try:
                points = _line(*_crop(paths[n], frames[n], row["xywh"]))
                pixel_checked = True
            except _PixelUnavailable as exc:
                pixel_error = str(exc)
                reason = "pixel_unavailable"
            if points:
                source = "estimated"
        rotation = options.get("geometry", {}).get("rotations", {}).get(row["frame_id"])
        positions = locate(view, model, rotation, row, points)
        candidates.append((row, points, rotation))
        counts["projection_" + positions["projection_status"]] += 1
        if model is None:
            reason = "missing_geometry"
        elif direction is None:
            reason = "missing_radiant"
        elif rotation is None:
            reason = "missing_rotation"
        else:
            if points and math.dist(*points) >= 8:
                residual = _residual(model, rotation, points, direction)
            if residual is None:
                reason = reason or "insufficient_direction"
        state = "unknown" if residual is None else "review" if residual > threshold else "consistent"
        location = (positions["main"] or {}).get("location", "unknown")
        reasons = []
        if state == "review":
            reasons.append("radiant_offset")
        if location in ("ground", "outside_canvas"):
            reasons.append(location)
        locked = (row.get("frame_status") == "reviewed" or bool(row.get("previously_confirmed"))
                  or row.get("kind") == "manual" or row.get("decision_source") in ("explicit", "manual")
                  or (row.get("decision") is not None and row.get("decision_source") != "threshold"))
        if reasons and not pixel_error:
            (protected if locked else suggested).append(row["id"])
        counts[state] += 1
        counts["pixel_checked"] += int(pixel_checked)
        counts["pixel_unavailable"] += int(pixel_error is not None)
        counts["located"] += int(positions["main"] is not None)
        counts["icrs"] += int(positions["icrs"] is not None)
        counts["direction_measured"] += int(bool(points and math.dist(*points) >= 8))
        counts["location_" + location] += 1
        axis = None
        if points and math.dist(*points) >= 8:
            delta = np.subtract(points[1], points[0])
            axis = math.degrees(math.atan2(delta[1], delta[0])) % 180
        direction_source = source if axis is not None else "unknown"
        counts["direction_" + direction_source] += 1
        result.append(dict(candidate_id=row["id"], frame_id=row["frame_id"], status=state,
                           deviation_deg=residual, reason=reason, evidence=source, source_axis_deg=axis,
                           direction_source=direction_source,
                           pixel_checked=pixel_checked, pixel_error=pixel_error,
                           endpoints=points, decision=row.get("decision"), protected=locked,
                           review_reasons=reasons, **positions))
    counts.update(suggested_reject=len(suggested), protected_review=len(protected))
    for k in ("review", "unknown", "consistent", "direction_observation", "direction_provided",
              "direction_estimated", "direction_unknown", "direction_measured", "pixel_checked",
              "pixel_unavailable"):
        counts.setdefault(k, 0)
    visibility = (background_visibility(options["background_frame_ids"], frames, model,
                                        options.get("geometry"), candidates)
                  if "background_frame_ids" in options else [])
    return dict(background_visibility=visibility, counts=dict(counts), sky_region=view["info"], main_frame_id=view["main_id"],
                icrs_calibrated=view["transform"] is not None and model is not None,
                suggested_reject=suggested, protected_review=protected,
                project_id=options.get("project_id"), revision=options.get("expected_revision"),
                total=len(rows), offset=offset, threshold_deg=threshold, items=result,
                next_offset=offset+limit if offset+limit < len(rows) else None,
                scope="page", advisory_only=True)
