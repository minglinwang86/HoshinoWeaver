"""MCP adapter contract and end-to-end stdio tests with local synthetic inputs."""
import asyncio
import base64
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from hoshicore.engine import service
from hoshicore.mcp_server import create_server


ROOT = Path(__file__).resolve().parents[2]


def test_requires_explicit_roots():
    with pytest.raises(service.ServiceError, match="--allow-root"):
        create_server(service.PathPolicy())


@pytest.fixture
def sdk():
    pytest.importorskip("mcp.server.mcpserver")
    import mcp
    return mcp


@pytest.fixture
def request_data(tmp_path):
    inputs = []
    for value in (1024, 8192, 2048):
        path = tmp_path / f"星轨 {value}.png"
        pixels = np.full((32, 48, 3), value, dtype=np.uint16)
        path.write_bytes(cv2.imencode(".png", pixels)[1].tobytes())
        inputs.append(str(path))
    return {"workflow": "startrail", "inputs": {"fnames": inputs},
            "configs": {"output_filename": str(tmp_path / "result.png"), "output_dtype": "uint16"},
            "routes": {"mode": "fifo"}}


async def call(client, tool, expect_error=None, **args):
    reply = await client.call_tool(tool, args)
    payload = json.loads(reply.content[0].text)
    assert payload == reply.structured_content
    assert payload["schema_version"] == "1"
    assert reply.is_error == (expect_error is not None), payload
    assert payload["ok"] != reply.is_error
    if expect_error:
        assert payload["error"]["code"] == expect_error
    return payload["data"]


def test_stdio_pipeline(sdk, tmp_path, request_data):
    """Use a separate launcher process, clean user settings and the real detached worker."""
    env = dict(os.environ, HOME=str(tmp_path), USERPROFILE=str(tmp_path),
               XDG_CONFIG_HOME=str(tmp_path), PYTHONDONTWRITEBYTECODE="1")
    server = sdk.StdioServerParameters(
        command=sys.executable,
        args=[str(ROOT / "launcher.py"), "mcp", "--allow-root", str(tmp_path)],
        env=env, cwd=str(tmp_path))

    async def run():
        async with sdk.Client(server, read_timeout_seconds=60) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            writable = {"export_batch", "run_sequence", "render_allsky", "start_run", "cancel_run", "create_sky_mask", "edit_sky_mask"}
            assert set(tools) == writable | {"report_sequence", "check_seam", "check_radiant", "check_sequence", "probe_alignment", "review_sequence", "rank_backgrounds",
                                             "list_workflows", "get_workflow_schema",
                                             "check_inputs", "plan_run", "get_run",
                                             "preview_image", "diagnose", "list_jobs", "list_settings", "review_meteor_candidates",
                                             "review_meteor_frames", "evaluate_meteors", "get_run_events"}
            assert {k for k, t in tools.items() if not t.annotations.read_only_hint} == writable
            source = tmp_path / "sphere.png"
            assert cv2.imwrite(str(source), np.full((64,128,3), 1234, dtype=np.uint16))
            req = dict(source=str(source), output=str(tmp_path/"sky.png"), long_edge=128)
            rendered = await call(client, "render_allsky", request=req)
            assert rendered["height"] == 123 and np.all(cv2.imread(req["output"], -1) == 1234)
            await call(client, "render_allsky", "OUTPUT_EXISTS", request=req)
            track = np.zeros((123,128,3), np.uint16)
            track[10,20] = 100
            layer = tmp_path / "meteor.png"
            assert cv2.imwrite(str(layer), track)
            adjusted = await call(client, "render_allsky", request=dict(
                source=req["output"], output=str(tmp_path/"adjusted.png"), input_space="canvas",
                meteor_layers=[dict(id="M",path=str(layer))],
                placement=dict(reference_size=[128,123],offsets={"M":[2,1]})))
            assert adjusted["placements"][0]["bounds"] == [22,11,1,1]
            assert cv2.imread(adjusted["output"],-1)[11,22,0] == 1334
            settings = await call(client, "list_settings")
            assert any(row["key"] == "temp_path" and row["redacted"] for row in settings["settings"])
            rows = await call(client, "review_meteor_frames", page={"revision": "r", "items": []})
            assert not rows["items"] and rows["pixels_inspected"] is False
            await call(client, "review_meteor_frames", "INVALID_VALUE", page={})
            advice = await call(client, "review_meteor_candidates", page={"revision": "r", "items": []})
            assert advice["scope"] == "page" and advice["items"] == []
            await call(client, "review_meteor_candidates", "INVALID_VALUE", page={})
            items = await call(client, "list_workflows")
            assert "startrail" in {i["name"] for i in items["workflows"]}
            schema = await call(client, "get_workflow_schema", workflow="startrail")
            assert "configs" in schema["properties"]
            checked = await call(client, "check_inputs", inputs=request_data["inputs"], deep=True)
            assert "fnames" in checked["inputs"]
            plan = await call(client, "plan_run", request=request_data)
            output = Path(request_data["configs"]["output_filename"])
            assert plan["runnable"] and not output.exists(), plan
            job = await call(client, "start_run", request=request_data, timeout_s=60)
            for _ in range(3):
                state = await call(client, "get_run", job_id=job["job_id"], wait_s=25)
                if state["state"] != "running":
                    break
            assert state["state"] == "succeeded", state
            assert state["result"]["ok"]
            recent = await call(client, "list_jobs", limit=1)
            assert recent["total"] == 1
            assert recent["jobs"][0]["job_id"] == job["job_id"]
            assert recent["jobs"][0]["state"] == "succeeded"
            await call(client, "list_jobs", "INVALID_VALUE", limit=101)
            image = cv2.imdecode(np.frombuffer(output.read_bytes(), np.uint8), cv2.IMREAD_UNCHANGED)
            assert image.dtype == np.uint16 and np.all(image == 8192)
            result = await client.call_tool("preview_image", {
                "path": str(output), "crop": [2, 3, 21, 17], "stretch": "auto"})
            assert not result.is_error
            assert result.structured_content["data"]["preview"]["crop"] == [2, 3, 21, 17]
            assert base64.b64decode(result.content[1].data).startswith(b"\xff\xd8")
            await call(client, "start_run", "OUTPUT_EXISTS", request=request_data)
            final = await call(client, "cancel_run", job_id=job["job_id"])
            assert final["state"] == "succeeded"

    asyncio.run(run())


def test_boundaries(sdk, tmp_path, request_data):
    server = create_server(service.PathPolicy([tmp_path]))

    async def run():
        async with sdk.Client(server) as client:
            for tool in ("plan_run", "start_run"):
                for key in ("ffmpeg_path", "photoshop_path"):
                    request = {**request_data, "configs": {key: str(tmp_path / "external")}}
                    await call(client, tool, "PATH_NOT_ALLOWED", request=request)
                await call(client, tool, "USAGE", request={"workflow_file": "custom.yaml"})
                await call(client, tool, "UNKNOWN_WORKFLOW", request={"workflow": "other.yaml"})
                outside = str(tmp_path.parent / "output.tif")
                await call(client, tool, "PATH_NOT_ALLOWED",
                           request={**request_data, "configs": {"output_filename": outside}})
            await call(client, "preview_image", "PATH_NOT_ALLOWED", path=outside)
            await call(client, "preview_image", "INVALID_VALUE", path=outside, max_edge=2049)
            await call(client, "create_sky_mask", "PATH_NOT_ALLOWED", image=outside,
                       output=str(tmp_path / "mask.png"))
            await call(client, "check_inputs", "PATH_NOT_ALLOWED", inputs={"fnames": [outside]})
            await call(client, "get_run", "INVALID_VALUE", job_id="x", wait_s=31)
            await call(client, "start_run", "INVALID_VALUE", request=request_data, timeout_s=0)

    asyncio.run(run())


def test_sky_mask_overlay(sdk, tmp_path, request_data, monkeypatch):
    class Segmentation:
        async def predict_sky(self, image, **kwargs):
            mask = np.zeros(image.shape[:2], dtype=bool)
            mask[:len(mask) // 2] = True
            return SimpleNamespace(mask=mask, info={})

    class Registry:
        def scope(self, settings):
            from contextlib import nullcontext
            return nullcontext(SimpleNamespace(segmentation=Segmentation()))

    monkeypatch.setattr(service, "create_service_registry", Registry)
    monkeypatch.setattr(service, "sky_model_status", lambda: {"available": True})
    server = create_server(service.PathPolicy([tmp_path]))

    async def run():
        async with sdk.Client(server) as client:
            output = tmp_path / "mask.png"
            result = await client.call_tool("create_sky_mask", {
                "image": request_data["inputs"]["fnames"][0], "output": str(output)})
            assert not result.is_error, result
            assert result.structured_content["data"]["sky_ratio"] == 0.5
            assert result.content[1].mime_type == "image/jpeg"
            assert output.read_bytes().startswith(b"\x89PNG")

    asyncio.run(run())
