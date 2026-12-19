"""Independent sky-coordinate checks for native alignment. Never transform image pixels."""
from collections import Counter

import cv2
import numpy as np
from loguru import logger

from ..queue import CancellationError
from .wcs_assist import load_solution, match_points, project_pixels, sky_candidates


def _check(cancel):
    if cancel is not None and cancel():
        raise CancellationError("Cancelled while aligning sky coordinates")


def _centroid(plane, mask, cx, cy, radius):
    h, w = plane.shape
    if not (radius <= cx < w-radius and radius <= cy < h-radius):
        return None
    cut = np.s_[cy-radius:cy+radius+1, cx-radius:cx+radius+1]
    patch = plane[cut].astype(float)
    if not np.isfinite(patch).all() or (mask is not None and not mask[cut].all()):
        return None
    bg = np.median(patch)
    noise = np.median(np.abs(patch - bg))
    signal = np.maximum(0., patch-bg-1.5*noise)
    if signal.max() <= 4*noise or np.count_nonzero(signal > .15*signal.max()) < 3:
        return None
    moments = cv2.moments(signal)
    px, py = moments["m10"]/moments["m00"], moments["m01"]/moments["m00"]
    x_star, y_star = cx-radius+px, cy-radius+py
    return x_star, y_star


def _native_overlap(image, mask, reference_xy):
    """Count verified reference positions with a measured peak within 3 px."""
    plane = image if image.ndim == 2 else image[..., min(1, image.shape[2]-1)]
    count = 0
    for x, y in reference_xy:
        peak = _centroid(plane, mask, round(x), round(y), 5)
        if peak is not None and np.hypot(peak[0] - x, peak[1] - y) <= 3:
            count += 1
    return count


def measure_stars(image, mask, per_region):
    """Use a bounded thumbnail for peaks, then measure centroids on original pixels."""
    h, w = image.shape[:2]
    factor = min(1., 2400 / max(h, w))
    dims = (max(1, round(w * factor)), max(1, round(h * factor)))
    # Use one channel even on large RAWs. Do not copy all RGB pixels for scoring.
    plane = image if image.ndim == 2 else image[..., min(1, image.shape[2]-1)]
    plane = np.asarray(plane, dtype=plane.dtype.newbyteorder("="))
    small = cv2.resize(plane, dims, interpolation=cv2.INTER_AREA) if factor < 1 else plane
    small = np.nan_to_num(small.astype(np.float32), copy=False)
    score = cv2.GaussianBlur(small, (3, 3), .7) - cv2.GaussianBlur(small, (11, 11), 2.)
    if mask is not None:
        valid = cv2.resize(mask.astype("uint8"), dims, interpolation=cv2.INTER_NEAREST)
        score[cv2.erode(valid, np.ones((5, 5), np.uint8)) == 0] = 0
    score[:2] = score[-2:] = 0
    score[:, :2] = score[:, -2:] = 0
    # Round-robin across cells prevents a bright cluster monopolizing the sample.
    ys, xs = (np.linspace(0, n, 4, dtype=int) for n in score.shape)
    cells = [(x, y, score[y:y2, x:x2]) for y, y2 in zip(ys, ys[1:])
             for x, x2 in zip(xs, xs[1:]) if x2 > x and y2 > y]
    radius = max(4, int(np.ceil(1/factor)) + 2)
    positions = []
    for _ in range(per_region):
        for x0, y0, cell in cells:
            _, peak, _, (i, j) = cv2.minMaxLoc(cell)
            if peak <= 0 or not np.isfinite(peak):
                continue
            x, y = x0+i, y0+j
            cv2.circle(score, (x, y), 5, 0, -1)
            cx = int((x+.5) * w/dims[0])
            cy = int((y+.5) * h/dims[1])
            peak_xy = _centroid(plane, mask, cx, cy, radius)
            if peak_xy is None:
                continue
            x_star, y_star = peak_xy
            if (int(x_star*3/w) != int(round(3*x0/dims[0])) or
                    int(y_star*3/h) != int(round(3*y0/dims[1]))):
                continue
            positions.append((peak, x_star, y_star))
    positions.sort(reverse=True)
    return np.asarray(positions, dtype=float).reshape(-1, 3)[:, 1:]


class DirectWCS:
    """Read-only star checks for frames already aligned by the native algorithm."""
    def __init__(self, configs, cancel):
        self.mode = configs["wcs_mode"]
        self.per_region = configs.get("wcs_stars_per_region", 9)
        self.timeout = configs.get("wcs_timeout_s", 30)
        if (self.mode not in ("header", "offline") or type(self.per_region) is not int or
                not 2 <= self.per_region <= 18 or type(self.timeout) is not int or not 1 <= self.timeout <= 300):
            raise ValueError("Invalid WCS mode, star budget or timeout")
        self.limit = self.per_region * 9
        self.cancel = cancel
        self.reference = None
        self.reasons = Counter()
        self.cache_stats = Counter(cache_hits=0, cache_writes=0)
        self.accepted = self.distorted = self.matches = 0
        self.max_error = 0.
        self.candidate_frames = self.candidate_pairs = 0
        self.native_overlap_stars = 0

    def _solve(self, path, image, mask, camera):
        _check(self.cancel)
        shape = image.shape[:2]
        points = measure_stars(image, mask, self.per_region)
        if len(points) < 6:
            return None
        result = load_solution(path, shape, points, mode=self.mode, max_stars=self.limit,
                               timeout_s=self.timeout, cancel=self.cancel, camera=camera,
                               cache_stats=self.cache_stats)
        return (result, points) if result is not None else None

    def prepare(self, path, image, mask, camera=None):
        self.reference = None
        try:
            self.reference = self._solve(path, image, mask, camera)
        except CancellationError:
            raise
        except Exception as exc:
            logger.debug("WCS reference unavailable ({})", type(exc).__name__)

    def verify(self, path, image, source_mask, target_mask, aligned, camera=None):
        """Compare measured stars only. This function has no image return path."""
        reason = "reference_unavailable"
        try:
            _check(self.cancel)
            if self.reference is not None:
                reason = "source_unavailable"
                solution = self._solve(path, image, source_mask, camera)
                if solution is not None:
                    ref, a = self.reference
                    src, b = solution
                    reason = "unverified"
                    pairs = match_points(ref, src, a, b, max_stars=self.limit)
                    if pairs is None:
                        candidates = sky_candidates(ref, src, a, b, max_stars=self.limit)
                        if candidates is not None:
                            self.candidate_frames += 1
                            self.candidate_pairs += len(candidates[0])
                    else:
                        reason = "projection_failed"
                        i, j = pairs
                        pred = np.column_stack(project_pixels(ref, src, *a[i].T))
                        p95 = np.percentile(np.linalg.norm(pred - b[j], axis=1), 95)
                        if not np.isfinite(p95):
                            raise ValueError("Non-finite WCS residual")
                        _check(self.cancel)
                        overlap = _native_overlap(aligned, target_mask, a[i])
                        self.accepted += 1
                        self.matches += len(i)
                        self.native_overlap_stars += overlap
                        self.max_error = max(self.max_error, float(p95))
                        self.distorted += int(ref.has_distortion or src.has_distortion)
                        return
        except CancellationError:
            raise
        except Exception as exc:
            logger.debug("WCS frame check unavailable ({})", type(exc).__name__)
        self.reasons[reason] += 1

    def report(self, native_aligned=None, native_skipped=0):
        # "aligned" is the legacy count of frames with strict WCS matches.
        # Only the native operator knows how many images were actually emitted.
        return dict(mode=self.mode, stars_per_region=self.per_region, max_stars=self.limit,
                    geometry_source="native", role="verification_only",
                    native_aligned=native_aligned, native_skipped=native_skipped,
                    aligned=self.accepted, verified_frames=self.accepted,
                    candidate_frames=self.candidate_frames, candidate_pairs=self.candidate_pairs,
                    native_overlap_stars=self.native_overlap_stars,
                    matched_pairs=self.matches, worst_p95_px=self.max_error if self.accepted else None,
                    distortion_frames=self.distorted, fallback=sum(self.reasons.values()),
                    reasons=dict(self.reasons), **(self.cache_stats if self.mode == "offline" else {}))
