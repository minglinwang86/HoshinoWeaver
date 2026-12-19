"""WCS is optional evidence for the existing shared-camera optimizer."""
from dataclasses import replace

import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs import WCS

from hoshicore.component.norma import bundle, bundle_wcs, wcs_assist
from hoshicore.component.norma.detection import DetectedStars
from hoshicore.component.norma.frame_align import AlignmentCameraCandidate
from hoshicore.component.norma.optimization import CameraOptimizationPolicy
from hoshicore.component.norma.types import CameraModel, Distortion, Intrinsics
from hoshicore.component.queue import CancellationError
from hoshicore.ops.bundle_ops import BundleAdjustmentOp
from hoshicore.ops.report_ops import build_bundle_frame_rotation_export


@pytest.fixture
def sequence(tmp_path):
    w = WCS(naxis=2)
    w.wcs.crval = [359.998, 20]
    w.wcs.crpix = [120.5, 80.5]
    w.wcs.cdelt = [-.0008, .0008]
    w.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    paths = [tmp_path / f"sky{i}.fits" for i in range(2)]
    for p in paths:
        fits.writeto(p, np.zeros((160, 240), np.uint16), w.to_header())
    # Ordered by region, so clipping to first N would choose only the top rows.
    x, y = np.meshgrid(np.linspace(6, 234, 21), np.linspace(6, 154, 15))
    pts = np.stack((x.ravel(), y.ravel()), axis=-1)
    stars = DetectedStars(pts, np.arange(len(pts), dtype=float)+1)
    camera = CameraModel(Intrinsics(20., 36., 24., 240, 160), Distortion())
    candidate = AlignmentCameraCandidate(camera, CameraOptimizationPolicy(False, False, False, 0), "manual")
    frames = [bundle.BundleFrame(i, stars, candidate) for i in range(2)]
    return dict(frames=frames, paths=paths, shape=(160, 240), mode="header", per_region=9,
                timeout=30, reference_frame_index=0)


def test_defaults_and_no_wcs_access(sequence, monkeypatch):
    cfg = BundleAdjustmentOp.CONFIGS
    assert cfg["wcs_mode"]["default"] == "off"
    assert cfg["wcs_stars_per_region"]["default"] == 9
    sequence["mode"] = "off"
    monkeypatch.setattr(wcs_assist, "load_solution", lambda *a, **k: pytest.fail("unexpected WCS read"))
    token = object()
    def original(frames, **kwargs):
        assert frames is sequence["frames"] and kwargs == dict(reference_frame_index=0)
        return token
    assert bundle_wcs.build_assisted_plan(original, **sequence) is token


@pytest.mark.parametrize("quota", [2, 9, 18])
def test_measured_edges_and_budget(sequence, monkeypatch, quota):
    sequence["per_region"] = quota
    calls = []
    def native(*args, **kwargs):
        calls.append(True)
        return _native_match(sequence)
    monkeypatch.setattr(bundle, "solve_star_alignment", native)

    def verify(frames, **kwargs):
        for frame in frames:
            stars = frame.wcs.xy
            cells = (3 * stars / (240,160)).astype(int)
            np.testing.assert_array_equal(np.bincount(3*cells[:,1]+cells[:,0]), np.full(9, quota))
        return bundle.build_bundle_plan(frames, **kwargs)

    plan = bundle_wcs.build_assisted_plan(verify, **sequence)
    report = plan.wcs_report
    assert calls and report["geometry_source"] == "native"
    assert report["fallback"] is None
    assert report["solved_frames"] == 2 and report["matched_edges"] == 1
    assert report["max_stars"] == report["pairs"] == 9*quota
    assert build_bundle_frame_rotation_export(plan).camera.wcs_report == report
    assert plan.accepted_edge_count == 1
    np.testing.assert_allclose(plan.frames[1].rotation_ref_to_src, np.eye(3), atol=1e-6)


def _legacy(frames, **options):
    return bundle.BAAlignmentPlan(0, frames[0].candidate.camera, (), 1, 0, 0, None)


def _native_match(sequence):
    from types import SimpleNamespace
    frame = sequence["frames"][0]
    points = frame.stars.positions[::3]
    indices = np.repeat(np.arange(len(points))[:,None],2,axis=1)
    result = SimpleNamespace(pair_idx=indices, ref_pts=points, src_pts=points,
                             ref_camera=frame.candidate.camera, rotation_ref_to_src=np.eye(3))
    return result, result


def test_corrupt_header_uses_conventional_edge(sequence, monkeypatch):
    fits.setval(sequence["paths"][1], "CRVAL1", value=359.90)
    class Matched:
        pair_idx = np.zeros((6, 2), dtype=int)
        ref_pts = src_pts = sequence["frames"][0].stars.positions[:6]
        ref_camera = sequence["frames"][0].candidate.camera
        rotation_ref_to_src = np.eye(3)
    calls = []
    def conventional(*args, **kwargs):
        calls.append(True)
        return Matched(), Matched()
    monkeypatch.setattr(bundle, 'solve_star_alignment', conventional)

    def verify(frames, **options):
        assert bundle._make_edge(*frames, random_seed=0).error is None
        assert bundle._make_edge(*frames, random_seed=0).error is None
        return _legacy(frames)
    plan = bundle_wcs.build_assisted_plan(verify, **sequence)
    assert calls == [True, True] and plan.wcs_report["fallback"] == "no_verified_pairs"
    assert plan.wcs_report["pair_reuses"] == 1


def test_native_failure_is_not_replaced_or_retried(sequence):
    calls = []
    def solve(frames, **options):
        calls.append(True)
        raise bundle.BundleAdjustmentError("model bounds")
    with pytest.raises(bundle.BundleAdjustmentError, match="model bounds"):
        bundle_wcs.build_assisted_plan(solve, **sequence)
    assert len(calls) == 1


def test_missing_header_and_no_star_data(sequence):
    sequence["paths"][0].unlink()
    sequence["frames"][1] = replace(sequence["frames"][1],
                                   stars=DetectedStars(np.empty((0,2)), np.empty(0)))
    plan = bundle_wcs.build_assisted_plan(_legacy, **sequence)
    assert plan.wcs_report["solved_frames"] == 0
    assert plan.wcs_report["fallback"] == "insufficient_solutions"


def test_do_not_retry_cancelled(sequence):
    with pytest.raises(CancellationError):
        bundle_wcs.build_assisted_plan(_legacy, cancel=lambda: True, **sequence)


@pytest.mark.parametrize("key,value", [("per_region", 1),("per_region", 19), ("timeout",0),
                                       ("timeout",301), ("mode","unexpected"),
                                       ("solve_frames", -2), ("solve_frames", 257),
                                       ("solve_frames", True), ("solve_frames", 1.5)])
def test_bad_options(sequence,key,value):
    sequence[key] = value
    with pytest.raises(ValueError):
        bundle_wcs.build_assisted_plan(_legacy, **sequence)



@pytest.mark.parametrize("count,quota,expected", [(8, 0, 8), (32, 0, 32), (33, 0, 32),
                                                  (171, 0, 32), (41, -1, 41), (26, 1, 1), (12, 6, 6),
                                                  (17, 7, 7), (257, 256, 256)])
def test_offline_group_budget(sequence, monkeypatch, count, quota, expected):
    from hoshicore.component.norma import wcs_solver

    monkeypatch.setattr(wcs_assist, "solution_cache", lambda *a, **k: _MemoryCache())
    frames = [replace(sequence["frames"][0], index=10*i) for i in range(count)]
    ref = count // 3
    sequence.update(mode="offline", solve_frames=quota, frames=frames,
                    paths=list(map(str, range(count))), reference_frame_index=10*ref)
    calls = []

    def existing(path, *args, **kwargs):
        assert kwargs["mode"] == "header"
        calls.append(path)

    monkeypatch.setattr(wcs_solver, "solver_available", lambda: True)
    monkeypatch.setattr(wcs_assist, "load_solution", existing)
    monkeypatch.setattr(wcs_assist, "solve_measured", lambda *args, **kwargs: object())
    selected = []

    def check(group, **opts):
        selected.extend(frame.index // 10 for frame in group if frame.wcs)
        return _legacy(group)

    report = bundle_wcs.build_assisted_plan(check, **sequence).wcs_report
    assert calls == sequence["paths"]
    assert report["solve_frame_limit"] == report["solve_frame_attempts"] == expected
    assert report["solved_frames"] == expected
    if expected >= 2:
        assert len(selected) == expected
        assert {0, ref, count - 1} <= set(selected)
    if count == 171:
        assert max(np.diff(selected)) <= 13
        assert all(i - 1 in selected or i + 1 in selected for i in selected)


@pytest.mark.parametrize("available", [True, False])
def test_existing_solutions_are_free_and_survive_failed_solves(sequence, monkeypatch, available):
    from hoshicore.component.norma import wcs_solver

    frames = [replace(sequence["frames"][0], index=i) for i in range(10)]
    sequence.update(mode="offline", frames=frames, solve_frames=2, normalized=True,
                    paths=list(map(str, range(10))))
    seen = []
    attempts = []

    def existing(path, *args, **kwargs):
        assert kwargs["mode"] == "header" and kwargs["normalized"] is True
        seen.append(path)
        if int(path) not in (2, 4, 6):
            return object()

    def solve(points, shape, timeout, cancel, *, camera):
        attempts.append(camera)
        raise TimeoutError

    monkeypatch.setattr(wcs_solver, "solver_available", lambda: available)
    monkeypatch.setattr(wcs_assist, "load_solution", existing)
    monkeypatch.setattr(wcs_assist, "solve_measured", solve)
    report = bundle_wcs.build_assisted_plan(_legacy, **sequence).wcs_report
    assert seen == sequence["paths"]
    assert report["solve_frame_limit"] == 2
    assert report["solve_frame_attempts"] == len(attempts) == (2 if available else 0)
    assert report["solved_frames"] == 7


def test_cancel_blind_solve(sequence, monkeypatch):
    from hoshicore.component.norma import wcs_solver

    def stop(*args, **kwargs):
        raise CancellationError("stop")

    sequence.update(mode="offline")
    monkeypatch.setattr(wcs_solver, "solver_available", lambda: True)
    monkeypatch.setattr(wcs_assist, "load_solution", lambda *a, **k: None)
    monkeypatch.setattr(wcs_assist, "solve_measured", stop)
    with pytest.raises(CancellationError):
        bundle_wcs.build_assisted_plan(_legacy, **sequence)

class _MemoryCache:
    def __init__(self):
        self.solution = None

    def read(self):
        return self.solution

    def write(self, solution):
        self.solution = solution
        return True


def test_duplicate_checks_dont_change_native_edges(sequence, monkeypatch):
    checks, matches = [], []
    identify = wcs_assist.sky_candidates
    def count(*args, **kwargs):
        checks.append(True)
        return identify(*args, **kwargs)
    def native(*args, **kwargs):
        matches.append(True)
        return _native_match(sequence)
    monkeypatch.setattr(bundle, "solve_star_alignment", native)
    monkeypatch.setattr(wcs_assist, "sky_candidates", count)
    def verify(group, **opts):
        stages = [group, [replace(f, index=f.index + 5) for f in group],
                  bundle._replace_camera(group, replace(group[0].candidate.camera))]
        for stage in stages:
            edge = bundle._make_edge(*stage, random_seed=0)
            assert edge.error is None
            np.testing.assert_array_equal(edge.first_pts, group[0].stars.positions[::3])
        return _legacy(group)
    report = bundle_wcs.build_assisted_plan(verify, **sequence).wcs_report
    assert len(matches) == 3 and len(checks) == 1
    assert report["pair_reuses"] == 2 and report["unposed_edges"] == 1
    assert report["matched_edges"] == 0 and "cache_hits" not in report


def test_bad_catalog_keeps_native_camera(sequence, monkeypatch, tmp_path):
    bad = tmp_path / "bad.fits"
    bad.write_bytes(b"bad")
    monkeypatch.setenv("HNW_WCS_CATALOG",str(bad))
    def solve(frames, **opts):
        return _legacy(frames)
    result = bundle_wcs.build_assisted_plan(solve, **sequence)
    assert result.shared_camera is sequence["frames"][0].candidate.camera
    assert result.wcs_report["role"] == "verification_only"


def test_reusable_solutions_without_solver(sequence, monkeypatch):
    from hoshicore.component.norma import wcs_solver

    store = {p: _MemoryCache() for p in sequence["paths"]}
    sequence.update(mode="offline", solve_frames=-1, normalized=True)
    enabled = True

    def get_cache(path, shape, *, normalized, camera, cancel):
        assert normalized and shape == sequence["shape"]
        assert camera is sequence["frames"][0].candidate.camera
        return store[path]

    monkeypatch.setattr(wcs_solver, "solver_available", lambda: enabled)
    monkeypatch.setattr(wcs_assist, "load_solution", lambda *a, **k: None)
    monkeypatch.setattr(wcs_assist, "solution_cache", get_cache)
    monkeypatch.setattr(wcs_assist, "solve_measured", lambda *a, **k: object())
    first = bundle_wcs.build_assisted_plan(_legacy, **sequence).wcs_report
    assert (first["cache_writes"], first["cache_hits"], first["solve_frame_attempts"]) == (2, 0, 2)
    enabled = False
    second = bundle_wcs.build_assisted_plan(_legacy, **sequence).wcs_report
    assert (second["cache_writes"], second["cache_hits"], second["solve_frame_attempts"]) == (0, 2, 0)
    assert second["solved_frames"] == 2


def test_cache_error_keeps_success_and_cancel_propagates(sequence, monkeypatch):
    from hoshicore.component.norma import wcs_solver

    class BrokenCache:
        def read(self):
            raise OSError("unavailable")

        def write(self, solution):
            raise OSError("unavailable")

    sequence.update(mode="offline")
    monkeypatch.setattr(wcs_solver, "solver_available", lambda: True)
    monkeypatch.setattr(wcs_assist, "load_solution", lambda *a, **k: None)
    monkeypatch.setattr(wcs_assist, "solution_cache", lambda *a, **k: BrokenCache())
    monkeypatch.setattr(wcs_assist, "solve_measured", lambda *a, **k: object())
    report = bundle_wcs.build_assisted_plan(_legacy, **sequence).wcs_report
    assert report["solved_frames"] == 2 and report["cache_writes"] == report["cache_hits"] == 0

    def stop(self):
        raise CancellationError("stop")

    monkeypatch.setattr(BrokenCache, "read", stop)
    with pytest.raises(CancellationError):
        bundle_wcs.build_assisted_plan(_legacy, **sequence)
