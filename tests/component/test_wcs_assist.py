"""Direct tests of optional sky coordinates. Synthetic inputs require no solver installation."""
from pathlib import Path
import os
import sys
import time

import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs import WCS, Sip

from hoshicore.component.norma import wcs_assist as wc
from hoshicore.component.norma import wcs_solver
from hoshicore.component.queue import CancellationError

SHAPE = (480, 640)


def camera(center=359.985, roll=0., scale=4.):
    radians = np.deg2rad(roll)
    a, b = np.cos(radians), np.sin(radians)
    w = WCS(naxis=2)
    w.wcs.crpix = [320.5, 240.5]
    w.wcs.crval = [center, 31]
    w.wcs.ctype = ["RA---TAN-SIP", "DEC--TAN-SIP"]
    w.wcs.cd = (scale / 3600) * np.array([[-a, b], [b, a]])
    u, v = np.zeros((4, 4)), np.zeros((4, 4))
    u[2, 0], v[0, 2] = 4e-5, -2e-5
    w.sip = Sip(u, v, None, None, w.wcs.crpix)
    w.array_shape = SHAPE
    return w


def stars(count=48):
    return np.random.default_rng(42).uniform([50, 50], [590, 430], (count, 2))


def test_disabled_and_header_only_do_not_start_solver(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("off must not read or solve, header must not solve")
    monkeypatch.setattr(wcs_solver, "solve_local", forbidden)
    assert wc.load_solution(tmp_path/"absent.fits", SHAPE, stars(), mode="header") is None
    monkeypatch.setattr(wc, "_embedded", forbidden)
    assert wc.load_solution(tmp_path/"image.fits", SHAPE, stars()) is None


@pytest.mark.parametrize("ext", [".fits", ".FTS"])
def test_match_fits_hdu_and_prefer_header(tmp_path, monkeypatch, ext):
    path = tmp_path / ("image" + ext)
    hdus = fits.HDUList([fits.PrimaryHDU(), fits.ImageHDU(np.zeros(SHAPE), camera().to_header(relax=True))])
    hdus.writeto(path)
    original = path.read_bytes()
    monkeypatch.setattr(wcs_solver, "solve_local", lambda *_: pytest.fail("valid header already exists"))
    sol = wc.load_solution(path, SHAPE, None, mode="header")
    assert sol.has_celestial and sol.sip is not None
    assert wc.load_solution(path, SHAPE, stars(), mode="offline") is not None
    assert wc.load_solution(path, SHAPE[::-1], stars(), mode="header") is None
    assert path.read_bytes() == original


def test_wrong_grid_and_corrupt_header(tmp_path):
    path = tmp_path/"image.fits"
    fits.HDUList([fits.PrimaryHDU(np.zeros(SHAPE)),
                  fits.ImageHDU(np.zeros(SHAPE), camera().to_header(relax=True))]).writeto(path)
    assert wc.load_solution(path, SHAPE, stars(), mode="header") is None
    path.write_bytes(b"corrupt")
    assert wc.load_solution(path, SHAPE, stars(), mode="header") is None


@pytest.mark.parametrize("key,value", [
    ("CTYPE1", "LINEAR"), ("CUNIT1", "metre"), ("CRVAL2", 140.),
    ("A_ORDER", 100), ("WCSAXES", 3), ("IMAGEH", 640), ("NAXIS", 3),
])
def test_bad_header(key, value):
    header = camera().to_header(relax=True)
    header[key] = value
    assert wc.read_wcs_header(header, SHAPE) is None


def test_verify_sip_and_ra_wrap_with_independent_positions():
    a, b = camera(), camera(.012, 2.1, 4.04)
    p = stars()
    q = np.column_stack(b.world_to_pixel(a.pixel_to_world(*p.T)))
    assert np.allclose(np.column_stack(wc.project_pixels(a, b, *p.T)), q, atol=1e-4)
    q += .08
    q[2:4] += 13
    ref, src = wc.match_points(a, b, p, q[::-1])
    assert len(ref) >= 44 and not {2, 3}.intersection(ref)
    assert np.all(ref == len(q) - 1 - src)
    b.wcs.crval[0] += .01
    assert wc.match_points(a, b, p, q) is None


def test_scattered_brightest_with_cap():
    xy = np.vstack([np.ones((500, 2)), stars(128), [np.nan, 3], [-1, 80], [640, 480]])
    keep = wc.select_indices(xy, SHAPE, 18)
    assert len(keep) == 18
    assert np.array_equal(keep[:2], [0, 1]) and keep[-1] < 628
    only_corner = xy[:500]
    assert np.array_equal(wc.select_indices(only_corner, SHAPE), np.arange(9))
    assert np.array_equal(wc.select_indices(only_corner, SHAPE, 162), np.arange(18))


@pytest.mark.parametrize("cap", [17, 163, 10.1, True])
def test_bad_cap(cap):
    with pytest.raises(ValueError):
        wc.select_indices(stars(), SHAPE, cap)


@pytest.mark.parametrize("cap", [18, 64, 81, 162])
def test_indices_are_bounded(cap):
    xy = np.array([[x*640/3+30+i*8, y*160+20+i%4*20] for x in range(3)
                   for y in range(3) for i in range(21)])
    a = camera()
    x, y = wc.match_points(a, a, xy, xy, max_stars=cap)
    assert len(x) == 9 * (cap // 9)
    assert np.all(np.bincount(x // 21) == cap // 9)
    assert np.array_equal(x, y)


def test_too_few_ambiguous_clustered_collinear_or_shifted():
    a = camera()
    xy = stars()
    assert wc.match_points(a, None, xy, xy) is None
    assert wc.match_points(a, a, xy[:5], xy[:5]) is None
    assert wc.match_points(a, a, xy[:12], np.repeat(xy[:12], 2, axis=0)) is None
    assert wc.match_points(a, a, xy / 100, xy / 100) is None
    line = np.column_stack([np.arange(100), np.arange(100)])
    assert wc.match_points(a, a, line, line) is None
    assert wc.match_points(a, a, xy, xy + 1.1) is None


def test_offline_needs_trusted_local_config(tmp_path, monkeypatch):
    monkeypatch.setenv("HNW_WCS_SOLVE_FIELD", sys.executable)
    monkeypatch.setenv("HNW_WCS_CONFIG", "untrusted.cfg")
    monkeypatch.setattr(wcs_solver.subprocess, "Popen", lambda *a, **k: pytest.fail("unexpected solve"))
    assert wc.load_solution(tmp_path/"image.ARW", SHAPE, stars(), mode="offline") is None
    assert wc.load_solution(tmp_path/"image.ARW", SHAPE, stars(10), mode="offline") is None
    with pytest.raises(CancellationError):
        wc.load_solution(None, SHAPE, stars(), mode="offline", cancel=lambda: True)


@pytest.mark.skipif(os.name != "posix", reason="fake executable uses a shebang")
@pytest.mark.parametrize("scenario", ["timeout", "cancel", "success", "wrong_size", "error"])
def test_isolated_xyls(tmp_path, monkeypatch, scenario):
    exe, config = tmp_path/"solver", tmp_path/"trusted.cfg"
    result = tmp_path/"out.wcs"
    header = camera().to_header(relax=True)
    header["IMAGEW"], header["IMAGEH"] = (999 if scenario == "wrong_size" else 640), 480
    fits.PrimaryHDU(header=header).writeto(result)
    config.write_text("test")
    xy = stars(120)
    output = tmp_path/"copy.xyls"
    exe.write_text(f"""#!{sys.executable}
import sys, time, shutil
from pathlib import Path
assert sys.argv[-1]=='stars.xyls'
assert not any('photo' in x for x in sys.argv)
shutil.copyfile(sys.argv[-1], {str(output)!r})
Path({str(tmp_path/'cwd')!r}).write_text(str(Path.cwd()))
if {scenario!r} in ('timeout','cancel'):
    time.sleep(20)
if {scenario!r}=='error':
    sys.exit(1)
shutil.copyfile({str(result)!r},'solution.wcs')
Path('done').touch()
""")
    exe.chmod(0o700)
    monkeypatch.setenv("HNW_WCS_SOLVE_FIELD", str(exe))
    monkeypatch.setenv("HNW_WCS_CONFIG", str(config))
    def run():
        return wc.load_solution(tmp_path/"photo.NEF", SHAPE, xy, mode="offline", max_stars=32,
                                timeout_s=1 if scenario == "timeout" else 5,
                                cancel=lambda: scenario == "cancel" and (tmp_path/"cwd").exists())
    started = time.monotonic()
    if scenario == "cancel":
        with pytest.raises(CancellationError):
            run()
    else:
        solution = run()
        assert (solution is not None) == (scenario == "success")
    assert time.monotonic() - started < 6
    assert not Path((tmp_path/"cwd").read_text()).exists()
    table = fits.getdata(output)
    assert list(table.names) == ["X", "Y"]
    assert np.allclose(np.column_stack((table["X"], table["Y"])), xy[wc.select_indices(xy, SHAPE, 32)] + 1.)

