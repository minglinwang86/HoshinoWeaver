"""Real launcher and MCP adapters using only temporary local assets."""
import asyncio
import json
from pathlib import Path
import subprocess
import sys

from PIL import Image
import pytest

from hoshicore.agent.mcp_server import create_server

ROOT = Path(__file__).resolve().parents[2]
ARGO = (ROOT / "hoshicore" / "agent" / "meteor_cli.py").exists()
WRITE = {"sequence-run", "export-batch"}
MAIN_TOOLS = {"sequence-report": "report_sequence", "seam-check": "check_seam", "radiant-check": "check_radiant",
              "sequence-check": "check_sequence", "sequence-review": "review_sequence",
              "alignment-probe": "probe_alignment", "background-rank": "rank_backgrounds",
              "sequence-run": "run_sequence", "export-batch": "export_batch"}


def _tool(command):
    return "argo_" + command.replace("-", "_") if ARGO else MAIN_TOOLS[command]


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path / "允许 测试"
    root.mkdir()
    for i in range(2):
        Image.new("RGB", (192, 128), (12, 30+i, 60)).save(root / f"{i}.png")
    Image.new("RGB", (192, 128)).save(tmp_path / "outside.png")
    return root


def _requests(root):
    images = [str(root/f"{i}.png") for i in range(2)]
    frames = [dict(id=str(i), width=192, height=128, path=image) for i, image in enumerate(images)]
    detect = dict(format="meteor.detections.v1", frames=frames, candidates=[], errors={})
    return {
        "radiant-check": dict(options=dict(detections=detect)),
        "seam-check": dict(images=images),
        "sequence-check": dict(images=images),
        "sequence-report": dict(images=images),
        "alignment-probe": dict(images=images),
        "sequence-review": dict(options=dict(detections=detect)),
        "background-rank": dict(images=images),
        "export-batch": dict(images=images[:1], output=str(root/"export"), options=dict(formats=["png"])),
        "sequence-run": dict(images=images, stages={"sequence-check": {}}, output=str(root/"run")),
    }


def _assert_data(root, name, data):
    if name == "sequence-check":
        assert data["counts"]["readable"] == 2
    elif name == "sequence-report":
        assert data["counts"]["frames"] == 2 and data["untested_indices"] == [0, 1]
    elif name == "alignment-probe":
        assert data["status"] == "no_solution" and data["sample_indices"] == [0, 1]
    elif name == "radiant-check":
        assert data["advisory_only"] and not data["items"]
    elif name == "seam-check":
        assert data["status"] == "unknown"
    elif name == "sequence-review":
        assert data["summary"]["frames"] == 2 and not data["items"]
    elif name == "background-rank":
        assert data["counts"]["ranked"] == 2
    elif name == "export-batch":
        assert data["counts"]["files"] == 1 and (root/"export"/"final.png").is_file()
    else:
        assert data["planned"] is False and "sequence-check" in data["stages"]
        assert (root/"run").is_dir()


def _cli(root, name, request=None, *, write=False, fail=False):
    args = [sys.executable, str(ROOT/"launcher.py")]
    if ARGO:
        args.append("argo")
    args.append(name)
    if request is not None:
        args += ["--allow-root", str(root), "--request", "-"]
        if write and ARGO:
            args += ["--output-root", str(root)]
    result = subprocess.run(args, cwd=root, input=json.dumps(request), encoding="utf-8",
                            capture_output=True, timeout=90)
    assert bool(result.returncode) == fail, (result.stdout[:350], result.stderr[-350:])
    payload = json.loads(result.stdout)
    assert payload["ok"] is not fail, payload
    return payload["error" if fail else "data"]


def test_cli_discovery_and_dispatch(workspace):
    root = workspace
    assert set(_requests(root)) == set(MAIN_TOOLS)
    assert set(MAIN_TOOLS) <= set(_cli(root, "commands")["commands"])
    for name, request in _requests(root).items():
        _assert_data(root, name, _cli(root, name, request, write=name in WRITE))


def _outside_requests(root):
    outside = root.parent/"outside.png"
    yield "sequence-check", dict(images=[str(outside)])
    yield "sequence-review", dict(options=dict(detections=str(root.parent/"outside.json")))
    yield "sequence-run", dict(_requests(root)["sequence-run"], output=str(root/"nested"),
                               stages={"sequence-review": {"detections": str(root.parent/"outside.json")}})
    yield "sequence-report", dict(images=str(root), options=dict(runs=[str(root.parent/"outside.json")]))
    for name in sorted(WRITE):
        yield name, dict(_requests(root)[name], output=str(root.parent/"denied"))


def test_cli_enforces_roots(workspace):
    root = workspace
    (root.parent/"outside.json").write_text("{}")
    for name, req in _outside_requests(root):
        err = _cli(root, name, req, write=True, fail=True)
        assert err["code"] == "PATH_NOT_ALLOWED"
    if ARGO:
        _cli(root, "export-batch", _requests(root)["export-batch"], fail=True)
        assert not (root/"export").exists()
    assert not (root.parent/"denied").exists() and not (root/"nested").exists()


def _server(root, write):
    if ARGO:
        from hoshicore.agent.meteor_inspect import Roots
        return create_server(Roots.create([root], outputs=[root] if write else []))
    from hoshicore.agent.service import PathPolicy
    return create_server(PathPolicy([root]))


def test_mcp_grants_and_dispatch(workspace):
    pytest.importorskip("mcp.server.mcpserver")
    import mcp
    root = workspace
    (root.parent/"outside.json").write_text("{}")

    async def run():
        if ARGO:
            async with mcp.Client(_server(root, False)) as client:
                tools = {t.name for t in (await client.list_tools()).tools}
                assert not tools.intersection(_tool(x) for x in WRITE)
                assert {_tool(x) for x in MAIN_TOOLS if x not in WRITE} <= tools
        async with mcp.Client(_server(root, True), read_timeout_seconds=90) as client:
            tools = {t.name for t in (await client.list_tools()).tools}
            assert {_tool(x) for x in MAIN_TOOLS} <= tools
            stages = _requests(root)["sequence-run"]
            plan = await client.call_tool(_tool("sequence-run"), {"request": dict(stages, plan=True)})
            assert not plan.is_error and plan.structured_content["data"]["planned"]
            assert not (root/"run").exists()
            for name, request in _requests(root).items():
                response = await client.call_tool(_tool(name), {"request": request})
                assert not response.is_error, response.content
                _assert_data(root, name, response.structured_content["data"])
            resume = await client.call_tool(_tool("sequence-run"), {"request": dict(stages, resume=True)})
            assert not resume.is_error and resume.structured_content["data"]["reused"] == ["sequence-check"]
            brief = await client.call_tool(_tool("sequence-review"), {
                "request": dict(_requests(root)["sequence-review"], summary=True)})
            assert not brief.is_error and "items" not in brief.structured_content["data"]
            for name, request in _outside_requests(root):
                response = await client.call_tool(_tool(name), {"request": request})
                assert response.is_error
                assert response.structured_content["error"]["code"] == "PATH_NOT_ALLOWED"
            assert not (root.parent/"denied").exists() and not (root/"nested").exists()

    asyncio.run(run())
