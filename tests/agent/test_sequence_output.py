from __future__ import annotations

import hashlib
import json

import cv2
import numpy as np
import pytest
import tifffile

from hoshicore.agent import sequence_output as output


def save(path, values):
    success, data = cv2.imencode(path.suffix, values)
    assert success
    data.tofile(path)
    return str(path)


def test_rank_observes_ground_and_bright_light(tmp_path):
    base = np.full((160, 240), 40, np.uint8)
    base[8:80:15, 8:-8:15] = 220
    flare = base.copy()
    flare[120:140, 50:70] = 255
    paths = [save(tmp_path / f"{i}.jpg", frame)
             for i, frame in enumerate((base, base, flare, base, base))]
    report = output.rank(paths, {"top_k": 5})
    assert report["counts"] == {"frames": 5, "ranked": 5, "errors": 0}
    assert report["items"][0]["index"] in (0, 4)
    bad = report["items"][-1]
    assert bad["index"] == 2
    assert {"ground_change", "bright_light"} <= set(bad["reasons"])
    assert bad["crop_risk"] is None and bad["estimated_kept"] is None
    assert str(tmp_path) not in json.dumps(report, allow_nan=False)


def test_rank_estimates_only_supplied_projection(tmp_path):
    path = save(tmp_path / "frame.png", np.full((80, 120), 90, np.uint8))
    boxes = {"0": [[0., .3, .2, .5], [.8, .9, .4, .1]], "1": [[0, 0, 1, 1]]}
    detail = output.rank([path, path], dict(projected_boxes=boxes, candidate_frames=[0]))
    best, last = detail["items"]
    assert best["index"] == 1 and best["estimated_kept"] == 1 and not best["crop_risk"]
    assert last["crop_risk"] == .5 and last["estimated_kept"] == 1
    assert last["contains_candidate"]
    assert not detail["warnings"]


def test_rank_tolerates_corrupt_frame_without_false_motion_claim(tmp_path):
    path = save(tmp_path / "frame.png", np.full((60, 80), 32, np.uint8))
    bad = tmp_path / "bad.jpg"
    bad.write_bytes(b"invalid")
    detail = output.rank([path, str(bad), path], {})
    assert detail["counts"]["errors"] == 1
    assert detail["failed_indices"] == [1]
    assert "ground_motion_unknown" in detail["warnings"]
    assert all(r["metrics"]["ground_motion"] is None for r in detail["items"])
    with pytest.raises(ValueError):
        output.rank([str(bad)], {})


@pytest.mark.parametrize("opts", [
    {"top_k": True}, {"ground_start": float("nan")}, {"thumbnail_edge": 0},
    {"projected_boxes": {"1": []}}, {"projected_boxes": {"0": [[0, 1, 0, 1]]}},
    {"candidate_frames": [True]}, {"unknown": True},
])
def test_rank_validation_before_read(opts):
    with pytest.raises(ValueError):
        output.rank(["frame.jpg"], opts)


def test_export_roundtrip_and_resume(tmp_path, monkeypatch):
    values = np.arange(60*80*3, dtype=np.uint16).reshape((60, 80, 3)) * 4
    src = save(tmp_path / "source.png", values)
    target = tmp_path / "out"
    opts = {"formats": ["png", "jpg", "tiff"]}
    result = output.export([src], opts, str(target))
    assert not result["reused"] and result["counts"] == {"files": 3, "errors": 0}
    for record in result["files"]:
        path = target / record["name"]
        assert hashlib.sha256(path.read_bytes()).hexdigest() == record["sha256"]
        assert path.stat().st_size == record["bytes"]
        pixels = cv2.imdecode(np.fromfile(path, np.uint8), -1)
        assert pixels.shape == values.shape
        if path.suffix == ".jpg":
            assert pixels.dtype == np.uint8 and record["bits"] == 8
        else:
            assert pixels.dtype == np.uint16 and record["bits"] == 16
            np.testing.assert_array_equal(pixels, values)
    with pytest.raises(FileExistsError):
        output.export([src], opts, target)
    opts.update(resume=True)
    monkeypatch.setattr(output, "_encode", lambda *_: pytest.fail("unexpected encoding"))
    assert output.export([src], opts, target) == dict(result, reused=True)
    with pytest.raises(ValueError):
        output.export([src], dict(opts, jpg_quality=80), target)
    path.write_bytes(b"x" * record["bytes"])
    with pytest.raises(ValueError, match="checksum"):
        output.export([src], opts, target)


def test_float_tiff_explicit_transfer_and_clipping(tmp_path):
    src = tmp_path / "linear.tiff"
    tifffile.imwrite(src, np.tile(np.array([-.1, 0, .5, 1, 1.1], dtype=np.float32), (20, 10)))
    target = tmp_path / "out"
    with pytest.raises(ValueError, match="linear"):
        output.export([src], {}, target)
    report = output.export([src], dict(input_transfer="linear", linear_scale=1), target)
    assert report["negative_samples_clipped"] == 200 and report["high_samples_clipped"] == 200
    image = cv2.imdecode(np.fromfile(target / "final.png", np.uint8), -1)
    np.testing.assert_allclose(image[0, :5], [0, 0, 48192, 65535, 65535], atol=1)


def test_export_failed_stage_and_foreign_manifest(tmp_path, monkeypatch):
    src = save(tmp_path / "input.png", np.ones((70, 50), np.uint16))
    target = tmp_path / "out"
    encode = output._encode

    def stop_after_jpeg(pixels, fmt, options):
        if fmt == "png":
            raise ValueError("simulated failure")
        return encode(pixels, fmt, options)
    with monkeypatch.context() as m:
        m.setattr(output, "_encode", stop_after_jpeg)
        with pytest.raises(ValueError, match="simulated"):
            output.export([src], {}, target)
    assert not target.exists() and not list(tmp_path.glob(".sequence-*"))
    output.export([src], {}, target)
    manifest = target / "manifest.json"
    old = manifest.read_bytes()
    save(tmp_path / "input.png", np.zeros((70, 50), np.uint16))
    with pytest.raises(ValueError):
        output.export([src], dict(resume=True), target)
    assert old == manifest.read_bytes()


@pytest.mark.parametrize("opts", [
    {"formats": []}, {"formats": ["jpg", "jpg"]}, {"formats": ["../path"]},
    {"resume": "yes"}, {"unknown": True}, {"input_transfer": "raw"}, {"jpg_quality": 0},
    {"png_compressing": 10}, {"linear_scale": 65535},
])
def test_reject_bad_options(tmp_path, opts):
    with pytest.raises(ValueError):
        output.export(["absent.png"], opts, tmp_path / "new")


def test_corrupt_raw_does_not_abort_camera_group(tmp_path):
    bad = tmp_path / "unsupported.NEF"
    bad.write_bytes(b"fake RAW")
    good = save(tmp_path / "good.png", np.full((32, 48, 3), 64, np.uint8))
    result = output.rank([str(bad), good], {})
    assert result["failed_indices"] == [0] and result["items"][0]["index"] == 1


def test_foreign_output_survives_and_manifest_must_match_header(tmp_path):
    target = tmp_path / "validated"
    src = save(tmp_path / "source.png", np.ones((32, 64, 3), np.uint16))
    output.export([src], {}, target)
    manifest = target / "manifest.json"
    values = json.loads(manifest.read_text())
    values["files"][0]["width"] += 1
    manifest.write_text(json.dumps(values))
    with pytest.raises(ValueError, match="header"):
        output.export([src], {"resume": True}, target)
    values["files"][0]["name"] = "../source.png"
    manifest.write_text(json.dumps(values))
    with pytest.raises(ValueError, match="entry"):
        output.export([src], {"resume": True}, target)
    other = tmp_path / "elsewhere"
    other.mkdir()
    with pytest.raises(FileExistsError):
        output.export([src], {}, other)
    assert not list(other.iterdir())


def test_float_tiff_nonfinite_is_not_exported(tmp_path):
    src = tmp_path / "linear.tiff"
    tifffile.imwrite(src, np.full((32, 64), np.inf, np.float32))
    with pytest.raises(ValueError, match="Nonfinite"):
        output.export([src], {"input_transfer": "linear"}, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_exclude_symlinked_output(tmp_path):
    src = save(tmp_path / "src.png", np.ones((32, 64), np.uint16))
    directory = tmp_path / "real"
    directory.mkdir()
    link = tmp_path / "link"
    try:
        link.symlink_to(directory, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks unavailable")
    with pytest.raises(ValueError):
        output.export([src], {"resume": True}, link)
    assert not list(directory.iterdir())


def test_display_8bit_expansion_does_not_invent_detail(tmp_path):
    pixels = np.arange(256, dtype=np.uint8).reshape((16, 16))
    path = save(tmp_path / "input.png", pixels)
    target = tmp_path / "out"
    result = output.export([path], {}, target)
    assert result["source_bits"] == 8
    encoded = cv2.imdecode(np.fromfile(target / "final.png", np.uint8), -1)
    np.testing.assert_array_equal(encoded, pixels.astype(np.uint16) * 257)
    assert output.export([path], {"resume": True}, target)["reused"]
    with pytest.raises(ValueError):
        output.export([path], {"input_transfer": "linear"}, tmp_path / "bad")
