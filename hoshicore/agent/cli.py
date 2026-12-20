"""JSON subcommands and optional MCP startup for HoshinoWeaver."""
import argparse
import base64
import json
import math
import os
import sys

from loguru import logger as default_logger

from . import service
from .sequence_service import COMMANDS as SEQUENCE_COMMANDS


SUBCOMMANDS = ("commands", "allsky", "meteor-box", "workflows", "schema", "check", "plan", "run", "jobs", "preview",
               "mask", "settings", "doctor", "mcp", "meteor-evaluate", "mask-edit", "meteor-review", "meteor-frames", *SEQUENCE_COMMANDS)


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

    for name, description in SEQUENCE_COMMANDS.items():
        sub = add(name, description)
        sub.add_argument("--request", required=True, help="JSON file or stdin (-)")
        sub.add_argument("--summary", action="store_true")
    from .review_box import add_box_arguments
    add_box_arguments(add("meteor-box", "把流星预览选框换算为原图审核草案"))
    sub = add("allsky", "全天域重投影，或在现有画布上按编号移动并叠加独立流星层")
    sub.add_argument("--request", required=True, help="JSON 文件或 -，含 source、output，可选 input_space、preset、long_edge、roll_deg、meteor_layers、sky_mask、placement")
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
    action.add_argument("--summary", action="store_true", help="仅显示进度、统计和首条失败")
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
        from .cli_catalog import describe
        return service.envelope(command, describe(_subcommand_parser(), "main"))
    if command in SEQUENCE_COMMANDS:
        return service.envelope(command, service.sequence(
            command, _request_object(args, policy), policy, summary=args.summary))
    if command == "meteor-box":
        from .review_box import draft_box
        return service.envelope(command, draft_box(
            _request_object(args, policy), args.frame_id, args.view, args.xywh))
    if command == "meteor-frames":
        return service.envelope(command, service.review_frames(_request_object(args, policy)))
    if command == "meteor-review":
        return service.envelope(command, service.review_page(_request_object(args, policy), args.margin))
    if command == "meteor-evaluate":
        return service.envelope(command, service.evaluate_review(_request_object(args, policy)))
    if command == "allsky":
        from .allsky_render import render
        return service.envelope(command, render(_request_object(args, policy), policy))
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
        detail = "summary" if args.summary else "full"
        return service.envelope(name, service.job_status(args.job_id, args.wait, policy=access, detail=detail))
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
            from .mcp_server import serve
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
