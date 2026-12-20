import os
import sys

import argparse
import asyncio
import json

from loguru import logger as default_logger

from hoshicore.component.runtime_diagnostics import log_runtime_components
from hoshicore.component.utils import _make_log_filename, init_logger
from hoshicore.engine.executor import DAGExecutionError
from hoshicore.engine.inspect import InspectResult, inspect_yaml
from hoshicore.engine.preflight import (PreflightAbortError, PreflightAction,
                                        CheckResult)
# Keep the launcher helpers available to existing command clients.
from hoshicore.agent.cli import (SUBCOMMANDS, _run_subcommand, _subcommand_parser,
                                 service_main)
# workflow_bench.py and the CLI tests import these names from here.
from hoshicore.engine.launcher_inputs import (_check_route_names, _coerce_value,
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

def main():
    if len(sys.argv) > 1 and sys.argv[1] in SUBCOMMANDS:
        sys.exit(service_main(sys.argv[1:]))
    parser = argparse.ArgumentParser(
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
            resolved = _resolve_input_value(val)
            # A bare file path would otherwise be iterated character by character.
            global_inputs[key] = ([resolved] if key in sequence_inputs
                                  and isinstance(resolved, str) else resolved)
        except (OSError, ValueError) as exc:
            logger.error(f"命令行输入无效：{exc}")
            sys.exit(1)

    # Build global_configs from --config flags with type coercion
    config_overrides = _parse_kv_list(args.configs, "--config")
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
