"""Only solved coordinates are persisted. Validation still uses this run's measured stars."""
from collections import Counter

import numpy as np
import pytest
from astropy.coordinates import ICRS

from hoshicore.component.norma import wcs_assist as wc
from hoshicore.component.norma.types import FisheyeCameraModel, Intrinsics
from hoshicore.component.queue import CancellationError
from .test_wcs_assist import camera, stars, SHAPE


@pytest.fixture
def photo(tmp_path, monkeypatch):
    monkeypatch.delenv("HNW_WCS_SOLUTION_DIR", raising=False)
    monkeypatch.setenv("HNW_WCS_CACHE_DIR", str(tmp_path))
    p = tmp_path / "secret-photo.ARW"
    p.write_bytes(b"synthetic-image")
    return p


def test_cache_sip_reused_without_solver_and_content_bound(photo, monkeypatch):
    calls = []
    def solve(*args, **kwargs):
        calls.append(True)
        return camera()
    monkeypatch.setattr(wc, "solve_measured", solve)
    stats = Counter()
    def load(mode="offline"):
        return wc.load_solution(photo, SHAPE, stars(), mode=mode, cache_stats=stats)
    first = load()
    assert first is not None and stats["cache_writes"] == 1
    assert load("off") is load("header") is None
    cached = load()
    assert len(calls) == stats["cache_hits"] == 1 and cached.has_distortion
    xy = stars()
    np.testing.assert_allclose(np.column_stack(wc.project_pixels(first,cached,*xy.T)),xy,atol=.0001)
    assert wc.match_points(first, cached, xy, xy + 10) is None
    assert wc.solution_cache(photo, SHAPE, normalized=True).read() is None
    assert wc.solution_cache(photo, SHAPE[::-1]).read() is None
    path = wc.solution_cache(photo, SHAPE).path
    assert path.stat().st_size < 4096 and b"secret-photo" not in path.read_bytes()
    photo.write_bytes(b"synthetic-other")
    assert wc.solution_cache(photo, SHAPE).read() is None
    assert load() is not None and len(calls) == 2


def test_fisheye_grid_bound_to_calibration_and_content(photo):
    cam = FisheyeCameraModel(Intrinsics(12.,36.,24.,640,480))
    solution = wc._FisheyeSolution(cam, SHAPE, ICRS(), np.diag([-1.,1.,1.]))
    cache = wc.solution_cache(photo, SHAPE, camera=cam)
    assert cache.write(solution) and cache.path.stat().st_size < 512
    assert wc.solution_cache(photo, SHAPE, camera=cam.with_focal_length(13.)).read() is None
    assert wc.solution_cache(photo, SHAPE).read() is None
    xy = stars()
    dst = cache.read()
    np.testing.assert_allclose(np.column_stack(wc.project_pixels(solution,dst,*xy.T)),xy,atol=1.e-5)


def test_missing_corrupt_or_untrusted_cache_does_not_block_or_overwrite(photo, monkeypatch):
    cache = wc.solution_cache(photo, SHAPE)
    assert not cache.write(None)
    assert not cache.path.exists()
    for data in [b"bad", b"a"*32769]:
        cache.path.write_bytes(data)
        assert cache.read() is None
    assert cache.write(camera()) and cache.read() is not None
    cache.path.unlink()
    cache.path.symlink_to(photo)
    assert cache.read() is None and not cache.write(camera())
    assert photo.read_bytes() == b"synthetic-image"
    with pytest.raises(CancellationError):
        wc.solution_cache(photo, SHAPE, cancel=lambda: True)
    for root in ("", "relative", str(photo), str(photo.parent/"absent")):
        monkeypatch.setenv("HNW_WCS_CACHE_DIR",root)
        assert not wc.solution_cache(photo, SHAPE).write(camera())


def test_sparse_nearest_matches_dense_oracle_with_invalid_and_tied_points(monkeypatch):
    xy = stars(162)
    predicted = xy + .12
    predicted[:3] = [[np.nan,1],[-1,2],(xy[2]+xy[3])/2]
    xy[3] = xy[2]
    monkeypatch.setattr(wc,"project_pixels",lambda *args: predicted.T)
    idx, err, n = wc._nearest(None,camera(),xy,xy)
    assert n == 160
    d = np.linalg.norm(predicted[:,None]-xy[None,:],axis=2)
    d[:2] = np.inf
    a,b = np.sort(d,axis=1)[:,:2].T
    expected = np.where(a+.5 < b,a,np.inf)
    np.testing.assert_allclose(err,expected)
    good = np.isfinite(expected)
    np.testing.assert_array_equal(idx[good],d.argmin(axis=1)[good])

