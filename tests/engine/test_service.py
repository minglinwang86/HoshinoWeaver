"""End-to-end service contracts with small generated frames and private settings."""
import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import numpy as np
from PIL import Image
import pytest

from hoshicore.engine import service as api, wiring


@pytest.fixture(autouse=True)
def workspace(tmp_path, monkeypatch):
    # The detached worker must use the same private jobs directory on all OSes.
    for key in ("HOME", "USERPROFILE", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(key, str(tmp_path))
    monkeypatch.delenv("HNW_ALLOWED_ROOTS", raising=False)
    settings = tmp_path / "settings.yaml"
    settings.write_text("{}\n", encoding="utf-8")
    monkeypatch.setattr(wiring, "_USER_SETTINGS_PATH", settings)
    monkeypatch.setattr(api, "_USER_SETTINGS_PATH", settings)
    pictures = tmp_path / "星 空"
    pictures.mkdir()
    for i in [10, 2, 1]:
        Image.new("RGB", (64, 32), (i, i, i)).save(pictures / f"a{i}.png")
    return {"workflow": "stack", "inputs": {"fnames": str(pictures)},
            "configs": {"output_filename": str(tmp_path / "合成.png"), "output_dtype": "uint8"}}


def cli(*args, request=None, code=0):
    command = [sys.executable, "-B", str(api._EXE_ROOT / "launcher.py"), *args]
    if request is not None:
        command += ["--request", "-"]
    result = subprocess.run(command, input=json.dumps(request).encode(), capture_output=True,
                            timeout=45)
    assert result.returncode == code, (result.stdout, result.stderr)
    lines = [json.loads(line) for line in result.stdout.splitlines()]
    assert len(lines) == 1 or "--events" in args
    assert lines[-1]["schema_version"] == "1"
    assert lines[-1]["ok"] is (code == 0)
    return lines if "--events" in args else lines[-1]


def test_catalog_and_schema():
    items = api.list_workflows()["workflows"]
    assert {item["name"] for item in items} == set(api.builtin_workflows())
    for item in items:
        schema = api.workflow_schema(item["name"], include_advanced=True)
        assert "inputs" in schema["properties"]
        json.dumps(schema, allow_nan=False)


def test_input_forms_and_path_boundaries(tmp_path, workspace):
    directory = Path(workspace["inputs"]["fnames"])
    files = [str(directory / f"a{i}.png") for i in (1, 2, 10)]
    listing = tmp_path / "files.txt"
    listing.write_text("# comment\n\n" + "\n".join(files), encoding="utf-8-sig")
    policy = api.PathPolicy([tmp_path])
    for source in (files, str(directory), {"glob": str(directory / "*.png")},
                   "@" + str(listing), json.dumps(files)):
        assert api.resolve_images(source, policy, "images") == files
    assert api.resolve_images(files[0], policy, "images") == files[:1]
    result, warnings = api.check_inputs(workspace["inputs"], policy, deep=True)
    assert result["inputs"]["fnames"]["count"] == 3
    assert not warnings
    with pytest.raises(api.ServiceError) as error:
        api.resolve_images([str(tmp_path / ".." / "outside.png")], policy, "images")
    assert error.value.code == "PATH_NOT_ALLOWED"


def test_symlink_escape(tmp_path, workspace):
    folder = Path(workspace["inputs"]["fnames"])
    workspace["configs"]["output_filename"] = str(folder / "safe.png")
    try:
        (folder / "escape.png").symlink_to(tmp_path / "outside.png")
    except OSError:
        pytest.skip("File symlinks unavailable")
    with pytest.raises(api.ServiceError) as error:
        api.build_request(workspace, api.PathPolicy([folder]))
    assert error.value.code == "PATH_NOT_ALLOWED"


@pytest.mark.parametrize("changes, code", [
    ({"workflow": "absent"}, "UNKNOWN_WORKFLOW"),
    ({"workflow": []}, "USAGE"),
    ({"inputs": []}, "USAGE"),
    ({"inputs": {}}, "MISSING_PARAM"),
    ({"inputs": {"fnames": []}}, "INPUT_EMPTY"),
    ({"configs": {"int_weight": "maybe"}}, "INVALID_VALUE"),
    ({"configs": {"jpg_quality": 999}}, "INVALID_VALUE"),
    ({"configs": {"fake": True}}, "UNKNOWN_PARAM"),
    ({"routes": {"stacker": "bad"}}, "INVALID_ROUTE"),
])
def test_parameter_errors(workspace, changes, code):
    with pytest.raises(api.ServiceError) as failure:
        api.build_request({**workspace, **changes})
    assert failure.value.code == code
    assert failure.value.exit_code == api.EXIT_CODES[code]


def test_plan_never_drops_inputs_or_permits_overwriting_bad_frame(workspace):
    broken = Path(workspace["inputs"]["fnames"]) / "damaged.png"
    broken.write_bytes(b"not an image")
    workspace["configs"]["output_filename"] = str(broken)
    request = api.build_request(workspace)
    plan, problems = api.plan_run(request, overwrite=True, skip_unreadable=True)
    assert not plan["runnable"]
    assert any(p.code == "OUTPUT_IS_INPUT" for p in problems)
    assert str(broken) in request.inputs["fnames"]
    assert broken.read_bytes() == b"not an image"


def test_crop_roundtrip_and_alias_guard(tmp_path, workspace):
    source = str(Path(workspace["inputs"]["fnames"]) / "a1.png")
    target = tmp_path / "thumb.png"
    metadata = api.save_preview(source, str(target), crop=iter(["3", "5", "23", "16"]),
                                max_edge=16, stretch="auto")
    assert metadata["preview"]["crop"] == [3, 5, 23, 16]
    with Image.open(target) as preview:
        assert preview.size == (16, 11)
    for crop in ([0, 0, 65, 1], [1.2, 2, 3, 4], [True, 2, 3, 4]):
        with pytest.raises(api.ServiceError) as error:
            api.render_preview(source, crop=crop)
        assert error.value.code == "INVALID_VALUE"
    with pytest.raises(api.ServiceError) as error:
        api.save_preview(source, source, overwrite=True)
    assert error.value.code == "OUTPUT_IS_INPUT"


def test_change_setting_validates_before_persisting(tmp_path):
    changed = api.change_setting("jpg_quality", "91")
    assert changed["file"] == str(tmp_path / "settings.yaml")
    assert changed["new"] == {"enabled": True, "value": 91}
    with pytest.raises(api.ServiceError):
        api.change_setting("jpg_quality", "-5")
    assert api.change_setting("jpg_quality", enable=False)["new"] == {
        "enabled": False, "value": 91}
    assert api.change_setting("int_weight", "false")["new"]["value"] is False
    assert api.change_setting("temp_path", str(tmp_path))["new"]["value"] == str(tmp_path)


def test_mask_with_fake_backend(tmp_path, workspace, monkeypatch):
    source = str(Path(workspace["inputs"]["fnames"]) / "a1.png")
    target = tmp_path / "sky.png"
    overlay = tmp_path / "overlay.jpg"

    async def predict(rgb, *, color_order, threshold):
        assert color_order == "RGB" and threshold == 0.6
        mask = np.zeros(rgb.shape[:2], dtype=bool)
        mask[:8] = True
        return SimpleNamespace(mask=mask, info={"providers": ["test"]})

    @asynccontextmanager
    async def scope(settings):
        yield SimpleNamespace(segmentation=SimpleNamespace(predict_sky=predict))

    monkeypatch.setattr(api, "create_service_registry", lambda: SimpleNamespace(scope=scope))
    monkeypatch.setattr(api, "sky_model_status", lambda: {"available": True})
    overlays = []
    data, warnings = api.create_mask(source, str(target), threshold=.6, invert=True,
                                     preview=str(overlay), preview_callback=overlays.append)
    assert overlays == [overlay.read_bytes()]
    assert not warnings and data["sky_ratio"] == .25 and overlay.is_file()
    with Image.open(target) as mask:
        assert np.mean(np.asarray(mask) > 0) == .75


def test_cli_plan_run_and_events(tmp_path, workspace):
    plan = cli("plan", request=workspace)
    assert plan["data"]["runnable"] and "run" in plan["next"][0]
    target = Path(workspace["configs"]["output_filename"])
    assert not target.exists()
    events = cli("run", "--events", request=workspace)
    assert events[0]["event"] == "started" and events[-2]["event"] == "finished"
    assert all(item["v"] == 1 for item in events[:-1])
    assert events[-1]["data"]["state"] == "succeeded"
    with Image.open(target) as output:
        np.testing.assert_array_equal(np.asarray(output), 4)
    legacy = tmp_path / "legacy.png"
    subprocess.run([sys.executable, "-B", str(api._EXE_ROOT / "launcher.py"),
                    str(api.builtin_workflows()["stack"]), workspace["inputs"]["fnames"],
                    "--config", f"output_filename={legacy}", "--config", "output_dtype=uint8",
                    "--log-path", str(tmp_path / "legacy.log"), "--no-progress",
                    "--preflight", "abort"], timeout=45, check=True, capture_output=True)
    with Image.open(legacy) as old, Image.open(target) as new:
        np.testing.assert_array_equal(np.asarray(old), np.asarray(new))
    blocked = cli("plan", request=workspace)
    assert not blocked["next"] and not blocked["data"]["runnable"]
    assert blocked["data"]["problems"][0]["code"] == "OUTPUT_EXISTS"
    assert api.list_jobs()["jobs"][0]["state"] == "succeeded"


def test_jobs_exclusive_and_access_control(tmp_path, workspace):
    policy = api.PathPolicy([tmp_path])
    request = api.build_request(workspace, policy, allow_programs=False)
    ident = api.create_job(request, api.RunOptions(), policy)
    assert api.job_status(ident, policy=policy)["state"] == "running"
    other = api.PathPolicy([tmp_path / "星 空"])
    assert api.list_jobs(policy=other)["total"] == 0
    assert api.list_jobs(policy=policy)["total"] == 1
    for read_or_cancel in [api.job_status, api.cancel_job]:
        for roots in [other, api.PathPolicy()]:
            with pytest.raises(api.ServiceError) as error:
                read_or_cancel(ident, policy=roots)
            assert error.value.code == "PATH_NOT_ALLOWED"
    with api._RunLock(ident):
        with pytest.raises(api.ServiceError) as error:
            api.start_job(request, api.RunOptions(), policy)
        assert error.value.code == "BUSY"
    folder = api.jobs_dir() / ident
    assert not (folder / "cancel").exists()
    assert not json.loads((folder / "job.json").read_text(encoding="utf-8"))["allow_programs"]
    api._write_json(folder / "process.json", {"pid": 99999999, "create_time": 0})
    assert api.job_status(ident)["state"] == "lost"


@pytest.mark.parametrize("reason", ["CANCELLED", "TIMEOUT"])
def test_worker_stops_during_run(workspace, monkeypatch, reason):
    async def blocked(*args, cancel_event, **kwargs):
        await asyncio.wait_for(cancel_event.wait(), timeout=3)
        raise asyncio.CancelledError

    # Start with cancellation clear, then request it while the DAG is running.
    monkeypatch.setattr(api, "run_from_yaml", blocked)
    options = api.RunOptions(timeout_s=.1 if reason == "TIMEOUT" else None)
    request = api.build_request(workspace)

    async def run():
        cancel = asyncio.Event()
        if reason == "CANCELLED":
            asyncio.get_running_loop().call_later(.1, cancel.set)
        await api.execute(request, options, cancel_requested=cancel.is_set)
    with pytest.raises(api.ServiceError) as err:
        asyncio.run(run())
    assert err.value.code == reason
    assert not Path(workspace["configs"]["output_filename"]).exists()


def test_detached_worker_startup_cancel_busy_and_retry(tmp_path, workspace):
    request = api.build_request(workspace)
    policy = api.PathPolicy([tmp_path])
    first = api.start_job(request, api.RunOptions(), policy)["job_id"]
    with pytest.raises(api.ServiceError) as err:
        api.start_job(request, api.RunOptions(), policy)
    assert err.value.code == "BUSY"
    result = api.cancel_job(first, policy=policy)
    assert result["state"] == "cancelled", result
    assert not Path(workspace["configs"]["output_filename"]).exists()
    second = api.start_job(request, api.RunOptions(), policy)["job_id"]
    result = api.job_status(second, wait_s=30, policy=policy)
    assert result["state"] == "succeeded", result
    assert api.cancel_job(second, policy=policy) == result


def test_job_status_handles_partial_multibyte_event(workspace):
    job_id = api.create_job(api.build_request(workspace), api.RunOptions(), api.PathPolicy())
    path = api.jobs_dir() / job_id / "events.jsonl"
    row = json.dumps({"v": 1, "event": "warning", "message": "提示"}, ensure_ascii=False)
    path.write_bytes(((row + "\n") * 7).encode() + row.encode()[:-4])
    assert api.job_status(job_id)["warnings"] == [{"message": "提示"}] * 5


def test_failed_job_does_not_repeat_error_in_progress(workspace, monkeypatch):
    async def fail(*args, **kwargs):
        api.logger.error("decode failed")
        raise ValueError("decode failed")

    monkeypatch.setattr(api, "run_from_yaml", fail)
    job = api.create_job(api.build_request(workspace), api.RunOptions(), api.PathPolicy())
    events = []
    result = api.run_job(job, events.append)
    assert result["error"]["message"] == "decode failed"
    assert not any(event.get("event") == "warning" for event in events)


def test_worker_start_failure_releases_reservation(monkeypatch, workspace):
    def fail(*args):
        raise OSError("failed to start")

    monkeypatch.setattr(api, "_spawn_job", fail)
    with pytest.raises(api.ServiceError) as err:
        api.start_job(api.build_request(workspace), api.RunOptions())
    assert err.value.code == "INTERNAL"
    assert api.job_status(err.value.details["job_id"])["state"] == "failed"
    with api._RunLock():
        assert not (api.jobs_dir() / "starting.json").exists()


def test_nuitka_worker_uses_packaged_entry(monkeypatch, tmp_path):
    binary = tmp_path / "App folder" / "launcher"
    monkeypatch.setattr(sys, "argv", [str(binary)])
    monkeypatch.setattr(api, "__compiled__", object(), raising=False)
    assert api._packaged_cli() == str(binary.resolve())
    assert "launcher.py" not in api.command_line("workflows")


def test_preview_never_overwrites_a_competing_writer(monkeypatch, tmp_path, workspace):
    target = tmp_path / "result.jpg"
    original = api.render_preview

    def render(*args, **kwargs):
        target.write_bytes(b"other writer")
        return original(*args, **kwargs)

    monkeypatch.setattr(api, "render_preview", render)
    source = str(Path(workspace["inputs"]["fnames"]) / "a1.png")
    with pytest.raises(api.ServiceError) as err:
        api.save_preview(source, str(target))
    assert err.value.code == "OUTPUT_EXISTS"
    assert target.read_bytes() == b"other writer"


def test_restricted_request_file_and_invalid_timeout(tmp_path, workspace):
    params = tmp_path / "request.json"
    params.write_text(json.dumps(workspace))
    result = cli("run", "--request", str(params), "--allow-root", workspace["inputs"]["fnames"],
                 code=13)
    assert result["error"]["code"] == "PATH_NOT_ALLOWED"
    assert cli("run", "--timeout", "nan", request=workspace, code=2)["error"]["code"] == "USAGE"
    result = cli("run", "--timeout", "0.000001", request=workspace, code=21)
    assert result["data"]["state"] == "timeout"
    assert not Path(workspace["configs"]["output_filename"]).exists()


@pytest.mark.parametrize("method, bias, dark", [("mean", 6, 10), ("median", 4, 8)])
def test_calibration_directories(method, bias, dark, tmp_path):
    """The three master routes need pixels, not directory or filename strings."""
    inputs = {}
    for kind, values in {"light": [76, 84], "bias": [4, 4, 10],
                         "dark": [8, 8, 14], "flat": [44, 44, 50]}.items():
        folder = tmp_path / kind
        folder.mkdir()
        inputs[kind + "_fnames"] = str(folder)
        for index, value in enumerate(values):
            pixels = np.full((32, 64, 3), value, np.uint8)
            if kind == "flat":
                pixels[:, 32:] += 40
            Image.fromarray(pixels).save(folder / f"{index}.png")
    output = tmp_path / f"{method}.png"
    request = api.build_request({
        "workflow": "calibration_stack", "inputs": inputs,
        "routes": {name + "_stacker": method for name in ("bias", "dark", "flat")},
        "configs": {"output_filename": str(output), "output_dtype": "uint8"},
    }, api.PathPolicy([tmp_path]))
    plan, problems = api.plan_run(request)
    assert not problems, plan["problems"]
    assert plan["estimate"] is not None
    assert {k: v["count"] for k, v in plan["inputs"].items()} == {
        "light_fnames": 2, "bias_fnames": 3, "dark_fnames": 3, "flat_fnames": 3}
    assert not output.exists()
    result, _ = asyncio.run(api.execute(request))
    assert result["frames"] == {"input": 11, "skipped": 0}
    with Image.open(output) as image:
        pixels = np.array(image)
    corrected = 80 - bias - dark
    # Flat minus bias is [40,80] under either reducer. Use exact integer
    # corrections for both light frames to avoid rounding in uint8 division.
    np.testing.assert_array_equal(pixels[:, :32], corrected * 3 // 2)
    np.testing.assert_array_equal(pixels[:, 32:], corrected * 3 // 4)


@pytest.mark.parametrize("method, provide, expected", [
    ("median", False, "MISSING_PARAM"),
    ("none", True, "INVALID_ROUTE"),
    ("mean", True, "INPUT_INCONSISTENT"),
    ("master", False, "INPUT_INCONSISTENT"),
])
def test_calibration_preflight_rejects_bad_inputs(tmp_path, workspace, method, provide, expected):
    dark = tmp_path / "dark.png"
    Image.new("RGB", (64, 64)).save(dark)
    inputs = {"light_fnames": workspace["inputs"]["fnames"]}
    if provide:
        inputs["dark_fnames"] = str(dark)
    if method == "master":
        workspace["configs"]["dark_master_path"] = str(dark)
    routes = {"dark_stacker": method}
    schema = api.workflow_schema("calibration_stack", routes)
    required = schema["properties"]["inputs"]["required"]
    assert ("dark_fnames" in required) == (method in ("mean", "median"))
    request = api.build_request({**workspace, "workflow": "calibration_stack",
                                 "routes": routes, "inputs": inputs})
    plan, problems = api.plan_run(request)
    assert not plan["runnable"] and problems[0].code == expected
    assert "dark" in problems[0].field
    assert api.RunOptions(preflight="ignore").blocking(problems) is problems[0]



def test_nikon_sony_raw_inputs_keep_requested_order_and_expand_naturally(tmp_path):
    policy = api.PathPolicy(roots=(str(tmp_path),))
    names = ['a1.NeF', 'a2.NRW', 'a3.ARW', 'a4.sRf', 'a5.Sr2', 'a10.aRq']
    for name in names + ['._a0.NRW', 'NRW', '.NEF', 'a.ARW.xmp', 'test.nrw.bak']:
        (tmp_path / name).touch()
    (tmp_path / 'folder.NEF').mkdir()
    files = [str(tmp_path / name) for name in names]
    assert api.resolve_images(str(tmp_path), policy, 'fnames') == files
    assert api.resolve_images(files[::-1], policy, 'fnames') == files[::-1]
    assert all(api._is_raw(path) for path in files)


def test_dialog_params_readonly_catalog(monkeypatch):
    raw = {'temp_path': {'enabled': True, 'value': '/private/cache'},
           'ffmpeg_path': {'enabled': True, 'value': '/private/bin'},
           'unknown': {'enabled': True, 'value': 'secret'},
           'jpg_quality': {'enabled': True, 'value': 86}}
    monkeypatch.setattr(api, '_read_raw_settings', lambda: raw)
    items = {i['key']: i for i in api.list_settings(public=True)['settings']}
    assert items['jpg_quality']['value'] == 86
    assert items['jpg_quality']['type'] == 'int' and items['jpg_quality']['range'] == [1, 100]
    assert 'unknown' not in items and '/private' not in str(items)
    assert items['ffmpeg_path']['redacted'] and items['temp_path']['redacted']
    assert '/private/bin' in str(api.list_settings())


def test_recent_jobs_scoped_and_ordered(tmp_path, workspace):
    policy = api.PathPolicy([tmp_path])
    other = api.PathPolicy([tmp_path / "星 空"])
    request = api.build_request(workspace, policy, allow_programs=False)
    ident = api.create_job(request, api.RunOptions(), policy)
    folder = api.jobs_dir() / ident
    metadata = api._read_json(folder / "job.json")
    # Same-second job IDs have a random suffix, not a time-ordered sequence.
    for suffix, created in (("ffff", 11), ("0000", 12)):
        name = "20000101-000000-" + suffix
        old = api.jobs_dir() / name
        old.mkdir()
        api._write_json(old / "job.json", dict(metadata, job_id=name, created=created))
    listing = api.list_jobs(2, policy=policy)
    assert listing["total"] == 3
    assert [j["job_id"] for j in listing["jobs"]] == [ident, "20000101-000000-0000"]
    for bad in (False, 1.5, 0, 101):
        with pytest.raises(api.ServiceError) as error:
            api.list_jobs(bad, policy=policy)
        assert error.value.code == "INVALID_VALUE"
    assert api.list_jobs(policy=other) == {"total": 0, "jobs": []}
    with api._RunLock(ident):
        with pytest.raises(api.ServiceError) as busy:
            api.start_job(request, api.RunOptions(), other)
        assert busy.value.code == "BUSY" and busy.value.details["running"] == []
    api._write_json(api.jobs_dir() / "starting.json", ident)
    with pytest.raises(api.ServiceError) as busy:
        api.start_job(request, api.RunOptions(), other)
    assert busy.value.code == "BUSY" and busy.value.details["running"] == []


def test_mask_replay_preview_and_new_file(tmp_path):
    import cv2
    import numpy as np
    src = tmp_path / 'base.png'
    dest = tmp_path / 'edited.png'
    assert cv2.imwrite(str(src), np.zeros((8, 12), np.uint8))
    policy = api.PathPolicy([tmp_path])
    req = dict(source=str(src), actions=[dict(op='invert')])
    assert api.edit_mask(req, policy)['changed_pixels'] == 96
    assert not dest.exists()
    assert api.edit_mask(dict(req, output=str(dest)), policy)['sky_ratio'] == 1
    assert cv2.imread(str(dest), -1).min() == 255 and not cv2.imread(str(src), -1).any()
    for path in (src, dest, tmp_path.parent / 'outside.png'):
        with pytest.raises(api.ServiceError):
            api.edit_mask(dict(req, output=str(path)), policy)


def test_mcp_settings_restricted_to_explicit_keys(workspace, tmp_path):
    with pytest.raises(api.ServiceError):
        api.approved_setting_keys(['temp_path'])
    keys = api.approved_setting_keys(['jpg_quality'])
    before = api._DEFAULT_SETTINGS_PATH.read_bytes()
    with pytest.raises(api.ServiceError):
        api.set_public_setting(keys, 'buffer_mode', 'disk')
    with pytest.raises(api.ServiceError):
        api.set_public_setting(keys, 'jpg_quality', 0)
    assert api.set_public_setting(keys, 'jpg_quality', 93)['new']['value'] == 93
    assert wiring._load_default_settings()['jpg_quality'] == 93
    api.set_public_setting(keys, 'jpg_quality', None, False)
    assert 'jpg_quality' not in wiring._load_default_settings()
    assert before == api._DEFAULT_SETTINGS_PATH.read_bytes()


def test_explicit_workflow_registration(workspace, tmp_path):
    source = api.find_workflow('stack')
    policy = api.PathPolicy([source.parent])
    with pytest.raises(api.ServiceError):
        api.register_workflows([str(source)], policy)
    path = tmp_path / 'approved.meta.yaml'
    path.write_text('name: approved\ninputs: {}\noutputs: {}\nnodes: {}\n')
    with pytest.raises(api.ServiceError):
        api.register_workflows([str(path)], policy)
    from hashlib import sha256
    registered = {"approved": (path, sha256(path.read_bytes()).digest())}
    assert api.registered_path(registered, 'approved') == str(path)
    path.write_text('changed')
    with pytest.raises(api.ServiceError, match='重新确认'):
        api.registered_path(registered, 'approved')


@pytest.mark.parametrize("workflow", ["aligned_stack", "norma_bundle_window"])
def test_wcs_all_frames_dry_run(workspace, workflow, monkeypatch, tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setenv("HNW_WCS_CACHE_DIR", str(cache))
    props = api.workflow_schema(workflow, include_advanced=True)["properties"]["configs"]["properties"]
    bounds = props["wcs_solve_frames"]
    assert (bounds["minimum"], bounds["default"], bounds["maximum"]) == (-1, 0, 256)
    routes = {"align_mode": "bundle"} if workflow == "aligned_stack" else {}
    configs = dict(wcs_mode="offline", wcs_solve_frames=-1)
    configs.update(workspace["configs"] if routes else {"output_dir": str(tmp_path / "out")})
    data = dict(workflow=workflow, inputs=workspace["inputs"], configs=configs, routes=routes)
    request = api.build_request(data, allow_programs=False)
    plan, _ = api.plan_run(request)
    assert plan["wcs"]["solve_frame_limit"] == 3
    assert plan["wcs"]["cache_configured"] and not list(cache.iterdir())
    assert any(item["code"] == "WCS_ALL_FRAMES" for item in plan["warnings"])
    for value in (-2, 257, False, 1.5):
        configs["wcs_solve_frames"] = value
        with pytest.raises(api.ServiceError, match="wcs_solve_frames"):
            api.build_request(data, allow_programs=False)


def test_collection_config_schema_and_validation(workspace, tmp_path):
    schema = api.workflow_schema('norma_bundle_window', include_advanced=True)
    props = schema["properties"]["configs"]["properties"]
    assert props["loader_configs"]["properties"]["on_read_error"]["enum"] == ["skip", "error"]
    assert props["distortion"]["x-hnw-lengths"] == [2,4,5]
    assert props["pair_offsets"]["items"]["minimum"] == 1
    for bad in ({"loader_configs":{"on_read_error":"ignore"}}, {"pair_offsets":[True]},
                {"distortion":[0,1,2]}, {"loader_type":"img_array"}):
        with pytest.raises(api.ServiceError) as err:
            api.build_request(dict(workflow="norma_bundle_window", inputs=workspace["inputs"],
                                   configs=bad), allow_programs=False)
        assert err.value.code == "INVALID_VALUE"


def test_unresolved_custom_subdag_produces_actionable_error(workspace, tmp_path):
    source = api.find_workflow('stack')
    custom = tmp_path / 'registered.meta.yaml'
    custom.write_text(source.read_text(encoding="utf-8").replace(
        "op: stacker.meta.yaml", "op: "+(tmp_path/"missing.meta.yaml").as_posix()), encoding="utf-8")
    request = api.build_request(dict(workflow="registered", routes={"stacker":"mean"},
                                     inputs=workspace["inputs"],
                                     configs={"output_filename":str(tmp_path/"new.png")}),
                                workflow_file=str(custom))
    with pytest.raises(api.ServiceError) as err:
        api.plan_run(request)
    assert err.value.code == 'INPUT_NOT_FOUND' and 'missing.meta.yaml' in err.value.message

def test_cli_inline_sky_and_crop(workspace, tmp_path, monkeypatch):
    from base64 import b64decode
    import launcher

    source = str(Path(workspace["inputs"]["fnames"]) / "a1.png")
    options = dict(crop=[3, 5, 23, 16], stretch="auto", max_edge=16)
    jpeg, expected = api.render_preview(source, **options)
    info = cli("preview", source, "--inline", "--crop", "3,5,23,16",
               "--stretch", "auto", "--max-edge", "16", "--allow-root", str(tmp_path))["data"]
    content = info.pop("image")
    assert content["mime_type"] == "image/jpeg"
    assert b64decode(content["data"], validate=True) == jpeg and info == expected
    assert "path" not in info["preview"]

    def mask(*args, **kwargs):
        kwargs["preview_callback"](jpeg)
        return {"sky_ratio": .5}, []

    monkeypatch.setattr(api, "create_mask", mask)
    parser = launcher._subcommand_parser()
    args = parser.parse_args(["mask", source, "--output", str(tmp_path/"out.png"), "--inline"])
    assert launcher._run_subcommand(args, None)["data"] == {"image": content, "sky_ratio": .5}
    with pytest.raises(api.ServiceError):
        parser.parse_args(["preview", source, "--inline", "--output", "also.jpg"])


def test_cli_rechecks_argo_metrics(workspace):
    from hoshicore.engine.review_metrics import evaluate_labels

    batch = {"frames": [dict(frame_id="f1", size=[36, 24], truth=[[0, 0, 23, 2]],
                             detected=[], reviewed=[[0, 0, 23, 2]])]}
    page = api.envelope("evaluate", dict(batch=batch, reviewed={"fp": 1000}, revision="v1"))
    result = cli("meteor-evaluate", request=page)
    assert result["data"] == evaluate_labels(batch)
    assert result["data"]["reviewed"]["tp"] == result["data"]["detected"]["fn"] == 1
    assert cli("meteor-evaluate", request=dict(page, ok=False), code=10)["error"]["code"] == "INVALID_VALUE"


def test_cli_authorized_settings_only(tmp_path):
    import launcher

    def execute(*args):
        return launcher._run_subcommand(
            launcher._subcommand_parser().parse_args(["settings", *args]), None)["data"]

    allow = ["--allow-setting", "jpg_quality"]
    response = execute("list", *allow)
    assert response["writable"] == ["jpg_quality"]
    paths = [item for item in response["settings"] if item.get("redacted")]
    assert paths and all(item["value"] is None for item in paths)
    with pytest.raises(api.ServiceError, match="未授权"):
        execute("set", "jpg_quality", "91", "--public")
    with pytest.raises(api.ServiceError, match="未授权"):
        execute("unset", "temp_path", *allow)
    with pytest.raises(api.ServiceError, match="非路径"):
        execute("set", "temp_path", str(tmp_path), "--allow-setting", "temp_path")
    initial = api._DEFAULT_SETTINGS_PATH.read_bytes()
    assert execute("set", "jpg_quality", "91", *allow)["new"]["value"] == 91
    assert wiring._load_default_settings()["jpg_quality"] == 91
    assert not execute("unset", "jpg_quality", *allow)["new"]["enabled"]
    assert initial == api._DEFAULT_SETTINGS_PATH.read_bytes()


def test_cli_trusted_workflow_identity_and_check(workspace, tmp_path):
    from hashlib import sha256
    import launcher

    def execute(*args):
        return launcher._run_subcommand(launcher._subcommand_parser().parse_args(list(args)), None)["data"]

    custom = tmp_path / "trusted.meta.yaml"
    custom.write_bytes(api.find_workflow("stack").read_bytes())
    args = ["--workflow-file", str(custom), "--allow-root", str(tmp_path)]
    items = execute("workflows", *args)["workflows"]
    entry = next(item for item in items if item["name"] == "trusted")
    assert entry["sha256"] == sha256(custom.read_bytes()).hexdigest()
    args += ["--workflow-sha256", entry["sha256"], "--route", "stacker=mean"]
    assert execute("schema", *args)["properties"]["workflow"]["const"] == "trusted"
    frames = workspace["inputs"]["fnames"]
    assert "fnames" in execute("check", "--input", "fnames="+frames, *args)["inputs"]
    for rest, code in ((["--input", "invalid="+frames], "UNKNOWN_PARAM"),
                       (["--input", "fnames="+frames, "--route", "bad=mean"], "INVALID_ROUTE")):
        with pytest.raises(api.ServiceError) as err:
            execute("check", *args, *rest)
        assert err.value.code == code
    bad = ["--workflow", "stack", "--input", "fnames="+frames, "--config", "ffmpeg_path=/tmp/test"]
    with pytest.raises(api.ServiceError) as err:
        execute("plan", "--public", "--allow-root", str(tmp_path), *bad)
    assert err.value.code == "PATH_NOT_ALLOWED"
    job = api.build_request(dict(workflow="trusted", inputs=workspace["inputs"],
                                 configs=workspace["configs"]), workflow_file=str(custom))
    jid = api.create_job(job, api.RunOptions(), api.PathPolicy([tmp_path]))
    custom.write_text("changed")
    for action in ("schema", "check", "plan", "run"):
        with pytest.raises(api.ServiceError) as err:
            execute(action, *args)
        assert err.value.code == "PLAN_STALE"
    assert api.run_job(jid)["error"]["code"] == "PLAN_STALE"


@pytest.mark.parametrize("estimated", [True, False])
def test_alignment_failure_explains_the_next_step(estimated):
    from hoshicore.component.norma.bundle import BundleAdjustmentError, FocalLengthUnknownError
    from hoshicore.engine.executor import DAGExecutionError
    cause = (FocalLengthUnknownError(20, "bounds") if estimated else BundleAdjustmentError("bounds"))
    error = api._node_error(DAGExecutionError(cause, "align", [("align", cause)], []))
    assert error.code == "NODE_FAILED" and error.hint
    assert "bounds" in str(cause)
    if estimated:
        assert "bounds" not in error.message and "20 mm" in error.message
        assert "相机" in error.hint and "规格" in error.hint
    else:
        assert "bounds" in error.message
    assert ("没有可用的焦距信息" in error.message) is estimated
    assert ("focal_length_mm" in error.hint) is estimated


def test_runtime_decode_skip_reports_file(workspace, monkeypatch):
    from hoshicore.component import dataloader

    request = api.build_request(workspace)
    bad = request.inputs["fnames"][1]
    load = dataloader.load_img
    monkeypatch.setattr(dataloader, "load_img", lambda path: None if path == bad else load(path))
    data, warnings = asyncio.run(api.execute(request, api.RunOptions(skip_unreadable=True)))
    assert data["frames"]["skipped"] == 1
    assert [w["file"] for w in warnings if w["code"] == "FRAME_SKIPPED"] == [bad]


def test_sky_report_uses_post_preflight_order(workspace, monkeypatch):
    from hoshicore.ops.bundle_ops import BundleRemapFrameReport, BundleRemapReport, FrameAlignmentStatus

    workspace["workflow"] = "aligned_stack"
    (Path(workspace["inputs"]["fnames"]) / "a0.png").write_bytes(b"bad")
    request = api.build_request(workspace)

    async def align(path, inputs, configs, **kwargs):
        assert len(inputs["fnames"]) == 3
        report = BundleRemapReport(tuple(
            BundleRemapFrameReport(i, FrameAlignmentStatus.EXCLUDED if i else FrameAlignmentStatus.SOLVED,
                                   not i, "no match" if i else None) for i in range(3)))
        api.logger.bind(remap_report=report).info("remapped")
        Image.new("RGB", (64, 32), "white").save(workspace["configs"]["output_filename"])

    monkeypatch.setattr(api, "run_from_yaml", align)
    data, _ = asyncio.run(api.execute(request, api.RunOptions(skip_unreadable=True)))
    assert data["frames"]["skipped"] == 1
    sky = data["frames"]["sky"]
    assert sky["used"] == 1 and sky["excluded_count"] == 2
    assert data["frames"]["skipped_files"] == request.inputs["fnames"][:1]
    assert sky["excluded"] == [{"file": name, "reason": "no match"}
                               for name in request.inputs["fnames"][2:]]


def test_forced_cancel_finishes_interrupted_event_stream(workspace, monkeypatch):
    from hoshicore.engine.job_events import read_events

    job = api.create_job(api.build_request(workspace), api.RunOptions(), api.PathPolicy())
    folder = api.jobs_dir() / job
    (folder / "events.jsonl").write_bytes(b'{"event":"started"}\n{"event":"warn')
    monkeypatch.setattr(api, "_CANCEL_GRACE_S", 0)
    monkeypatch.setattr(api, "_is_alive", lambda owner: None)
    assert api.cancel_job(job)["state"] == "cancelled"
    assert api.cancel_job(job)["state"] == "cancelled"
    assert read_events(folder)["events"] == [
        {"event": "started"}, {"v": 1, "event": "finished", "state": "cancelled"}]
