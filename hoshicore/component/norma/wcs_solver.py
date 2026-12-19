"""Run a trusted local Astrometry.net backend on a private XY list only."""
import math
import os
from pathlib import Path
import signal
import subprocess
from tempfile import TemporaryDirectory
import threading
import time

from loguru import logger

from .wcs_assist import _check_cancel, read_wcs_header

_SERIAL = threading.BoundedSemaphore(1)


def _trusted_file(name):
    value = os.environ.get(name)
    if value:
        path = Path(value)
        if path.is_absolute() and path.is_file():
            return path.resolve(strict=True)
    return None


def solver_available():
    """Only trusted host paths are eligible for offline attempts."""
    try:
        exe = _trusted_file("HNW_WCS_SOLVE_FIELD")
        return bool(exe and os.access(exe, os.X_OK) and _trusted_file("HNW_WCS_CONFIG"))
    except (OSError, RuntimeError, ValueError):
        return False


def _stop(process):
    if os.name == "posix":
        # The engine is a subprocess of solve-field. Stop the entire private group.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    else:
        import psutil
        try:
            children = psutil.Process(process.pid).children(recursive=True)
        except psutil.NoSuchProcess:
            children = []
        process.kill()
        for child in children:
            try:
                child.kill()
            except psutil.NoSuchProcess:
                pass
    process.wait()


def _solve(exe, config, points, shape, deadline, cancel, focal_px):
    from astropy.io import fits

    height, width = shape
    with TemporaryDirectory(prefix="hnw-stars-") as directory:
        folder = Path(directory)
        # XYLS pixel centers use FITS one-based coordinates. Keep the existing
        # strength order, without writing any photo, filename or EXIF metadata.
        table = fits.BinTableHDU.from_columns([
            fits.Column(name=name, format="D", array=axis + 1.)
            for name, axis in zip(("X", "Y"), points.T)
        ])
        table.writeto(folder / "stars.xyls")
        _check_cancel(cancel)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        command = [str(exe), "--config", str(config), "--width", str(width), "--height", str(height),
                   "--x-column", "X", "--y-column", "Y", "--objs", str(len(points)),
                   "--no-plots", "--no-remove-lines", "--uniformize", "0",
                   "--new-fits", "none", "--temp-dir", ".", "--solved", "done",
                   "--wcs", "solution.wcs", "--cpulimit", str(math.ceil(remaining)), "stars.xyls"]
        if focal_px is not None:
            # Synthetic TAN plane with known scale and principal point.
            # Fit a rigid sky basis, without fitting lens distortion twice.
            scale = math.degrees(1. / focal_px) * 3600.
            command[-1:-1] = [
                "--scale-units", "arcsecperpix", "--scale-low", str(.74 * scale),
                "--scale-high", str(1.1 * scale), "--quad-size-min", "0.025",
                "--crpix-center", "--no-tweak", "--code-tolerance", "0.03",
                "--pixel-error", "3"]
        process = subprocess.Popen(command, cwd=folder, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   start_new_session=os.name == "posix")
        try:
            while process.poll() is None:
                _check_cancel(cancel)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    logger.debug("Offline WCS solve timed out")
                    return None
                try:
                    process.wait(timeout=min(remaining, .1))
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if process.returncode is None:
                _stop(process)
        path = folder / "solution.wcs"
        if (process.returncode or not (folder / "done").is_file() or
                path.is_symlink() or not path.is_file() or path.stat().st_size > 1024**2):
            return None
        header = fits.getheader(path)
        if header.get("IMAGEW") != width or header.get("IMAGEH") != height:
            return None
        return read_wcs_header(header, shape)


def solve_local(points, shape, timeout_s, cancel, *, focal_px=None):
    """The host supplies an explicit executable and index config, never an agent request."""
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        return None
    exe = _trusted_file("HNW_WCS_SOLVE_FIELD")
    config = _trusted_file("HNW_WCS_CONFIG")
    if not exe or not config:
        logger.debug("Offline WCS solver or index configuration unavailable")
        return None
    deadline = time.monotonic() + timeout_s
    while not _SERIAL.acquire(timeout=.1):
        _check_cancel(cancel)
        if time.monotonic() >= deadline:
            return None
    try:
        return _solve(exe, config, points, shape, deadline, cancel, focal_px)
    finally:
        _SERIAL.release()

