"""Legacy launcher and GUI input handling, independent of the agent adapters."""
import json
import os

from ..component.utils import is_support_format
from .inspect import InspectResult
from .wiring import _read_raw_settings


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
