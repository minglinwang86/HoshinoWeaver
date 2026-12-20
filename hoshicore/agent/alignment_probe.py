"""Bounded read-only trials of Norma using authorized local images."""
from __future__ import annotations

import math

import cv2
import numpy as np


_DEFAULT = dict(focal_length_mm=0., crop_factor=1., lens_type="auto",
                optimize_focal=True, optimize_distortion=True,
                optimize_principal_point=True, budget=3, sample_size=4)


def _settings(options):
    if not isinstance(options, dict) or options.keys() - _DEFAULT.keys():
        raise ValueError("Invalid alignment probe options")
    values = {**_DEFAULT, **options}
    for key in ("optimize_focal", "optimize_distortion", "optimize_principal_point"):
        if type(values[key]) is not bool:
            raise ValueError(key)
    for key, low, high in (("budget", 1, 4), ("sample_size", 2, 8)):
        if type(values[key]) is not int or not low <= values[key] <= high:
            raise ValueError(key)
    for key, low, high in (("focal_length_mm", 0., 3000.), ("crop_factor", .01, 100.)):
        number = values[key]
        if type(number) not in (int, float) or not low <= number <= high:
            raise ValueError(key)
    if values["lens_type"] not in ("auto", "perspective", "fisheye"):
        raise ValueError("lens_type")
    return values


def _trials(config, inferred, equivalent=None):
    family = config["lens_type"]
    first = inferred if family == "auto" else family
    base = dict(config, lens_type=first)
    fixed_center = dict(base, optimize_principal_point=False)
    fixed_lens = dict(fixed_center, optimize_focal=False)
    # A resized export can carry the sensor's original pixel density.
    # Try its independent 35 mm EXIF estimate without overriding a lock.
    normalized = fixed_lens
    if equivalent and not config["focal_length_mm"] and config["optimize_focal"]:
        mm = equivalent / config["crop_factor"]
        if 0 < mm <= 3000:
            normalized = dict(fixed_lens, focal_length_mm=mm)
    choices = [base, normalized]
    if family == "auto":
        other = "perspective" if first == "fisheye" else "fisheye"
        choices.extend([dict(fixed_center, lens_type=other), fixed_lens,
                        dict(fixed_lens, lens_type=other)])
    choices.extend([fixed_center, fixed_lens, dict(fixed_lens, optimize_distortion=False)])
    seen = []
    for trial in choices:
        if trial not in seen:
            seen.append(trial)
    return seen


def _read(path):
    from ..component.image_io import load_img
    from ..component.norma.geometry_view import StarDetectionCache

    frame = load_img(path)
    if frame is None:
        raise ValueError("unreadable image")
    return frame.shape, StarDetectionCache.from_image(frame).pywt_stars


def _minimum(left, right):
    return max(8, math.ceil(.1 * min(left, right)))


def _quality(plan, stars):
    """Check all adjacent sample pairs, not just inliers retained by BA."""
    from scipy.spatial import cKDTree
    from ..component.norma.alignment import RELAXED_POLICY_MAX_RESIDUAL_P90_PX

    camera = plan.shared_camera
    matches, p90, required = [], [], []
    for i in range(len(stars) - 1):
        a, b = stars[i].positions, stars[i + 1].positions
        required.append(_minimum(len(a), len(b)))
        left = plan.frame(i).rotation_ref_to_src
        right = plan.frame(i + 1).rotation_ref_to_src
        if left is None or right is None or not len(a) or not len(b):
            matches.append(0)
            continue
        rotation = right @ left.T
        predicted = camera.project(camera.unproject(a) @ rotation.T)
        valid = np.isfinite(predicted).all(axis=1)
        dist, j = cKDTree(b).query(predicted[valid], distance_upper_bound=6.)
        found = np.isfinite(dist)
        if not found.any():
            matches.append(0)
            continue
        # Keep mutual nearest neighbors only, in the same image space.
        reverse = camera.project(camera.unproject(b[j[found]]) @ rotation)
        good = np.isfinite(reverse).all(axis=1)
        back, k = cKDTree(a).query(reverse[good])
        mutual = (k == np.flatnonzero(valid)[found][good]) & (back <= 6.)
        errors = np.maximum(dist[found][good][mutual], back[mutual])
        matches.append(len(errors))
        if len(errors):
            p90.append(float(np.percentile(errors, 90)))
    worst = max(p90, default=None)
    enough = all(n >= target for n, target in zip(matches, required))
    ok = enough and worst is not None and worst <= RELAXED_POLICY_MAX_RESIDUAL_P90_PX
    return dict(matches=matches, required_matches=required, enough_matches=enough, min_matches=min(matches), worst_pair_p90_px=worst,
                median_pair_p90_px=float(np.median(p90)) if p90 else None,
                passed=bool(ok))


def _reason(error):
    # Never echo third-party exceptions containing the input path or EXIF.
    text = str(error).lower()
    for word, code in (("bound", "parameter_bound"), ("rank", "rank_deficient"),
                       ("p90", "reprojection"), ("coverage", "poor_coverage"),
                       ("connect", "disconnected"), ("star", "insufficient_stars")):
        if word in text:
            return code
    return "solver_failure"


def _attempt(config, stars, shape, exif):
    from ..component.norma.bundle import BundleFrame, build_bundle_plan
    from ..component.norma.frame_align import (CameraInitializationPolicy, ESTIMATED_CAMERA_SOURCES,
                                                build_camera_candidate)

    policy = CameraInitializationPolicy(
        lens_type=config["lens_type"], optimize_focal=config["optimize_focal"],
        optimize_distortion=config["optimize_distortion"],
        optimize_principal_point=config["optimize_principal_point"])
    focal = config["focal_length_mm"] * config["crop_factor"]
    candidate = build_camera_candidate(None if focal else exif, shape, "distortion",
                                        focal_equiv_mm=focal or None, init_policy=policy)
    if not policy.optimize_focal and candidate.init_source in ESTIMATED_CAMERA_SOURCES:
        return dict(passed=False, reason="locked_focal_missing")
    frames = [BundleFrame(i, s, candidate) for i, s in enumerate(stars)]
    plan = build_bundle_plan(frames, len(frames) // 2, max_nfev=100, random_seed=0)
    quality = _quality(plan, stars)
    if not quality["passed"]:
        quality["reason"] = "insufficient_matches" if not quality["enough_matches"] else "reprojection"
    if not all(math.isfinite(v) and v > 0 for v in (
            plan.shared_camera.intrinsics.focal_length_mm,
            plan.shared_camera.intrinsics.sensor_width_mm)):
        return dict(passed=False, reason="invalid_solution")
    return dict(quality, mode=plan.camera_solve_mode,
                fallback=_reason(plan.camera_fallback_reason) if plan.camera_fallback_reason else None,
                seed_source=candidate.init_source,
                fitted_focal_mm=float(plan.shared_camera.intrinsics.focal_length_mm),
                fitted_sensor_width_mm=float(plan.shared_camera.intrinsics.sensor_width_mm),
                accepted_edges=plan.accepted_edge_count, rejected_edges=plan.rejected_edge_count,
                connected_fraction=sum(x.rotation_ref_to_src is not None for x in plan.frames)/len(frames))


def probe(paths: list[str], options: dict) -> dict:
    """Compare bounded parameter trials. Caller validates path authorization."""
    from ..component.exif import read_exif_data
    from ..component.norma.frame_align import AlignmentError
    from ..component.norma.intrinsics_from_exif import (
        FOCAL_METADATA_TOLERANCE, exif_focal_sources, lens_type_from_exif)

    from .sequence_report import identify
    if not isinstance(options, dict):
        raise ValueError("Invalid probe options")
    options = dict(options)
    start = options.pop("source_start", 0)
    names = options.pop("include_names", False)
    if type(start) is not int or not 0 <= start <= 2**31 - 1 or type(names) is not bool:
        raise ValueError("Expected nonnegative source_start and boolean include_names")
    config = _settings(options)
    budget = config.pop("budget")
    size = min(config.pop("sample_size"), len(paths))
    if len(set(paths)) != len(paths):
        raise ValueError("alignment-probe requires distinct images")
    if size < 2:
        raise ValueError("alignment-probe requires at least two images")
    indices = np.linspace(0, len(paths)-1, size).round().astype(int).tolist()
    samples = [dict(local_index=i, source_index=start+i, **identify(paths[i], names)) for i in indices]
    report = dict(samples=samples, sample_indices=indices, attempts=[], recommended=None, status="no_solution")
    stars = []
    reference_shape = None
    for index in indices:
        try:
            shape, detections = _read(paths[index])
        except (ValueError, RuntimeError, OSError, cv2.error, AlignmentError):
            return dict(report, reason="sample_unusable", failed_index=index)
        if stars and shape[:2] != reference_shape[:2]:
            return dict(report, reason="mixed_geometry", failed_index=index)
        stars.append(detections)
        reference_shape = shape
    report["star_counts"] = [len(item.positions) for item in stars]
    pairs = [dict(source_indices=[start+i, start+j], required=_minimum(a, b))
             for i, j, a, b in zip(indices, indices[1:], report["star_counts"], report["star_counts"][1:])]
    report["sample_pairs"] = pairs
    if min(report["star_counts"]) < 8:
        return dict(report, reason="insufficient_stars")
    try:
        metadata = read_exif_data(paths[indices[size // 2]])
        exif = (metadata.exif if metadata else None) or {}
    except (ValueError, OSError, RuntimeError):
        exif = {}
    height, width = reference_shape[:2]
    sources = exif_focal_sources(exif, width, height)
    equivalent = None
    if sources.ratio is not None and math.isfinite(sources.ratio):
        report["focal_metadata_ratio"] = sources.ratio
        if abs(sources.ratio - 1.) > FOCAL_METADATA_TOLERANCE:
            equivalent = sources.focal_equiv_focal_px * 36. / max(width, height)
    family = lens_type_from_exif(exif) or "perspective"
    trials = _trials(config, family, equivalent)
    for trial in trials[:budget]:
        try:
            row = _attempt(trial, stars, reference_shape, exif)
        except (ValueError, RuntimeError, ArithmeticError, np.linalg.LinAlgError, cv2.error, AlignmentError) as error:
            row = dict(passed=False, reason=_reason(error))
        row["pairs"] = [dict(pair, matches=n, enough=n >= pair["required"] if n is not None else None)
                        for pair, n in zip(pairs, row.get("matches", [None]*len(pairs)))]
        report["attempts"].append(dict(row, options=trial))
    valid = [item for item in report["attempts"] if item["passed"]]
    if valid:
        best = min(valid, key=lambda x: (x["worst_pair_p90_px"], -x["min_matches"]))
        report.update(status="ok", recommended=best["options"])
    else:
        report["reason"] = "no_trial_passed"
        # Suggest a separate, bounded retry. Never expand the current budget.
        larger = min(len(paths), 8)
        if larger > size or min(len(trials), 4) > budget:
            report["retry_options"] = dict(config, sample_size=larger, budget=4, source_start=start, include_names=names)
    return report
