"""An opt-in store of externally solved FITS headers, keyed by source content.

Only a trusted process configures the store. A request cannot choose an
arbitrary local header, and matching a file never substitutes for sky checks.
"""
from hashlib import sha256
import os
from pathlib import Path


def load_sidecar(path, shape, *, normalized=False):
    directory = os.getenv("HNW_WCS_SOLUTION_DIR")
    if not directory or not path or not Path(directory).is_absolute():
        return None
    store = Path(directory)
    source = Path(path)
    if not store.is_dir() or not source.is_file():
        return None
    digest = sha256()
    with source.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    suffix = ".landscape.wcs" if normalized else ".wcs"
    grid = "landscape-xy-v1" if normalized else "decoded-xy-v1"
    solution = store / (digest.hexdigest() + suffix)
    if (solution.is_symlink() or not solution.is_file() or
            solution.stat().st_size > 256 * 1024):
        return None
    from astropy.io.fits import Header
    from .wcs_assist import read_wcs_header
    # Standalone FITS header only. Coordinates must describe the full decoded
    # image, not the camera sensor before orientation or a solver's thumbnail.
    header = Header.fromfile(solution)
    if (header.get("IMAGEW") != shape[1] or header.get("IMAGEH") != shape[0] or
            header.get("HNWGRID") != grid):
        return None
    return read_wcs_header(header, shape)

