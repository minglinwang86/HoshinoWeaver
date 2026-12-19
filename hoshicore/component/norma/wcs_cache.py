"""Private, content-addressed celestial hints. No images, paths or executable objects."""
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile

import numpy as np
from loguru import logger

from ..queue import CancellationError

_MAX_BYTES = 32768


def _encode(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


class SolutionCache:
    def __init__(self, path, shape, camera):
        self.path = path
        self.shape = shape
        self.camera = camera

    def read(self):
        if self.path is None:
            return None
        try:
            if self.path.is_symlink() or not self.path.is_file():
                return None
            with self.path.open("rb") as stream:
                raw = stream.read(_MAX_BYTES + 1)
            if len(raw) > _MAX_BYTES:
                return None
            checksum, data = raw.split(b"\n", 1)
            if sha256(self.path.stem.encode() + data).hexdigest().encode() != checksum:
                return None
            value = json.loads(data)
            from .wcs_assist import _FisheyeSolution, read_wcs_header
            if self.camera is not None:
                from astropy.coordinates import ICRS
                basis = np.asarray(value["icrs"], dtype=float)
                if (basis.shape == (3, 3) and np.isfinite(basis).all() and
                        np.allclose(basis.T @ basis, np.eye(3), atol=1e-8, rtol=0)):
                    return _FisheyeSolution(self.camera, self.shape, ICRS(), basis)
                return None
            from astropy.io.fits import Header
            return read_wcs_header(Header.fromstring(value["fits"]), self.shape)
        except Exception as exc:
            logger.debug("Ignoring unusable WCS cache entry ({})", type(exc).__name__)
            return None

    def write(self, solution):
        if self.path is None or solution is None:
            return False
        temp = None
        try:
            if self.camera is not None:
                if solution.frame.name != "icrs":
                    return False
                value = {"icrs": solution.basis.tolist()}
            else:
                # The local solver emits self-contained WCS/SIP, never lookup tables.
                value = {"fits": solution.to_header(relax=True).tostring(padding=False)}
            data = _encode(value)
            raw = sha256(self.path.stem.encode() + data).hexdigest().encode() + b"\n" + data
            if len(raw) > _MAX_BYTES or self.path.is_symlink():
                return False
            with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as stream:
                temp = Path(stream.name)
                stream.write(raw)
            temp.replace(self.path)
            return True
        except Exception as exc:
            logger.debug("WCS cache write skipped ({})", type(exc).__name__)
            return False
        finally:
            if temp is not None:
                try:
                    temp.unlink(missing_ok=True)
                except OSError:
                    pass


def solution_cache(path, shape, *, normalized=False, camera=None, cancel=None):
    """Only a host-selected existing directory can enable reads or writes."""
    disabled = SolutionCache(None, None, None)
    root = os.getenv("HNW_WCS_CACHE_DIR")
    if not root or not path:
        return disabled
    try:
        from .wcs_assist import _check_cancel
        folder = Path(root)
        source = Path(path)
        if not (folder.is_absolute() and folder.is_dir() and source.is_file()):
            return disabled
        model = None
        if getattr(camera, "remap_projection", None) == "fisheye":
            model = [camera.K.tolist(), camera.dist_k4.tolist()]
        else:
            camera = None
        # Identical bytes can be shared across programs, moves and projects.
        # A different decoder grid or calibrated lens must never reuse the rays.
        digest = sha256(_encode(["hnw-wcs-1", list(map(int, shape)), bool(normalized), model]))
        with source.open("rb") as stream:
            before = os.fstat(stream.fileno())
            while True:
                _check_cancel(cancel)
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
            after = os.fstat(stream.fileno())
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            return disabled
        return SolutionCache(folder / (digest.hexdigest() + ".hnwwcs"), shape, camera)
    except CancellationError:
        raise
    except Exception as exc:
        logger.debug("WCS cache unavailable ({})", type(exc).__name__)
        return disabled

