import argparse
import json

from hoshicore.engine.cli_catalog import describe


def test_expose_only_public_native_syntax():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("mcp")
    run = sub.add_parser("run")
    run.add_argument("--job", help=argparse.SUPPRESS)
    run.add_argument("--allow-root", action="append", default=[])
    run.add_argument("--timeout", type=float)
    run.add_argument("--xywh", nargs=4, type=int)
    group = run.add_mutually_exclusive_group(required=True)
    group.add_argument("--inline", action="store_true")
    group.add_argument("--output")
    sub.add_parser("jobs").add_subparsers(dest="action").add_parser("list")
    data = json.loads(json.dumps(describe(parser, "main")))
    assert data["prefix"] == ["launcher.py"]
    assert set(data["commands"]) == {"run", "jobs list"}
    cmd = data["commands"]["run"]
    assert cmd["exclusive"] == [{"required": True, "members": ["inline", "output"]}]
    flags = {s["name"]: s for s in cmd["arguments"]}
    assert "job" not in flags
    assert flags["inline"]["type"] == "boolean"
    assert flags["timeout"]["type"] == "number"
    assert flags["xywh"]["nargs"] == 4
    assert flags["allow_root"]["repeatable"] and flags["allow_root"]["flags"] == ["--allow-root"]


def test_argo_job_actions_are_distinct():
    parser = argparse.ArgumentParser()
    jobs = parser.add_subparsers(dest="command").add_parser("jobs")
    jobs.add_argument("action", choices=("status", "events", "cancel", "list"))
    jobs.add_argument("job_id", nargs="?")
    for key in ("--cursor", "--limit", "--wait-s", "--allow-root"):
        jobs.add_argument(key)
    data = describe(parser, "argo")
    assert data["prefix"] == ["launcher.py", "argo"]
    commands = {key: {a["name"]: a for a in spec["arguments"]} for key, spec in data["commands"].items()}
    assert set(commands["jobs list"]) == {"limit", "allow_root"}
    assert set(commands["jobs events"]) == {"limit", "cursor", "job_id", "allow_root"}
    for key in ("jobs status", "jobs cancel"):
        assert commands[key]["job_id"]["required"] and "wait_s" in commands[key]
        assert "cursor" not in commands[key]

