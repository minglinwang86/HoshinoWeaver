import os
import sys

import argparse
import asyncio
import base64
import json
import math

from loguru import logger as default_logger

from hoshicore.component.runtime_diagnostics import log_runtime_components
# [原代码] 修改前：
# from hoshicore.component.utils import (_make_log_filename, init_logger,
#                                        is_support_format)
# [修改后]
from hoshicore.component.utils import _make_log_filename, init_logger
from hoshicore.engine.executor import DAGExecutionError
from hoshicore.engine.inspect import InspectResult, inspect_yaml
from hoshicore.engine.preflight import (PreflightAbortError, PreflightAction,
                                        CheckResult)
# [原代码] 修改前：
# from hoshicore.engine.wiring import _read_raw_settings, run_from_yaml
# [修改后]
from hoshicore.engine import service
# workflow_bench.py and the CLI tests import these names from here.
from hoshicore.engine.service import (_check_route_names, _coerce_value,
                                      _dir_to_file_list,
                                      _resolve_config_overrides,
                                      _resolve_input_value)
from hoshicore.engine.wiring import _load_default_settings, run_from_yaml


def _parse_kv_list(items: list[str], flag_name: str) -> dict[str, str]:
    """Parse a list of KEY=VALUE strings into a dict."""
    result: dict[str, str] = {}
    for item in items:
        if "=" not in item:
            print(f"错误：{flag_name} 格式应为 KEY=VALUE，得到：{item}",
                  file=sys.stderr)
            sys.exit(1)
        k, v = item.split("=", 1)
        result[k.strip()] = v.strip()
    return result
# [原代码] 修改前：
# def _coerce_value(raw: str, declared_type: str | None) -> object:
#     """Coerce a CLI string value to the appropriate Python type."""
#     if declared_type == "bool":
#         return raw.lower() in ("true", "1", "yes")
#     if declared_type == "int":
#         return int(raw)
#     if declared_type == "float":
#         return float(raw)
#     if declared_type in ("dict", "list"):
#         return json.loads(raw)
#     if declared_type == "str" or declared_type is None:
#         return raw
#     return raw
#
#
# def _resolve_config_overrides(
#     raw_overrides: dict[str, str],
#     inspect_result: InspectResult,
# ) -> dict[str, object]:
#     """Resolve CLI config names and coerce their values.
#
#     Route configs accept either their full dotted name or a leaf name when
#     that leaf is unique among the currently selected routes. Unknown and
#     ambiguous names are rejected so a typo cannot silently use a default.
#     """
#     configs = {c.name: c for c in inspect_result.configs}
#     route_configs = {c.name: c for c in inspect_result.route_configs}
#     runtime_config_types: dict[str, str | None] = {}
#     for name, entry in _read_raw_settings().items():
#         if name == "output_format" or not isinstance(entry, dict):
#             continue
#         value = entry.get("value")
#         value_type = type(value).__name__ if value is not None else None
#         runtime_config_types[name] = value_type
#     route_config_leaves: dict[str, list[str]] = {}
#     for full_name in route_configs:
#         leaf = full_name.rsplit(".", 1)[-1]
#         route_config_leaves.setdefault(leaf, []).append(full_name)
#
#     resolved: dict[str, object] = {}
#     for supplied_name, raw_value in raw_overrides.items():
#         if supplied_name in configs:
#             target_name = supplied_name
#             declared_type = configs[supplied_name].type
#         elif supplied_name in route_configs:
#             target_name = supplied_name
#             declared_type = route_configs[supplied_name].type
#         elif supplied_name in runtime_config_types:
#             target_name = supplied_name
#             declared_type = runtime_config_types[supplied_name]
#         else:
#             matches = route_config_leaves.get(supplied_name, [])
#             if len(matches) == 1:
#                 target_name = matches[0]
#                 declared_type = route_configs[target_name].type
#             elif len(matches) > 1:
#                 choices = ", ".join(matches)
#                 raise ValueError(
#                     f"配置项 '{supplied_name}' 有歧义，请使用完整名称：{choices}")
#             else:
#                 known = sorted([
#                     *configs, *route_configs, *runtime_config_types])
#                 hint = f" 可用配置项：{', '.join(known)}" if known else ""
#                 raise ValueError(f"未知配置项 '{supplied_name}'。{hint}")
#         resolved[target_name] = _coerce_value(raw_value, declared_type)
#     return resolved
#
#
# def _dir_to_file_list(dir_path: str) -> list[str]:
#     """List supported image files in a directory, sorted."""
#     entries = os.listdir(dir_path)
#     entries.sort()
#     return [os.path.join(dir_path, x) for x in entries if is_support_format(x)]
#
#
# def _read_input_list_file(list_path: str) -> list[str]:
#     """Read a newline-separated input path list (UTF-8; blank/# lines ignored)."""
#     with open(list_path, "r", encoding="utf-8-sig") as handle:
#         entries = []
#         for raw_line in handle:
#             line = raw_line.strip()
#             if line and not line.startswith("#"):
#                 entries.append(line)
#     return entries
#
#
# def _resolve_input_value(value: str) -> object:
#     """Resolve a single --input VALUE into the launcher's input payload.
#
#     Supported forms, first match wins:
#         ``@<file>``    newline-separated path list, e.g. ``@E:/tmp/lights.txt``
#         ``<dir>``      existing directory expanded to sorted supported files
#         ``[...]``      JSON array of paths, e.g. ``["a.tif","b.tif"]``
#         anything else  passed through unchanged (backward compatible)
#     """
#     if value.startswith("@"):
#         list_path = value[1:]
#         if not os.path.isfile(list_path):
#             raise ValueError(f"输入清单文件不存在：{list_path}")
#         return _read_input_list_file(list_path)
#     if os.path.isdir(value):
#         return _dir_to_file_list(value)
#     if value.startswith("["):
#         try:
#             parsed = json.loads(value)
#         except json.JSONDecodeError:
#             return value
#         if isinstance(parsed, list):
#             return [str(item) for item in parsed]
#     return value
# [修改后] 已移除


def _print_inspect(result: InspectResult) -> None:
    """Pretty-print the inspect result."""
    print(f"Pipeline: {os.path.basename(result.yaml_path)}")
    if result.description:
        print(f"Description: {result.description}")
    print()

    # Inputs
    if result.inputs:
        print("=== Inputs ===")
        for inp in result.inputs:
            req_str = "[REQUIRED]" if inp.required else "(optional)"
            print(f"  {inp.name:<20s} {inp.type:<12s} {req_str}")
        print()

    # Routes
    if result.routes:
        print("=== Routes ===")
        for route in result.routes:
            opts = []
            for opt in route.options:
                if opt == route.default:
                    opts.append(f"{opt}*")
                else:
                    opts.append(opt)
            print(f"  {route.name:<20s} options: {', '.join(opts)}")
        print("  (* = default)")
        print()

    # Global configs
    if result.configs:
        print("=== Configs ===")
        for cfg in result.configs:
            if cfg.has_default:
                info = f"default={_format_default(cfg.default)}"
            elif not cfg.required:
                info = "(optional, no default)"
            else:
                info = "[REQUIRED]"
            print(f"  {cfg.name:<24s} {cfg.type:<8s} {info}")
        print()

    # Route configs
    if result.route_configs:
        print("=== Route Configs ===")
        for cfg in result.route_configs:
            if cfg.has_default:
                info = f"default={_format_default(cfg.default)}"
            else:
                info = "[REQUIRED]"
            print(f"  {cfg.name:<40s} {cfg.type:<8s} {info}")
        print()


def _format_default(value: object) -> str:
    if isinstance(value, str):
        return f'"{value}"'
    if value is None:
        return "null"
    if isinstance(value, bool):
        return str(value).lower()
    return str(value)


def _cli_preflight_callback(result: CheckResult) -> PreflightAction:
    """CLI 预检回调：打印警告和建议，等待用户选择。"""
    print("\n" + "=" * 60)
    print(f"  {result.check_name}警告")
    print("=" * 60)

    for issue in result.issues:
        print(f"  ⚠ {issue.message}")

    has_fix = result.has_fix
    if has_fix:
        print("\n建议修复方案：")
        for issue in result.issues:
            if issue.fix is not None:
                print(f"  {issue.fix.config_key}: {issue.fix.current_value} -> {issue.fix.proposed_value}"
                      f" ({issue.fix.reason})")
    else:
        print("\n无可用的自动修复方案。")

    print("\n请选择操作：")
    if has_fix:
        suffix = "（问题仍可能存在）" if result.still_problematic_after_fix else ""
        print(f"  [A] 应用修复并继续{suffix}")
    print("  [I] 忽略警告，按原配置继续")
    print("  [Q] 中止执行")
    print()

    while True:
        try:
            choice = input("输入选择: ").strip().upper()
        except (EOFError, KeyboardInterrupt):
            return "abort"
        if choice in ("A", "APPLY") and has_fix:
            return "apply"
        if choice in ("I", "IGNORE"):
            return "ignore"
        if choice in ("Q", "QUIT", "ABORT"):
            return "abort"
        hint = "A、I 或 Q" if has_fix else "I 或 Q"
        print(f"  无效输入，请输入 {hint}")


def _make_preflight_callback(mode: str):
    """Build the preflight callback for the requested ``--preflight`` mode.

    ``ask`` keeps the interactive CLI prompt. The other modes answer every
    preflight prompt deterministically so an automated run never blocks on
    stdin; every issue is still logged so the decision stays auditable.
    """
    if mode == "ask":
        return _cli_preflight_callback

    def _fixed_callback(result: CheckResult) -> PreflightAction:
        for issue in result.issues:
            default_logger.warning(
                f"[Preflight][--preflight={mode}] {issue.message}")
        return mode  # type: ignore[return-value]

    return _fixed_callback


# ── 供脚本和 AI 调用的子命令 ──────────────────────────────────────────────────
#
# 第一个参数是子命令名时走这里，否则保持原来的用法。标准输出只有 JSON，日志写到
# 标准错误。说明见 skills/hoshinoweaver/SKILL.md。

SUBCOMMANDS = ("commands", "meteor-box", "workflows", "schema", "check", "plan", "run", "jobs", "preview",
               "mask", "settings", "doctor", "mcp", "meteor-evaluate", "mask-edit", "meteor-review", "meteor-frames")


class _JsonParser(argparse.ArgumentParser):
    """写错命令时给出 JSON 错误，而不是打印用法后退出。"""

    def error(self, message):
        raise service.ServiceError("USAGE", message, hint=self.format_usage().strip())


def _subcommand_parser() -> _JsonParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="默认就是 JSON，仅为兼容")
    common.add_argument("--text", action="store_true", help="输出便于阅读的文字，格式不保证稳定")
    common.add_argument("--debug", action="store_true", help="在标准错误输出全部日志")
    common.add_argument("--allow-root", action="append", default=[], metavar="DIR",
                        help="只允许读写这些目录（可重复），也可用环境变量 HNW_ALLOWED_ROOTS")

    custom = argparse.ArgumentParser(add_help=False)
    custom.add_argument("--workflow-file", metavar="YAML", help="使用自定义流程文件")
    custom.add_argument("--workflow-sha256", metavar="SHA256", help="要求自定义流程文件与 workflows 返回的摘要一致")
    request = argparse.ArgumentParser(add_help=False, parents=[custom])
    request.add_argument("--request", metavar="FILE", help="JSON 请求文件，- 表示标准输入")
    request.add_argument("--workflow", metavar="NAME")
    for flag, name in (("--input", "inputs"), ("--route", "routes"), ("--config", "configs")):
        request.add_argument(flag, action="append", default=[], dest=name, metavar="KEY=VALUE")

    output = argparse.ArgumentParser(add_help=False)
    output.add_argument("--public", action="store_true", help="限制程序路径和加载器，需指定允许目录")
    output.add_argument("--overwrite", action="store_true", help="允许覆盖已有输出")
    output.add_argument("--mkdir", action="store_true", help="自动创建输出目录")
    output.add_argument("--skip-unreadable", action="store_true", help="跳过坏帧，而不是报错")

    parser = _JsonParser(prog="launcher", description="HoshinoWeaver 命令行接口")
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name, text, *parents):
        return commands.add_parser(name, help=text, description=text,
                                   parents=[common, *parents])

    from hoshicore.engine.review_box import add_box_arguments
    add_box_arguments(add("meteor-box", "把流星预览选框换算为原图审核草案"))
    add("commands", "列出命令、参数和调用约定")
    sub = add("meteor-frames", "复核 Argo frames 返回的逐帧排查页")
    sub.add_argument("--request", required=True, help="逐帧 JSON 文件，- 表示标准输入")
    sub = add("meteor-review", "审核 Argo candidates 返回的候选页")
    sub.add_argument("--request", required=True, help="候选 JSON 文件，- 表示标准输入")
    sub.add_argument("--margin", type=float, default=0.05)
    for name in ("meteor-evaluate", "mask-edit"):
        sub = add(name, "评估已标注流星帧" if name == "meteor-evaluate" else "基于笔画列表生成新蒙版")
        sub.add_argument("--request", required=True, help="JSON 文件或 - 表示标准输入")
    trusted = argparse.ArgumentParser(add_help=False)
    trusted.add_argument("--workflow-file", action="append", default=[], help="登记用户信任的 YAML（可重复）")
    sub = add("workflows", "列出流程", trusted)
    sub = add("schema", "流程的参数说明（JSON Schema）", custom)
    sub.add_argument("workflow", nargs="?")
    sub.add_argument("--route", action="append", default=[], dest="routes", metavar="KEY=VALUE")
    sub.add_argument("--all", action="store_true", help="包含全部路线和高级参数")
    sub = add("check", "检查输入图片", request)
    sub.add_argument("--deep", action="store_true", help="完整解码每一帧")
    add("plan", "试运行：校验、预检和估算，不写文件", request, output)
    sub = add("run", "执行", request, output)
    sub.add_argument("--preflight", choices=("stop", "apply", "ignore"), default="stop",
                     help="预检有问题时：停下（默认）、应用修复、忽略")
    sub.add_argument("--timeout", type=float, metavar="SECONDS")
    sub.add_argument("--events", action="store_true", help="逐行输出进度事件，最后一行是结果")
    sub.add_argument("--detach", action="store_true", help="后台执行，立即返回任务编号")
    sub.add_argument("--job", help=argparse.SUPPRESS)
    sub = add("jobs", "查看和取消任务")
    actions = sub.add_subparsers(dest="action", required=True)
    action = actions.add_parser("list", parents=[common])
    action.add_argument("--limit", type=int, default=20)
    action = actions.add_parser("events", parents=[common])
    action.add_argument("job_id")
    action.add_argument("--cursor", type=int, default=0)
    action.add_argument("--limit", type=int, default=50)
    action = actions.add_parser("status", parents=[common])
    action.add_argument("job_id")
    action.add_argument("--wait", type=float, default=0, metavar="SECONDS")
    action = actions.add_parser("cancel", parents=[common])
    action.add_argument("job_id")
    sub = add("preview", "生成预览图和统计")
    sub.add_argument("image")
    target = sub.add_mutually_exclusive_group(required=True)
    target.add_argument("--output", help="保存预览图")
    target.add_argument("--inline", action="store_true", help="不写文件，返回 data.image 中的 JPEG")
    sub.add_argument("--max-edge", type=int, default=1536)
    sub.add_argument("--crop", metavar="X,Y,W,H", help="只看原图的一块")
    sub.add_argument("--stretch", choices=("none", "auto"), default="none")
    sub.add_argument("--overwrite", action="store_true")
    sub = add("mask", "识别天空，生成遮罩（白色为天空）")
    sub.add_argument("image")
    sub.add_argument("--output", required=True)
    sub.add_argument("--threshold", type=float, default=0.5)
    sub.add_argument("--invert", action="store_true")
    sub.add_argument("--preview", help="另存一张叠加示意图")
    sub.add_argument("--inline", action="store_true", help="在 data.image 返回叠色 JPEG")
    sub.add_argument("--overwrite", action="store_true")
    sub = add("settings", "查看和修改全局设置")
    actions = sub.add_subparsers(dest="action", required=True)
    authorized = argparse.ArgumentParser(add_help=False)
    authorized.add_argument("--allow-setting", action="append", default=[], help="逐项授权非路径设置，并启用 --public")
    settings = argparse.ArgumentParser(add_help=False, parents=[common, authorized])
    settings.add_argument("--public", action="store_true", help="隐藏路径，仅允许更新授权项的用户覆盖值")
    actions.add_parser("list", parents=[settings])
    action = actions.add_parser("set", parents=[settings])
    action.add_argument("key")
    action.add_argument("value")
    action = actions.add_parser("unset", parents=[settings])
    action.add_argument("key")
    add("doctor", "环境诊断")
    add("mcp", "启动 MCP 服务（标准输入输出）", trusted, authorized)
    return parser


def _pairs(items: list[str], flag: str) -> dict[str, str]:
    result = {}
    for item in items:
        key, separator, value = item.partition("=")
        if not separator or not key.strip():
            raise service.ServiceError("USAGE", f"{flag} 格式应为 KEY=VALUE，得到：{item}")
        if key.strip() in result:
            raise service.ServiceError("USAGE", f"{flag} {key.strip()} 给了两次")
        result[key.strip()] = value.strip()
    return result


def _request_object(args, policy):
    raw: dict = {}
    if args.request:
        try:
            if args.request == "-":
                content = sys.stdin.buffer.read()
            else:
                with open(policy.check(args.request, "request"), "rb") as handle:
                    content = handle.read()
            raw = json.loads(content.decode("utf-8-sig"))
        except OSError as error:
            raise service.ServiceError("USAGE", f"无法读取请求文件：{error}",
                                       field="request") from error
        except ValueError as error:
            raise service.ServiceError("USAGE", f"请求不是有效的 UTF-8 JSON：{error}",
                                       field="request") from error
        if not isinstance(raw, dict):
            raise service.ServiceError("USAGE", "请求应为 JSON 对象", field="request")
    return raw


def _raw_request(args, policy) -> tuple[dict, set[str]]:
    """合并 --request 与命令行参数，命令行优先。"""
    raw = _request_object(args, policy)
    if args.workflow:
        raw["workflow"] = args.workflow
    configs = _pairs(args.configs, "--config")
    for key, values in (("inputs", _pairs(args.inputs, "--input")),
                        ("routes", _pairs(args.routes, "--route")), ("configs", configs)):
        current = raw.get(key, {})
        if not isinstance(current, dict):
            raise service.ServiceError("USAGE", f"{key} 应为对象", field=key)
        raw[key] = {**current, **values}
    return raw, set(configs)


def _inline_jpeg(jpeg):
    return {"mime_type": "image/jpeg", "data": base64.b64encode(jpeg).decode("ascii")}


def _run_subcommand(args, write) -> dict:
    """执行一个子命令并返回结果外层；write 用于输出进度事件。"""
    command = args.command
    policy = service.PathPolicy.from_environment(args.allow_root)
    if command == "commands":
        from hoshicore.engine.cli_catalog import describe
        return service.envelope(command, describe(_subcommand_parser(), "main"))
    if command == "meteor-box":
        from hoshicore.engine.review_box import draft_box
        return service.envelope(command, draft_box(
            _request_object(args, policy), args.frame_id, args.view, args.xywh))
    if command == "meteor-frames":
        return service.envelope(command, service.review_frames(_request_object(args, policy)))
    if command == "meteor-review":
        return service.envelope(command, service.review_page(_request_object(args, policy), args.margin))
    if command == "meteor-evaluate":
        return service.envelope(command, service.evaluate_review(_request_object(args, policy)))
    if command == "mask-edit":
        return service.envelope(command, service.edit_mask(_request_object(args, policy), policy))
    if command == "workflows":
        registered = service.register_workflows(args.workflow_file, policy)
        return service.envelope(command, service.list_workflows(registered))
    if getattr(args, "workflow_sha256", None) is not None:
        service.check_workflow_digest(args.workflow_file, args.workflow_sha256, policy)
    if command == "schema":
        return service.envelope(command, service.workflow_schema(
            args.workflow, _pairs(args.routes, "--route"), include_advanced=args.all,
            workflow_file=args.workflow_file, policy=policy))
    if command == "doctor":
        data, warnings = service.diagnose()
        return service.envelope(command, data, warnings=warnings)
    if command == "preview":
        crop = args.crop.split(",") if args.crop else None
        options = dict(policy=policy, max_edge=args.max_edge, crop=crop, stretch=args.stretch)
        if args.inline:
            if args.overwrite:
                raise service.ServiceError("USAGE", "--inline 不需要 --overwrite")
            if args.max_edge > 2048:
                raise service.ServiceError("INVALID_VALUE", "内联预览长边上限为 2048", field="max_edge")
            jpeg, data = service.render_preview(args.image, **options)
            return service.envelope(command, {**data, "image": _inline_jpeg(jpeg)})
        return service.envelope(command, service.save_preview(
            args.image, args.output, overwrite=args.overwrite, **options))
    if command == "mask":
        overlays = []
        data, warnings = service.create_mask(
            args.image, args.output, threshold=args.threshold, invert=args.invert,
            preview=args.preview, overwrite=args.overwrite, policy=policy,
            preview_callback=overlays.append if args.inline else None)
        if args.inline:
            data["image"] = _inline_jpeg(overlays[0])
        return service.envelope(command, data, warnings=warnings)
    if command == "settings":
        name = f"settings.{args.action}"
        if args.public or args.allow_setting:
            allowed = service.approved_setting_keys(args.allow_setting)
            if args.action == "list":
                return service.envelope(name, {**service.list_settings(public=True), "writable": sorted(allowed)})
            return service.envelope(name, service.set_public_setting(
                allowed, args.key, getattr(args, "value", None), args.action == "set", policy=policy))
        if args.action == "list":
            return service.envelope(name, service.list_settings())
        return service.envelope(name, service.change_setting(
            args.key, getattr(args, "value", None), enable=args.action == "set"))
    if command == "jobs":
        name = f"jobs.{args.action}"
        access = policy if policy.roots else None
        if args.action == "list":
            return service.envelope(name, service.list_jobs(args.limit, policy=access))
        if args.action == "events":
            return service.envelope(name, service.job_events(args.job_id, args.cursor, args.limit, policy=access))
        if args.action == "cancel":
            return service.envelope(name, service.cancel_job(args.job_id, policy=access))
        return service.envelope(name, service.job_status(args.job_id, args.wait, policy=access))
    if command == "run" and args.job:
        return service.run_job(args.job)

    raw, from_cli = _raw_request(args, policy)
    if command == "check":
        data, warnings = service.check_inputs(
            raw["inputs"], policy, workflow=raw.get("workflow"), deep=args.deep,
            workflow_file=args.workflow_file, routes=raw["routes"])
        return service.envelope(command, data, warnings=warnings)
    if args.public and not policy.roots:
        raise service.ServiceError("USAGE", "--public 需要 --allow-root 或 HNW_ALLOWED_ROOTS")
    request = service.build_request(raw, policy, workflow_file=args.workflow_file,
                                    from_cli=from_cli, allow_programs=not args.public)
    if command == "plan":
        data, _ = service.plan_run(request, overwrite=args.overwrite, mkdir=args.mkdir,
                                   skip_unreadable=args.skip_unreadable)
        next_steps = []
        if data["runnable"]:
            next_steps.append(service.command_line("run", *args.plan_args))
        return service.envelope(command, data, warnings=data.pop("warnings"), next=next_steps)
    if args.timeout is not None and (not math.isfinite(args.timeout) or args.timeout <= 0):
        raise service.ServiceError("USAGE", "--timeout 应大于 0")
    options = service.RunOptions(
        preflight=args.preflight, overwrite=args.overwrite, mkdir=args.mkdir,
        skip_unreadable=args.skip_unreadable, timeout_s=args.timeout)
    if args.detach:
        data = service.start_job(request, options, policy)
        return service.envelope(command, data, next=[
            service.command_line("jobs", "status", data["job_id"], "--wait", "30")])
    job_id = service.create_job(request, options, policy)
    return service.run_job(job_id, write if args.events else lambda event: None)


def _claim_stdout():
    """返回专用于结果的输出流，并把其他代码对标准输出的写入转到标准错误。

    第三方库可能直接向标准输出打印，会破坏 JSON。
    """
    try:
        if sys.stdout.fileno() != 1:
            raise OSError
        stream = os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n")
        os.dup2(2, 1)
        sys.stdout = sys.stderr
        return stream
    except (AttributeError, OSError, ValueError):  # replaced by a test or host
        return sys.stdout


def service_main(argv: list[str]) -> int:
    """子命令入口，返回退出码。"""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    command = argv[0]
    default_logger.remove()
    # The worker keeps full diagnostic logs. DAG failures also propagate through
    # several nodes; report the single structured root cause unless debugging.
    sink = default_logger.add(sys.stderr, level="WARNING",
                              filter=lambda record: command != "run"
                              or record["level"].name == "WARNING")
    parser = _subcommand_parser()
    if command == "mcp":
        try:
            args = parser.parse_args(argv)
            from hoshicore.mcp_server import serve
            serve(service.PathPolicy.from_environment(args.allow_root),
                  workflow_files=args.workflow_file, allowed_settings=args.allow_setting)
            return 0
        except ImportError as error:
            print(f"MCP 服务需要安装 mcp 包：pip install mcp（{error}）", file=sys.stderr)
            return 1
        except service.ServiceError as error:
            print(error.message, file=sys.stderr)
            return error.exit_code
    if not {"-h", "--help"} & set(argv):
        stream = _claim_stdout()
    else:
        stream = sys.stdout
    as_text = "--text" in argv

    def write(payload):
        stream.write(json.dumps(payload, ensure_ascii=False) + "\n")
        stream.flush()

    try:
        args = parser.parse_args(argv)
        if command == "plan":
            args.plan_args = argv[1:]
        if args.debug:
            default_logger.remove(sink)
            default_logger.add(sys.stderr, level="DEBUG")
        result = _run_subcommand(args, write)
    except service.ServiceError as error:
        result = service.envelope(command, error=error)
    except KeyboardInterrupt:
        result = service.envelope(command, error=service.ServiceError("CANCELLED", "已中断"))
    except Exception as error:
        default_logger.exception("Subcommand failed")
        result = service.envelope(command, error=service.ServiceError(
            "INTERNAL", f"{type(error).__name__}: {error}",
            hint="这是程序内部错误，请加 --debug 查看日志"))
    if as_text:
        import yaml
        stream.write(yaml.safe_dump(json.loads(json.dumps(result)), allow_unicode=True,
                                    sort_keys=False))
        stream.flush()
    else:
        write(result)
    return 0 if result["ok"] else service.EXIT_CODES[result["error"]["code"]]


def main():
    if len(sys.argv) > 1 and sys.argv[1] in SUBCOMMANDS:
        sys.exit(service_main(sys.argv[1:]))
    parser = argparse.ArgumentParser(
        # [原代码] 修改前：
        # description="Run the DAG-based image processing pipeline.")
        # [修改后]
        description="Run the DAG-based image processing pipeline.",
        epilog=f"Scripts and AI agents: launcher <{'|'.join(SUBCOMMANDS)}> "
        "(JSON output, see skills/hoshinoweaver/SKILL.md).")
    parser.add_argument("config",
                        type=str,
                        help="Path to the YAML configuration file.")
    parser.add_argument("dir",
                        type=str,
                        nargs="?",
                        default=None,
                        help="Directory containing the input images "
                        "(shortcut for --input fnames=<dir>).")
    parser.add_argument(
        "--route",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="Route selection (repeatable), e.g. --route stacker=sigma_clip")
    parser.add_argument(
        "--input",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        dest="inputs",
        help="Global input (repeatable). VALUE may be: a directory of images "
             "(expanded and sorted), @<list file> (newline-separated paths, "
             "'#' comments allowed), or a JSON array like '[\"a.tif\",\"b.tif\"]'. "
             "Example: --input fnames=@lights.txt")
    parser.add_argument(
        "--config",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        dest="configs",
        help="Global config (repeatable), e.g. --config int_weight=true")
    parser.add_argument("--inspect",
                        action="store_true",
                        help="Show parameter schema and exit.")
    parser.add_argument(
        "--preflight",
        choices=("ask", "apply", "ignore", "abort"),
        default="ask",
        help="Preflight policy: ask (interactive prompt, default), apply fixes, "
        "ignore warnings and continue, or abort the run.")
    parser.add_argument(
        "--log-path",
        default=None,
        metavar="PATH",
        help="Explicit log file path (default: logs/hnw_<ver>_<os>_<task>_<ts>.log).")
    parser.add_argument("--no-progress",
                        action="store_true",
                        help="Disable tqdm progress bars (useful for automation).")
    log_group = parser.add_mutually_exclusive_group()
    log_group.add_argument("--debug",
                           action="store_true",
                           help="Enable DEBUG level logging.")
    log_group.add_argument(
        "--trace",
        action="store_true",
        help="Enable TRACE level logging (includes [MEM] diagnostics).")

    args = parser.parse_args()

    task = os.path.splitext(os.path.basename(args.config))[0]
    log_path = (os.path.abspath(args.log_path) if args.log_path
                else _make_log_filename(task))
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    logger = init_logger(default_logger, args.debug, args.trace, log_path,
                         # [原代码] 修改前：
                         # task=task)
                         # [修改后]
                         task=task,
                         level=_load_default_settings().get("log_level"))
    # Printed exactly once so callers can discover the log file without guessing.
    print(f"[Launcher] log file: {log_path}", flush=True)
    logger.debug(f"[Launcher] log file: {log_path}")
    log_runtime_components(logger)

    yaml_path = args.config
    if not os.path.isfile(yaml_path):
        logger.error(f"Config file does not exist: {yaml_path}")
        sys.exit(1)

    # Route choices
    route_choices = _parse_kv_list(args.route, "--route")

    try:
        inspect_result = inspect_yaml(yaml_path,
                                      route_choices=route_choices or None)
        _check_route_names(route_choices, inspect_result)
    except ValueError as exc:
        logger.error(f"流程或路线无效：{exc}")
        sys.exit(1)

    # --inspect mode
    if args.inspect:
        # [原代码] 修改前：
        # result = inspect_yaml(yaml_path,
        #                       route_choices=route_choices or None)
        # _print_inspect(result)
        # [修改后]
        _print_inspect(inspect_result)
        return 0

    # Build global_inputs from dir shortcut + --input flags
    input_overrides = _parse_kv_list(args.inputs, "--input")
    global_inputs: dict[str, object] = {}

    if args.dir:
        if not os.path.isdir(args.dir):
            logger.error(f"Directory does not exist: {args.dir}")
            sys.exit(1)
        global_inputs["fnames"] = _dir_to_file_list(args.dir)

    sequence_inputs = {inp.name for inp in inspect_result.inputs
                       if inp.type == "sequence"}
    for key, val in input_overrides.items():
        try:
            # [原代码] 修改前：
            # global_inputs[key] = _resolve_input_value(val)
            # [修改后]
            resolved = _resolve_input_value(val)
            # A bare file path would otherwise be iterated character by character.
            global_inputs[key] = ([resolved] if key in sequence_inputs
                                  and isinstance(resolved, str) else resolved)
        except (OSError, ValueError) as exc:
            logger.error(f"命令行输入无效：{exc}")
            sys.exit(1)

    # Build global_configs from --config flags with type coercion
    config_overrides = _parse_kv_list(args.configs, "--config")
    # [原代码] 修改前：
    # inspect_result = inspect_yaml(yaml_path, route_choices=route_choices or None)
    # [修改后] 已移除
    try:
        global_configs = _resolve_config_overrides(
            config_overrides, inspect_result)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        logger.error(f"命令行配置无效：{exc}")
        sys.exit(1)

    # Validate required inputs
    for inp in inspect_result.inputs:
        if inp.required and inp.name not in global_inputs:
            logger.error(
                f"Required input '{inp.name}' not provided. "
                f"Use positional dir argument or --input {inp.name}=<path>")
            sys.exit(1)

    try:
        asyncio.run(
            run_from_yaml(yaml_path,
                          global_inputs,
                          global_configs,
                          progress=not args.no_progress,
                          route_choices=route_choices,
                          preflight_callback=_make_preflight_callback(
                              args.preflight)))
    except KeyboardInterrupt:
        print("\n已中止", file=sys.stderr)
        sys.exit(130)
    except PreflightAbortError as e:
        logger.error(f"预检中止：{e}")
        sys.exit(2)
    except DAGExecutionError as e:
        logger.error(
            f"节点 '{e.root_node}' 执行失败: "
            f"{type(e.root_cause).__name__}: {e.root_cause}")
        if len(e.failed_nodes) > 1:
            for name, exc in e.failed_nodes[1:]:
                logger.error(
                    f"  同时失败: {name}: {type(exc).__name__}: {exc}")
        if e.cancelled_nodes:
            logger.info(
                f"  ({len(e.cancelled_nodes)} 个节点因此取消)")
        if args.debug or args.trace:
            raise
        sys.exit(1)
    except Exception as e:
        root = e.__cause__ if e.__cause__ is not None else e
        logger.error(f"{type(root).__name__}: {root}")
        if args.debug or args.trace:
            raise
        sys.exit(1)


if __name__ == "__main__":
    main()
