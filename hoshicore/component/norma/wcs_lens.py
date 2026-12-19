"""An optional shared lens for star identification only. Never resample an image."""
import os
from pathlib import Path

import numpy as np
from scipy.optimize import least_squares
from scipy.spatial import cKDTree
from scipy.spatial.transform import Rotation

from .wcs_assist import _check_cancel
from .types import CameraModel, FisheyeCameraModel, Intrinsics, Distortion, FisheyeDistortion


def catalog():
    """RA, DEC in ICRS degrees from an explicit host-side FITS table."""
    from astropy.io import fits
    name = os.environ.get("HNW_WCS_CATALOG")
    if not name or not Path(name).is_absolute():
        return None
    path = Path(name)
    if not path.is_file() or path.stat().st_size > 64 * 1024**2:
        return None
    table = fits.getdata(path, 1, memmap=False)
    if not (20 <= len(table) <= 1000000):
        return None
    ra, dec = np.deg2rad(table["RA"]), np.deg2rad(table["DEC"])
    if ra.ndim != 1 or dec.ndim != 1 or not np.all(np.abs(dec) <= np.pi / 2):
        return None
    return cKDTree(np.column_stack((np.cos(ra)*np.cos(dec), np.sin(ra)*np.cos(dec), np.sin(dec))))


def _basis(x, y):
    u, _, v = np.linalg.svd(x.T @ y)
    return u @ v


def _camera(shape, params, fisheye):
    h, w = shape
    f, dx, dy, k1, k2 = params
    intr = Intrinsics(f, w, h, w, h, w/2 + dx, h/2 + dy)
    if fisheye:
        return FisheyeCameraModel(intr, FisheyeDistortion(k1, k2))
    return CameraModel(intr, Distortion(k1, k2))


def _identify(solution, xy, tree):
    xyz = solution.pixel_to_world(*xy.T).icrs.cartesian.xyz.value.T
    d, idx = tree.query(xyz, k=2)
    nearest = idx[:, 0]
    back = cKDTree(xyz).query(tree.data[nearest])[1]
    good = ((d[:, 0] < np.deg2rad(.18)) & (2*d[:, 0] < d[:, 1]) &
            (back == np.arange(len(xy))))
    return xy[good], tree.data[nearest[good]], d[good, 0]


def fit(solution, xy, tree, camera, fixed=None, cancel=None):
    """Fit the lens on one frame. Transfer only that lens and refit pointing."""
    _check_cancel(cancel)
    shape = solution.array_shape
    h, w = shape
    fisheye = isinstance(camera, FisheyeCameraModel)
    pixels, stars, before = _identify(solution, xy, tree)
    if len(pixels) < (24 if fixed is None else 12):
        return None
    cols, rows = (pixels * [3/w,3/h]).astype(int).T
    region = 3*rows + cols
    if len(np.unique(region)) < (7 if fixed is None else 4):
        return None
    # Reserve stars in each populated region before any fitting.
    test = np.zeros(len(stars),dtype=bool)
    for cell in np.unique(region):
        group = np.flatnonzero(region == cell)
        test[group[1::4]] = True
    # A full-field model needs outer observations around the optical axis.
    if fixed is None and (len(np.unique(region[~test])) < 7 or
                          len(np.unique(region[test])) < 5):
        return None
    if test.sum() < 4:
        return None
    fit_xy, fit_stars = pixels[~test], stars[~test]
    focal = float(camera.K[0,0])
    guess = np.array([focal, 0., 0., 0., 0.]) if fixed is None else fixed
    initial = _camera(shape, guess, fisheye)
    basis = _basis(initial.unproject(fit_xy), fit_stars)
    def model(v):
        params = v[3:] if fixed is None else fixed
        return _camera(shape, params, fisheye), Rotation.from_rotvec(v[:3]).as_matrix() @ basis
    def error(v):
        _check_cancel(cancel)
        cam, pose = model(v)
        return (cam.project(fit_stars @ pose.T) - fit_xy).ravel()
    bound = [.25,.25,.25]
    low, high = [-x for x in bound], bound.copy()
    start = np.zeros(3)
    if fixed is None:
        start = np.r_[start,guess]
        low += [.7*focal,-.05*w,-.05*h,-.45,-.35]
        high += [1.3*focal,.05*w,.05*h,.45,.35]
    result = least_squares(error,start,bounds=(low,high),loss="soft_l1",f_scale=1.5,
                           max_nfev=80,x_scale="jac")
    cam, pose = model(result.x)
    if not result.success or result.active_mask.any():
        return None
    predicted = cam.project(stars @ pose.T)
    dist = np.linalg.norm(predicted-pixels,axis=1)
    params = result.x[3:] if fixed is None else fixed
    if not np.isfinite(dist).all() or not np.isfinite(params).all():
        return None
    # Compare identical ICRS chord distances on held-out stars. Scale both
    # numbers by the same nominal focal length for an angular pixel equivalent.
    after = np.linalg.norm(cam.unproject(pixels[test]) @ pose - stars[test], axis=1)
    old = np.percentile(before[test], [50, 90])
    new = np.percentile(after, [50, 90])
    if not (np.all(new < old) and new[0] <= .9 * old[0] and
            np.median(dist[test]) <= 1.5 and np.percentile(dist[test], 90) <= 4.):
        return None
    # Reject folds or extrapolation failure between the central and outer cells.
    x, y = np.meshgrid(np.linspace(0, w-1, 13), np.linspace(0, h-1, 11))
    grid = np.column_stack((x.ravel(), y.ravel()))
    rays = cam.unproject(grid)
    if not np.allclose(cam.project(rays), grid, rtol=0., atol=.1):
        return None
    radius = np.arccos(np.clip(rays[:, 2], -1, 1)).max()
    r2 = np.linspace(0., (radius if fisheye else np.tan(radius))**2, 128)
    if np.min(1 + 3*params[3]*r2 + 5*params[4]*r2**2) <= .1:
        return None
    return cam, pose, params, dict(
        catalog_pairs=len(stars), held_out=int(test.sum()),
        regions=len(np.unique(region)), before_median_px_equiv=float(old[0]*focal),
        after_median_px_equiv=float(new[0]*focal),
        held_out_p90_px=float(np.percentile(dist[test], 90)))
