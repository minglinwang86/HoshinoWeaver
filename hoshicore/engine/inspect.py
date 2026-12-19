# [原代码] 修改前：
# YAML 参数内省层：从 DAG/Meta YAML 中提取参数 schema 供 CLI --inspect 使用。
# [修改后]
"""
YAML 参数内省层：从 DAG/Meta YAML 中提取参数 schema 供 CLI --inspect 使用；
describe_workflow 再合并 ui.yaml 的说明和全局设置，供命令行子命令与 MCP 使用。

不实例化 Op、不布线、不执行——仅读取 YAML 声明并做浅层 meta_resolve
以获取路由选择后的完整参数集。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .build import _load_yaml, _flatten_configs_for_validation
# [原代码] 修改前：
# from .meta import meta_resolve
# from .wiring import _spec_needs_meta_resolve
# [修改后]
from .meta import MetaResolveError, meta_resolve
from .wiring import (_BUILTIN_DAG_DIR, _load_default_settings,
                     _spec_needs_meta_resolve)
from .yaml_loader import load_ui_yaml


@dataclass
class InputParam:
    name: str
    type: str
    required: bool


@dataclass
class ConfigParam:
    name: str
    type: str
    default: Any = None
    has_default: bool = False
    required: bool = True
    source: str = "global"


@dataclass
class RouteInfo:
    name: str
    options: list[str]
    default: str | None


@dataclass
class InspectResult:
    yaml_path: str
    description: str
    inputs: list[InputParam]
    configs: list[ConfigParam]
    routes: list[RouteInfo]
    route_configs: list[ConfigParam]


def inspect_yaml(
    yaml_path: str,
    route_choices: dict[str, str] | None = None,
) -> InspectResult:
    """从 YAML 文件提取参数 schema。

    Args:
        yaml_path: YAML 文件路径。
        route_choices: 路由选择。提供后会运行 meta_resolve 以展示
                       route_configs 中的完整参数集。

    Returns:
        InspectResult 包含 inputs, configs, routes, route_configs。
    """
    raw_spec = _load_yaml(yaml_path)
    description = raw_spec.get("description", "")
    is_meta = _spec_needs_meta_resolve(raw_spec)

    # --- inputs ---
    inputs = _collect_inputs(raw_spec)

    # --- routes (before meta_resolve) ---
    routes = _collect_routes(raw_spec) if is_meta else []

    # --- configs (global, before route_configs merge) ---
    configs = _collect_configs(raw_spec.get("configs", {}))

    # --- route_configs (resolve explicit choices or route defaults) ---
    route_cfgs: list[ConfigParam] = []
    if is_meta:
        route_cfgs = _collect_route_configs(raw_spec, route_choices or {})

    return InspectResult(
        yaml_path=yaml_path,
        description=description,
        inputs=inputs,
        configs=configs,
        routes=routes,
        route_configs=route_cfgs,
    )


def _collect_inputs(spec: dict[str, Any]) -> list[InputParam]:
    raw = spec.get("inputs", {})
    if not isinstance(raw, dict):
        return []
    result = []
    for name, entry in raw.items():
        if not isinstance(entry, dict):
            continue
        result.append(InputParam(
            name=name,
            type=entry.get("type", "?"),
            required=entry.get("required", True),
        ))
    return result


def _collect_configs(configs_raw: dict[str, Any]) -> list[ConfigParam]:
    if not isinstance(configs_raw, dict):
        return []
    result = []
    for name, entry in configs_raw.items():
        if not isinstance(entry, dict):
            continue
        if "type" not in entry and "default" not in entry:
            continue
        has_default = "default" in entry
        required = entry.get("required", not has_default)
        result.append(ConfigParam(
            name=name,
            type=entry.get("type", "?"),
            default=entry.get("default"),
            has_default=has_default,
            required=required,
            source="global",
        ))
    return result


def _collect_routes(spec: dict[str, Any]) -> list[RouteInfo]:
    routes_def = spec.get("routes", {})
    if not isinstance(routes_def, dict):
        return []
    result = []
    for name, info in routes_def.items():
        if not isinstance(info, dict):
            continue
        options = list(info.get("options", {}).keys())
        default = info.get("default")
        result.append(RouteInfo(name=name, options=options, default=default))
    return result


def _collect_route_configs(
    raw_spec: dict[str, Any],
    route_choices: dict[str, str],
) -> list[ConfigParam]:
    """通过 meta_resolve 获取选中路由后的 route_configs 参数。"""
    spec = copy.deepcopy(raw_spec)
    resolved = meta_resolve(spec, route_choices, {})

    resolved_routes = resolved.get("_resolved_routes", {})
    resolved_configs = resolved.get("configs", {})

    result: list[ConfigParam] = []
    for route_key, choice in resolved_routes.items():
        nested = resolved_configs.get(route_key, {}).get(choice, {})
        if not isinstance(nested, dict):
            continue
        for param_name, param_spec in nested.items():
            if not isinstance(param_spec, dict):
                continue
            has_default = "default" in param_spec
            full_name = f"{route_key}.{choice}.{param_name}"
            result.append(ConfigParam(
                name=full_name,
                type=param_spec.get("type", "?"),
                default=param_spec.get("default"),
                has_default=has_default,
                required=not has_default,
                source=f"route({route_key}={choice})",
            ))
    return result


# ── 带说明的参数模型 ──────────────────────────────────────────────────────────

# Engine-level settings every workflow honours although no pipeline declares them.
_RUNTIME_SETTINGS = {"buffer_mode": "str", "temp_path": "str",
                     "runtime_planner": "bool", "ffmpeg_path": "str",
                     "photoshop_path": "str"}
_JSON_TYPES = {"str": "string", "int": "integer", "float": "number",
               "bool": "boolean", "list": "array", "dict": "object"}
_WELL_KNOWN_OUTPUTS = {"output_filename": "image", "output_dir": "sequence",
                       "video_output_filename": "video"}
_PATH_ROLES = {"ffmpeg_path": "program", "photoshop_path": "program",
               "temp_path": "directory"}


@dataclass
class OutputDoc:
    """一项输出：key 是路径参数，template_key 只用于图片序列。"""
    key: str
    kind: str  # image | sequence | video | data
    enable_key: str | None = None
    template_key: str | None = None
    dtype_key: str | None = None


@dataclass
class ParamDoc:
    """一个参数的完整说明。name 与 --config、请求文件里的写法相同。"""
    name: str
    type: str
    default: Any = None
    default_source: str | None = None  # default_settings | workflow | None
    required: bool = False
    title: str = ""
    description: str = ""
    minimum: float | None = None
    maximum: float | None = None
    step: float | None = None
    options: list[tuple[Any, str]] | None = None
    nullable: bool = False
    advanced: bool = False
    output: bool = False
    # input_file | output_file | output_dir | program | directory
    path_role: str | None = None
    active_when: dict[str, Any] | None = None
    required_when: dict[str, Any] | None = None

    def to_schema(self) -> dict[str, Any]:
        kind = _JSON_TYPES.get(self.type, "string")
        schema: dict[str, Any] = {"type": [kind, "null"] if self.nullable else kind}
        if self.title:
            schema["title"] = self.title
        if self.description:
            schema["description"] = self.description
        if self.default_source is not None:
            schema["default"] = self.default
            schema["x-hnw-default-source"] = self.default_source
        for key, value in (("minimum", self.minimum), ("maximum", self.maximum),
                           ("x-hnw-step", self.step),
                           ("x-hnw-path", self.path_role),
                           ("x-hnw-active-when", self.active_when),
                           ("x-hnw-required-when", self.required_when)):
            if value is not None:
                schema[key] = value
        if self.options is not None:
            schema["enum"] = [value for value, _ in self.options]
            labels = {str(value): label for value, label in self.options
                      if str(value) != label}
            if labels:
                schema["x-hnw-enum-labels"] = labels
        if self.advanced:
            schema["x-hnw-advanced"] = True
        if self.output:
            schema["x-hnw-output"] = True
        return schema


@dataclass
class WorkflowDoc:
    name: str
    path: Path
    title: str
    summary: str
    inputs: list[InputParam]
    input_ui: dict[str, dict[str, Any]]
    routes: list[RouteInfo]
    route_ui: dict[str, dict[str, Any]]
    chosen_routes: dict[str, str]
    params: list[ParamDoc]
    outputs: list[OutputDoc]

    def param(self, name: str) -> ParamDoc | None:
        return next((p for p in self.params if p.name == name), None)


def builtin_workflows() -> dict[str, Path]:
    """内置流程名 → YAML 路径。放进 hoshicore/dag/ 的新流程会自动出现。"""
    suffix = ".meta.yaml"
    return {path.name[:-len(suffix)]: path
            for path in sorted(_BUILTIN_DAG_DIR.glob(f"*{suffix}"))}


def condition_matches(condition: dict[str, Any], values: dict[str, Any]) -> bool:
    """按界面的规则计算 visible_when / required_when 条件。"""
    if "all" in condition:
        return all(condition_matches(child, values) for child in condition["all"])
    current = values.get(condition.get("key"))
    if "eq" in condition:
        return current == condition["eq"]
    if "neq" in condition:
        return current != condition["neq"]
    return bool(current)


def describe_workflow(
    path: str | Path,
    route_choices: dict[str, str] | None = None,
    *,
    all_routes: bool = False,
) -> WorkflowDoc:
    """合并 meta.yaml、ui.yaml 和全局设置，返回流程的完整说明。

    all_routes=True 时列出每个路线选项的参数，否则只列所选（或默认）选项的。

    Raises:
        MetaResolveError: 路线名或选项不存在。
    """
    path = Path(path)
    spec = _load_yaml(str(path))
    name = path.name
    for suffix in (".meta.yaml", ".yaml", ".yml"):
        if name.endswith(suffix):
            name = name[:-len(suffix)]
            break
    ui_path = path.with_name(f"{name}.ui.yaml")
    ui = load_ui_yaml(ui_path) if ui_path.is_file() else {}

    routes = _collect_routes(spec)
    chosen = {route.name: route.default or route.options[0]
              for route in routes if route.options}
    for route_name, option in (route_choices or {}).items():
        route = next((r for r in routes if r.name == route_name), None)
        if route is None:
            raise MetaResolveError(
                f"未知路线 '{route_name}'。可用路线："
                f"{', '.join(r.name for r in routes) or '无'}")
        if option not in route.options:
            raise MetaResolveError(
                f"路线 '{route_name}' 没有选项 '{option}'。"
                f"可用选项：{', '.join(route.options)}")
        chosen[route_name] = option

    settings = _load_default_settings()
    settings_ui = load_ui_yaml(_BUILTIN_DAG_DIR / "global_settings.ui.yaml")
    ui_configs = ui.get("configs") or {}
    params: list[ParamDoc] = []
    for config in _collect_configs(spec.get("configs", {})):
        params.append(_param_doc(config.name, spec["configs"][config.name],
                                 ui_configs, settings, settings_ui))
    for route in routes:
        for option in route.options:
            if not all_routes and chosen[route.name] != option:
                continue
            declared = ((spec.get("route_configs") or {}).get(route.name) or {}
                        ).get(option) or {}
            option_ui = (ui.get("route_configs") or {}).get(option) or {}
            for leaf, param_spec in declared.items():
                params.append(_param_doc(
                    leaf, param_spec, option_ui, settings, settings_ui,
                    route=(route.name, option)))
    known = {param.name for param in params}
    for key, kind in _RUNTIME_SETTINGS.items():
        if key not in known:
            param = _param_doc(key, {"type": kind, "default": None}, {},
                               settings, settings_ui)
            param.advanced = True
            params.append(param)

    return WorkflowDoc(
        name=name, path=path, title=ui.get("title", name),
        summary=ui.get("summary") or spec.get("description", ""),
        inputs=_collect_inputs(spec), input_ui=ui.get("inputs") or {},
        routes=routes, route_ui=ui.get("routes") or {},
        chosen_routes=chosen, params=params,
        outputs=_apply_outputs(params, ui.get("outputs") or []))


def _param_doc(leaf, spec, siblings_ui, settings, settings_ui, route=None) -> ParamDoc:
    """siblings_ui 是同组参数的界面描述，用来查找绑定到同一滑条的另一端。"""
    entry = siblings_ui.get(leaf) or {}
    shared = settings_ui.get(leaf) or {}
    binder = next((other for other in siblings_ui.values()
                   if isinstance(other, dict) and other.get("bind") == leaf), {})

    def pick(key):
        for source in (entry, binder, shared):
            if source.get(key) is not None:
                return source[key]
        return None

    name = f"{route[0]}.{route[1]}.{leaf}" if route else leaf
    has_default = "default" in spec
    default, source = spec.get("default"), "workflow" if has_default else None
    if leaf in settings and (route is None or spec.get("global")):
        default, source, has_default = settings[leaf], "default_settings", True
    options = entry.get("options") or shared.get("options")
    if options is not None:
        options = [(item["value"], str(item.get("label", item["value"])))
                   if isinstance(item, dict) else (item, str(item))
                   for item in options]
    widget = entry.get("widget")
    role = entry.get("path_role") or _PATH_ROLES.get(leaf) or (
        "input_file" if widget in ("file_picker", "mask_picker") else None)

    def localize(condition):
        # ui.yaml writes "route.param" for a sibling of the selected option.
        if condition is None or route is None:
            return condition
        if "all" in condition:
            return {"all": [localize(child) for child in condition["all"]]}
        head, _, tail = str(condition.get("key", "")).partition(".")
        if tail and head == route[0]:
            return {**condition, "key": f"{route[0]}.{route[1]}.{tail}"}
        return condition

    return ParamDoc(
        name=name, type=spec.get("type", "str"),
        default=default, default_source=source,
        required=spec.get("required", not has_default),
        title=entry.get("api_label") or entry.get("label") or shared.get("label", ""),
        description=(entry.get("api_description") or entry.get("description")
                     or shared.get("description", "")),
        minimum=pick("min"), maximum=pick("max"), step=pick("step"),
        options=options,
        nullable=(not spec.get("required", False)
                  and (bool(entry.get("nullable")) or (has_default and default is None)
                       or spec.get("default", 0) is None
                       or any(value is None for value, _ in options or ()))),
        advanced=bool(entry.get("hidden")) or not entry,
        path_role=role,
        active_when=localize(entry.get("visible_when")),
        required_when=localize(entry.get("required_when")))


def _apply_outputs(params: list[ParamDoc], entries: list[dict[str, Any]]) -> list[OutputDoc]:
    """标记由界面输出面板负责的参数，并返回输出列表。"""
    by_name = {param.name: param for param in params}
    outputs = [OutputDoc(entry["filename_key"], entry.get("type", "image"),
                         entry.get("enable_key"), entry.get("template_key"),
                         entry.get("dtype_key")) for entry in entries]
    if not outputs:  # a user pipeline without ui.yaml
        outputs = [OutputDoc(key, kind, template_key="output_template"
                             if kind == "sequence" and "output_template" in by_name else None)
                   for key, kind in _WELL_KNOWN_OUTPUTS.items() if key in by_name]
    for param in params:
        if param.path_role == "output_file" and param.name not in {o.key for o in outputs}:
            outputs.append(OutputDoc(param.name, "data"))

    for entry in entries:
        keys = [entry.get(key) for key in
                ("filename_key", "template_key", "dtype_key", "enable_key")]
        keys += [*(entry.get("format_params") or {}).values(), *(entry.get("params") or [])]
        for key in keys:
            if key in by_name:
                by_name[key].output, by_name[key].advanced = True, False
        dtype = by_name.get(entry.get("dtype_key"))
        if dtype is not None and entry.get("dtype_options"):
            dtype.options = [(value, value) for value in entry["dtype_options"]]
    for output in outputs:
        param = by_name.get(output.key)
        if param is None:
            continue
        param.path_role = "output_dir" if output.kind == "sequence" else "output_file"
        if output.kind != "data":
            param.output, param.advanced = True, False
        if output.enable_key and param.required_when is None:
            param.required_when = {"key": output.enable_key, "eq": True}
    return outputs


_IMAGES_SCHEMA = {
    "description": "图片来源。相对路径按当前目录解析；目录和通配符按自然顺序排序。",
    "anyOf": [
        {"type": "string",
         "description": "目录、单个图片文件，或 @清单文件（UTF-8，每行一个路径）"},
        {"type": "array", "items": {"type": "string"}, "minItems": 1,
         "description": "图片路径列表，保留顺序"},
        {"type": "object", "additionalProperties": False, "properties": {
            "dir": {"type": "string"},
            "pattern": {"type": "string", "description": "文件名通配符，如 *.ARW"},
            "recursive": {"type": "boolean", "default": False},
            "glob": {"type": "string", "description": "带通配符的路径，与 dir 二选一"},
            "list_file": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1,
                      "description": "只取前 N 张，用于快速试跑"}}}]}


def request_schema(doc: WorkflowDoc, *, include_advanced: bool = False) -> dict[str, Any]:
    """生成 run / plan 请求的 JSON Schema。"""
    shown = [p for p in doc.params
             if include_advanced or p.required or not p.advanced]
    inputs = {}
    for item in doc.inputs:
        ui = doc.input_ui.get(item.name) or {}
        entry: dict[str, Any] = ({"$ref": "#/$defs/images"} if item.type == "sequence"
                                 else {"type": "string"})
        entry["title"] = ui.get("label", item.name)
        if ui.get("description"):
            entry["description"] = ui["description"]
        inputs[item.name] = entry
    routes = {}
    for route in doc.routes:
        ui = doc.route_ui.get(route.name) or {}
        option_ui = ui.get("options") or {}
        routes[route.name] = {
            "type": "string", "title": ui.get("label", route.name),
            "enum": route.options, "default": route.default or route.options[0],
            "x-hnw-selected": doc.chosen_routes[route.name],
            "x-hnw-options": {
                option: {key: value for key, value in (
                    ("title", (option_ui.get(option) or {}).get("label", option)),
                    ("description", (option_ui.get(option) or {}).get("description")))
                    if value}
                for option in route.options}}
        if ui.get("visible_when"):
            routes[route.name]["x-hnw-active-when"] = ui["visible_when"]

    def section(properties, required=()):
        result = {"type": "object", "additionalProperties": False,
                  "properties": properties}
        if required:
            result["required"] = list(required)
        return result

    selected = {f"{route}.{option}" for route, option in doc.chosen_routes.items()}
    required_configs = [p.name for p in shown if p.required and (
        "." not in p.name or p.name.rsplit(".", 1)[0] in selected)]
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": doc.name, "description": f"{doc.title}：{doc.summary}",
        "type": "object", "additionalProperties": False,
        "required": ["workflow", "inputs"] + (["configs"] if required_configs else []),
        "properties": {
            "workflow": {"const": doc.name},
            "inputs": section(inputs, [i.name for i in doc.inputs if i.required]),
            "routes": section(routes),
            "configs": section({p.name: p.to_schema() for p in shown},
                               required_configs)},
        "$defs": {"images": _IMAGES_SCHEMA}}
