"""命令行、MCP 和其他调用方共用的服务层：参数解析、检查、执行和任务管理。

launcher.py 的子命令和 mcp_server.py 只负责收发，行为都在这里。
失败一律抛出 ServiceError，错误代码与退出码见 EXIT_CODES。
"""
from __future__ import annotations

import asyncio
import difflib
import fnmatch
import glob
import json
import math
import os
import platform
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from typing import Any, Callable, Iterable

import numpy as np
import psutil
import yaml
from loguru import logger

from .ai_protocol import EXIT_CODES, SCHEMA_VERSION, ServiceError, envelope, recent_jobs
from .frame_review import review_frames
from .review_advice import review_page
from ..component.exif import CommonExifTags, _parse_rational, read_exif_data
from ..component.image_io import UnreadableImagesError, load_img, scan_all_exif
from ..component.photoshop import resolve_photoshop
from ..component.progress import EventTracker
from ..component.runtime_diagnostics import (get_runtime_components_report,
                                             probe_external_components)
from ..component.utils import (_EXE_ROOT, RAW_SUFFIX, VERSION, is_support_format,
                               user_config_dir)
from ..component.video_io import probe_ffmpeg
from ..ops.image_saver import IMAGE_SUFFIXES, validate_output_template
from ..wcs_preview import offline_preview
from ..services import create_service_registry
from ..services.segmentation import segmentation_settings
from .executor import DAGExecutionError
from .inspect import (InspectResult, OutputDoc, ParamDoc, WorkflowDoc,
                      builtin_workflows, condition_matches, describe_workflow,
                      request_schema)
from .meta import MetaResolveError
from .output_presets import (IMAGE_FORMAT_PRESETS, detect_format_by_path,
                             existing_sequence_outputs)
from .preflight import PreflightAbortError, run_preflight_checks
from .wiring import (_BUILTIN_DAG_DIR, _DEFAULT_SETTINGS_PATH,
                     _USER_SETTINGS_PATH, _load_default_settings,
                     _read_raw_settings, compile_pipeline, run_from_yaml,
                     save_settings)
from .yaml_loader import load_ui_yaml

# ── 旧命令行用法的参数解析（原在 launcher.py）────────────────────────────────

def _coerce_value(raw: str, declared_type: str | None) -> object:
    """把命令行字符串转成声明的类型；``null`` 表示空值。"""
    if raw == "null":
        return None
    if declared_type == "bool":
        lowered = raw.lower()
        if lowered in ("true", "1", "yes", "on"):
            return True
        if lowered in ("false", "0", "no", "off"):
            return False
        raise ValueError(f"应为 true 或 false，得到 {raw!r}")
    if declared_type == "int":
        try:
            return int(raw)
        except ValueError:
            raise ValueError(f"应为整数，得到 {raw!r}") from None
    if declared_type == "float":
        try:
            return float(raw)
        except ValueError:
            raise ValueError(f"应为数字，得到 {raw!r}") from None
    if declared_type in ("dict", "list"):
        return json.loads(raw)
    return raw


def _resolve_config_overrides(
    raw_overrides: dict[str, str],
    inspect_result: InspectResult,
) -> dict[str, object]:
    """Resolve CLI config names and coerce their values.

    Route configs accept either their full dotted name or a leaf name when
    that leaf is unique among the currently selected routes. Unknown and
    ambiguous names are rejected so a typo cannot silently use a default.
    """
    configs = {c.name: c for c in inspect_result.configs}
    route_configs = {c.name: c for c in inspect_result.route_configs}
    runtime_config_types: dict[str, str | None] = {}
    for name, entry in _read_raw_settings().items():
        if name == "output_format" or not isinstance(entry, dict):
            continue
        value = entry.get("value")
        value_type = type(value).__name__ if value is not None else None
        runtime_config_types[name] = value_type
    route_config_leaves: dict[str, list[str]] = {}
    for full_name in route_configs:
        leaf = full_name.rsplit(".", 1)[-1]
        route_config_leaves.setdefault(leaf, []).append(full_name)

    resolved: dict[str, object] = {}
    for supplied_name, raw_value in raw_overrides.items():
        if supplied_name in configs:
            target_name = supplied_name
            declared_type = configs[supplied_name].type
        elif supplied_name in route_configs:
            target_name = supplied_name
            declared_type = route_configs[supplied_name].type
        elif supplied_name in runtime_config_types:
            target_name = supplied_name
            declared_type = runtime_config_types[supplied_name]
        else:
            matches = route_config_leaves.get(supplied_name, [])
            if len(matches) == 1:
                target_name = matches[0]
                declared_type = route_configs[target_name].type
            elif len(matches) > 1:
                choices = ", ".join(matches)
                raise ValueError(
                    f"配置项 '{supplied_name}' 有歧义，请使用完整名称：{choices}")
            else:
                known = sorted([
                    *configs, *route_configs, *runtime_config_types])
                hint = f" 可用配置项：{', '.join(known)}" if known else ""
                raise ValueError(f"未知配置项 '{supplied_name}'。{hint}")
        try:
            resolved[target_name] = _coerce_value(raw_value, declared_type)
        except ValueError as error:
            raise ValueError(f"配置项 '{supplied_name}' 的值无效：{error}") from error
    return resolved


def _dir_to_file_list(dir_path: str) -> list[str]:
    """List supported image files in a directory, sorted."""
    with os.scandir(dir_path) as entries:
        return sorted(entry.path for entry in entries
                      if not entry.name.startswith("._") and is_support_format(entry.name)
                      and entry.is_file())


def _read_input_list_file(list_path: str) -> list[str]:
    """Read a newline-separated input path list (UTF-8; blank/# lines ignored)."""
    with open(list_path, "r", encoding="utf-8-sig") as handle:
        entries = []
        for raw_line in handle:
            line = raw_line.strip()
            if line and not line.startswith("#"):
                entries.append(line)
    return entries


def _resolve_input_value(value: str) -> object:
    """Resolve a single --input VALUE into the launcher's input payload.

    Supported forms, first match wins:
        ``@<file>``    newline-separated path list, e.g. ``@E:/tmp/lights.txt``
        ``<dir>``      existing directory expanded to sorted supported files
        ``[...]``      JSON array of paths, e.g. ``["a.tif","b.tif"]``
        anything else  passed through unchanged (backward compatible)
    """
    if value.startswith("@"):
        list_path = value[1:]
        if not os.path.isfile(list_path):
            raise ValueError(f"输入清单文件不存在：{list_path}")
        return _read_input_list_file(list_path)
    if os.path.isdir(value):
        return _dir_to_file_list(value)
    if value.startswith("["):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return value
        if isinstance(parsed, list):
            return [str(item) for item in parsed]
    return value


def _check_route_names(route_choices: dict[str, str],
                       inspect_result: InspectResult) -> None:
    """拒绝流程里不存在的路线名，避免拼错后悄悄使用默认路线。"""
    known = [route.name for route in inspect_result.routes]
    for name in route_choices:
        if name not in known:
            raise ValueError(
                f"未知路线 '{name}'。可用路线：{', '.join(known) or '无'}")


# ── 错误 ────────────────────────────────────────────────────────────────────

_MAX_LISTED = 20


def _warning(code: str, message: str, **details) -> dict[str, Any]:
    return {"code": code, "message": message, **details}


def _shorten(items: list[Any]) -> dict[str, Any]:
    """长列表只返回开头若干项和总数，避免结果过长。"""
    return {"count": len(items), "items": items[:_MAX_LISTED]}


# ── 路径限制 ─────────────────────────────────────────────────────────────────

class PathPolicy:
    """可读写目录的白名单；roots 为空表示不限制。"""

    def __init__(self, roots: Iterable[str | os.PathLike] | None = None):
        self.roots = [os.path.realpath(root) for root in roots or ()]

    @classmethod
    def from_environment(cls, roots: Iterable[str] = ()) -> "PathPolicy":
        roots = list(roots) or [
            part for part in os.environ.get("HNW_ALLOWED_ROOTS", "").split(os.pathsep)
            if part]
        for root in roots:
            if not os.path.isdir(root):
                raise ServiceError("INPUT_NOT_FOUND", f"允许目录不存在：{root}",
                                   field="allow_root")
        return cls(roots)

    def check(self, path: str, field: str | None = None) -> str:
        """返回绝对路径；解析符号链接和 .. 之后不在允许目录内则报错。"""
        path = os.path.abspath(os.path.expanduser(path))
        if self.roots:
            real = os.path.normcase(os.path.realpath(path))
            for root in self.roots:
                try:
                    if os.path.commonpath([real, os.path.normcase(root)]) == os.path.normcase(root):
                        return path
                except ValueError:  # different Windows drives
                    continue
            raise ServiceError(
                "PATH_NOT_ALLOWED", f"路径不在允许的目录内：{path}", field=field,
                hint="改用允许目录内的路径；允许范围只能由用户在启动时设置",
                details={"allowed_roots": self.roots})
        return path


# ── 输入 ────────────────────────────────────────────────────────────────────

def _natural_key(path: str) -> list[Any]:
    # A leading marker keeps numbers and text comparable at the same position.
    return [(0, int(part)) if part.isdigit() else (1, part.lower())
            for part in re.split(r"(\d+)", path) if part]


def resolve_images(source: Any, policy: PathPolicy, field: str) -> list[str]:
    """把请求里的一项输入展开成绝对路径列表。支持的写法见 request_schema。"""
    limit = None
    if isinstance(source, str):
        if source.startswith("@"):
            source = {"list_file": source[1:]}
        elif source.startswith("[") and (policy.roots or not os.path.exists(source)):
            try:
                source = json.loads(source)
            except ValueError as error:
                raise ServiceError("INVALID_VALUE", f"不是有效的 JSON 数组：{error}",
                                   field=field) from error
        elif os.path.isdir(policy.check(source, field)):
            source = {"dir": source}
        else:
            source = [source]
    if isinstance(source, dict):
        unknown = set(source) - {"dir", "pattern", "recursive", "glob", "list_file", "limit"}
        origins = [key for key in ("dir", "glob", "list_file") if source.get(key)]
        if unknown or len(origins) != 1:
            raise ServiceError(
                "INVALID_VALUE", "输入对象须且只能包含 dir、glob、list_file 之一"
                + (f"；未知字段：{', '.join(sorted(unknown))}" if unknown else ""),
                field=field)
        if any(key in source and "dir" not in origins for key in ("pattern", "recursive")):
            raise ServiceError("INVALID_VALUE", "pattern 和 recursive 只能与 dir 同用",
                               field=field)
        if any(not isinstance(source[key], str) for key in (*origins, "pattern") if key in source):
            raise ServiceError("INVALID_VALUE", "dir、glob、list_file、pattern 应为字符串",
                               field=field)
        if not isinstance(source.get("recursive", False), bool):
            raise ServiceError("INVALID_VALUE", "recursive 应为 true 或 false", field=field)
        limit = source.get("limit")
        if limit is not None and (not isinstance(limit, int) or isinstance(limit, bool)
                                  or limit < 1):
            raise ServiceError("INVALID_VALUE", "limit 应为正整数", field=field)
        if "list_file" in origins:
            files = _list_file_entries(source["list_file"], policy, field)
        else:
            files = _expand_directory(source, policy, field)
    elif isinstance(source, list):
        if not all(isinstance(item, str) and item for item in source):
            raise ServiceError("INVALID_VALUE", "图片列表的每一项都应为路径字符串", field=field)
        files = source
    else:
        raise ServiceError("INVALID_VALUE", "输入应为路径、路径列表或对象", field=field)

    files = [policy.check(path, field) for path in files[:limit]]
    if not files:
        raise ServiceError("INPUT_EMPTY", "没有找到支持的图片", field=field,
                           hint="检查目录和通配符；目录默认不包含子目录")
    missing = [path for path in files if not os.path.isfile(path)]
    if missing:
        raise ServiceError("INPUT_NOT_FOUND", f"{len(missing)} 个文件不存在，例如 {missing[0]}",
                           field=field, details={"files": _shorten(missing)})
    unsupported = [path for path in files if not is_support_format(path)]
    if unsupported:
        raise ServiceError("INPUT_UNREADABLE", f"不支持的图片格式：{unsupported[0]}",
                           field=field, details={"files": _shorten(unsupported)})
    return files


def _list_file_entries(path: str, policy: PathPolicy, field: str) -> list[str]:
    path = policy.check(path, field)
    if not os.path.isfile(path):
        raise ServiceError("INPUT_NOT_FOUND", f"输入清单文件不存在：{path}", field=field)
    try:
        return _read_input_list_file(path)
    except UnicodeDecodeError as error:
        raise ServiceError("INPUT_UNREADABLE", f"输入清单文件不是 UTF-8 编码：{path}",
                           field=field) from error


def _expand_directory(source: dict[str, Any], policy: PathPolicy, field: str) -> list[str]:
    if "glob" in source:
        pattern = os.path.abspath(os.path.expanduser(source["glob"]))
        # Check the fixed part first so a wildcard cannot probe other folders.
        policy.check(re.split(r"[*?\[]", pattern, maxsplit=1)[0] or pattern, field)
        found = glob.iglob(pattern, recursive=True)
    else:
        root = policy.check(source["dir"], field)
        if not os.path.isdir(root):
            raise ServiceError("INPUT_NOT_FOUND", f"目录不存在：{root}", field=field)
        pattern = source.get("pattern", "*")
        if source.get("recursive"):
            found = (os.path.join(folder, name)
                     for folder, _, names in os.walk(root) for name in names)
        else:
            found = (os.path.join(root, name) for name in os.listdir(root))
        found = (path for path in found
                 if fnmatch.fnmatch(os.path.basename(path), pattern))
    # macOS writes "._name.jpg" resource forks next to images on external disks.
    return sorted((path for path in found if is_support_format(path)
                   and not os.path.basename(path).startswith("._")
                   and os.path.isfile(policy.check(path, field))), key=_natural_key)


def inspect_images(files: list[str], *, deep: bool = False,
                   raw_backend: str = "native") -> tuple[dict[str, Any], list[str]]:
    """检查一组图片：能否读取、格式与尺寸是否一致、抽样 EXIF。

    返回 (报告, 读不了的文件)。默认只读文件头；deep=True 完整解码每一帧。
    """
    failures: dict[str, str] = {}
    try:
        report = scan_all_exif(files, raw_backend=raw_backend)
    except UnreadableImagesError as error:
        failures.update((path, str(reason)) for path, reason in error.failures)
        readable = [path for path in files if path not in failures]
        report = scan_all_exif(readable, raw_backend=raw_backend) if readable else []
    if deep:
        candidates = [path for path in files if path not in failures]
        if raw_backend == "photoshop":
            candidates = [path for path in candidates if not _is_raw(path)]
        with ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
            decoded = pool.map(lambda path: load_img(path) is not None, candidates)
            failures.update((path, "无法解码") for path, ok in zip(candidates, decoded)
                            if not ok)

    consistency = {}
    for item in report:
        others = item["other_fname_list"] or []
        consistency[item["attr_name"]] = {
            "main": item["mode_attr"],
            "others": [{"value": value, "count": count}
                       for value, count in item["other_dist"]],
            "other_files": _shorten(others)}
    readable = [path for path in files if path not in failures]
    return {
        "count": len(files), "first": files[0], "last": files[-1],
        "unreadable": _shorten([{"file": path, "reason": reason}
                                for path, reason in failures.items()]),
        "consistency": consistency, "exif": _sample_exif(readable),
        "deep": deep}, [path for path in files if path in failures]


def _is_raw(path: str) -> bool:
    return Path(path).suffix[1:].lower() in RAW_SUFFIX


def _sample_exif(files: list[str], count: int = 5) -> dict[str, Any]:
    # Reading EXIF loads the whole file, so sample evenly instead of every frame.
    step = max(1, (len(files) - 1) // max(1, count - 1))
    picked = files[::step][:count]
    values: dict[str, set] = {"focal_length_mm": set(), "exposure_s": set(), "iso": set()}
    tags = {"focal_length_mm": CommonExifTags.FocalLength,
            "exposure_s": CommonExifTags.ExposureTime,
            "iso": CommonExifTags.ISOSpeedRatings}
    for path in picked:
        data = read_exif_data(path)
        for key, tag in tags.items():
            value = _parse_rational(data.get_exif(tag)) if data else None
            if value is not None:
                values[key].add(round(value, 6))
    return {"sampled": len(picked), **{key: sorted(found) for key, found in values.items()}}


# ── 请求 ────────────────────────────────────────────────────────────────────

@dataclass
class Request:
    """校验过的运行请求。configs 只含显式给出的参数，路径均为绝对路径。"""
    doc: WorkflowDoc
    inputs: dict[str, list[str]]
    configs: dict[str, Any]
    warnings: list[dict[str, Any]] = field(default_factory=list)
    allow_programs: bool = True
    workflow_sha256: str | None = None

    @property
    def routes(self) -> dict[str, str]:
        return self.doc.chosen_routes

    def effective(self, name: str) -> Any:
        if name in self.configs:
            return self.configs[name]
        param = self.doc.param(name)
        return param.default if param else None

    def condition_values(self) -> dict[str, Any]:
        return {**{param.name: self.effective(param.name) for param in self.doc.params},
                **self.routes}

    def enabled_outputs(self) -> list[OutputDoc]:
        return [output for output in self.doc.outputs
                if self.effective(output.key)
                and (output.enable_key is None or self.effective(output.enable_key))
                and (output.kind != "data" or self._is_required(output.key))]

    def _is_required(self, name: str) -> bool:
        param = self.doc.param(name)
        return param.required or bool(
            param.required_when
            and condition_matches(param.required_when, self.condition_values()))

    def to_json(self) -> dict[str, Any]:
        return {"workflow": self.doc.name, "inputs": self.inputs,
                "routes": self.routes, "configs": self.configs}


def find_workflow(name: str | None, workflow_file: str | None = None,
                  policy: PathPolicy | None = None) -> Path:
    if workflow_file:
        path = Path((policy or PathPolicy()).check(workflow_file, "workflow_file"))
        if not path.is_file():
            raise ServiceError("UNKNOWN_WORKFLOW", f"流程文件不存在：{path}",
                               field="workflow_file")
        return path
    available = builtin_workflows()
    if name is not None and not isinstance(name, str):
        raise ServiceError("USAGE", "workflow 应为字符串", field="workflow")
    if not name:
        raise ServiceError("MISSING_PARAM", "未指定流程", field="workflow",
                           hint=f"可用流程：{', '.join(available)}")
    if name not in available:
        raise ServiceError("UNKNOWN_WORKFLOW", f"没有流程 '{name}'", field="workflow",
                           hint=f"可用流程：{', '.join(available)}。"
                                "自定义流程文件请用 --workflow-file")
    return available[name]


def load_workflow(name: str | None, routes: dict[str, str] | None = None, *,
                  workflow_file: str | None = None, policy: PathPolicy | None = None,
                  all_routes: bool = False) -> WorkflowDoc:
    path = find_workflow(name, workflow_file, policy)
    try:
        return describe_workflow(path, routes, all_routes=all_routes)
    except MetaResolveError as error:
        raise ServiceError("INVALID_ROUTE", str(error), field="routes") from error
    except (ValueError, yaml.YAMLError) as error:
        raise ServiceError("UNKNOWN_WORKFLOW", f"流程文件无效：{error}",
                           field="workflow_file") from error


def build_request(raw: dict[str, Any], policy: PathPolicy | None = None, *,
                  workflow_file: str | None = None,
                  from_cli: Iterable[str] = (),
                  allow_programs: bool = True) -> Request:
    """校验请求并解析全部路径。

    from_cli 列出以字符串形式来自 --config 的参数名，其中 ``null`` 表示空值。
    allow_programs=False 时拒绝设置会被当作程序启动的路径（MCP 使用）。
    """
    policy = policy or PathPolicy()
    if not isinstance(raw, dict):
        raise ServiceError("USAGE", "请求应为 JSON 对象")
    unknown = set(raw) - {"workflow", "inputs", "routes", "configs"}
    if unknown:
        raise ServiceError(
            "USAGE", f"请求中有未知字段：{', '.join(sorted(unknown))}",
            hint="只能使用 workflow、inputs、routes、configs")
    for key in ("inputs", "routes", "configs"):
        if key in raw and not isinstance(raw[key], dict):
            raise ServiceError("USAGE", f"{key} 应为对象", field=key)
    routes = raw.get("routes") or {}
    for name, option in routes.items():
        if not isinstance(option, str):
            raise ServiceError("INVALID_ROUTE", "路线选项应为字符串", field=f"routes.{name}")
    digest = None
    if workflow_file:
        path = find_workflow(None, workflow_file, policy)
        digest = sha256(path.read_bytes()).hexdigest()
    doc = load_workflow(raw.get("workflow"), routes, workflow_file=workflow_file,
                        policy=policy)

    configs: dict[str, Any] = {}
    for supplied, value in (raw.get("configs") or {}).items():
        param = _find_param(doc, supplied)
        location = f"configs.{param.name}"
        if param.name in configs:
            raise ServiceError("INVALID_VALUE", f"参数 {param.name} 给了两次", field=location)
        if param.path_role == "program" and not allow_programs:
            raise ServiceError("PATH_NOT_ALLOWED", f"{param.name} 只能由用户在程序设置中指定",
                               field=location)
        value = check_value(param, value, location, text=supplied in from_cli)
        if param.path_role and isinstance(value, str) and value:
            value = policy.check(value, location)
        if doc.path in builtin_workflows().values() and value is not None:
            if param.name.endswith("pair_offsets") and not all(type(v) is int and v > 0 for v in value):
                raise ServiceError("INVALID_VALUE", "帧间隔必须为正整数", field=location)
            if param.name == "distortion" and (len(value) not in (2, 4, 5) or any(
                    type(v) not in (int, float) or not math.isfinite(v) for v in value)):
                raise ServiceError("INVALID_VALUE", "畸变需要 2、4 或 5 个有限数值", field=location)
            if param.name == "loader_configs":
                if value.get("on_read_error", "skip") not in ("skip", "error"):
                    raise ServiceError("INVALID_VALUE", "读取错误策略必须为 skip 或 error", field=location)
                if value.keys() - {"on_read_error"} and not allow_programs:
                    raise ServiceError("UNKNOWN_PARAM", "文件加载器只接受 on_read_error", field=location)
            if param.name == "loader_type" and not allow_programs and value != "img_file_list":
                raise ServiceError("INVALID_VALUE", "文件工作流仅支持 img_file_list", field=location)
        configs[param.name] = value

    known_inputs = {item.name: item for item in doc.inputs}
    inputs = {}
    for name, source in (raw.get("inputs") or {}).items():
        if name not in known_inputs:
            raise ServiceError("UNKNOWN_PARAM", f"流程 {doc.name} 没有输入 '{name}'",
                               field=f"inputs.{name}",
                               hint=f"可用输入：{', '.join(known_inputs)}")
        if source is not None:
            inputs[name] = resolve_images(source, policy, f"inputs.{name}")
    for item in doc.inputs:
        if item.required and item.name not in inputs:
            raise ServiceError("MISSING_PARAM", f"缺少输入 '{item.name}'",
                               field=f"inputs.{item.name}")

    request = Request(doc, inputs, configs, allow_programs=allow_programs, workflow_sha256=digest)
    _check_dependencies(request, policy)
    return request


def _find_param(doc: WorkflowDoc, name: str) -> ParamDoc:
    """按全名查找；路线参数可只写末段，前提是在所选路线中唯一。"""
    param = doc.param(name)
    if param is not None:
        return param
    matches = [p for p in doc.params if p.name.rsplit(".", 1)[-1] == name]
    if len(matches) == 1:
        return matches[0]
    if matches:
        raise ServiceError("UNKNOWN_PARAM", f"参数 '{name}' 有歧义", field=f"configs.{name}",
                           hint=f"请写全名：{', '.join(p.name for p in matches)}")
    close = difflib.get_close_matches(name, [p.name for p in doc.params], 3, 0.5)
    parts = name.split(".")
    route = next((r for r in doc.routes if r.name == parts[0]), None)
    if len(parts) == 3 and route and parts[1] in route.options:
        hint = f"该参数属于路线选项 {parts[0]}={parts[1]}，当前为 {doc.chosen_routes[parts[0]]}"
    else:
        hint = (f"是否想用：{', '.join(close)}？" if close else "") + \
            f"用 schema {doc.name} --all 查看全部参数"
    raise ServiceError("UNKNOWN_PARAM", f"流程 {doc.name} 没有参数 '{name}'",
                       field=f"configs.{name}", hint=hint)


def check_value(param: ParamDoc, value: Any, location: str, *, text: bool = False) -> Any:
    """检查类型、范围和选项，返回转换后的值。text 表示值来自命令行字符串。"""
    def invalid(message):
        return ServiceError("INVALID_VALUE", f"{param.name} {message}", field=location)

    if isinstance(value, str) and (text or param.type != "str"):
        try:
            value = _coerce_value(value, param.type)
        except ValueError as error:
            raise invalid(str(error)) from error
    if value is None:
        if not param.nullable:
            raise invalid("不能为空值")
        return None
    expected = {"str": str, "bool": bool, "int": int, "float": (int, float),
                "list": list, "dict": dict}.get(param.type, object)
    if param.type == "int" and isinstance(value, float) and value.is_integer():
        value = int(value)
    if not isinstance(value, expected) or (
            isinstance(value, bool) and param.type in ("int", "float")):
        raise invalid(f"类型应为 {param.type}，得到 {value!r}")
    if param.type == "float" and not math.isfinite(value):
        raise invalid("必须是有限的数")
    if param.options is not None and value not in [option for option, _ in param.options]:
        raise invalid(f"应为 {'、'.join(str(o) for o, _ in param.options)} 之一，得到 {value!r}")
    if param.type in ("int", "float"):
        if param.minimum is not None and value < param.minimum:
            raise invalid(f"不能小于 {param.minimum}，得到 {value}")
        if param.maximum is not None and value > param.maximum:
            raise invalid(f"不能大于 {param.maximum}，得到 {value}")
        if (param.type == "int" and param.step and param.step > 1
                and param.minimum is not None and (value - param.minimum) % param.step):
            raise invalid(f"应为 {param.minimum}、{param.minimum + param.step}、"
                          f"{param.minimum + 2 * param.step} … 这样的值，得到 {value}")
    return value


def _check_dependencies(request: Request, policy: PathPolicy) -> None:
    doc, values = request.doc, request.condition_values()
    for param in doc.params:
        value = values[param.name]
        location = f"configs.{param.name}"
        if value in (None, "") and request._is_required(param.name):
            reason = ("" if param.required else "（当前设置下必填）")
            switch = next((o.enable_key for o in doc.outputs
                           if o.key == param.name and o.enable_key), None)
            raise ServiceError(
                "MISSING_PARAM", f"缺少参数 {param.name}{reason}", field=location,
                hint=f"不需要这项输出时把 {switch} 设为 false" if switch
                else param.description or None)
        if param.name in request.configs and param.active_when and not condition_matches(
                param.active_when, values):
            request.warnings.append(_warning(
                "PARAM_INACTIVE", f"{param.name} 在当前设置下不起作用",
                field=location, active_when=param.active_when))
        if param.path_role == "input_file" and value:
            if not os.path.isfile(value):
                raise ServiceError("INPUT_NOT_FOUND", f"{param.name} 指向的文件不存在：{value}",
                                   field=location)
            if not is_support_format(value):
                raise ServiceError("INPUT_UNREADABLE", f"{param.name} 不是支持的图片格式：{value}",
                                   field=location)
        if param.path_role == "directory" and param.name in request.configs and value \
                and not os.path.isdir(value):
            raise ServiceError("INPUT_NOT_FOUND", f"{param.name} 指向的目录不存在：{value}",
                               field=location)

    switches = [output.enable_key for output in doc.outputs if output.enable_key]
    if switches and not any(values.get(key) for key in switches):
        raise ServiceError("MISSING_PARAM", "至少要开启一种输出",
                           field=f"configs.{switches[0]}",
                           hint=f"把 {' 或 '.join(switches)} 设为 true")
    for output in doc.outputs:
        if (output.enable_key and not values.get(output.enable_key)
                and request.configs.get(output.key)):
            request.warnings.append(_warning(
                "PARAM_INACTIVE", f"{output.enable_key} 为 false，不会写 {output.key}",
                field=f"configs.{output.key}"))
    for output in request.enabled_outputs():
        _check_output_format(request, output)


def _check_output_format(request: Request, output: OutputDoc) -> None:
    location = f"configs.{output.key}"
    target = request.effective(output.key)
    if output.kind == "video":
        if not target.lower().endswith((".mp4", ".avi")):
            raise ServiceError("INVALID_VALUE", "视频输出应为 .mp4 或 .avi 文件", field=location)
        return
    if output.kind == "data":
        return
    if output.kind == "sequence":
        template = request.effective(output.template_key) if output.template_key else "frame.png"
        location = f"configs.{output.template_key}"
        if os.path.basename(template) != template:
            raise ServiceError("INVALID_VALUE", "文件名模板不能包含目录", field=location)
        try:
            target = validate_output_template(
                template, has_frame_index="{frame_index" in template)
        except ValueError as error:
            raise ServiceError("INVALID_VALUE", str(error), field=location) from error
    image_format = detect_format_by_path(target)
    if image_format is None:
        raise ServiceError(
            "INVALID_VALUE", f"不支持的输出格式：{target}", field=location,
            hint=f"可用扩展名：{'、'.join(IMAGE_SUFFIXES)}")
    if output.dtype_key:
        dtype = request.effective(output.dtype_key)
        allowed = IMAGE_FORMAT_PRESETS[image_format]["allowed_dtypes"]
        if dtype and dtype not in allowed:
            if image_format != "JPG":
                raise ServiceError(
                    "INVALID_VALUE", f"{image_format} 不支持 {dtype}",
                    field=f"configs.{output.dtype_key}", hint=f"可用：{'、'.join(allowed)}")
            if output.dtype_key in request.configs:
                request.warnings.append(_warning(
                    "JPG_8BIT", f"JPG 只能保存 8 位，忽略 {output.dtype_key}={dtype}"))


# ── 输出 ────────────────────────────────────────────────────────────────────

def _file_identity(path: str) -> Any:
    try:
        stat = os.stat(path)
    except OSError:
        return os.path.normcase(os.path.realpath(path))
    # Some network file systems report inode 0 for every file.
    return ((stat.st_dev, stat.st_ino) if stat.st_ino
            else os.path.normcase(os.path.realpath(path)))


def planned_outputs(request: Request, *, overwrite: bool = False,
                    mkdir: bool = False) -> tuple[list[dict[str, Any]], list[ServiceError]]:
    """列出将要写的文件，以及阻止写入的问题。不创建任何目录或文件。"""
    protected = {_file_identity(path) for files in request.inputs.values() for path in files}
    protected |= {_file_identity(request.effective(param.name)) for param in request.doc.params
                  if param.path_role == "input_file" and request.effective(param.name)}
    planned, problems = [], []
    for output in request.enabled_outputs():
        path, location = request.effective(output.key), f"configs.{output.key}"
        entry = {"key": output.key, "kind": output.kind, "path": path}
        if output.kind == "sequence":
            template = (request.effective(output.template_key) if output.template_key
                        else "frame.png")
            existing = existing_sequence_outputs(path, template)
            entry.update(template=template, existing=_shorten(existing))
            folder = path
        else:
            existing = [path] if os.path.lexists(path) else []
            entry["exists"] = bool(existing)
            folder = os.path.dirname(path)
        planned.append(entry)
        clash = [item for item in existing if _file_identity(item) in protected]
        if clash:
            problems.append(ServiceError(
                "OUTPUT_IS_INPUT", f"输出会覆盖输入文件：{clash[0]}", field=location,
                hint="换一个输出位置；输入文件任何情况下都不会被覆盖"))
        elif output.kind != "sequence" and os.path.isdir(path):
            problems.append(ServiceError("INVALID_VALUE", f"输出路径是一个目录：{path}",
                                         field=location))
        elif existing and not overwrite:
            problems.append(ServiceError(
                "OUTPUT_EXISTS", f"输出文件已存在：{existing[0]}"
                + (f" 等 {len(existing)} 个" if len(existing) > 1 else ""), field=location,
                hint="换一个位置。只有用户同意覆盖时才允许覆盖（overwrite）"))
        if not os.path.isdir(folder):
            entry["creates_directory"] = mkdir
            if os.path.exists(folder):
                problems.append(ServiceError("INVALID_VALUE", f"不是目录：{folder}",
                                             field=location))
            elif not mkdir:
                problems.append(ServiceError(
                    "OUTPUT_DIR_MISSING", f"输出目录不存在：{folder}", field=location,
                    hint="先创建目录，或允许自动创建（mkdir）"))
        elif not os.access(folder, os.W_OK):
            problems.append(ServiceError("PATH_NOT_ALLOWED", f"输出目录不可写：{folder}",
                                         field=location))
    return planned, problems


def _verify_output(entry: dict[str, Any], before: dict[str, int]) -> tuple[dict[str, Any], list[dict]]:
    """重新打开输出，确认文件存在、可读，且不是全黑。"""
    path, kind = entry["path"], entry["kind"]
    result: dict[str, Any] = {"key": entry["key"], "kind": kind, "path": path}
    files = [path]
    if kind == "sequence":
        files = [item for item in existing_sequence_outputs(path, entry["template"])
                 if before.get(item) != os.stat(item).st_mtime_ns]
        files.sort(key=_natural_key)
        result.update(count=len(files), first=files[0] if files else None,
                      last=files[-1] if files else None)
    empty = [item for item in files if not os.path.isfile(item) or not os.path.getsize(item)]
    if not files or empty:
        raise ServiceError("NODE_FAILED", f"处理结束，但没有得到有效的输出：{empty[0] if empty else path}",
                           field=f"configs.{entry['key']}")
    result["bytes"] = sum(os.path.getsize(item) for item in files)
    warnings = []
    if kind in ("image", "sequence"):
        image = load_img(files[0])
        if image is None:
            raise ServiceError("NODE_FAILED", f"输出文件无法读取：{files[0]}",
                               field=f"configs.{entry['key']}")
        result.update(width=image.shape[1], height=image.shape[0], dtype=str(image.dtype))
        if not image.any():
            warnings.append(_warning("BLACK_OUTPUT", f"输出图像全黑：{files[0]}"))
    return result, warnings


# ── 试运行与执行 ─────────────────────────────────────────────────────────────

def list_workflows(registered=None) -> dict[str, Any]:
    """列出全部内置流程。"""
    items = []
    for name in [*builtin_workflows(), *(registered or {})]:
        doc = load_workflow(name, workflow_file=registered_path(registered or {}, name))
        items.append({
            "name": name, "title": doc.title, "summary": doc.summary,
            "inputs": [{"name": i.name, "required": i.required} for i in doc.inputs],
            "routes": {r.name: {"options": r.options, "default": doc.chosen_routes[r.name]}
                       for r in doc.routes},
            "outputs": sorted({o.kind for o in doc.outputs if o.kind != "data"})})
        if registered and name in registered:
            items[-1]["sha256"] = registered[name][1].hex()
    return {"workflows": items}


def _calibration_sources(doc: WorkflowDoc) -> Iterable[tuple[str, str]]:
    """Only sequence-based routes consume the corresponding input directory."""
    if doc.path != _BUILTIN_DAG_DIR / "calibration_stack.meta.yaml":
        return
    for kind in ("bias", "dark", "flat"):
        yield kind, doc.chosen_routes[kind + "_stacker"]


def workflow_schema(name: str | None, routes: dict[str, str] | None = None, *,
                    include_advanced: bool = False, workflow_file: str | None = None,
                    policy: PathPolicy | None = None) -> dict[str, Any]:
    """流程的请求格式（JSON Schema）。include_advanced 时包含全部路线和高级参数。"""
    doc = load_workflow(name, routes, workflow_file=workflow_file, policy=policy,
                        all_routes=include_advanced)
    schema = request_schema(doc, include_advanced=include_advanced)
    if doc.path in builtin_workflows().values():
        for key, entry in schema["properties"]["configs"]["properties"].items():
            if key.endswith("pair_offsets"):
                entry.update(items={"type": "integer", "minimum": 1},
                             **{"x-hnw-note": "正整数帧间隔，使用相邻偏移拓扑时生效"})
            elif key == "distortion":
                entry.update(items={"type": "number"},
                             **{"x-hnw-order": ["k1", "k2", "p1", "p2", "k3"],
                                "x-hnw-lengths": [2, 4, 5]})
            elif key == "loader_configs":
                entry.update(properties={"on_read_error": {"type": "string", "enum": ["skip", "error"]}},
                             **{"x-hnw-note": "img_file_list 使用 on_read_error，img_array 为内存调用专用"})
    for kind, method in _calibration_sources(doc):
        if method in ("mean", "median"):
            schema["properties"]["inputs"]["required"].append(kind + "_fnames")
    return schema


def check_inputs(raw_inputs: dict[str, Any], policy: PathPolicy | None = None, *,
                 workflow: str | None = None, deep: bool = False, workflow_file: str | None = None,
                 routes: dict[str, str] | None = None
                 ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """检查输入文件，返回 (结果, 警告)。坏文件和不一致只算警告，由调用方决定。"""
    policy = policy or PathPolicy()
    if not isinstance(raw_inputs, dict) or not raw_inputs:
        raise ServiceError("MISSING_PARAM", "没有给出输入", field="inputs")
    if workflow or workflow_file or routes:
        doc = load_workflow(workflow, routes, workflow_file=workflow_file, policy=policy)
        names = [item.name for item in doc.inputs]
        for name in raw_inputs:
            if name not in names:
                raise ServiceError("UNKNOWN_PARAM", f"流程 {doc.name} 没有输入 '{name}'",
                                   field=f"inputs.{name}", hint=f"可用输入：{', '.join(names)}")
        for item in doc.inputs:
            if item.required and item.name not in raw_inputs:
                raise ServiceError("MISSING_PARAM", f"缺少输入 '{item.name}'",
                                   field=f"inputs.{item.name}")
    result, warnings = {}, []
    for name, source in raw_inputs.items():
        files = resolve_images(source, policy, f"inputs.{name}")
        result[name], bad = inspect_images(files, deep=deep)
        warnings += _input_warnings(name, result[name], bad)
    return {"inputs": result}, warnings


def _input_warnings(name: str, report: dict[str, Any], bad: list[str]) -> list[dict]:
    labels = {"suffix": "格式", "size": "尺寸", "bits": "位深"}
    warnings = []
    if bad:
        warnings.append(_warning("INPUT_UNREADABLE", f"{name}：{len(bad)} 张图片无法读取",
                                 files=_shorten(bad)))
    for key, item in report["consistency"].items():
        if item["others"]:
            warnings.append(_warning(
                "INPUT_INCONSISTENT",
                f"{name}：{item['other_files']['count']} 张图片的{labels.get(key, key)}与其他图片不同",
                attribute=key, files=item["other_files"]))
    return warnings


def _calibration_problems(request: Request, reports: dict[str, Any]) -> Iterable[ServiceError]:
    """Cross-check selected master frames against light frames before computation."""
    def size(report):
        return report["consistency"].get("size", {}).get("main")

    for kind, method in _calibration_sources(request.doc):
        key = kind + "_fnames"
        field = "inputs." + key
        if key in reports and method not in ("mean", "median"):
            yield ServiceError("INVALID_ROUTE", f"{kind}_stacker={method} 不会使用 {key}",
                               field=field, hint=f"改用 {kind}_stacker=mean 或 median，或移除该输入")
            continue
        if method == "master":
            key = kind + "_master_path"
            field = "configs." + key
            report, bad = inspect_images([request.effective(key)])
            if bad:
                yield ServiceError("INPUT_UNREADABLE", f"无法读取校准主帧：{bad[0]}", field=field)
                continue
        elif method in ("mean", "median"):
            if key not in reports:
                yield ServiceError("MISSING_PARAM", f"{kind}_stacker={method} 需要 {key}",
                                   field=field)
                continue
            report = reports[key]
        else:
            continue
        lights = size(reports["light_fnames"])
        calibration = size(report)
        if lights and calibration and lights != calibration:
            yield ServiceError("INPUT_INCONSISTENT", f"{key} 尺寸与亮场不一致", field=field,
                               details={"light": lights, "calibration": calibration,
                                        "incompatible": True})


def plan_run(request: Request, *, overwrite: bool = False, mkdir: bool = False,
             skip_unreadable: bool = False) -> tuple[dict[str, Any], list[ServiceError]]:
    """试运行：检查输入输出、外部程序，并做预检和估算。不写任何文件。

    返回 (计划, 阻止运行的问题)。预检问题的 code 为 PREFLIGHT_BLOCKED 或
    INPUT_INCONSISTENT，可由 preflight 选项放行，其余必须先解决。
    """
    report, problems, _ = _plan(request, overwrite, mkdir, skip_unreadable)
    return report, problems


def _plan(request: Request, overwrite: bool, mkdir: bool, skip_unreadable: bool
          ) -> tuple[dict[str, Any], list[ServiceError], Request]:
    selected: dict[str, list[str]] = {}
    # Keep every original input protected from overwrite, even when skipping bad
    # headers. Planning must not mutate a reusable request or the worker payload.
    problems: list[ServiceError] = []
    warnings = list(request.warnings)
    raw_backend = request.effective("raw_backend") or "native"
    inputs = {}
    for name, files in request.inputs.items():
        inputs[name], bad = inspect_images(files, raw_backend=raw_backend)
        found = _input_warnings(name, inputs[name], bad)
        if bad and (not skip_unreadable or len(bad) == len(files)):
            problems.append(ServiceError(
                "INPUT_UNREADABLE", f"{len(bad)} 张图片无法读取，例如 {bad[0]}",
                field=f"inputs.{name}", details={"files": _shorten(bad)},
                hint="从输入中去掉这些文件，或在用户同意后允许跳过坏帧（skip_unreadable）"))
            found = [item for item in found if item["code"] != "INPUT_UNREADABLE"]
        for item in found:
            if item["code"] == "INPUT_INCONSISTENT" and item["attribute"] == "size":
                problems.append(ServiceError(
                    "INPUT_INCONSISTENT", item["message"], field=f"inputs.{name}",
                    hint="去掉尺寸不同的图片后重试", details={"files": item["files"]}))
            else:
                warnings.append(item)
        # Headers already show these frames cannot be decoded; drop them up front.
        rejected = set(bad)
        selected[name] = [path for path in files if path not in rejected] or files

    problems.extend(_calibration_problems(request, inputs))
    if raw_backend == "photoshop" and any(
            _is_raw(path) for files in request.inputs.values() for path in files):
        try:
            resolve_photoshop(request.effective("photoshop_path"))
        except Exception as error:
            problems.append(ServiceError("PHOTOSHOP_MISSING", str(error),
                                         field="configs.photoshop_path"))
    video = next((o for o in request.enabled_outputs() if o.kind == "video"), None)
    if video is not None:
        try:
            probe_ffmpeg(request.effective("ffmpeg_path"),
                         request.effective("video_chroma") or "420",
                         request.effective(video.key).rsplit(".", 1)[-1].lower(),
                         request.effective("video_codec") or "h264")
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            problems.append(ServiceError(
                "FFMPEG_MISSING", str(error), field="configs.ffmpeg_path",
                hint="安装 FFmpeg 并加入 PATH，或用 settings set ffmpeg_path 指定"))

    outputs, output_problems = planned_outputs(request, overwrite=overwrite, mkdir=mkdir)
    problems += output_problems

    try:
        dag, effective = compile_pipeline(str(request.doc.path), dict(request.configs),
                                          request.routes)
        explicit = set(request.configs)
        report, checks = run_preflight_checks(dag, effective, selected)
    except FileNotFoundError as error:
        raise ServiceError("INPUT_NOT_FOUND", f"流程依赖不存在：{error}", field="workflow",
                           hint="检查子流程路径及依赖文件") from error
    except ValueError as error:
        raise ServiceError("INVALID_VALUE", str(error)) from error
    issues = [issue for check in checks for issue in check.issues]
    preflight = [{
        "code": issue.code, "severity": issue.severity, "message": issue.message,
        "fix": {issue.fix.config_key: issue.fix.proposed_value} if issue.fix else None,
    } for issue in issues]
    if issues:
        fixable = all(issue["fix"] or issue["code"].endswith("after_fix")
                      for issue in preflight)
        problems.append(ServiceError(
            "PREFLIGHT_BLOCKED", "；".join(issue.message for issue in issues),
            hint=("可以应用建议的修复（preflight=apply）" if fixable
                  else "按提示调整参数，或在用户同意后忽略（preflight=ignore）"),
            details={"issues": preflight, "fixable": fixable}))

    estimate = None
    if report.estimate.peak_memory_bytes or report.estimate.peak_disk_bytes:
        estimate = {
            "memory_gb": round(report.estimate.peak_memory_bytes / 1e9, 2),
            "memory_available_gb": round(report.available_memory_bytes / 1e9, 2),
            "disk_gb": round(report.estimate.peak_disk_bytes / 1e9, 2),
            "disk_available_gb": round(report.available_disk_bytes / 1e9, 2)}
    configs = {}
    for param in request.doc.params:
        source = "request" if param.name in explicit else param.default_source
        if source is not None and (source == "request" or not param.advanced or not param.path_role):
            configs[param.name] = {"value": effective.get(param.name, param.default),
                                   "source": source}
            if source == "request" and not param.path_role:
                configs[param.name].update(previous=param.default,
                                           changed=request.configs[param.name] != param.default)
    wcs_info = {}
    if request.configs.get("wcs_mode", "off") != "off" and request.doc.name in (
            "aligned_stack", "norma_bundle_window"):
        per_region = request.configs.get("wcs_stars_per_region", 9)
        offline = request.configs["wcs_mode"] == "offline"
        # Planning never runs a solver or loads a sidecar. Presence is not verification.
        solver_files = [Path(os.environ.get(key, "")) for key in ("HNW_WCS_SOLVE_FIELD", "HNW_WCS_CONFIG")]
        wcs_info["wcs"] = dict(mode=request.configs["wcs_mode"], regions=[3, 3],
                               stars_per_region=per_region, max_stars=per_region*9,
                               fits_inputs=sum(Path(f).suffix.lower() in (".fits", ".fts")
                                               for f in request.inputs.get("fnames", ())),
                               sidecar_configured=bool(os.environ.get("HNW_WCS_SOLUTION_DIR")),
                               solver_configured=offline and all(p.is_absolute() and p.is_file()
                                                                for p in solver_files),
                               fallback="original", verified=False)
        if offline:
            bundle = request.doc.name == "norma_bundle_window" or request.routes.get("align_mode") == "bundle"
            budget = request.configs.get("wcs_solve_frames", 0) if bundle else None
            preview = offline_preview(len(selected.get("fnames", ())), budget)
            wcs_info["wcs"].update(preview)
            if "warning" in preview:
                warnings.append(_warning("WCS_ALL_FRAMES", preview["warning"]))
    return {
        "workflow": request.doc.name, "runnable": not problems, "routes": request.routes,
        "inputs": inputs, "outputs": outputs, "estimate": estimate,
        "preflight": preflight, "configs": configs, **wcs_info,
        "problems": [problem.to_dict() for problem in problems],
        "warnings": warnings}, problems, replace(request, inputs=selected)


@dataclass
class RunOptions:
    preflight: str = "stop"  # stop | apply | ignore
    overwrite: bool = False
    mkdir: bool = False
    skip_unreadable: bool = False
    timeout_s: float | None = None

    def __post_init__(self):
        if self.preflight not in ("stop", "apply", "ignore"):
            raise ServiceError("INVALID_VALUE", "未知预检策略", field="preflight")
        if self.timeout_s is not None and (
                type(self.timeout_s) not in (int, float)
                or not math.isfinite(self.timeout_s) or self.timeout_s <= 0):
            raise ServiceError("INVALID_VALUE", "超时须为正数", field="timeout_s")

    def blocking(self, problems: list[ServiceError]) -> ServiceError | None:
        """返回第一个阻止运行的问题；预检类问题按 preflight 选项放行。"""
        for problem in problems:
            if (problem.code == "INPUT_INCONSISTENT" and self.preflight == "ignore"
                    and not problem.details.get("incompatible")):
                continue
            if problem.code == "PREFLIGHT_BLOCKED" and (
                    self.preflight == "ignore"
                    or self.preflight == "apply" and problem.details["fixable"]):
                continue
            return problem
        return None


async def execute(
    request: Request,
    options: RunOptions | None = None,
    *,
    emit: Callable[[dict[str, Any]], None] = lambda event: None,
    cancel_requested: Callable[[], bool] = lambda: False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """执行请求，返回 (结果, 警告)。失败时抛出 ServiceError。

    emit 接收进度和警告事件；cancel_requested 每 0.5 秒查询一次。
    """
    options = options or RunOptions()
    started = time.monotonic()
    # [原代码] 修改前：
    # total = {name: len(files) for name, files in request.inputs.items()}
    # [修改后]
    original = request.inputs
    plan, problems, request = await asyncio.to_thread(
        _plan, request, options.overwrite, options.mkdir, options.skip_unreadable)
    if cancel_requested():
        raise ServiceError("CANCELLED", "预检结束时任务已取消")
    if options.timeout_s is not None and time.monotonic() - started >= options.timeout_s:
        raise ServiceError("TIMEOUT", "预检超时，尚未开始执行")
    blocked = options.blocking(problems)
    if blocked is not None:
        raise blocked
    warnings = list(plan["warnings"])
    warnings += [_warning(p.code, p.message) for p in problems]
    for warning in warnings:
        emit({"event": "warning", **warning})
    # [原代码] 修改前：
    # skipped = sum(total.values()) - sum(len(files) for files in request.inputs.values())
    # [修改后]
    # Count input files once even if multiple DAG branches read them.
    skipped_files = set()
    for name, files in original.items():
        skipped_files.update(set(files).difference(request.inputs[name]))

    before = {}
    for entry in plan["outputs"]:
        folder = entry["path"] if entry["kind"] == "sequence" else os.path.dirname(entry["path"])
        os.makedirs(folder, exist_ok=True)
        if entry["kind"] == "sequence":
            before.update((path, os.stat(path).st_mtime_ns) for path in
                          existing_sequence_outputs(entry["path"], entry["template"]))

    cancel_event = asyncio.Event()
    stop_reason: list[str] = []

    async def watch():
        while not stop_reason:
            if cancel_requested():
                stop_reason.append("CANCELLED")
            elif options.timeout_s and time.monotonic() - started > options.timeout_s:
                stop_reason.append("TIMEOUT")
            else:
                delay = 0.5
                if options.timeout_s is not None:
                    delay = min(delay, max(0, options.timeout_s - (time.monotonic() - started)))
                await asyncio.sleep(delay)
        cancel_event.set()

    # [原代码] 修改前：
    # # The engine reports skipped frames and quality problems only through its log.
    # [修改后]
    captured: list[dict[str, Any]] = []
    loop = asyncio.get_running_loop()

    wcs_report = {}
    # [原代码] 修改前：
    # wcs_scope = secrets.token_hex(8) if plan.get("wcs") else None
    # [修改后]
    scope = secrets.token_hex(8)
    frames: dict[str, Any] = {"input": sum(map(len, original.values())), "skipped": 0}

    def forward(message):
        extra = message.record["extra"]
        # [原代码] 修改前：
        # if wcs_scope and extra.get("wcs_scope") == wcs_scope and "wcs_report" in extra:
        # [修改后]
        if "remap_report" in extra:
            if request.doc.name == "aligned_stack":
                files = request.inputs["fnames"]
                rows = extra["remap_report"].frames
                excluded = [{"file": files[row.index], "reason": row.reason or "联合对齐未解出姿态"}
                            for row in rows if not row.emitted]
                frames["sky"] = {"used": len(rows) - len(excluded),
                                 "excluded_count": len(excluded), "excluded": excluded}
            return
        if "wcs_report" in extra:
            wcs_report["wcs"] = extra["wcs_report"]
            loop.call_soon_threadsafe(emit, {"event": "wcs", "report": extra["wcs_report"]})
            return
        text = message.record["message"].strip()
        # [原代码] 修改前：
        # code = "FRAME_SKIPPED" if text.startswith("Failed to read ") else "ENGINE_WARNING"
        # item = _warning(code, text)
        # [修改后]
        if "skipped_file" in extra:
            path = extra["skipped_file"]
            skipped_files.add(path)
            item = _warning("FRAME_SKIPPED", text, file=path)
        else:
            item = _warning("ENGINE_WARNING", text)
        if item not in captured:
            captured.append(item)
            loop.call_soon_threadsafe(emit, {"event": "warning", **item})

    def decide(result):
        return "apply" if options.preflight == "apply" and result.has_fix else "ignore"

    # Errors are already represented by the terminal error object.
    # [原代码] 修改前：
    # sink = logger.add(forward, level="INFO" if wcs_scope else "WARNING",
    #                   filter=lambda r: r["level"].name == "WARNING" or (
    #                       wcs_scope is not None and r["extra"].get("wcs_scope") == wcs_scope and
    #                       "wcs_report" in r["extra"]))
    # [修改后]
    def relevant(record):
        extra = record["extra"]
        if record["level"].name == "WARNING":
            return extra.get("run_scope") in (None, scope)
        return extra.get("run_scope") == scope and ("wcs_report" in extra or "remap_report" in extra)

    sink = logger.add(forward, level="INFO", filter=relevant)
    watcher = asyncio.create_task(watch())
    try:
        # [原代码] 修改前：
        # with logger.contextualize(wcs_scope=wcs_scope):
        # [修改后]
        with logger.contextualize(run_scope=scope):
            await run_from_yaml(
                str(request.doc.path), dict(request.inputs),
                {**request.configs,
                 "on_read_error": "skip" if options.skip_unreadable else "error"},
                route_choices=request.routes, tracker=EventTracker(emit),
                cancel_event=cancel_event, preflight_callback=decide)
    except asyncio.CancelledError:
        if not stop_reason:
            raise
        seconds = round(time.monotonic() - started, 1)
        raise ServiceError(stop_reason[0], f"已取消，用时 {seconds} 秒"
                           if stop_reason[0] == "CANCELLED" else f"超过时限，{seconds} 秒后停止",
                           details={"elapsed_s": seconds}) from None
    except DAGExecutionError as error:
        raise _node_error(error) from error
    except PreflightAbortError as error:
        raise ServiceError("PREFLIGHT_BLOCKED", str(error),
                           details={"issues": [], "fixable": False}) from error
    except (ValueError, OSError) as error:
        raise ServiceError("INVALID_VALUE", str(error)) from error
    finally:
        watcher.cancel()
        logger.remove(sink)
        await asyncio.gather(watcher, return_exceptions=True)

    outputs = []
    for entry in plan["outputs"]:
        result, found = await asyncio.to_thread(_verify_output, entry, before)
        outputs.append(result)
        warnings += found
    # [原代码] 修改前：
    # skipped += sum(item["code"] == "FRAME_SKIPPED" for item in captured)
    # [修改后]
    if skipped_files:
        frames["skipped_files"] = [path for files in original.values()
                                   for path in files if path in skipped_files]
        frames["skipped"] = len(frames["skipped_files"])
    if len(captured) > _MAX_LISTED:
        captured[_MAX_LISTED:] = [_warning(
            "ENGINE_WARNING", f"另有 {len(captured) - _MAX_LISTED} 条警告，见日志")]
    return {
        "workflow": request.doc.name, "elapsed_s": round(time.monotonic() - started, 1),
        # [原代码] 修改前：
        # "frames": {"input": sum(total.values()), "skipped": skipped},
        # [修改后]
        "frames": frames,
        "outputs": outputs, **wcs_report}, warnings + captured


def _node_error(error: DAGExecutionError) -> ServiceError:
    cause = error.root_cause
    if isinstance(cause, UnreadableImagesError):
        files = [path for path, _ in cause.failures]
        return ServiceError(
            "INPUT_UNREADABLE", f"图片无法解码：{files[0]}", details={"files": _shorten(files)},
            hint="去掉该文件，或在用户同意后允许跳过坏帧（skip_unreadable）")
    hint = None
    if isinstance(cause, MemoryError):
        hint = "内存不足：把 buffer_mode 设为 disk，或减少帧数"
    # [原代码] 修改前：
    # return ServiceError(
    #     "NODE_FAILED", f"节点 {error.root_node} 执行失败：{type(cause).__name__}: {cause}",
    # [修改后]
    message = f"节点 {error.root_node} 执行失败：{type(cause).__name__}: {cause}"
    from ..component.norma.bundle import BundleAdjustmentError, FocalLengthUnknownError
    if isinstance(cause, FocalLengthUnknownError):
        # [原代码] 修改前：
        # message = str(cause)
        # [修改后]
        message = cause.user_message
        hint = ("把对齐分支的 camera_setup_mode 设为 manual，并填写 focal_length_mm（镜头实际焦距）"
                # [原代码] 修改前：
                # "和 crop_factor（裁切系数，全画幅为 1）。先向用户核实数值，不要猜测")
                # [修改后]
                "和 crop_factor（裁切系数，全画幅为 1）。按机身型号查厂商的相机规格或说明书，向用户核实后重试")
    elif isinstance(cause, BundleAdjustmentError):
        message = f"对齐失败：{cause}"
        hint = "确认照片来自同一相机、镜头和焦距，画面有清晰星点且前后重叠，并核对焦距和镜头类型"
    return ServiceError(
        "NODE_FAILED", message,
        hint=hint, details={
            "node": error.root_node, "cause": type(cause).__name__,
            "also_failed": [{"node": name, "message": f"{type(exc).__name__}: {exc}"}
                            for name, exc in error.failed_nodes if name != error.root_node]})


# ── 任务 ────────────────────────────────────────────────────────────────────
#
# 每次 run 对应一个目录：
#   job.json      参数与启动信息      request.json  校验后的请求
#   process.json  执行进程的标识      events.jsonl  进度事件
#   result.json   最终结果            cancel        取消标记
# 查询只读这些文件，不需要常驻服务。

_JOB_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{4}")
_KEPT_JOBS = 50
_CANCEL_GRACE_S = 10


def jobs_dir() -> Path:
    return user_config_dir() / "jobs"


def _write_json(path: Path, payload: Any) -> None:
    # Readers poll these files, so they must never see a half-written one.
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    for attempt in range(20):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:  # Windows: a reader has the file open
            if attempt == 19:
                raise
            time.sleep(0.05)


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _identity(pid: int) -> dict[str, Any]:
    return {"pid": pid, "create_time": psutil.Process(pid).create_time()}


def _is_alive(identity: dict[str, Any] | None) -> psutil.Process | None:
    """进程号会被系统重复使用，所以同时核对启动时间。"""
    if not identity:
        return None
    try:
        process = psutil.Process(identity["pid"])
        if (process.create_time() == identity["create_time"]
                and process.status() != psutil.STATUS_ZOMBIE):
            return process
    except psutil.Error:
        pass
    return None


class _RunLock:
    """同一时间只允许一个任务。用系统文件锁，进程意外退出时自动释放。"""

    def __init__(self, job_id: str | None = None, *, policy: PathPolicy | None = None):
        self._policy = policy
        self._job_id = job_id  # the caller's own job, not a competitor

    def __enter__(self) -> "_RunLock":
        folder = jobs_dir()
        folder.mkdir(parents=True, exist_ok=True)
        self._file = open(folder / "run.lock", "a+b")
        try:
            if os.name == "nt":
                import msvcrt
                self._file.seek(0)
                msvcrt.locking(self._file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self._file.close()
            running = [job["job_id"] for job in list_jobs(5, policy=self._policy)["jobs"]
                       if job["state"] == "running" and job["job_id"] != self._job_id]
            raise ServiceError("BUSY", "已有任务在运行", hint="等它结束，或先取消它",
                               details={"running": running}) from None
        # Reserve the slot across interpreter startup. Only the reserved child
        # may take the lock before it starts processing the first event.
        pending = folder / "starting.json"
        try:
            owner = _read_json(pending)
            if owner and owner != self._job_id and _JOB_ID.fullmatch(owner):
                if _read_status(folder / owner)["state"] == "running":
                    visible = _job_accessible(folder / owner, self._policy)
                    raise ServiceError("BUSY", "后台任务正在启动",
                                       details={"running": [owner] if visible else []})
            pending.unlink(missing_ok=True)
        except BaseException:
            self._file.close()
            raise
        return self

    def __exit__(self, *exc) -> None:
        if os.name == "nt":
            import msvcrt
            self._file.seek(0)
            msvcrt.locking(self._file.fileno(), msvcrt.LK_UNLCK, 1)
        self._file.close()


def _job_path(job_id: str) -> Path:
    if not isinstance(job_id, str) or not _JOB_ID.fullmatch(job_id):
        raise ServiceError("INVALID_VALUE", f"任务编号无效：{job_id}", field="job_id")
    path = jobs_dir() / job_id
    if path.is_symlink() or not (path / "job.json").is_file():
        raise ServiceError("INVALID_VALUE", f"没有任务 {job_id}", field="job_id",
                           hint="用 jobs list 查看最近的任务")
    return path


def create_job(request: Request, options: RunOptions, policy: PathPolicy) -> str:
    """建立任务目录，并清理较旧的已结束任务。"""
    root = jobs_dir()
    root.mkdir(parents=True, exist_ok=True)
    old = sorted((p for p in root.iterdir() if _JOB_ID.fullmatch(p.name)
                  and (p / "job.json").is_file() and not p.is_symlink()), reverse=True)
    for path in old[_KEPT_JOBS - 1:]:
        if job_status(path.name)["state"] != "running":
            shutil.rmtree(path, ignore_errors=True)
    while True:
        job_id = f"{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"
        try:
            (root / job_id).mkdir()
            break
        except FileExistsError:
            continue
    folder = root / job_id
    _write_json(folder / "request.json", request.to_json())
    _write_json(folder / "job.json", {
        "job_id": job_id, "workflow": request.doc.name,
        "workflow_file": (None if request.doc.path in builtin_workflows().values()
                          else str(request.doc.path)),
        "workflow_sha256": request.workflow_sha256,
        "options": asdict(options),
        "allowed_roots": policy.roots, "allow_programs": request.allow_programs,
        "created": time.time(), "spawned": None,
        "log": str(folder / "run.log")})
    return job_id


def run_job(job_id: str, emit: Callable[[dict[str, Any]], None] = lambda event: None
            ) -> dict[str, Any]:
    """在当前进程执行任务，返回结果外层，并写入任务目录。"""
    folder = _job_path(job_id)
    job = _read_json(folder / "job.json")
    _write_json(folder / "process.json", _identity(os.getpid()))
    events = open(folder / "events.jsonl", "a", encoding="utf-8")

    snapshot = {"warnings": []}

    def record(event):
        line = {"v": 1, **event}
        events.write(json.dumps(line, ensure_ascii=False) + "\n")
        events.flush()
        # Keep polling costs independent of total frames and log length.
        if event["event"] == "progress":
            snapshot["progress"] = event
        elif event["event"] == "warning":
            warning = {k: v for k, v in event.items() if k != "event"}
            snapshot["warnings"] = [*snapshot["warnings"][-4:], warning]
        if event["event"] in ("progress", "warning"):
            _write_json(folder / "progress.json", snapshot)
        emit(line)

    state, data, warnings, error = "failed", None, [], None
    log = logger.add(job["log"], level="DEBUG", encoding="utf-8")
    try:
        with _RunLock(job_id, policy=PathPolicy(job["allowed_roots"])):
            record({"event": "started", "job_id": job_id, "workflow": job["workflow"]})
            policy = PathPolicy(job["allowed_roots"])
            if job["workflow_file"] and job.get("workflow_sha256"):
                check_workflow_digest(job["workflow_file"], job["workflow_sha256"], policy)
            request = build_request(
                _read_json(folder / "request.json"), policy,
                workflow_file=job["workflow_file"], allow_programs=job.get("allow_programs", True))
            data, warnings = asyncio.run(execute(
                request, RunOptions(**job["options"]), emit=record,
                cancel_requested=(folder / "cancel").exists))
            state = "succeeded"
    except ServiceError as failure:
        error = failure
        state = {"CANCELLED": "cancelled", "TIMEOUT": "timeout"}.get(failure.code, "failed")
    except KeyboardInterrupt:
        error, state = ServiceError("CANCELLED", "已中断"), "cancelled"
    except Exception as failure:
        logger.exception("Job failed unexpectedly")
        error = ServiceError("INTERNAL", f"{type(failure).__name__}: {failure}",
                             hint="这是程序内部错误，请查看日志，不要反复重试")
    finally:
        logger.remove(log)
    data = {"job_id": job_id, "state": state, **(data or {}), "log": job["log"]}
    previews = [command_line("preview", item.get("first") or item["path"], "--output",
                             "<预览图.jpg>") for item in data.get("outputs", ())
                if item["kind"] in ("image", "sequence")]
    result = envelope("run", data, warnings=warnings, error=error, next=previews)
    _write_json(folder / "result.json", result)
    record({"event": "finished", "state": state})
    events.close()
    return result


def _packaged_cli() -> str | None:
    if getattr(sys, "frozen", False):  # PyInstaller
        return sys.executable
    if "__compiled__" in globals():  # Nuitka
        return str(Path(sys.argv[0]).resolve())
    return None


def command_line(*args: str) -> str:
    """给出可直接运行的命令，按当前系统的规则加引号。"""
    packaged = _packaged_cli()
    program = [packaged] if packaged else ["python", "launcher.py"]
    parts = [*program, *map(str, args)]
    return subprocess.list2cmdline(parts) if os.name == "nt" else shlex.join(parts)


def start_job(request: Request, options: RunOptions, policy: PathPolicy | None = None
              ) -> dict[str, Any]:
    """在后台进程执行任务，立即返回任务编号。明显的问题在启动前就报错。"""
    _, problems = plan_run(request, overwrite=options.overwrite, mkdir=options.mkdir,
                           skip_unreadable=options.skip_unreadable)
    blocked = options.blocking(problems)
    if blocked is not None:
        raise blocked
    with _RunLock(policy=policy):  # report a running job now instead of from the background
        job_id = create_job(request, options, policy or PathPolicy())
        _write_json(jobs_dir() / "starting.json", job_id)
    folder = jobs_dir() / job_id
    try:
        process = _spawn_job(folder, job_id)
    except OSError as exc:
        # A failed spawn must not reserve the queue for the startup grace period.
        error = ServiceError("INTERNAL", f"无法启动后台进程：{exc}", details={"job_id": job_id})
        _write_json(folder / "result.json", envelope(
            "run", {"job_id": job_id, "state": "failed"}, error=error))
        raise error from exc
    try:
        spawned = _identity(process.pid)
    except psutil.Error:
        spawned = None
    _write_json(folder / "job.json", {**_read_json(folder / "job.json"), "spawned": spawned})
    _spawned_processes.add(process)
    return {"job_id": job_id, "state": "running"}


def _spawn_job(folder: Path, job_id: str) -> subprocess.Popen:
    packaged = _packaged_cli()
    command = [packaged] if packaged else [sys.executable, str(_EXE_ROOT / "launcher.py")]
    command += ["run", "--job", job_id]
    with open(folder / "stderr.log", "wb") as stderr:
        common = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=stderr,
                      cwd=str(folder), env={**os.environ, "PYTHONUTF8": "1"})
        if os.name == "nt":
            flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
            try:
                # Survive the terminal or agent tool that started us.
                process = subprocess.Popen(
                    command, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **common)
            except PermissionError:
                process = subprocess.Popen(command, creationflags=flags, **common)
        else:
            process = subprocess.Popen(command, start_new_session=True, **common)
    return process


# Keeps Popen objects so finished children are reaped while the MCP server lives.
_spawned_processes: set[subprocess.Popen] = set()


def _job_accessible(folder: Path, policy: PathPolicy | None) -> bool:
    if folder.is_symlink() or (folder / "job.json").is_symlink():
        return False
    if policy is None:
        return True
    job = _read_json(folder / "job.json")
    roots = job.get("allowed_roots") if isinstance(job, dict) else None
    return (bool(policy.roots) and isinstance(roots, list) and all(isinstance(p, str) for p in roots)
            and set(roots) == set(policy.roots))


def job_status(job_id: str, wait_s: float = 0, *,
               policy: PathPolicy | None = None) -> dict[str, Any]:
    """读取任务状态；wait_s 大于 0 时最多等待这么久，任务结束就立即返回。"""
    folder = _job_path(job_id)
    if not _job_accessible(folder, policy):
        raise ServiceError("PATH_NOT_ALLOWED", "任务不属于当前允许目录", field="job_id")
    if not math.isfinite(wait_s) or wait_s < 0:
        raise ServiceError("INVALID_VALUE", "等待时间须为非负数", field="wait_s")
    deadline = time.monotonic() + wait_s
    while True:
        status = _read_status(folder)
        if status["state"] != "running" or time.monotonic() >= deadline:
            return status
        time.sleep(min(0.5, max(0.0, deadline - time.monotonic())))


def _read_status(folder: Path) -> dict[str, Any]:
    job = _read_json(folder / "job.json") or {}
    status: dict[str, Any] = {"job_id": folder.name, "workflow": job.get("workflow")}
    for process in tuple(_spawned_processes):
        if process.poll() is not None:
            _spawned_processes.discard(process)
    owner = _read_json(folder / "process.json") or job.get("spawned")
    starting = owner is None and time.time() - job.get("created", 0) < 30
    alive = starting or _is_alive(owner) is not None
    result = _read_json(folder / "result.json")  # after the process check on purpose
    if result is not None:
        status.update(state=result["data"]["state"], result=result)
        return status
    status.update(state="running" if alive else "lost", result=None)
    snapshot = _read_json(folder / "progress.json")
    if snapshot is None:  # Older workers have only a JSONL event stream.
        snapshot = {"warnings": []}
        try:
            with (folder / "events.jsonl").open("rb") as events:
                events.seek(max(0, events.seek(0, os.SEEK_END) - 65536))
                for line in events:
                    try:
                        event = json.loads(line)
                    except ValueError:  # partial line, possibly split UTF-8
                        continue
                    if event["event"] == "progress":
                        snapshot["progress"] = event
                    elif event["event"] == "warning":
                        snapshot["warnings"].append({k: v for k, v in event.items()
                                                     if k not in ("v", "event")})
        except OSError:
            pass
    progress = snapshot.get("progress")
    warnings = snapshot["warnings"]
    if progress:
        status.update({key: progress[key] for key in (
            "stage", "title", "done", "total", "percent")})
    status["elapsed_s"] = round(time.time() - job.get("created", time.time()), 1)
    status["warnings"] = warnings[-5:]
    if status["state"] == "lost":
        status["hint"] = f"进程意外结束，详见 {folder / 'run.log'} 和 {folder / 'stderr.log'}"
    return status


def list_jobs(limit: int = 20, *, policy: PathPolicy | None = None) -> dict[str, Any]:
    root = jobs_dir()

    def records():
        if not root.is_dir():
            return
        for folder in root.iterdir():
            if not _JOB_ID.fullmatch(folder.name) or not _job_accessible(folder, policy):
                continue
            job = _read_json(folder / "job.json")
            if isinstance(job, dict) and job.get("job_id") == folder.name:
                yield {"job_id": folder.name, "created": job.get("created")}

    page = recent_jobs(records(), limit)
    for job in page["jobs"]:
        status = _read_status(root / job["job_id"])
        job.update({key: status.get(key) for key in ("workflow", "state", "percent")})
    return page


def cancel_job(job_id: str, *, policy: PathPolicy | None = None) -> dict[str, Any]:
    """请求取消；10 秒内没有停下才结束该进程。"""
    folder = _job_path(job_id)
    status = job_status(job_id, policy=policy)
    if status["state"] != "running":
        return status
    (folder / "cancel").touch()
    status = job_status(job_id, wait_s=_CANCEL_GRACE_S)
    if status["state"] != "running":
        return status
    process = _is_alive(_read_json(folder / "process.json")
                        or _read_json(folder / "job.json").get("spawned"))
    if process is not None:
        members = [*process.children(recursive=True), process]
        for member in members:
            try:
                member.kill()
            except psutil.NoSuchProcess:
                pass
        psutil.wait_procs(members, timeout=5)
        if process.is_running() and process.status() != psutil.STATUS_ZOMBIE:
            return job_status(job_id)
    if not (folder / "result.json").exists():
        job = _read_json(folder / "job.json")
        # A killed writer may leave an incomplete UTF-8 line. Resume at the
        # last complete event so every cursor already issued remains valid.
        path = folder / "events.jsonl"
        if path.is_symlink():
            raise ServiceError("PATH_NOT_ALLOWED", "事件路径不能是链接")
        with path.open("a+b") as stream:
            end = stream.tell()
            if end:
                stream.seek(max(0, end - 1024 * 1024))
                tail = stream.read()
                stream.truncate(end - len(tail) + tail.rfind(b"\n") + 1)
            event = {"v": 1, "event": "finished", "state": "cancelled"}
            stream.write((json.dumps(event) + "\n").encode())
        _write_json(folder / "result.json", envelope(
            "run", {"job_id": job_id, "state": "cancelled", "log": job["log"]},
            error=ServiceError("CANCELLED", "任务没有及时停下，已结束其进程",
                               hint="输出文件可能不完整")))
    return job_status(job_id)


# ── 预览与遮罩 ───────────────────────────────────────────────────────────────

def _load_rgb(path: str, policy: PathPolicy, location: str) -> np.ndarray:
    path = policy.check(path, location)
    if not os.path.isfile(path):
        raise ServiceError("INPUT_NOT_FOUND", f"文件不存在：{path}", field=location)
    image = load_img(path)
    if image is None:
        raise ServiceError("INPUT_UNREADABLE", f"无法读取图片：{path}", field=location)
    if image.ndim == 2:
        image = image[:, :, None]
    if image.shape[2] == 1:
        return np.repeat(image, 3, axis=2)
    return image[:, :, 2::-1]


def _check_single_output(path: str, suffixes: tuple[str, ...], source: str,
                         policy: PathPolicy, overwrite: bool, location: str) -> str:
    path = policy.check(path, location)
    source = policy.check(source, "image")
    if not path.lower().endswith(suffixes):
        raise ServiceError("INVALID_VALUE", f"输出扩展名应为 {'、'.join(suffixes)}", field=location)
    if not os.path.isdir(os.path.dirname(path)):
        raise ServiceError("OUTPUT_DIR_MISSING", f"输出目录不存在：{os.path.dirname(path)}",
                           field=location)
    if os.path.lexists(path):
        if _file_identity(path) == _file_identity(source):
            raise ServiceError("OUTPUT_IS_INPUT", "输出不能覆盖原图", field=location)
        if not overwrite:
            raise ServiceError("OUTPUT_EXISTS", f"输出文件已存在：{path}", field=location,
                               hint="换一个文件名，或在用户同意后允许覆盖（overwrite）")
    return path


def _encode(image_rgb8: np.ndarray, suffix: str) -> bytes:
    import cv2
    ok, buffer = cv2.imencode(suffix, image_rgb8[:, :, ::-1],
                              [int(cv2.IMWRITE_JPEG_QUALITY), 88] if suffix != ".png" else [])
    if not ok:
        raise ServiceError("INTERNAL", "图片编码失败")
    return buffer.tobytes()


def _auto_stretch(image: np.ndarray) -> np.ndarray:
    """只用于预览：把暗部提亮到中位数约 0.25（天文软件常用的中间调变换）。"""
    low, high = np.percentile(image, (0.1, 99.95))
    if high <= low:
        return image
    image = np.clip((image - low) / (high - low), 0, 1)
    median = float(np.median(image))
    if not 0 < median < 0.25:
        return image
    midtone = median * (0.25 - 1) / ((2 * 0.25 - 1) * median - 0.25)
    return (midtone - 1) * image / ((2 * midtone - 1) * image - midtone)


def render_preview(source: str, *, max_edge: int = 1536, crop: Iterable[int] | None = None,
                   stretch: str = "none", suffix: str = ".jpg",
                   policy: PathPolicy | None = None) -> tuple[bytes, dict[str, Any]]:
    """生成缩略图和统计，返回 (编码后的图片, 说明)。不做色彩管理。"""
    import cv2
    if stretch not in ("none", "auto"):
        raise ServiceError("INVALID_VALUE", "stretch 应为 none 或 auto", field="stretch")
    if isinstance(max_edge, bool) or not isinstance(max_edge, int) or not 16 <= max_edge <= 8192:
        raise ServiceError("INVALID_VALUE", "max_edge 应为 16～8192 的整数", field="max_edge")
    policy = policy or PathPolicy()
    source = policy.check(source, "image")
    image = _load_rgb(source, policy, "image")
    height, width = image.shape[:2]
    dtype = image.dtype
    data = np.nan_to_num(image) if dtype.kind == "f" else image
    white = float(np.iinfo(dtype).max) if dtype.kind in "ui" else max(1.0, float(data.max()))
    stats = {"min": float(data.min()), "max": float(data.max()),
             "mean": [round(float(v), 4) for v in data.mean(axis=(0, 1))],
             "median": float(np.median(data[::4, ::4])),
             "clipped_high_ratio": round(float((data >= white).any(axis=2).mean()), 6)}
    if crop is not None:
        try:
            values = tuple(crop)
            if any(type(value) not in (int, str) for value in values):
                raise ValueError
            x, y, w, h = map(int, values)
        except (TypeError, ValueError):
            raise ServiceError("INVALID_VALUE", "crop 应为 x,y,宽,高 四个整数",
                               field="crop") from None
        if x < 0 or y < 0 or w < 1 or h < 1 or x + w > width or y + h > height:
            raise ServiceError("INVALID_VALUE", f"裁切范围超出图片 {width}×{height}", field="crop")
        data = data[y:y + h, x:x + w]
    scaled = np.ascontiguousarray(data).astype(np.float32) / white
    factor = max_edge / max(scaled.shape[:2])
    if factor < 1:
        size = [max(1, round(edge * factor)) for edge in scaled.shape[1::-1]]
        scaled = cv2.resize(scaled, size, interpolation=cv2.INTER_AREA)
    if stretch == "auto":
        scaled = _auto_stretch(scaled)
    pixels = np.rint(np.clip(scaled, 0, 1) * 255).astype(np.uint8)
    return _encode(pixels, suffix), {
        "source": {"path": os.path.abspath(source), "width": width, "height": height,
                   "dtype": str(dtype)},
        "preview": {"width": pixels.shape[1], "height": pixels.shape[0], "stretch": stretch,
                    "crop": [x, y, w, h] if crop is not None else None},
        "stats": stats}


def save_preview(source: str, output: str, *, policy: PathPolicy | None = None,
                 overwrite: bool = False, **options) -> dict[str, Any]:
    policy = policy or PathPolicy()
    output = _check_single_output(output, (".jpg", ".jpeg", ".png"), source, policy,
                                  overwrite, "output")
    content, info = render_preview(source, policy=policy,
                                   suffix=os.path.splitext(output)[1].lower(), **options)
    _write_image_bytes(output, content, overwrite)
    info["preview"]["path"] = output
    return info


def _write_image_bytes(path: str, content: bytes, overwrite: bool) -> None:
    # The target may have appeared while the image or model was loading.
    try:
        with open(path, "wb" if overwrite else "xb") as target:
            target.write(content)
    except FileExistsError as error:
        raise ServiceError("OUTPUT_EXISTS", f"输出文件已存在：{path}") from error


def sky_model_status() -> dict[str, Any]:
    path = Path(segmentation_settings(_load_default_settings())["model_path"])
    if not path.is_file():
        return {"available": False, "path": str(path), "reason": "模型文件不存在"}
    if path.stat().st_size < 100_000:
        return {"available": False, "path": str(path),
                "reason": "模型文件只是 Git LFS 占位文件，没有下载真正的内容"}
    return {"available": True, "path": str(path)}


def create_mask(source: str, output: str, *, threshold: float = 0.5, invert: bool = False,
                preview: str | None = None, overwrite: bool = False,
                preview_callback: Callable[[bytes], None] | None = None,
                policy: PathPolicy | None = None) -> tuple[dict[str, Any], list[dict]]:
    """识别天空并保存为 PNG，白色为天空。preview 另存一张叠加示意图。"""
    import cv2
    policy = policy or PathPolicy()
    if type(threshold) not in (float, int) or not 0 < threshold < 1:
        raise ServiceError("INVALID_VALUE", "threshold 应在 0 和 1 之间", field="threshold")
    output = _check_single_output(output, (".png",), source, policy, overwrite, "output")
    if preview:
        preview = _check_single_output(preview, (".jpg", ".jpeg", ".png"), source, policy,
                                       overwrite, "preview")
        if _file_identity(preview) == _file_identity(output):
            raise ServiceError("INVALID_VALUE", "preview 与 output 不能是同一个文件", field="preview")
    image = _load_rgb(source, policy, "image")
    model = sky_model_status()
    if not model["available"]:
        raise ServiceError("MODEL_MISSING", f"天空识别模型不可用：{model['reason']}",
                           hint="使用官方安装包，或用 Git LFS 下载模型；也可由用户在界面里手绘遮罩",
                           details=model)

    async def predict():
        async with create_service_registry().scope(_load_default_settings()) as services:
            return await services.segmentation.predict_sky(
                np.ascontiguousarray(image), color_order="RGB", threshold=threshold)

    result = asyncio.run(predict())
    sky = result.mask.astype(bool)
    ratio = float(sky.mean())
    warnings = []
    if not 0.01 <= ratio <= 0.99:
        warnings.append(_warning("MASK_SUSPICIOUS", f"天空占比为 {ratio:.1%}，很可能识别失败"))
    if invert:
        sky = ~sky
    pixels = sky.astype(np.uint8) * 255
    _write_image_bytes(output, cv2.imencode(".png", pixels)[1].tobytes(), overwrite)
    data = {"path": output, "width": sky.shape[1], "height": sky.shape[0],
            "sky_ratio": round(ratio, 4), "inverted": invert,
            "providers": result.info.get("providers")}
    if preview or preview_callback is not None:
        white = float(np.iinfo(image.dtype).max) if image.dtype.kind in "ui" else 1.0
        factor = min(1.0, 1536 / max(sky.shape))
        size = [max(1, round(edge * factor)) for edge in sky.shape[::-1]]
        small = cv2.resize(np.ascontiguousarray(image).astype(np.float32) / white, size,
                           interpolation=cv2.INTER_AREA)
        small = _auto_stretch(np.clip(small, 0, 1))
        shade = cv2.resize(pixels, size, interpolation=cv2.INTER_NEAREST)[:, :, None] > 127
        tint = np.where(shade, (0.1, 0.4, 1.0), (1.0, 0.35, 0.1))
        mixed = np.rint((small * 0.65 + tint * 0.35) * 255).astype(np.uint8)
        if preview:
            encoded = _encode(mixed, os.path.splitext(preview)[1].lower())
            _write_image_bytes(preview, encoded, overwrite)
            data["preview"] = preview
        if preview_callback is not None:
            preview_callback(_encode(mixed, ".jpg"))
    return data, warnings


# ── 设置与诊断 ───────────────────────────────────────────────────────────────

def _setting_params() -> dict[str, ParamDoc]:
    ui = load_ui_yaml(_BUILTIN_DAG_DIR / "global_settings.ui.yaml")
    params = {}
    for key, entry in _read_raw_settings().items():
        if not isinstance(entry, dict):
            continue
        hint, value = ui.get(key) or {}, entry.get("value")
        widget = hint.get("widget")
        options = hint.get("options")
        if options:
            options = [(item["value"], item.get("label", item["value"]))
                       if isinstance(item, dict) else (item, str(item)) for item in options]
        is_path = widget in ("dir_picker", "file_picker")
        params[key] = ParamDoc(
            name=key, type="str" if is_path or value is None else type(value).__name__,
            title=hint.get("label", key), description=hint.get("description", ""),
            minimum=hint.get("min"), maximum=hint.get("max"), step=hint.get("step"),
            options=options, nullable=is_path,
            path_role={"dir_picker": "directory", "file_picker": "program"}.get(widget))
    return params


def list_settings(*, public: bool = False) -> dict[str, Any]:
    raw, items = _read_raw_settings(), []
    visible = load_ui_yaml(_BUILTIN_DAG_DIR / "global_settings.ui.yaml") if public else None
    for key, param in _setting_params().items():
        if visible is not None and key not in visible:
            continue
        item = {"key": key, "enabled": bool(raw[key].get("enabled")),
                "value": raw[key].get("value"), "title": param.title,
                "description": param.description}
        item.update(type=param.type, step=param.step, nullable=param.nullable)
        if public and param.path_role:
            item.update(value=None, redacted=True, path_role=param.path_role)
        if param.options:
            item["options"] = [value for value, _ in param.options]
        if param.minimum is not None:
            item["range"] = [param.minimum, param.maximum]
        items.append(item)
    return {"settings": items}


def change_setting(key: str, value: str | None = None, *, enable: bool = True) -> dict[str, Any]:
    """写入并启用一项设置；enable=False 时只停用，保留原值。"""
    params = _setting_params()
    if key not in params:
        raise ServiceError("UNKNOWN_PARAM", f"没有设置 '{key}'", field=key,
                           hint=f"可用：{', '.join(params)}")
    old = dict(_read_raw_settings()[key])
    new = {**old, "enabled": enable}
    if enable:
        param = params[key]
        new["value"] = check_value(param, value, key, text=True)
        if new["value"] and param.path_role:
            new["value"] = os.path.abspath(os.path.expanduser(new["value"]))
            exists = (os.path.isdir(new["value"]) if param.path_role == "directory"
                      else os.path.exists(new["value"]))
            if not exists:
                raise ServiceError("INPUT_NOT_FOUND", f"路径不存在：{new['value']}", field=key)
    path = save_settings({key: new})
    return {"key": key, "old": old, "new": new, "file": str(path)}


def diagnose() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """汇总运行环境：内核、外部程序、模型、内存和可写目录。"""
    report = get_runtime_components_report()
    tools = probe_external_components(_load_default_settings())
    compiled = report["compiled_custom_ops"]
    gpu = report["cuda_runtime"]
    model = sky_model_status()
    warnings = []
    if compiled.get("status") != "available":
        warnings.append(_warning("KERNELS_MISSING", "没有编译内核，会用较慢的 NumPy 实现"))
    if not model["available"]:
        warnings.append(_warning("MODEL_MISSING", model["reason"]))
    if tools["ffmpeg"]["status"] != "available":
        warnings.append(_warning("FFMPEG_MISSING", "没有可用的 FFmpeg，不能导出视频"))
    root = jobs_dir()
    return {
        "version": VERSION, "python": platform.python_version(),
        "platform": f"{platform.system()} {platform.machine()}",
        "packaged": _packaged_cli() is not None,
        "kernels": {
            "compiled": compiled.get("status") == "available",
            "reason": compiled.get("reason"),
            "cuda": gpu.get("status") == "available", "cuda_device": gpu.get("device"),
            "metal": report["metal_runtime"].get("status") == "available"},
        "ffmpeg": tools["ffmpeg"], "photoshop": tools["photoshop"], "sky_model": model,
        "cpu_count": os.cpu_count(),
        "memory_available_gb": round(psutil.virtual_memory().available / 1e9, 1),
        "workflows": list(builtin_workflows()), "jobs_dir": str(root),
        "settings_file": str(_USER_SETTINGS_PATH if _USER_SETTINGS_PATH.exists()
                             else _DEFAULT_SETTINGS_PATH)}, warnings


def edit_mask(request, policy):
    """Edit a standalone sky mask. Omit output for a write-free preview."""
    import cv2
    from PIL import Image
    from .mask_actions import edit_pixels
    if (not isinstance(request, dict) or request.keys() - {"source", "actions", "output"}
            or not isinstance(request.get("source"), str) or not request["source"]
            or ("output" in request and not isinstance(request["output"], str))):
        raise ServiceError("INVALID_VALUE", "需要 source、actions 和可选的 output")
    source = policy.check(request["source"], "source")
    output = None
    if "output" in request:
        output = _check_single_output(request["output"], (".png",), source, policy, False, "output")
    try:
        with Image.open(source) as image:
            if image.format not in ("PNG", "JPEG"):
                raise ServiceError("INVALID_VALUE", "需要 PNG/JPEG 蒙版")
            if "A" in image.getbands() or "transparency" in image.info:
                if image.convert("RGBA").getchannel("A").getextrema()[0] != 255:
                    raise ServiceError("INVALID_VALUE", "不支持透明蒙版")
            gray = np.asarray(image.convert("L"))
    except OSError as exc:
        raise ServiceError("INPUT_UNREADABLE", "无法读取蒙版", field="source") from exc
    pixels, summary = edit_pixels(gray >= 128, request.get("actions"))
    if output:
        _write_image_bytes(output, cv2.imencode(".png", pixels.astype(np.uint8)*255)[1].tobytes(), False)
    return dict(**summary, output=output)


def job_events(job_id, cursor=0, limit=50, *, policy=None):
    from .job_events import read_events
    folder = _job_path(job_id)
    if not _job_accessible(folder, policy):
        raise ServiceError("PATH_NOT_ALLOWED", "任务不属于当前允许目录", field="job_id")
    return read_events(folder, cursor, limit)


def evaluate_review(payload):
    """Recompute from the frame labels. Do not trust an upstream summary."""
    from .review_metrics import evaluate_labels
    if isinstance(payload, dict) and "data" in payload:
        if (payload.get("ok") is not True or payload.get("schema_version") != SCHEMA_VERSION
                or payload.get("command") != "evaluate" or not isinstance(payload["data"], dict)):
            raise ServiceError("INVALID_VALUE", "需要成功的 Argo evaluate 结果", field="request")
        payload = payload["data"]
    if isinstance(payload, dict) and "batch" in payload:
        payload = payload["batch"]
    return evaluate_labels(payload)


def check_workflow_digest(workflow_file, expected, policy):
    """Check the selected top-level YAML between separate CLI invocations."""
    if not workflow_file or not re.fullmatch(r"[0-9a-fA-F]{64}", expected):
        raise ServiceError("USAGE", "需要 --workflow-file 及 64 位十六进制摘要", field="workflow_sha256")
    path = Path(policy.check(workflow_file, "workflow_file"))
    if not path.is_file() or sha256(path.read_bytes()).hexdigest() != expected.lower():
        raise ServiceError("PLAN_STALE", "自定义流程文件已改变，请重新核对并预演", field="workflow_file")


def register_workflows(paths, policy):
    """Resolve only workflow files explicitly supplied by the trusted caller."""
    registered = {}
    for value in paths:
        path = find_workflow(None, value, policy).resolve()
        name = load_workflow(None, workflow_file=str(path), policy=policy).name
        if name in builtin_workflows() or name in registered:
            raise ServiceError("USAGE", "自定义流程名重复，请更换文件名", field="workflow_file")
        registered[name] = (path, sha256(path.read_bytes()).digest())
    return registered


def registered_path(registered, name):
    if not isinstance(name, str) or name not in registered:
        return None
    path, expected = registered[name]
    if path.is_symlink() or not path.is_file() or sha256(path.read_bytes()).digest() != expected:
        raise ServiceError("PLAN_STALE", "已登记的流程文件发生变化，请重新确认并启动服务")
    return str(path)


def approved_setting_keys(keys):
    visible = {r["key"] for r in list_settings(public=True)["settings"] if not r.get("redacted")}
    if not set(keys) <= visible:
        raise ServiceError("USAGE", "只能授权界面中非路径的全局设置", field="allow_setting")
    return frozenset(keys)


def set_public_setting(keys, key, value, enabled=True, *, policy=None):
    """Write only a user override, never mutate bundled settings through MCP."""
    if key not in keys or key not in approved_setting_keys([key]):
        raise ServiceError("PATH_NOT_ALLOWED", "未授权修改此设置", field=key)
    if type(enabled) is not bool or (not enabled and value is not None):
        raise ServiceError("INVALID_VALUE", "停用时请省略 value", field=key)
    with _RunLock(policy=policy):
        old = _read_raw_settings()[key]
        chosen = check_value(_setting_params()[key], value, key) if enabled else old.get("value")
        new = {"enabled": enabled, "value": chosen}
        _USER_SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
        save_settings({key: new}, path=_USER_SETTINGS_PATH)
    return dict(key=key, old=old, new=new)
