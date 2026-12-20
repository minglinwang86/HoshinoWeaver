"""Build and install the rawpy wheel for the active packaging interpreter."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from urllib.request import urlretrieve


RAWPY_VERSION = "0.28.0"
LIBRAW_COMMIT = "c0775147f3f6b8f5d92b62daec04f195c227740b"
CMAKE_COMMIT = "eb98e4325aef2ce85d2eb031c2ff18640ca616d3"
SDIST_SHA256 = "3176c865b786dfec4e54251759f98e5a00733035f1f256e8c09909c59b5353d2"
SDIST_URL = (
    "https://files.pythonhosted.org/packages/84/17/"
    "d9b34cdf64b1377e4f9d070375674276a5f68954741849592eda81c67557/"
    f"rawpy-{RAWPY_VERSION}.tar.gz"
)
ACTION_DIR = Path(__file__).resolve().parent


def run(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


def fetch(directory, repository, commit):
    run("git", "init", directory)
    run("git", "-C", directory, "fetch", "--depth", "1", repository, commit)
    run("git", "-C", directory, "checkout", "--detach", commit)


def main():
    with TemporaryDirectory(prefix="hnw-rawpy-") as directory:
        work = Path(directory)
        archive = work / "rawpy.tar.gz"
        urlretrieve(SDIST_URL, archive)
        if hashlib.sha256(archive.read_bytes()).hexdigest() != SDIST_SHA256:
            raise RuntimeError("rawpy source archive checksum mismatch")
        with tarfile.open(archive) as tar:
            tar.extractall(work, filter="data")

        source = work / f"rawpy-{RAWPY_VERSION}"
        libraw = source / "external/LibRaw"
        libraw.rename(work / "original-libraw")
        fetch(libraw, "https://github.com/LibRaw/LibRaw.git", LIBRAW_COMMIT)
        run("git", "-C", libraw, "apply", ACTION_DIR / "libraw-case-scope.patch")
        cmake = source / "external/LibRaw-cmake"
        cmake.rename(work / "original-libraw-cmake")
        fetch(cmake, "https://github.com/LibRaw/LibRaw-cmake.git", CMAKE_COMMIT)

        version = f"{RAWPY_VERSION}+libraw202611.{LIBRAW_COMMIT[:7]}"
        (source / "rawpy/_version.py").write_text(f'__version__ = "{version}"\n', encoding="utf-8")
        for license_file in sorted(Path(os.environ["HNW_RAWPY_LICENSE_DIR"]).glob("LICENSE.*")):
            shutil.copy2(license_file, source)

        env = os.environ.copy()
        env["RAWPY_USE_SYSTEM_LIBRAW"] = "0"
        env.setdefault("CMAKE_BUILD_PARALLEL_LEVEL", "4")
        wheelhouse = work / "wheelhouse"
        run(sys.executable, "-m", "pip", "wheel", "--no-deps", "--wheel-dir", wheelhouse, ".", cwd=source, env=env)
        (wheel,) = wheelhouse.glob(f"rawpy-{version}-*.whl")
        run(sys.executable, "-m", "pip", "install", "--no-deps", "--force-reinstall", wheel)
        run(sys.executable, "-m", "pip", "check")
        run(
            sys.executable, "-c",
            "import rawpy, sys; "
            "print(rawpy.__version__, rawpy.libraw_version_compiled, rawpy.libraw_version, rawpy.flags); "
            f"assert rawpy.__version__ == {version!r}; "
            "assert rawpy.libraw_version == rawpy.libraw_version_compiled == (0, 23, 0); "
            "assert all(rawpy.flags[k] for k in ('LCMS', 'DNGLOSSYCODEC', 'DNGDEFLATECODEC')); "
            "assert sys.platform != 'win32' or rawpy.flags['OPENMP']; "
            "rawpy.RawPy()",
        )
        if output := os.environ.get("HNW_RAWPY_WHEEL_DIR"):
            destination = Path(output)
            destination.mkdir(parents=True, exist_ok=True)
            shutil.copy2(wheel, destination)


if __name__ == "__main__":
    main()
