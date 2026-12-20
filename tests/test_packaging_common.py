import importlib.util
import subprocess
import sys
from argparse import Namespace
from pathlib import Path

import pytest

from hoshicore.component import utils
from hoshicore.packaging import common

ROOT = Path(__file__).resolve().parents[1]


def test_shared_distribution_keeps_both_executables_and_one_runtime(tmp_path):
    gui, cli, output = (tmp_path / name for name in ("gui", "cli", "output"))
    gui.mkdir()
    cli.mkdir()
    (gui / "desktop.exe").write_bytes(b"gui")
    (cli / "launcher.exe").write_bytes(b"cli")
    for directory in (gui, cli):
        (directory / "runtime.dll").write_bytes(b"shared runtime")
    common.merge_distribution(gui, output)
    common.merge_distribution(cli, output)
    assert sorted(path.name for path in output.iterdir()) == [
        "desktop.exe", "launcher.exe", "runtime.dll"]
    assert (output / "runtime.dll").read_bytes() == b"shared runtime"



def test_shared_distribution_rejects_same_size_dll_collision(tmp_path):
    first, second, output = (tmp_path / name for name in ("first", "second", "output"))
    first.mkdir()
    second.mkdir()
    (first / "runtime.dll").write_bytes(b"first!")
    (second / "runtime.dll").write_bytes(b"second")
    common.merge_distribution(first, output)
    with pytest.raises(RuntimeError, match="Conflicting distribution file"):
        common.merge_distribution(second, output)
    assert (output / "runtime.dll").read_bytes() == b"first!"



def test_no_build_requires_importable_extension_unless_fallback_allowed(monkeypatch):
    calls = []

    def missing(command, **kwargs):
        calls.append(command)
        return common.subprocess.CompletedProcess(command, 1, stderr=b"missing _C")

    monkeypatch.setattr(common.subprocess, "run", missing)
    with pytest.raises(RuntimeError, match="Custom ops"):
        common.ensure_custom_ops(skip_build=True, allow_numpy_only=False)
    assert common.ensure_custom_ops(skip_build=True, allow_numpy_only=True) is False
    assert all(command[1] == "-c" for command in calls)



def test_successful_build_is_rechecked_before_packaging(monkeypatch):
    results = iter((1, 0, 1))

    def result(command, **kwargs):
        return common.subprocess.CompletedProcess(command, next(results), stderr=b"bad _C")

    monkeypatch.setattr(common.subprocess, "run", result)
    with pytest.raises(RuntimeError, match="Custom ops"):
        common.ensure_custom_ops(skip_build=False, allow_numpy_only=False)



def test_upx_preserves_custom_op_extensions_and_vc_runtime(tmp_path, monkeypatch):
    for name in ("_C.cp313.pyd", "_C.cpython.so", "_metal.so", "vcruntime140.dll", "VCRUNTIME140_1.dll", "launcher.exe"):
        (tmp_path / name).write_bytes(b"binary")
    monkeypatch.setattr(common.shutil, "which", lambda name: "upx")
    calls = []

    def compress(command, **kwargs):
        calls.append(Path(command[-1]).name)
        return common.subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(common.subprocess, "run", compress)
    common.apply_upx(tmp_path)
    assert calls == ["launcher.exe"]



def test_compiler_environment_keeps_toolchain_paths_and_drops_credentials(monkeypatch):
    monkeypatch.setenv("INCLUDE", "test-sdk")
    monkeypatch.setenv("TEST_API_KEY", "test-placeholder")
    monkeypatch.setenv("TEST_AUTH_TOKEN", "test-placeholder")
    env = common.compiler_environment()
    assert env["INCLUDE"] == "test-sdk"
    assert "TEST_API_KEY" not in env
    assert "TEST_AUTH_TOKEN" not in env


# Platform selection: Intel macOS dependencies, native build flags, user paths

@pytest.mark.parametrize("platform, machine, expected", [
    ("darwin", "x86_64", {"onnxruntime==1.23.2", "rawpy==0.25.1"}),
    ("darwin", "arm64", {"onnxruntime>=1.24.4", "rawpy>=0.26.0"}),
    ("win32", "AMD64", {"onnxruntime>=1.24.4", "rawpy>=0.26.0"}),
    ("linux", "x86_64", {"onnxruntime>=1.24.4", "rawpy>=0.26.0"}),
])
def test_requirements_select_one_version_per_platform(platform, machine, expected):
    requirements = pytest.importorskip("packaging.requirements")
    lines = (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
    parsed = [requirements.Requirement(line) for line in lines if line and not line.startswith("#")]
    environment = {"sys_platform": platform, "platform_machine": machine}
    selected = [f"{item.name}{item.specifier}" for item in parsed
                if item.name in ("onnxruntime", "rawpy")
                and (item.marker is None or item.marker.evaluate(environment))]
    assert sorted(selected) == sorted(expected)


@pytest.mark.parametrize("system, machine, flags, enabled", [
    ("Darwin", "arm64", {}, True),
    ("Darwin", "arm64", {"no_metal": True}, False),
    ("Darwin", "x86_64", {}, False),
    ("Darwin", "x86_64", {"metal": True}, True),
    ("Linux", "x86_64", {"metal": True}, False),
])
def test_metal_is_opt_in_on_intel(monkeypatch, system, machine, flags, enabled):
    spec = importlib.util.spec_from_file_location("hnw_build_ops", ROOT / "csrc/build_ops.py")
    build_ops = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build_ops)
    monkeypatch.setattr(build_ops, "SYSTEM", system)
    monkeypatch.setattr(build_ops, "MACHINE", machine)
    assert build_ops._metal_enabled(Namespace(**{"metal": False, "no_metal": False, **flags})) is enabled


@pytest.mark.parametrize("machine", ["arm64", "x86_64"])
def test_macos_release_name_contains_the_architecture(monkeypatch, machine):
    monkeypatch.setattr(common.sys, "platform", "darwin")
    monkeypatch.setattr(common.platform, "mac_ver", lambda: ("15.1", ("", "", ""), machine))
    monkeypatch.setattr(common.platform, "machine", lambda: machine)
    assert common.platform_name() == f"macos13+-{machine}"


def test_application_imports_and_saves_without_pyexiv2(tmp_path):
    """A missing Homebrew dylib must only cost EXIF, not the whole application."""
    code = """
import sys
class Block:
    def find_spec(self, name, path=None, target=None):
        if name == 'pyexiv2':
            raise ImportError('Library not loaded: libINIReader.0.dylib')
sys.meta_path.insert(0, Block())
import numpy as np
from hoshicore.component.exif import ExifData, read_exif_data
from hoshicore.component.image_io import load_img, save_img
import hoshicore.component.photoshop, hoshicore.engine.wiring
image = np.full((8, 9, 3), 500, np.uint16)
save_img(sys.argv[1], image, exif=ExifData({}, b''))
assert (load_img(sys.argv[1]) == image).all()
assert read_exif_data(sys.argv[1]) is None
"""
    result = subprocess.run([sys.executable, "-c", code, str(tmp_path / "out.tif")], cwd=ROOT,
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert result.returncode == 0, result.stderr


def test_log_directory_falls_back_when_program_directory_is_unusable(tmp_path, monkeypatch):
    blocked = tmp_path / "program"
    blocked.write_text("a file, so logs/ cannot be created below it")
    monkeypatch.setattr(utils, "_EXE_ROOT", blocked)
    monkeypatch.setattr(utils, "user_config_dir", lambda: tmp_path / "user")
    assert Path(utils._make_log_filename("gui")).parent == tmp_path / "user/logs"
    assert list((tmp_path / "user/logs").iterdir()) == []
    monkeypatch.setattr(utils, "_EXE_ROOT", tmp_path)
    assert Path(utils._make_log_filename("gui")).parent == tmp_path / "logs"
