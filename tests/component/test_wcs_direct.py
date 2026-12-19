"""Verify native-only image geometry and bounded WCS comparisons."""
import asyncio
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock
import cv2
import numpy as np
import pytest
from loguru import logger
from astropy.io import fits
from astropy.wcs import WCS, Sip

from hoshicore.component.norma import wcs_direct
from hoshicore.component.norma.wcs_sidecar import load_sidecar
from hoshicore.component.queue import CancellationError


def grid(shift=0., bad=False):
    w = WCS(naxis=2)
    w.wcs.crval = [0.2 if bad else 359.999, 5]
    w.wcs.ctype = ["RA---TAN-SIP", "DEC--TAN-SIP"]
    w.wcs.crpix = [180+shift, 180]
    w.wcs.cdelt = [-.0009, .0009]
    a, b = np.zeros((4, 4)), np.zeros((4, 4))
    a[2, 0] = 4e-5
    b[0, 2] = -3e-5
    w.sip = Sip(a, b, None, None, w.wcs.crpix)
    w.array_shape = (360, 360)
    return w


def stars(shift=0):
    data = np.zeros((360, 360), np.float32)
    for x in range(10, 360, 20):
        for y in range(10, 360, 20):
            data[y, x+shift] = 5000
    return cv2.GaussianBlur(data, (9, 9), 1.15)


@pytest.mark.parametrize('budget', [2, 9, 18])
def test_nine_regions_not_a_global_quota(budget):
    src = stars()
    xy = wcs_direct.measure_stars(src, None, budget)
    assert xy.shape == (budget*9, 2)
    np.testing.assert_array_equal(np.histogram2d(*xy.T, bins=[np.arange(4)*120]*2)[0],
                                  np.full((3, 3), budget))
    mask = np.zeros_like(src, bool)
    mask[:120, :120] = True
    assert len(wcs_direct.measure_stars(src, mask, budget)) == budget


def test_direct_sip_validates_measured_stars_and_preserves_input(tmp_path):
    ref, other = tmp_path/"a.fits", tmp_path/"b.fits"
    a, b = stars(), stars(3)
    fits.writeto(ref, a, grid().to_header(relax=True))
    fits.writeto(other, b, grid(3).to_header(relax=True))
    original = other.read_bytes()
    session = wcs_direct.DirectWCS(dict(wcs_mode="header"), None)
    session.prepare(ref, a, None)
    native = a.copy()
    native.flags.writeable = False
    b.flags.writeable = False
    assert session.verify(other, b, None, None, native) is None
    report = session.report(1)
    assert report["distortion_frames"] == report["verified_frames"] == report["aligned"] == 1
    assert report["geometry_source"] == "native" and report["role"] == "verification_only"
    assert 6 <= report["matched_pairs"] <= 81
    assert report["native_overlap_stars"] == report["matched_pairs"]
    assert other.read_bytes() == original
    np.testing.assert_array_equal(native, a)
    fits.writeto(other, b, grid(3, bad=True).to_header(relax=True), overwrite=True)
    assert session.verify(other, b, None, None, native) is None
    assert session.report()["reasons"] == {"unverified": 1}


def test_native_overlap_measures_only_target_mask():
    image = stars()
    xy = np.array([[10., 10.], [30., 10.], [50., 10.]])
    mask = np.ones_like(image, dtype=bool)
    mask[:, :25] = False
    assert wcs_direct._native_overlap(image, mask, xy) == 2
    assert wcs_direct._native_overlap(stars(4), mask, xy) == 0


def test_sky_candidates_never_count_as_verified(monkeypatch, tmp_path):
    path = tmp_path / "candidates.fits"
    a = stars()
    fits.writeto(path, a, grid().to_header(relax=True))
    session = wcs_direct.DirectWCS(dict(wcs_mode="header"), None)
    session.prepare(path, a, None)
    monkeypatch.setattr(wcs_direct, "match_points", lambda *args, **kwargs: None)
    monkeypatch.setattr(wcs_direct, "sky_candidates", lambda *args, **kwargs: (np.arange(8),)*2)
    assert session.verify(path, a, None, None, a) is None
    report = session.report(1)
    assert report["candidate_frames"] == 1 and report["candidate_pairs"] == 8
    assert report["verified_frames"] == report["matched_pairs"] == 0
    assert report["native_overlap_stars"] == 0 and report["worst_p95_px"] is None
    assert report["native_aligned"] == 1 and report["fallback"] == 1


def test_failed_coordinate_check_never_supplies_pixels(monkeypatch, tmp_path):
    path = tmp_path/"file.fits"
    a = stars()
    fits.writeto(path, a, grid().to_header(relax=True))
    session = wcs_direct.DirectWCS(dict(wcs_mode="header"), None)
    session.prepare(path, a, None)

    def fail(*args):
        raise ValueError("non-convergent")

    monkeypatch.setattr(wcs_direct, "project_pixels", fail)
    assert session.verify(path, a, None, None, a) is None
    assert session.report()["reasons"] == {"projection_failed": 1}
    session.cancel = lambda: True
    with pytest.raises(CancellationError):
        session.verify(path, a, None, None, a)


@pytest.mark.parametrize("method", ["homography", "distortion"])
def test_wcs_never_replaces_native_output_or_rescues_failure(monkeypatch, tmp_path, method):
    from hoshicore.ops import alignment_ops as module
    from hoshicore.component.norma.detection import DetectedStars

    reference = stars()
    source = stars(3)
    ref = tmp_path / "ref.fits"
    path = tmp_path / "source.fits"
    fits.writeto(ref, reference, grid().to_header(relax=True))
    fits.writeto(path, source, grid(3).to_header(relax=True))
    op = module.StarAlignmentOp("native-only")
    op.length = 2
    op.tracker = Mock()
    op.inputs["exifs"] = SimpleNamespace(active=False)
    detected = DetectedStars(np.array([[30., 10.]]), np.ones(1))
    seen, outputs, reports = [], [], []
    expected = np.full_like(reference, 77.)

    async def ready(item):
        return item

    async def run_cpu(fn, *args, **kwargs):
        return fn(*args, **kwargs)

    async def broadcast(data):
        outputs.append(data["result"])

    def align(frame, ref_geo, *args, **kwargs):
        assert frame is source and ref_geo.stars is detected
        seen.append(True)
        if len(seen) == 2:
            raise module.AlignmentError("intentionally unaligned")
        return expected

    def detect(image, **kwargs):
        assert image is reference
        return SimpleNamespace(median_stars=detected, pywt_stars=detected)

    def record(msg):
        if "wcs_report" in msg.record["extra"]:
            reports.append(msg.record["extra"]["wcs_report"])

    monkeypatch.setattr(op, "_async_convert_inputs", lambda: {"data": ready(source), "fnames": ready(path)})
    monkeypatch.setattr(op, "_run_cpu", run_cpu)
    monkeypatch.setattr(op, "_broadcast_outputs", broadcast)
    monkeypatch.setattr(module.StarDetectionCache, "from_image", staticmethod(detect))
    fn = "align_frame_homography" if method == "homography" else "align_frame_camera_model"
    monkeypatch.setattr(module, fn, align)
    sink = logger.add(record)
    try:
        asyncio.run(op._async_filter(dict(reference=reference, reference_path=ref,
                                          method=method, wcs_mode="header")))
    finally:
        logger.remove(sink)
    assert len(seen) == 2 and len(outputs) == 1 and outputs[0] is expected
    assert len(reports) == 1
    report = reports[0]
    assert report["native_aligned"] == report["native_skipped"] == 1
    assert report["verified_frames"] == 1 and report["native_overlap_stars"] == 0


def test_explicit_header_store_requires_source_grid_and_dimensions(tmp_path, monkeypatch):
    photo = tmp_path/"input.png"
    cv2.imwrite(str(photo), stars().astype("uint16"))
    name = sha256(photo.read_bytes()).hexdigest()+".wcs"
    header = grid().to_header(relax=True)
    header["IMAGEW"], header["IMAGEH"] = 360, 360
    header.tofile(tmp_path/name)
    monkeypatch.setenv("HNW_WCS_SOLUTION_DIR", str(tmp_path))
    assert load_sidecar(photo, (360,360)) is None
    header["HNWGRID"] = "decoded-xy-v1"
    header.tofile(tmp_path/name, overwrite=True)
    assert load_sidecar(photo, (350,360)) is None
    assert load_sidecar(photo, (360,360)).has_distortion
    photo.write_bytes(b"edited")
    assert load_sidecar(photo, (360,360)) is None


def test_landscape_solution_requires_distinct_store_key_and_grid(tmp_path, monkeypatch):
    photo = tmp_path / "image.ARW"
    photo.write_bytes(b"synthetic WCS key")
    name = sha256(photo.read_bytes()).hexdigest()
    header = grid().to_header(relax=True)
    header["IMAGEW"], header["IMAGEH"] = 360, 360
    header["HNWGRID"] = "decoded-xy-v1"
    monkeypatch.setenv("HNW_WCS_SOLUTION_DIR", str(tmp_path))
    header.tofile(tmp_path / (name + ".wcs"))
    dest = tmp_path / (name + ".landscape.wcs")
    assert load_sidecar(photo, (360,360), normalized=True) is None
    header.tofile(dest)
    assert load_sidecar(photo, (360,360), normalized=True) is None
    header["HNWGRID"] = "landscape-xy-v1"
    header.tofile(dest, overwrite=True)
    assert load_sidecar(photo, (360,360), normalized=True).has_distortion
    assert load_sidecar(photo, (360,361), normalized=True) is None


def test_blind_fisheye_uses_virtual_rays_and_returns_original_pixel_grid(monkeypatch):
    from hoshicore.component.norma import wcs_assist, wcs_solver
    from hoshicore.component.norma.types import FisheyeCameraModel, Intrinsics
    from scipy.spatial.transform import Rotation

    camera = FisheyeCameraModel(Intrinsics(12., 36., 24., 1200, 800))
    xy = np.random.default_rng(451).uniform([145., 100.], [1055., 700.], (81, 2))
    rays = camera.unproject(xy)
    scale = 799 / (2 * np.sqrt(3.))
    seen = []

    def solver(virtual, shape, timeout_s, cancel, *, focal_px):
        assert focal_px == scale
        seen.append(virtual.copy())
        assert len(virtual) <= 81 and (virtual >= 0).all() and (virtual < [1200, 800]).all()
        w = WCS(naxis=2)
        w.wcs.crval = [0. if len(seen)==1 else 20., 0.]
        w.wcs.crpix = [600.5, 400.5]
        w.wcs.ctype = ["RA---TAN", "DEC--TAN"]
        w.wcs.cd = np.diag([-1., 1.]) * np.rad2deg(1/scale)
        w.array_shape = shape
        return w

    monkeypatch.setattr(wcs_solver, "solve_local", solver)
    def solve(stars):
        return wcs_assist.solve_measured(stars, (800, 1200), 30, None, camera=camera)
    assert solve(xy[:10]) is None and not seen
    s1 = solve(xy)
    rotated = camera.project(Rotation.from_euler("y",20,degrees=True).apply(rays))
    valid = ((rotated >= 0) & (rotated < [1200,800])).all(axis=1)
    s2 = solve(rotated[valid])
    assert len(seen) == 2 and len(seen[0]) < len(xy)
    pred = np.column_stack(wcs_assist.project_pixels(s1, s2, *xy[valid].T))
    np.testing.assert_allclose(pred, rotated[valid], atol=1e-4)
    pairs = wcs_assist.match_points(s1, s2, xy, rotated[valid])
    assert pairs is not None and len(pairs[0]) >= 20

