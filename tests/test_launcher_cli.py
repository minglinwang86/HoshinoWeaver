"""CLI-level checks for the launcher flags used by automation tooling.

These cover the parts of ``launcher.py`` that other tools (the workflow
benchmark harness) depend on: input-list resolution, non-interactive
preflight policies, the single printed log-path line, and the exit-code
contract.
"""
from __future__ import annotations

import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

import launcher
from hoshicore.component import utils
from hoshicore.engine.executor import DAGExecutionError
from hoshicore.engine.preflight import (CheckResult, PreflightAbortError,
                                        PreflightIssue)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
STACK_YAML = PROJECT_ROOT / "hoshicore" / "dag" / "stack.meta.yaml"


@pytest.fixture
def log_env(monkeypatch, tmp_path):
    """Pin the log location and skip native capability probing.

    ``init_logger`` stays real so the log-path contract (exactly one printed
    line, the file actually created) is exercised without spawning a second
    interpreter.
    """
    default_log = tmp_path / "default" / "run.log"
    monkeypatch.setattr(launcher, "_make_log_filename",
                        lambda task: str(default_log))
    monkeypatch.setattr(launcher, "log_runtime_components", lambda logger: None)
    return default_log


# ── --input value resolution ────────────────────────────────────────────────

def test_resolve_input_value_plain_string():
    assert launcher._resolve_input_value("some_value") == "some_value"


def test_resolve_input_value_directory_is_sorted_and_filtered(tmp_path):
    for name in ("b.tif", "a.jpg", "notes.txt"):
        (tmp_path / name).write_bytes(b"x")
    resolved = launcher._resolve_input_value(str(tmp_path))
    assert [Path(entry).name for entry in resolved] == ["a.jpg", "b.tif"]


def test_resolve_input_value_list_file_skips_blank_and_comments(tmp_path):
    entries = tmp_path / "lights.txt"
    entries.write_text("\n# comment\na.tif\n\n   b.tif   \n", encoding="utf-8")
    assert launcher._resolve_input_value(f"@{entries}") == ["a.tif", "b.tif"]


def test_resolve_input_value_missing_list_file(tmp_path):
    with pytest.raises(ValueError):
        launcher._resolve_input_value(f"@{tmp_path / 'missing.txt'}")


def test_resolve_input_value_json_array():
    assert launcher._resolve_input_value('["a.tif", "b.tif"]') == [
        "a.tif", "b.tif"]


def test_resolve_input_value_non_array_json_passes_through():
    assert launcher._resolve_input_value('{"a": 1}') == '{"a": 1}'


@pytest.fixture
def captured_run(monkeypatch, log_env):
    """Replace processing and record what the CLI hands to the pipeline."""
    captured: dict[str, object] = {}

    async def _capture(yaml_path, inputs, configs, *args, **kwargs):
        captured.update(kwargs, inputs=inputs, configs=configs)
        return {}

    monkeypatch.setattr(launcher, "run_from_yaml", _capture)
    return captured


def test_single_file_input_is_one_frame(monkeypatch, captured_run, tmp_path):
    frame = tmp_path / "only.tif"
    frame.write_bytes(b"x")
    _run_main(monkeypatch, [str(STACK_YAML), "--input", f"fnames={frame}"])
    assert captured_run["inputs"] == {"fnames": [str(frame)]}


# ── --config and --route validation ────────────────────────────────────────

@pytest.mark.parametrize("raw, declared_type, expected", [
    ("true", "bool", True), ("YES", "bool", True), ("off", "bool", False),
    ("0", "bool", False), ("null", "float", None), ("null", "str", None),
    ("1.5", "float", 1.5), ("[1, 2]", "list", [1, 2]), ("text", "str", "text")])
def test_coerce_value(raw, declared_type, expected):
    value = launcher._coerce_value(raw, declared_type)
    assert value == expected and type(value) is type(expected)


@pytest.mark.parametrize("args, message", [
    (["--config", "int_weight=ture"], "int_weight"),
    (["--config", "jpg_quality=high"], "jpg_quality"),
    (["--route", "xx=mean"], "未知路线 'xx'"),
    (["--route", "stacker=foo"], "foo"),
    (["--inspect", "--route", "stacker=foo"], "foo"),
])
def test_bad_option_is_a_short_error(monkeypatch, captured_run, log_env, capsys,
                                     args, message):
    with pytest.raises(SystemExit) as excinfo:
        _run_main(monkeypatch, [str(STACK_YAML), "--input", "fnames=a.tif", *args])
    assert excinfo.value.code == 1 and "configs" not in captured_run
    log = log_env.read_text(encoding="utf-8")
    assert message in log and "Traceback" not in log


# ── --preflight callback factory ───────────────────────────────────────────

def _check_result() -> CheckResult:
    return CheckResult(check_name="资源检查",
                       issues=[PreflightIssue(severity="warning",
                                              code="resource.ram",
                                              message="RAM 不足")])


@pytest.mark.parametrize("mode", ["apply", "ignore", "abort"])
def test_fixed_preflight_callback_returns_requested_action(mode):
    callback = launcher._make_preflight_callback(mode)
    assert callback(_check_result()) == mode


def test_ask_preflight_callback_stays_interactive():
    assert launcher._make_preflight_callback("ask") is launcher._cli_preflight_callback


# ── exit codes ─────────────────────────────────────────────────────────────

def _run_main(monkeypatch, argv: list[str]):
    monkeypatch.setattr(sys, "argv", ["launcher.py", *argv])
    launcher.main()


def test_main_exits_two_when_preflight_aborts(monkeypatch, log_env):
    def _abort(*args, **kwargs):
        raise PreflightAbortError("用户中止预检，执行已取消。")

    monkeypatch.setattr(launcher, "run_from_yaml", _abort)
    with pytest.raises(SystemExit) as excinfo:
        _run_main(monkeypatch, [str(STACK_YAML),
                                "--input", "fnames=a.tif",
                                "--preflight", "abort"])
    assert excinfo.value.code == 2


def test_apply_reports_the_problem_it_cannot_fix(monkeypatch, log_env, tmp_path):
    frame = tmp_path / "frame.png"
    assert cv2.imwrite(str(frame), np.zeros((8, 8, 3), np.uint8))
    with pytest.raises(SystemExit) as excinfo:
        _run_main(monkeypatch, [
            str(STACK_YAML.with_name("startrail.meta.yaml")),
            "--input", f"fnames=@{_list_file(tmp_path, frame)}",
            "--config", "enable_satellite_clean=true",
            "--config", "sat_camera_mode=manual",
            "--config", f"output_filename={tmp_path / 'out.tif'}",
            "--preflight", "apply", "--no-progress"])
    assert excinfo.value.code == 2
    last = log_env.read_text(encoding="utf-8").splitlines()[-1]
    assert "预检中止" in last and "焦距" in last and "用户中止" not in last


def _list_file(folder, *paths):
    target = folder / "list.txt"
    target.write_text("\n".join(map(str, paths)), encoding="utf-8")
    return target


def test_main_exits_one_on_dag_execution_error(monkeypatch, log_env):
    def _fail(*args, **kwargs):
        raise DAGExecutionError(RuntimeError("boom"), "stacker",
                                [("stacker", RuntimeError("boom"))], [])

    monkeypatch.setattr(launcher, "run_from_yaml", _fail)
    with pytest.raises(SystemExit) as excinfo:
        _run_main(monkeypatch, [str(STACK_YAML), "--input", "fnames=a.tif"])
    assert excinfo.value.code == 1


def test_main_passes_progress_and_preflight_to_pipeline(monkeypatch, log_env):
    captured: dict[str, object] = {}

    async def _capture(*args, **kwargs):
        captured.update(kwargs)
        return {}

    monkeypatch.setattr(launcher, "run_from_yaml", _capture)
    _run_main(monkeypatch, [str(STACK_YAML), "--input", "fnames=a.tif",
                            "--no-progress", "--preflight", "ignore"])
    assert captured["progress"] is False
    assert captured["preflight_callback"](_check_result()) == "ignore"


# ── printed log path ───────────────────────────────────────────────────────

def test_default_log_path_is_printed_when_flag_missing(monkeypatch, log_env,
                                                       capsys):
    _run_main(monkeypatch, [str(STACK_YAML), "--inspect"])
    out = capsys.readouterr().out
    assert out.count("[Launcher] log file:") == 1
    assert str(log_env) in out
    assert log_env.is_file()
    assert log_env.stat().st_size > 0


def test_log_path_supports_nested_directories(monkeypatch, log_env, capsys,
                                              tmp_path):
    custom = tmp_path / "deep" / "dir" / "run.log"
    _run_main(monkeypatch, [str(STACK_YAML), "--inspect",
                            "--log-path", str(custom)])
    out = capsys.readouterr().out
    assert out.count("[Launcher] log file:") == 1
    assert str(custom) in out
    assert custom.is_file()
    assert custom.stat().st_size > 0


# ── log_level setting ──────────────────────────────────────────────────────

@pytest.mark.parametrize("level, flags, expected", [
    (None, [], ["DEBUG", "INFO", "WARNING"]),
    ("INFO", [], ["INFO", "WARNING"]),
    ("warning", [], ["WARNING"]),
    ("WARNING", ["--debug"], ["DEBUG", "INFO", "WARNING"]),
    ("LOUD", [], ["DEBUG", "INFO", "WARNING"]),  # hand-edited typo
])
def test_log_level_setting_limits_the_log_file(monkeypatch, log_env, level, flags,
                                               expected):
    monkeypatch.setattr("hoshicore.engine.wiring._read_raw_settings",
                        lambda path=None: {"log_level": {
                            "enabled": level is not None, "value": level}})

    def emit(logger):
        for name in ("DEBUG", "INFO", "WARNING"):
            logger.log(name, f"probe-{name}")

    monkeypatch.setattr(launcher, "log_runtime_components", emit)
    _run_main(monkeypatch, [str(STACK_YAML), "--inspect", *flags])
    log = log_env.read_text(encoding="utf-8")
    assert [name for name in ("DEBUG", "INFO", "WARNING")
            if f"probe-{name}" in log] == expected


def test_nikon_sony_raw_cli_directory_uses_only_image_files(tmp_path):
    from hoshicore.component.utils import is_support_format

    names = ['夜空.NeF', '二.NRW', 'a.ARW', 'b.sRf', 'c.Sr2', 'd.aRq', 'a2.ARW', 'a10.ARW']
    for name in names + ['._a0.NRW', 'NRW', '.NEF', 'a.ARW.xmp', 'test.nrw.bak', 'b.sr22', 'x.srf~']:
        (tmp_path / name).touch()
    (tmp_path / 'folder.NEF').mkdir()
    assert launcher._resolve_input_value(str(tmp_path)) == sorted(str(tmp_path / n) for n in names)
    assert all(is_support_format(tmp_path / n) for n in names)
    assert not is_support_format('NEF')
