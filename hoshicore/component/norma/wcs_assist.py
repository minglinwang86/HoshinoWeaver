"""Optional celestial hints. Only independently verified pairs may influence alignment."""
from pathlib import Path

import numpy as np
from loguru import logger

from ..queue import CancellationError
from .wcs_cache import solution_cache


def _check_cancel(cancel):
    if cancel is not None and cancel():
        raise CancellationError("WCS solve cancelled")


def select_indices(points, shape, max_stars=81):
    """Pick a bounded, spatially diverse subset. Input is strongest first, in pixels."""
    if type(max_stars) is not int or not 18 <= max_stars <= 162:
        raise ValueError("max_stars must be an integer in [18, 162]")
    height, width = shape
    xy = np.asarray(points, dtype=float)
    if xy.size == 0:
        return np.empty(0, dtype=np.intp)
    size = np.array([width, height])
    valid = np.flatnonzero(np.isfinite(xy).all(1) & (xy >= 0).all(1) & (xy < size).all(1))
    # Independent quotas. No region can claim vacant slots in another region.
    cells = np.minimum((3 * xy[valid] / size).astype(int), 2)
    cell_id = 3 * cells[:, 1] + cells[:, 0]
    quota = max_stars // 9
    selected = np.concatenate([np.flatnonzero(cell_id == k)[:quota] for k in range(9)])
    return valid[np.sort(selected)]


def read_wcs_header(header, shape, hdul=None):
    """Read a two-dimensional celestial FITS solution for one exact decoded grid."""
    from astropy.coordinates import FK4, FK5, Galactic, ICRS
    from astropy.wcs import WCS
    from astropy.wcs.utils import wcs_to_celestial_frame

    try:
        h, w = shape
        if min(shape) <= 0 or header.get("NAXIS", 0) not in (0, 2):
            return None
        for key, expected in (("NAXIS1", w), ("NAXIS2", h), ("IMAGEW", w), ("IMAGEH", h)):
            if key in header and header[key] != expected:
                return None
        if not all(key in header for key in ("CTYPE1", "CTYPE2", "CRVAL1", "CRVAL2",
                                             "CRPIX1", "CRPIX2")):
            return None
        if not (all(f"CDELT{i}" in header for i in (1, 2)) or
                all(any(f"CD{i}_{j}" in header for j in (1, 2)) for i in (1, 2))):
            return None
        # Reject malformed SIP orders before allocating coefficient arrays.
        if any(not 2 <= header[k] <= 9 for k in ("A_ORDER", "B_ORDER", "AP_ORDER", "BP_ORDER")
               if k in header):
            return None
        if header.get("WCSAXES", 2) != 2:
            return None
        if header.get("NAXIS") == 0:
            # A header-only .wcs has no data axes. Give Astropy the verified
            # grid on a private copy without editing the original source.
            header = header.copy()
            header["NAXIS"], header["NAXIS1"], header["NAXIS2"] = 2, w, h
        solution = WCS(header, fobj=hdul, fix=False)
        if not solution.is_celestial or solution.pixel_n_dim != 2:
            return None
        if not isinstance(wcs_to_celestial_frame(solution), (ICRS, FK4, FK5, Galactic)):
            return None
        if np.linalg.cond(solution.pixel_scale_matrix) > 20:
            return None
        solution.array_shape = tuple(shape)
        # Numerical invertibility is only a sanity check; match_points checks the sky.
        samples = np.array([[.25, .25], [.75, .25], [.5, .5], [.25, .75], [.75, .75]]) * (w-1, h-1)
        world = solution.all_pix2world(samples, 0)
        back = solution.all_world2pix(world, 0)
        if not np.isfinite(world).all() or not np.allclose(samples, back, atol=.05, rtol=0):
            return None
        return solution
    except Exception as exc:
        logger.debug("WCS header rejected ({})", type(exc).__name__)
        return None


def _embedded(path, shape):
    from astropy.io import fits

    if path is None or Path(path).suffix.lower() not in (".fits", ".fts"):
        return None
    # Match fits.getdata() in image_io: primary, or first extension if empty.
    with fits.open(Path(path), mode="readonly", memmap=True) as hdus:
        hdu = hdus[0] if hdus[0].header.get("NAXIS", 0) else hdus[1]
        if not hdu.is_image or tuple(hdu.shape) != tuple(shape):
            return None
        return read_wcs_header(hdu.header, shape, hdus)


class _RaySolution:
    """Map calibrated camera rays to the solved celestial frame, including image parity."""

    def __init__(self, camera, shape, frame, basis):
        self.camera = camera
        self.array_shape = tuple(shape)
        self.frame = frame
        self.basis = basis
        self.has_distortion = True

    def pixel_to_world(self, x, y):
        from astropy.coordinates import SkyCoord
        x, y = np.broadcast_arrays(x, y)
        rays = self.camera.unproject(np.column_stack((x.ravel(), y.ravel())))
        xyz = (rays @ self.basis).T.reshape((3,) + x.shape)
        return SkyCoord(*xyz, representation_type="cartesian", frame=self.frame)

    def pixels(self, sky):
        xyz = sky.transform_to(self.frame).cartesian.xyz.value
        xy = self.camera.project(xyz.reshape(3, -1).T @ self.basis.T)
        return tuple(xy.T.reshape((2,) + xyz.shape[1:]))


_FisheyeSolution = _RaySolution


def solve_measured(points, shape, timeout_s, cancel, *, camera=None):
    """Solve only measured coordinates. Never resample a photo for blind solving."""
    from .wcs_solver import solve_local

    _check_cancel(cancel)
    if getattr(camera, "remap_projection", None) != "fisheye":
        return solve_local(points, shape, timeout_s, cancel)

    # Blind solvers expect approximately rectilinear geometry. Use the central
    # 120-degree cone and keep the original fisheye locations for verification.
    rays = camera.unproject(np.asarray(points, dtype=float))
    rays = rays[np.isfinite(rays).all(axis=1) & (rays[:, 2] >= .5)]
    if len(rays) < 12:
        return None
    h, w = shape
    scale = (min(w, h) - 1) / (2 * np.sqrt(3.))
    virtual = rays[:, :2] / rays[:, 2:] * scale + np.array([(w-1)/2, (h-1)/2])
    if not _spread(virtual, shape):
        return None
    # Central quads on a wide TAN plane suffer less perspective distortion.
    order = np.argsort(-rays[:, 2], kind="stable")
    solved = solve_local(virtual[order], shape, timeout_s, cancel, focal_px=scale)
    if solved is None:
        return None
    _check_cancel(cancel)
    # Derive a spherical basis rather than extrapolating a TAN/SIP solution
    # to the fisheye boundary. The celestial axes may have reversed parity.
    world = solved.pixel_to_world(*virtual.T).icrs
    xyz = world.cartesian.xyz.value.T
    left, singular, right = np.linalg.svd(rays.T @ xyz)
    if not np.isfinite(singular).all() or singular[-1] < 1.e-6 * singular[0]:
        return None
    basis = left @ right
    residual = np.linalg.norm(camera.project(xyz @ basis.T) - camera.project(rays), axis=1)
    if not np.isfinite(residual).all() or np.percentile(residual, 95) > 2.:
        return None
    return _FisheyeSolution(camera, shape, world.frame.replicate_without_data(), basis)


def load_solution(path, shape, points=None, *, mode="off", timeout_s=30, cancel=None, max_stars=81,
                  normalized=False, camera=None, cache_stats=None):
    """Prefer embedded and trusted grid-bound solutions. Otherwise try the local solver."""
    if mode not in ("header", "offline"):
        return None
    _check_cancel(cancel)
    for origin in ("header", "sidecar", "offline"):
        try:
            if origin == "header":
                solution = None if normalized else _embedded(path, shape)
            elif origin == "sidecar":
                from .wcs_sidecar import load_sidecar

                solution = load_sidecar(path, shape, normalized=normalized)
            elif mode == "offline" and points is not None:
                cache = solution_cache(path, shape, normalized=normalized, camera=camera, cancel=cancel)
                cached = cache.read()
                if cached is not None:
                    _check_cancel(cancel)
                    if cache_stats is not None:
                        cache_stats["cache_hits"] += 1
                    return cached
                xy = np.asarray(points, dtype=float)[select_indices(points, shape, max_stars)]
                if len(xy) < 12 or not _spread(xy, shape):
                    return None
                solution = solve_measured(xy, shape, timeout_s, cancel, camera=camera)
                _check_cancel(cancel)
                if cache.write(solution) and cache_stats is not None:
                    cache_stats["cache_writes"] += 1
            else:
                return None
        except CancellationError:
            raise
        except Exception as exc:
            logger.debug("No usable WCS from {} ({})", origin, type(exc).__name__)
            continue
        _check_cancel(cancel)
        if solution is not None:
            return solution
    return None


def project_pixels(ref_wcs, src_wcs, x, y):
    """Map zero-based pixels via sky coordinates and all SIP terms, without resampling."""
    from astropy.wcs.utils import wcs_to_celestial_frame

    if isinstance(ref_wcs, _FisheyeSolution) and isinstance(src_wcs, _FisheyeSolution):
        # Both stored bases use ICRS, so a matrix product suffices here.
        x, y = np.broadcast_arrays(x, y)
        rays = ref_wcs.camera.unproject(np.column_stack((x.ravel(), y.ravel())))
        mapped = src_wcs.camera.project(rays @ (ref_wcs.basis @ src_wcs.basis.T))
        return tuple(mapped.T.reshape((2,) + x.shape))
    sky = ref_wcs.pixel_to_world(x, y)
    if isinstance(src_wcs, _FisheyeSolution):
        return src_wcs.pixels(sky)
    sky = sky.transform_to(wcs_to_celestial_frame(src_wcs))
    coords = [None, None]
    coords[src_wcs.wcs.lng] = sky.spherical.lon.deg
    coords[src_wcs.wcs.lat] = sky.spherical.lat.deg
    # Use the low-level inverse here so nonconvergence raises instead of returning
    # a best-effort estimate that might accidentally be used to warp an image.
    return tuple(src_wcs.all_world2pix(*coords, 0, quiet=False))


def _spread(points, shape):
    normalized = points / np.array(shape[::-1])
    centered = normalized - normalized.mean(axis=0)
    return np.linalg.eigvalsh(centered.T @ centered / len(points))[0] >= .04 ** 2


def _nearest(src, dst, p, q):
    predicted = np.column_stack(project_pixels(src, dst, *p.T))
    visible = ((predicted >= 0) & (predicted < dst.array_shape[::-1])).all(axis=1)
    # Only the nearest two candidates matter. Query in pixel space to keep
    # the same thresholds even near the edge of a distorted field.
    from scipy.spatial import cKDTree
    idx = np.zeros(len(p), dtype=np.intp)
    error = np.full(len(p), np.inf)
    if visible.any():
        distances, indices = cKDTree(q).query(predicted[visible], k=2)
        best, runner_up = distances.T
        idx[visible] = indices[:, 0]
        error[visible] = np.where(best + .5 < runner_up, best, np.inf)
    return idx, error, int(visible.sum())


def match_points(ref_wcs, src_wcs, ref_xy, src_xy, *, max_stars=81):
    """Return original row indices of bidirectionally verified stars, or None to fall back."""
    if ref_wcs is None or src_wcs is None:
        return None
    try:
        i = select_indices(ref_xy, ref_wcs.array_shape, max_stars)
        j = select_indices(src_xy, src_wcs.array_shape, max_stars)
        if min(len(i), len(j)) < 6:
            return None
        a, b = np.asarray(ref_xy)[i], np.asarray(src_xy)[j]
        ab, ea, va = _nearest(ref_wcs, src_wcs, a, b)
        ba, eb, vb = _nearest(src_wcs, ref_wcs, b, a)
        error = np.maximum(ea, eb[ab])
        good = (ba[ab] == np.arange(len(a))) & (error <= 2.5)
        if good.sum() < max(6, .25 * min(va, vb)):
            return None
        if not (_spread(a[good], ref_wcs.array_shape) and _spread(b[ab[good]], src_wcs.array_shape)):
            return None
        median, p95 = np.percentile(error[good], [50, 95])
        if median > 1 or p95 > 2:
            return None
        return i[good], j[ab[good]]
    except Exception as exc:
        logger.debug("WCS verification failed ({})", type(exc).__name__)
        return None


def sky_candidates(ref_wcs, src_wcs, ref_xy, src_xy, *, max_stars=81):
    """Propose identities in ICRS. Never use them as a camera or warp estimate.

    Wide, partially overlapping fields need only the forward sky transform.
    A star outside the other image cannot spoil the batch with an unstable
    inverse SIP extrapolation. Chord distances handle both poles and RA wrap.
    """
    from scipy.spatial import cKDTree

    def directions(solution, xy):
        indices = select_indices(xy, solution.array_shape, max_stars)
        if not len(indices):
            return indices, np.empty((0, 3))
        sky = solution.pixel_to_world(*np.asarray(xy)[indices].T).icrs
        xyz = sky.cartesian.xyz.value.T
        valid = np.isfinite(xyz).all(axis=1)
        return indices[valid], xyz[valid]

    try:
        i, x = directions(ref_wcs, ref_xy)
        j, y = directions(src_wcs, src_xy)
        if min(len(x), len(y)) < 2:
            return None
        ab, ai = cKDTree(y).query(x, k=2)
        ba, bi = cKDTree(x).query(y, k=2)
        near = ai[:, 0]
        # A generous search radius only nominates stars for an independent
        # comparison. Require a clear winner from both directions.
        good = ((bi[near, 0] == np.arange(len(x))) &
                (ab[:, 0] <= 2 * np.sin(np.deg2rad(.2) / 2)) &
                (2 * ab[:, 0] < ab[:, 1]) & (2 * ba[near, 0] < ba[near, 1]))
        if good.any():
            return i[good], j[near[good]]
    except CancellationError:
        raise
    except Exception as exc:
        logger.debug("Sky identification unavailable ({})", type(exc).__name__)
    return None
