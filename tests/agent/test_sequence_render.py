from pathlib import Path

import cv2
import numpy as np
import pytest

from hoshicore.agent.sequence_output import export
from hoshicore.agent.sequence_render import render
from hoshicore.agent.service import PathPolicy
from hoshicore.agent.ai_protocol import ServiceError


def _save(path, values):
    ok, encoded = cv2.imencode(".png", values)
    assert ok
    encoded.tofile(path)
    return str(path)


@pytest.mark.parametrize("preset", ["allsky", "allsky_stereo"])
def test_real_projection_and_export(tmp_path, preset):
    source = np.arange(64 * 128, dtype=np.uint16).reshape((64, 128))
    paths = [_save(tmp_path / "source.png", source)]
    folder = tmp_path / "delivery"
    options = dict(preset=preset, long_edge=100, roll_deg=32.5)
    check = PathPolicy([tmp_path]).check
    pending = render(paths, options, folder, check, False, True)
    assert pending["state"] == "pending" and not folder.exists()
    folder.mkdir()
    ready = render(paths, options, folder, check, False, False)
    assert ready["key"] == pending["key"]
    assert ready["state"] == "ready" and not ready["reused"]
    assert ready["width"] == 100 and ready["height"] == 96
    assert ready["dtype"] == "uint16"
    file = Path(ready["rendered_file"])
    assert file.is_absolute() and file.is_relative_to(folder)
    export([str(file)], {}, folder / "result")
    assert render(paths, options, folder, check, True, False) == dict(ready, reused=True)
    with pytest.raises(FileExistsError):
        render(paths, options, folder, check, False, False)
    changed = render(paths, dict(options, roll_deg=90), folder, check, True, True)
    assert changed["key"] != ready["key"] and changed["state"] == "pending"
    file.write_bytes(b"bad")
    with pytest.raises(ValueError):
        render(paths, options, folder, check, True, False)


def test_canvas_mask_offsets_and_checkpoint_inputs(tmp_path):
    source = np.full((32, 48, 3), 20, np.uint8)
    layer = np.zeros_like(source)
    layer[6, 8:12, :] = 96
    mask = np.full(source.shape[:2], 255, np.uint8)
    mask[6, 10] = 0
    paths = [_save(tmp_path / "source.png", source)]
    args = dict(input_space="canvas", sky_mask=_save(tmp_path / "sky.png", mask),
                meteor_layers=[dict(id="m", path=_save(tmp_path / "m.png", layer))],
                placement=dict(reference_size=[48, 32], offsets={"m": [2, 0]}))
    check = PathPolicy([tmp_path]).check
    ready = render(paths, args, tmp_path, check, False, False)
    assert ready["counts"]["rendered"] == 1 and ready["counts"]["clipped_pixels"] == 1
    file = Path(ready["rendered_file"])
    pixels = cv2.imdecode(np.fromfile(file, np.uint8), -1)
    source[6, 11:14] += 96
    np.testing.assert_array_equal(source, pixels)
    assert render(paths, args, tmp_path, check, False, True)["reused"]
    report = file.parent / "report.json"
    backup = report.read_bytes()
    report.write_bytes(b"{}")
    with pytest.raises(ValueError):
        render(paths, args, tmp_path, check, True, False)
    report.write_bytes(backup)
    mask[:] = 0
    _save(tmp_path / "sky.png", mask)
    changed = render(paths, args, tmp_path, check, True, True)
    assert changed["key"] != ready["key"] and changed["state"] == "pending"
    _save(tmp_path / "m.png", np.zeros_like(layer))
    second = render(paths, args, tmp_path, check, True, True)
    assert second["key"] != changed["key"]


def test_preflight_invalid_options_and_outside_input(tmp_path):
    folder = tmp_path / "allowed"
    folder.mkdir()
    img = np.ones((32, 64), np.uint8)
    paths = [_save(folder / "src.png", img)]
    other = _save(tmp_path / "no.png", img)
    check = PathPolicy([folder]).check
    for invalid in [{"source": "other"}, {"output": "tmp"}, {"input_space": "canvas", "long_edge": 100},
                    {"placement": {}}, {"roll_deg": float("nan")}, {"meteor_layers": [{"id": "missing"}]}]:
        with pytest.raises(ValueError):
            render(paths, invalid, folder, check, False, True)
    for extra in [{"sky_mask": other}, {"meteor_layers": [{"id": "a", "path": other}]}]:
        with pytest.raises(ServiceError):
            render(paths, extra, folder, check, False, True)
    assert len(list(folder.iterdir())) == 1


def test_reject_checkpoint_symlink(tmp_path):
    paths = [_save(tmp_path / "src.png", np.ones((32, 64), np.uint16))]
    check = PathPolicy([tmp_path]).check
    opts = {"input_space": "canvas"}
    ready = render(paths, opts, tmp_path, check, False, False)
    file = Path(ready["rendered_file"])
    original = file.rename(file.with_suffix(".backup"))
    try:
        file.symlink_to(original)
    except OSError:
        pytest.skip("symlinks unavailable")
    with pytest.raises(ValueError):
        render(paths, opts, tmp_path, check, True, False)



def test_sequence_run_with_8bit_canvas_and_changed_mask(tmp_path):
    from hoshicore.agent.service import sequence

    source = _save(tmp_path / "source.png", np.full((32, 48, 3), 5, np.uint8))
    layer = _save(tmp_path / "layer.png", np.full((32, 48, 3), 30, np.uint8))
    mask = _save(tmp_path / "mask.png", np.full((32, 48), 255, np.uint8))
    options = dict(input_space="canvas", sky_mask=mask, meteor_layers=[dict(id="layer", path=layer)])
    stages = {"render": options, "export-batch": {"formats": ["png"]}}
    root = tmp_path / "work"
    req = dict(images=[source], stages=stages, output=str(root))
    allowed = PathPolicy([tmp_path])
    planned = sequence("sequence-run", dict(req, plan=True), allowed)
    assert planned["pending"] == ["render", "export-batch"] and not root.exists()
    result = sequence("sequence-run", req, allowed)
    assert not result["reused"]
    saved = root / result["stages"]["export-batch"]["folder"] / "final.png"
    assert np.all(cv2.imdecode(np.fromfile(saved, np.uint8), -1) == 35*257)
    req.update(resume=True)
    again = sequence("sequence-run", req, allowed)
    assert again["reused"] == ["render", "export-batch"]
    _save(tmp_path / "mask.png", np.zeros((32, 48), np.uint8))
    changed = sequence("sequence-run", req, allowed)
    assert not changed["reused"]
    other = root / changed["stages"]["export-batch"]["folder"] / "final.png"
    assert other != saved and saved.is_file()
    assert np.all(cv2.imdecode(np.fromfile(other, np.uint8), -1) == 5*257)
