"""Reference-camera rays, optionally tied to the ICRS by a supplied boresight and roll."""
import math

import numpy as np

from .sequence_review import _number, _require


def _basis(reference):
    if reference is None:
        return None
    _require(isinstance(reference, dict) and set(reference) == {
        "ra_deg", "dec_deg", "up_pa_deg", "right"}, "sky_reference")
    a, d, p = (reference[k] for k in ("ra_deg", "dec_deg", "up_pa_deg"))
    _require(all(map(_number, (a, d, p))) and 0 <= a < 360 and -90 <= d <= 90 and
             -360 <= p <= 360 and reference["right"] in ("east", "west"), "sky_reference")
    a, d, p = np.deg2rad([a, d, p])
    east = np.array([-np.sin(a), np.cos(a), 0])
    north = np.array([-np.sin(d)*np.cos(a), -np.sin(d)*np.sin(a), np.cos(d)])
    center = np.array([np.cos(d)*np.cos(a), np.cos(d)*np.sin(a), np.sin(d)])
    up = np.cos(p)*north + np.sin(p)*east
    right = np.cos(p)*east - np.sin(p)*north
    return np.array([right if reference["right"] == "east" else -right, -up, center])


def _lonlat(ray):
    x, y, z = ray
    return dict(ra_deg=math.degrees(math.atan2(y, x)) % 360 if math.hypot(x, y) > 1e-12 else None,
                dec_deg=math.degrees(math.atan2(z, math.hypot(x, y))))


def _position_angle(ray, delta):
    east = np.cross([0, 0, 1], ray)
    if np.linalg.norm(east) < 1e-12 or np.linalg.norm(delta) < 1e-10:
        return None
    return math.degrees(math.atan2(delta @ east, delta @ np.cross(ray, east))) % 180


def _display_grid(options, frames, shape):
    """Read only projection metadata. Never open assets referenced inside a report."""
    report = options["composition"]
    _require(isinstance(report, dict) and type(report.get("version")) is int
             and report["version"] == 1 and "projection" not in report,
             "single-frame composition v1 (for panoramas use main_tracks)")
    _require(not options.get("main_tracks"), "composition conflicts with main_tracks")
    if "group_id" in options:
        _require(report.get("group_id") == options["group_id"], "composition group_id")
    frame_id = report.get("background_frame_id")
    frame = next((f for f in frames if f["id"] == frame_id), None)
    _require(frame is not None and options.get("main_frame_id", frame_id) == frame_id,
             "composition background_frame_id")
    turns = report.get("display_turns")
    _require(type(turns) is int and 0 <= turns < 4 and
             ("compute_turns" not in frame or (turns + frame["compute_turns"]) % 4 == 0),
             "composition display_turns")
    size = [report.get("width"), report.get("height")]
    _require(all(type(v) is int and 1 <= v <= 30000 for v in size), "composition size")
    w, h = size[::-1] if turns % 2 else size
    crop = options.get("display_crop_xywh", [0, 0, w, h])
    _require(isinstance(crop, list) and len(crop) == 4 and all(type(v) is int for v in crop)
             and min(crop[:2]) >= 0 and min(crop[2:]) > 0
             and crop[0]+crop[2] <= w and crop[1]+crop[3] <= h, "display_crop_xywh")
    output = options.get("display_size", crop[2:])
    _require(isinstance(output, list) and len(output) == 2 and
             all(type(v) is int and 1 <= v <= 100000 for v in output), "display_size")
    offsets = {}
    placements = report.get("placements", [])
    _require(isinstance(placements, list), "composition placements")
    for item in placements:
        _require(isinstance(item, dict), "composition placement")
        key, shift = item.get("candidate_id"), item.get("offset")
        _require(isinstance(key, str) and key and key not in offsets and
                 isinstance(shift, list) and len(shift) == 2 and
                 all(type(v) is int and abs(v) <= bound for v, bound in zip(shift, size)),
                 "composition offset")
        offsets[key] = shift
    return dict(frame_id=frame_id, size=size, turns=turns, offsets=offsets,
                input_size=shape[::-1], crop=crop, output_size=output)


def _display_xy(grid, xy, candidate_id):
    # Half-pixel scaling matches the renderer. Placement offsets are applied
    # on the resized compute canvas BEFORE np.rot90 in the exporter.
    xy = (xy + .5) * grid["size"] / grid["input_size"] - .5
    xy += grid["offsets"].get(candidate_id, (0, 0))
    width, height = grid["size"]
    for _ in range(grid["turns"]):
        xy = np.column_stack((xy[:, 1], width - 1 - xy[:, 0]))
        width, height = height, width
    crop = grid["crop"]
    return (xy - crop[:2] + .5) * grid["output_size"] / crop[2:] - .5


def _frame_rotation(geo, frame_id):
    if frame_id == geo.get("reference"):
        return np.eye(3)
    values = geo.get("rotations", {}).get(frame_id)
    if values is None:
        return None
    _require(isinstance(values, list) and len(values) == 3 and
             all(isinstance(row, list) and len(row) == 3 and all(map(_number, row))
                 for row in values), "main frame rotation")
    rotation = np.asarray(values, dtype=float)
    _require(np.allclose(rotation.T@rotation, np.eye(3), atol=1e-4)
             and np.linalg.det(rotation) > 0, "main frame rotation")
    return rotation


def adapt_views(options, model, frames):
    geo = options.get("geometry", {})
    transform = _basis(options.get("sky_reference"))
    shape = (frames[0]["height"], frames[0]["width"])
    main_id = options.get("main_frame_id", geo.get("reference"))
    grid = None
    if "composition" in options:
        _require(model is not None, "composition requires geometry")
        grid = _display_grid(options, frames, shape)
        main_id = grid["frame_id"]
        shape = tuple(grid["output_size"][::-1])
    elif "display_size" in options or "display_crop_xywh" in options:
        raise ValueError("Display transforms require composition")
    mask = info = None
    if options.get("main_image"):
        from .sky_region import identify
        mask, info = identify(options["main_image"], options.get("sky_mask"))
    elif "sky_mask" in options:
        raise ValueError("sky_mask requires main_image")
    rotation = np.eye(3)
    if "main_frame_id" in options or grid is not None:
        _require(isinstance(main_id, str), "main_frame_id")
        if main_id not in {f["id"] for f in frames}:
            raise ValueError("Unknown main_frame_id")
        rotation = _frame_rotation(geo, main_id)
        _require(rotation is not None, "main frame rotation")
    if mask is not None and mask.shape != shape and not options.get("main_tracks"):
        if grid is not None:
            raise ValueError("Main image size differs from composition. Verify display_crop_xywh and display_size.")
        raise ValueError("Main image must match geometry. Supply composition for exported images or main_tracks.")
    return dict(transform=transform, mask=mask, info=info, shape=shape, rotation=rotation,
                main_id=main_id, grid=grid, overrides=options.get("main_tracks", {}))


def _main_position(xy, mask, shape):
    height, width = shape if mask is None else mask.shape
    x, y = map(float, xy[len(xy)//2])
    track = len(xy) > 1
    inside = (xy[:, 0] >= 0) & (xy[:, 0] < width) & (xy[:, 1] >= 0) & (xy[:, 1] < height)
    state = "unknown"
    canvas = "inside"
    sky_status = "no_mask" if mask is None else "not_sampled"
    ratio = unknown = None
    if not inside.any() and track and (np.all(xy[:, 0]<0) or np.all(xy[:, 0]>=width)
                                     or np.all(xy[:, 1]<0) or np.all(xy[:, 1]>=height)):
        canvas = state = "outside_canvas"
    elif not inside.all():
        canvas = state = "partial_canvas" if track else "center_outside"
    elif mask is not None:
        ix, iy = np.floor(xy + .5).astype(int).T
        labels = mask[np.minimum(iy, height-1), np.minimum(ix, width-1)]
        ratio = float(np.mean(labels == 1))
        unknown = float(np.mean(labels == 2))
        sky_status = "uncertain" if unknown else "center_only"
        if track and unknown == 0:
            sky_status = state = "sky" if ratio == 1 else "ground" if ratio == 0 else "crossing"
    delta = xy[-1] - xy[0]
    axis = math.degrees(math.atan2(delta[1], delta[0])) % 180 if track else None
    return dict(xy=[x, y], normalized_xy=[x/width, y/height], axis_deg=axis,
                endpoints=xy[[0, -1]].tolist() if track else None, location=state,
                canvas_state=canvas, sky_status=sky_status, inside_samples=int(inside.sum()),
                sky_fraction=ratio, unknown_fraction=unknown, samples=len(xy))


def locate(view, model, rotation, row, points):
    """Match the same sampled track midpoint across coordinate systems."""
    cx, cy, w, h = row["xywh"]
    track = points is not None and math.dist(*points) >= 8
    pixels = np.linspace(*points, 65) if track else np.array([[cx+w/2, cy+h/2]])
    result = dict(position_source="track" if track else "box_center", reference_ray=None,
                  icrs=None, main=None, projection_status=(
                      "missing_geometry" if model is None else "missing_rotation" if rotation is None
                      else "source_projection_failed"))
    rays = None
    if model is not None and rotation is not None:
        raw = model.unproject(pixels)
        if (np.isfinite(raw).all() and np.allclose(model.project(raw), pixels, rtol=0, atol=.5)
                and np.min(np.linalg.norm(raw, axis=1)) > 1e-10):
            rays = raw @ np.asarray(rotation)
            rays /= np.linalg.norm(rays, axis=1)[:, None]
            result["reference_ray"] = rays[len(rays)//2].tolist()
            if view["transform"] is not None:
                sky = rays @ view["transform"]
                mid = sky[len(sky)//2]
                result["icrs"] = dict(**_lonlat(mid), axis_pa_deg=_position_angle(mid, sky[-1]-sky[0]),
                                      endpoints=[_lonlat(sky[0]), _lonlat(sky[-1])] if track else None)

    xy = None
    if row["id"] in view["overrides"]:
        pair = view["overrides"][row["id"]]
        _require(isinstance(pair, list) and len(pair) == 2 and
                 all(isinstance(p, list) and len(p) == 2 and all(map(_number, p)) for p in pair)
                 and math.dist(*pair) >= 8, "main_tracks")
        xy = np.linspace(*pair, 65)
        result["position_source"] = "provided_main_track"
    elif view["overrides"]:
        result["projection_status"] = "missing_main_track"
        # Never assume that unlisted rows in a custom panorama use the source camera grid.
        return result
    elif rays is not None:
        target = rays @ view["rotation"].T
        front = target[:, 2] > 1e-7
        result["projection_status"] = "crosses_camera_plane" if front.any() else "behind_camera"
        if front.all():
            result["projection_status"] = "target_projection_failed"
            projected = model.project(target)
            if np.isfinite(projected).all() and np.max(np.abs(projected)) < 1e8:
                back = model.unproject(projected)
                norms = np.linalg.norm(back, axis=1)
                if (np.isfinite(norms).all() and np.min(norms) > 1e-10
                        and np.allclose(back / norms[:, None], target, rtol=0, atol=1e-5)):
                    xy = projected
    if xy is not None:
        if view["grid"] is not None:
            xy = _display_xy(view["grid"], xy, row["id"])
        result["projection_status"] = "ok"
        result["main"] = _main_position(xy, view["mask"], view["shape"])
    return result


def background_visibility(frame_ids, frames, model, geometry, candidates):
    """Estimate native-frame visibility for a page, before any crop, offsets or masking."""
    _require(model is not None, "background_frame_ids requires geometry")
    _require(isinstance(frame_ids, list) and 1 <= len(frame_ids) <= 32 and
             all(isinstance(i, str) for i in frame_ids) and len(set(frame_ids)) == len(frame_ids)
             and set(frame_ids) <= {frame["id"] for frame in frames}, "background_frame_ids")
    summaries = []
    for frame_id in frame_ids:
        target = _frame_rotation(geometry, frame_id)
        view = dict(transform=None, grid=None, rotation=target, mask=None, overrides={},
                    shape=(frames[0]["height"], frames[0]["width"]))
        visible, outside, unknown, partial, centers = [], [], [], [], []
        for row, points, rotation in candidates:
            key = row["id"]
            if points is None or math.dist(*points) < 8:
                centers.append(key)
            main = None if target is None else locate(view, model, rotation, row, points)["main"]
            if main is None:
                unknown.append(key)
            elif main["canvas_state"] in ("outside_canvas", "center_outside"):
                outside.append(key)
            elif main["canvas_state"] == "partial_canvas":
                partial.append(key)
                if main["inside_samples"]:
                    visible.append(key)
                else:
                    unknown.append(key)
            else:
                visible.append(key)
        summaries.append(dict(frame_id=frame_id, visible=len(visible), outside=len(outside),
                              unknown=len(unknown), visible_ids=visible, outside_ids=outside,
                              unknown_ids=unknown, partial_ids=partial, center_only_ids=centers,
                              advisory_only=True, scope="page", canvas="native"))
    return summaries
