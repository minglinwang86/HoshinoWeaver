"""Compare celestial identities with the completed native camera geometry."""
from dataclasses import dataclass, replace
from os import PathLike

import numpy as np
from loguru import logger

from ..queue import CancellationError
from . import wcs_assist


@dataclass
class _Hint:
    index: int
    solution: object
    xy: np.ndarray
    limit: int
    requests: dict
    cancel: object
    ray_camera: object = None
    rays: np.ndarray | None = None
    ray_reuses: int = 0

    def observe(self, other):
        _check(self.cancel)
        key = tuple(sorted((self.index, other.index)))
        self.requests[key] = self.requests.get(key, 0) + 1

    def vectors(self, camera, indices):
        # Reuse measured rays across neighbours, not across camera calibration.
        if self.ray_camera is camera and self.rays is not None:
            self.ray_reuses += 1
        else:
            try:
                rays = camera.unproject(self.xy)
            except CancellationError:
                raise
            except Exception:
                # An unrelated point may fall outside the usable camera domain.
                return camera.unproject(self.xy[indices])
            self.ray_camera, self.rays = camera, rays
        return self.rays[indices]


def _check(cancel):
    if cancel is not None and cancel():
        raise CancellationError("WCS bundle alignment cancelled")


def _calibrate(frames, cancel):
    """Single shared lens for recognition only. Refuse unverified transfers."""
    from . import wcs_lens
    from astropy.coordinates import ICRS

    tree = wcs_lens.catalog()
    if tree is None:
        return None
    fixed = None
    report = dict(accepted=0, attempted=0, examples=[])
    for frame in frames:
        a = frame.wcs
        if a is None:
            continue
        _check(cancel)
        camera = frame.candidate.camera
        if fixed is not None and (type(camera) is not family or
                                  not np.allclose(camera.K, key, rtol=1e-5, atol=1e-5)):
            continue
        report["attempted"] += 1
        try:
            fit = wcs_lens.fit(a.solution, a.xy, tree, camera, fixed, cancel)
            if fit is None:
                continue
            cam, pose, params, stats = fit
            corrected = wcs_assist._RaySolution(cam, a.solution.array_shape, ICRS(), pose)
            if fixed is None:
                fixed, family, key = params, type(camera), camera.K
                report.update(anchor=frame.index, focal_px=float(params[0]),
                              center_px=list(map(float, cam.intrinsics.principal_point_px)),
                              radial=params[3:].tolist(), projection=camera.remap_projection)
            a.solution = corrected
            report["accepted"] += 1
            if len(report["examples"]) < 8:
                report["examples"].append(dict(frame=frame.index, **stats))
        except CancellationError:
            raise
        except Exception as exc:
            logger.debug("Skipping optional WCS lens fit ({})", type(exc).__name__)
    return report


def _compare(plan, frames, requests, cancel, report):
    """Compare proposed identities against the original, completed camera solve."""
    hints = {f.wcs.index: f.wcs for f in frames if f.wcs is not None}
    rotations = {f.index: f.rotation_ref_to_src for f in plan.frames}
    camera = plan.shared_camera
    for i, j in requests:
        _check(cancel)
        a, b = hints[i], hints[j]
        try:
            pairs = wcs_assist.sky_candidates(a.solution, b.solution, a.xy, b.xy,
                                              max_stars=a.limit)
            if pairs is None:
                continue
            x, y = pairs
            report["candidate_edges"] += 1
            report["candidate_pairs"] += len(x)
            first, second = rotations.get(i), rotations.get(j)
            if first is None or second is None:
                report["unposed_edges"] += 1
                continue
            relative = second @ first.T
            p, q = a.xy[x], b.xy[y]
            forward = camera.project(a.vectors(camera, x) @ relative.T)
            reverse = camera.project(b.vectors(camera, y) @ relative)
            residual = np.maximum(np.linalg.norm(forward-q, axis=1),
                                  np.linalg.norm(reverse-p, axis=1))
            keep = np.isfinite(residual) & (residual <= 3.)
            count = int(keep.sum())
            if (count < max(6, .5 * len(x)) or
                    not wcs_assist._spread(p[keep], a.solution.array_shape) or
                    not wcs_assist._spread(q[keep], b.solution.array_shape)):
                continue
            report["matched_edges"] += 1
            report["pairs"] += count
            if len(report["examples"]) < 8:
                report["examples"].append(dict(frames=[i,j], candidates=len(x),
                                               confirmed=count, median_px=float(np.median(residual[keep]))))
        except CancellationError:
            raise
        except Exception as exc:
            logger.debug("WCS comparison unavailable ({})", type(exc).__name__)


def _solve_positions(positions, reference, limit):
    """Sample consecutive ranks among eligible frames. Already solved frames cost nothing."""
    count = len(positions)
    if count <= limit:
        return positions
    ref = min(range(count), key=lambda i: abs(positions[i] - reference))
    if limit <= 2:
        start = min(ref, count - limit)
        return positions[start:start + limit]
    chosen = {0, ref, count - 1}
    if limit >= 4:
        chosen.add(ref + 1 if ref < count - 1 else ref - 1)
    if limit >= 6:
        # Reserve one pair for the reference. Space the others across the group.
        for start in np.linspace(0, count - 2, limit // 2 - 1).round().astype(int):
            chosen.update((int(start), int(start) + 1))
    # Fill an odd slot or overlap near the reference from the largest remaining gap.
    while len(chosen) < limit:
        ranks = sorted(chosen)
        lo, hi = max(zip(ranks, ranks[1:]), key=lambda pair: pair[1] - pair[0])
        mid = lo + 1 if len(chosen) + 1 == limit else (lo + hi) // 2
        chosen.add(mid)
        if len(chosen) < limit and mid + 1 < hi:
            chosen.add(mid + 1)
    return [positions[i] for i in sorted(chosen)]


@dataclass
class _SolveBudget:
    limit: int
    attempts: int = 0
    cache_hits: int = 0
    cache_writes: int = 0


def _attach(frames, paths, shape, limit, timeout, cancel, requests, reference, budget, normalized):
    from . import wcs_solver

    can_solve = budget.limit > 0 and wcs_solver.solver_available()
    result = list(frames)
    pending = {}

    def attach(pos, solution, points):
        frame = frames[pos]
        hint = _Hint(frame.index, solution, points, limit, requests, cancel)
        result[pos] = replace(frame, wcs=hint)

    for pos, frame in enumerate(frames):
        _check(cancel)
        path = paths[pos]
        if not isinstance(path, (str, PathLike)) or len(frame.stars.positions) < 6:
            continue
        rank = np.argsort(-np.asarray(frame.stars.volumes, dtype=float), kind="stable")
        points = frame.stars.positions[rank]
        points = points[wcs_assist.select_indices(points, shape, max_stars=limit)]
        if len(points) < 6:
            continue
        solution = wcs_assist.load_solution(
            path, shape, points, mode="header", timeout_s=timeout, cancel=cancel,
            max_stars=limit, normalized=normalized)
        cache = None
        if solution is None and budget.limit:
            try:
                cache = wcs_assist.solution_cache(path, shape, normalized=normalized,
                                                  camera=frame.candidate.camera, cancel=cancel)
                solution = cache.read()
                if solution is not None:
                    budget.cache_hits += 1
            except CancellationError:
                raise
            except Exception as exc:
                logger.debug("WCS cache read unavailable ({})", type(exc).__name__)
        if solution is not None:
            attach(pos, solution, points)
        elif can_solve and len(points) >= 12 and wcs_assist._spread(points, shape):
            pending[pos] = points, cache

    middle = next((i for i, f in enumerate(frames) if f.index == reference), len(frames) // 2)
    for pos in _solve_positions(list(pending), middle, budget.limit):
        _check(cancel)
        points, cache = pending[pos]
        budget.attempts += 1
        try:
            solution = wcs_assist.solve_measured(
                points, shape, timeout, cancel, camera=frames[pos].candidate.camera)
        except CancellationError:
            raise
        except Exception as exc:
            logger.debug("Offline WCS frame unavailable ({})", type(exc).__name__)
            continue
        if solution is not None:
            attach(pos, solution, points)
            if cache is not None:
                _check(cancel)
                try:
                    if cache.write(solution):
                        budget.cache_writes += 1
                except CancellationError:
                    raise
                except Exception as exc:
                    logger.debug("WCS cache write unavailable ({})", type(exc).__name__)
    return result


def build_assisted_plan(build, frames, *, paths, shape, mode, per_region, timeout,
                        cancel=None, solve_frames=0, normalized=False, **options):
    """Run native alignment exactly once and independently check its result."""
    if mode == "off":
        return build(frames, **options)
    if mode not in ("header", "offline") or type(per_region) is not int or not 2 <= per_region <= 18:
        raise ValueError("Invalid WCS mode or star budget")
    if type(timeout) is not int or not 1 <= timeout <= 300:
        raise ValueError("WCS solve timeout must be 1..300 seconds")
    if type(solve_frames) is not int or not -1 <= solve_frames <= 256:
        raise ValueError("WCS solve frame budget must be -1..256")
    quota = len(frames) if solve_frames == -1 else (solve_frames or 32)
    budget = _SolveBudget(min(len(frames), quota) if mode == "offline" else 0)
    limit = 9 * per_region
    requests = {}
    observed = frames
    solved = 0
    report = dict(mode=mode, role="verification_only", geometry_source="native",
                  input_frames=len(frames), matched_edges=0, pairs=0, candidate_edges=0,
                  candidate_pairs=0, unposed_edges=0, examples=[], solve_frame_limit=budget.limit,
                  max_stars=limit, stars_per_region=per_region, fallback=None)
    try:
        if len(paths) == len(frames):
            observed = _attach(frames, paths, shape, limit, timeout, cancel,
                               requests, options.get("reference_frame_index"), budget, normalized)
            solved = sum(item.wcs is not None for item in observed)
    except CancellationError:
        raise
    except Exception as exc:
        logger.debug("WCS unavailable ({})", type(exc).__name__)
        report["fallback"] = "solution_unavailable"
    _check(cancel)
    # Native errors propagate unchanged. No WCS-derived bootstrapping,
    # camera scales, substitute edges or second geometry attempts.
    plan = build(observed if solved >= 2 else frames, **options)
    _check(cancel)
    if solved >= 2:
        try:
            lens = _calibrate(observed, cancel)
            if lens is not None:
                report["lens"] = lens
        except CancellationError:
            raise
        except Exception as exc:
            logger.debug("Optional WCS catalogue unavailable ({})", type(exc).__name__)
        _compare(plan, observed, requests, cancel, report)
        if not report["matched_edges"]:
            report["fallback"] = "no_verified_pairs"
    elif not report["fallback"]:
        report["fallback"] = "insufficient_solutions"
    hints = [frame.wcs for frame in observed if frame.wcs is not None]
    report.update(solved_frames=solved, solve_frame_attempts=budget.attempts,
                  compared_edges=len(requests), pair_reuses=sum(requests.values())-len(requests),
                  ray_reuses=sum(h.ray_reuses for h in hints))
    if mode == "offline":
        report.update(cache_hits=budget.cache_hits, cache_writes=budget.cache_writes)
    _check(cancel)
    logger.bind(wcs_report=report).info("WCS bundle {}", report)
    return replace(plan, wcs_report=report)
