"""Poll persisted job records through both read-only adapters."""
import asyncio
import json
from pathlib import Path

import pytest

from hoshicore.agent import cli, cli_catalog, service
from hoshicore.agent.job_summary import summarize_job

ARGO = (Path(__file__).resolve().parents[2] / "hoshicore/agent/meteor_cli.py").exists()
JOB_ID = "a" * 64 if ARGO else "20250101-010203-abcd"


def _access(root):
    if ARGO:
        from hoshicore.agent.meteor_inspect import Roots
        return Roots.create([root])
    return service.PathPolicy([root])


@pytest.fixture
def job(tmp_path, monkeypatch):
    folder = tmp_path / "jobs"
    if ARGO:
        from hoshicore.agent import meteor_jobs
        monkeypatch.setenv("ARGO_JOB_DIR", str(folder))
        scope = meteor_jobs._base(_access(tmp_path))
        data = dict(job_id=JOB_ID, state="partial", applied=False,
                    counts=dict(rendered=0, errors=200), failed_candidates=["x"] * 20,
                    panorama=dict(coverage_fraction=0.8), artifacts=["report.json", "layer.npy"],
                    placements=[dict(clipped=99)] * 100)
    else:
        monkeypatch.setattr(service, "jobs_dir", lambda: folder)
        scope = folder
        data = dict(state="succeeded", frames=dict(
            input=12, skipped=0, sky=dict(used=10, excluded_count=2, excluded=["x", "y"])),
            outputs=[dict(path="first"), dict(path="second")])
    target = scope / JOB_ID
    target.mkdir(parents=True)
    if ARGO:
        (target / "status.json").write_text(json.dumps(data))
    else:
        meta = dict(workflow="aligned_stack", allowed_roots=[str(tmp_path)])
        (target / "job.json").write_text(json.dumps(meta))
        result = dict(ok=True, data=data, warnings=["a", "b"])
        (target / "result.json").write_text(json.dumps(result))
    return tmp_path


def _check(full, brief):
    assert "first_failure" not in full
    assert brief == summarize_job(full)
    assert brief["state"] == full["state"] and brief["job_id"] == JOB_ID
    assert brief["first_failure"]["item"] == "x"
    if ARGO:
        assert len(full["placements"]) == 100 and "placements" not in brief
        assert brief["counts"] == dict(rendered=0, errors=200, artifacts=2)
        assert brief["panorama"]["coverage_fraction"] == 0.8 and not brief["applied"]
        assert brief["artifacts"] == ["report.json"]
    else:
        assert len(full["result"]["warnings"]) == 2 and "result" not in brief
        assert brief["counts"] == dict(input=12, skipped=0, sky_used=10, sky_excluded_count=2, outputs=2)
        assert brief["warning_count"] == 2 and brief["warnings"] == ["a"]
        assert brief["outputs"] == [dict(path="first")]


def test_empty_counts_and_bounded_errors():
    assert summarize_job(dict(counts={}))["counts"] is None
    error = dict(code="NODE_FAILED", message="x" * 4000, details=dict(ids=list(range(1000))))
    for row in (dict(job_error=error), dict(result=dict(error=error))):
        brief = summarize_job(dict(row, state="failed", quality=dict(score=0.1)))
        assert len(json.dumps(brief)) < 1024
        assert brief["first_failure"]["item"]["code"] == "NODE_FAILED"
        assert brief["quality"]["score"] == 0.1
    assert len(error["details"]["ids"]) == 1000


def test_cli_status_summary(job, capsys):
    parser = cli._parser() if ARGO else cli._subcommand_parser()
    commands = cli_catalog.describe(parser, "argo" if ARGO else "main")["commands"]
    for key in ("jobs status", "jobs cancel", "jobs list", "jobs events"):
        flags = {item["name"] for item in commands[key]["arguments"]}
        assert ("summary" in flags) == (key == "jobs status")

    def read(*extra):
        args = ["jobs", "status", JOB_ID, "--allow-root", str(job), *extra]
        if ARGO:
            assert cli.main(args) == 0
            return json.loads(capsys.readouterr().out)["data"]
        return cli._run_subcommand(parser.parse_args(args), print)["data"]

    _check(read(), read("--summary"))
    if ARGO:
        assert cli.main(["jobs", "cancel", JOB_ID, "--summary"]) != 0
        assert json.loads(capsys.readouterr().out)["error"]["code"] == "USAGE"


def test_mcp_status_summary(job):
    pytest.importorskip("mcp.server.mcpserver")
    import mcp
    from hoshicore.agent.mcp_server import create_server
    name = "argo_get_job" if ARGO else "get_run"

    async def run():
        async with mcp.Client(create_server(_access(job))) as client:
            async def read(**kwargs):
                reply = await client.call_tool(name, dict(job_id=JOB_ID, **kwargs))
                assert not reply.is_error, reply.content
                return reply.structured_content["data"]

            full = await read()
            assert await read(detail="full") == full
            _check(full, await read(detail="summary"))
            invalid = await client.call_tool(name, dict(job_id=JOB_ID, detail="invalid"))
            assert invalid.is_error and invalid.structured_content["error"]["field"] == "detail"
        other = job / "other"
        other.mkdir()
        async with mcp.Client(create_server(_access(other))) as client:
            denied = await client.call_tool(name, dict(job_id=JOB_ID, detail="summary"))
            assert denied.is_error and "first_failure" not in str(denied.content)

    asyncio.run(run())
