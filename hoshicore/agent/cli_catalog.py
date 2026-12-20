"""Discover native CLI arguments from the live parser without loading optional adapters."""
import argparse

from .ai_protocol import EXIT_CODES


def _argument(action):
    # Only public flags and positionals. Never expose the private worker hooks.
    spec = {"name": action.dest, "flags": action.option_strings,
            "required": action.required if action.option_strings else action.nargs not in ("?", "*"),
            "type": {int: "integer", float: "number"}.get(action.type, "string")}
    if action.nargs == 0:
        spec["type"] = "boolean"
    elif action.nargs is not None:
        spec["nargs"] = action.nargs
    if isinstance(action, argparse._AppendAction):
        spec["repeatable"] = True
    if action.default != argparse.SUPPRESS and action.default is not None:
        spec["default"] = action.default
    if action.choices:
        spec["choices"] = list(action.choices)
    if action.metavar:
        spec["metavar"] = action.metavar
    if action.help:
        spec["help"] = action.help
    return spec


def _leaves(parser, path=()):
    # argparse does not offer a public visitor for nested subcommands.
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for name, child in action.choices.items():
                if name != "mcp":
                    yield from _leaves(child, (*path, name))
            return
    args = [_argument(a) for a in parser._actions if a.dest != "help" and a.help != argparse.SUPPRESS]
    groups = [dict(required=g.required, members=[a.dest for a in g._group_actions])
              for g in parser._mutually_exclusive_groups]
    yield " ".join(path), dict(arguments=args, exclusive=groups, description=parser.description)


def describe(parser, product):
    """Machine-readable syntax. Nested request semantics stay with the engine."""
    argo = product == "argo"
    commands = dict(_leaves(parser))
    if argo:
        # Argo encodes job actions as choices rather than separate parsers.
        jobs = commands.pop("jobs")
        for action, fields in {"list": ("limit",), "events": ("job_id", "limit", "cursor"),
                               "status": ("job_id", "wait_s", "summary"), "cancel": ("job_id", "wait_s")}.items():
            args = []
            for item in jobs["arguments"]:
                if item["name"] in ("action", "job_id", "wait_s", "limit", "cursor", "summary") and item["name"] not in fields:
                    continue
                if item["name"] == "job_id":
                    item = dict(item, required=True)
                    item.pop("nargs", None)
                args.append(item)
            commands["jobs " + action] = dict(jobs, arguments=args)
    guides = ({"operations": ["capabilities"], "operation_inputs": ["capabilities", "--operation", "OPERATION"],
               "project": ["status", "--project", "PROJECT"], "approval": [
                   "先 plan，核对工程版本和影响。写回时由可信端单独提供 --project-root 和 --approve-plan。",
                   "start 使用相同请求、--plan-id 和唯一 --request-id。用 jobs status 检查 applied。"]}
              if argo else
              {"workflows": ["workflows"], "parameters": ["schema", "WORKFLOW", "--all"],
               "settings": ["settings", "list", "--public"],
               "run": ["先 plan 检查 runnable。后台运行用 run --detach，随后 jobs status。"]})
    from .sequence_service import describe as sequence_spec
    return dict(sequence=sequence_spec(), product=product, prefix=["launcher.py"] + (["argo"] if argo else []),
                commands=commands, discover=guides, exit_codes=EXIT_CODES,
                stdin=["--request", "-"],
                review_box={"command": "box" if argo else "meteor-box",
                            "input": "Argo preview JSON，使用中心帧的原始 JPEG 像素坐标",
                            "output": "原图 xywh、expected_revision、inputs.decisions 草案。不会写入或确认。"})

