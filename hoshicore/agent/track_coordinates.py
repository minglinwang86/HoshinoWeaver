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


def adapt_views(options, model, frames):
    geo = options.get("geometry", {})
    transform = _basis(options.get("sky_reference"))
    mask = info = None
    if options.get("main_image"):
        from .sky_region import identify
        mask, info = identify(options["main_image"], options.get("sky_mask"))
    elif "sky_mask" in options:
        raise ValueError("sky_mask requires main_image")
    shape = (frames[0]["height"], frames[0]["width"])
    main_id = options.get("main_frame_id", geo.get("reference"))
    rotation = np.eye(3)
    if "main_frame_id" in options:
        _require(isinstance(main_id, str), "main_frame_id")
        if main_id not in {f["id"] for f in frames}:
            raise ValueError("Unknown main_frame_id")
        if main_id != geo.get("reference"):
            rotation = np.asarray(geo.get("rotations", {}).get(main_id, []), dtype=float)
            _require(rotation.shape == (3, 3) and np.allclose(rotation.T@rotation, np.eye(3),
                     atol=1e-4) and np.linalg.det(rotation) > 0, "main frame rotation")
    if mask is not None and mask.shape != shape and not options.get("main_tracks"):
        raise ValueError("Main image must use the geometry grid or supply projected main_tracks")
    return dict(transform=transform, mask=mask, info=info, shape=shape, rotation=rotation,
                main_id=main_id, overrides=options.get("main_tracks", {}))


def _main_position(xy, mask, shape):
    height, width = shape if mask is None else mask.shape
    x, y = map(float, xy[len(xy)//2])
    track = len(xy) > 1
    inside = (xy[:, 0] >= 0) & (xy[:, 0] < width) & (xy[:, 1] >= 0) & (xy[:, 1] < height)
    state = "unknown"
    ratio = unknown = None
    if not inside.any() and track and (np.all(xy[:, 0]<0) or np.all(xy[:, 0]>=width)
                                     or np.all(xy[:, 1]<0) or np.all(xy[:, 1]>=height)):
        state = "outside_canvas"
    elif not inside.all():
        state = "partial_canvas"
    elif mask is not None:
        ix, iy = np.floor(xy + .5).astype(int).T
        labels = mask[np.minimum(iy, height-1), np.minimum(ix, width-1)]
        ratio = float(np.mean(labels == 1))
        unknown = float(np.mean(labels == 2))
        if track and unknown == 0:
            state = "sky" if ratio == 1 else "ground" if ratio == 0 else "crossing"
    delta = xy[-1] - xy[0]
    axis = math.degrees(math.atan2(delta[1], delta[0])) % 180 if track else None
    return dict(xy=[x, y], normalized_xy=[x/width, y/height], axis_deg=axis,
                endpoints=xy[[0, -1]].tolist() if track else None, location=state,
                sky_fraction=ratio, unknown_fraction=unknown, samples=len(xy))


def locate(view, model, rotation, row, points):
    """Match the same sampled track midpoint across coordinate systems."""
    cx, cy, w, h = row["xywh"]
    track = points is not None and math.dist(*points) >= 8
    pixels = np.linspace(*points, 65) if track else np.array([[cx+w/2, cy+h/2]])
    result = dict(position_source="track" if track else "box_center", reference_ray=None,
                  icrs=None, main=None)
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
        # Never assume that unlisted rows in a custom panorama use the source camera grid.
        return result
    elif rays is not None:
        target = rays @ view["rotation"].T
        if np.all(target[:, 2] > 1e-7):
            projected = model.project(target)
            if np.isfinite(projected).all() and np.max(np.abs(projected)) < 1e8:
                back = model.unproject(projected)
                back /= np.linalg.norm(back, axis=1)[:, None]
                if np.allclose(back, target, rtol=0, atol=1e-5):
                    xy = projected
    if xy is not None:
        result["main"] = _main_position(xy, view["mask"], view["shape"])
    return result
