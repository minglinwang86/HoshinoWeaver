"""Sequence preflight diagnostics, with real headers and no private fixtures."""
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

from PIL import Image, TiffImagePlugin
import pytest

from hoshicore.agent import sequence_check as api


def _jpeg(root, name, stamp, fraction="", *, size=(32, 16), camera="A", lens="14", mm=14):
    path = root / ("private-" + name + ".JPG")
    meta = Image.Exif()
    meta[272] = "private-" + camera
    meta[0x8769] = {
        36867: "2026:03:04 12:" + stamp,
        37521: fraction,
        42033: "private-camera-serial",
        42036: "private-lens-" + lens,
        37386: TiffImagePlugin.IFDRational(mm, 1),
    }
    Image.new("RGB", size).save(path, exif=meta)
    return path


@pytest.mark.parametrize("options", [
    [], {"other": 1}, {"limit": False}, {"limit": 0}, {"limit": 101}, {"deep": 1},
    {"max_gap_seconds": True}, {"max_gap_seconds": float("inf")}, {"max_gap_seconds": 0},
    {"focal_length_mm": -11}, {"focal_length_mm": float("nan")}, {"focal_length_mm": 10**400},
])
def test_bad_options(options):
    with pytest.raises(ValueError):
        api.check([], options)


def test_failed_images_and_duplicates_are_counted_even_if_examples_truncated(tmp_path):
    ok = tmp_path / "ok.png"
    Image.new("RGB", (4, 6)).save(ok)
    broken = tmp_path / "private-broken.jpg"
    broken.write_bytes(b"not an image")
    wrong = tmp_path / "notes.txt"
    wrong.touch()
    paths = [ok, broken, ok, wrong, tmp_path / "missing.jpg", tmp_path / "photo.NEF.PART"]
    result = api.check(paths, {"limit": 1})
    assert not result["ready"]
    assert result["counts"] == dict(frames=6, readable=2, failed=4, unknown_lens=2, missing_time=2)
    assert result["issues"] == dict(unreadable=1, duplicate_path=1, unsupported=1,
                                    missing=1, unfinished=1)
    assert result["examples"] == [dict(index=1, code="unreadable", error_type="UnidentifiedImageError")]
    assert "private" not in json.dumps(result)


def test_mixed_fields_skip_leading_unknowns_and_do_not_leak_text(tmp_path):
    unknown = tmp_path / "unknown.png"
    Image.new("RGB", (32, 16)).save(unknown)
    paths = [unknown, _jpeg(tmp_path, "1", "00:00"), _jpeg(tmp_path, "2", "00:10"),
             _jpeg(tmp_path, "3", "00:20", size=(16, 32), camera="B", lens="15", mm=15)]
    result = api.check(paths, {"focal_length_mm": 14.1})
    assert result["issues"] == dict(mixed_size=1, mixed_camera=1, mixed_lens=1,
                                    mixed_focal=1, focal_conflict=1)
    assert {e["index"] for e in result["examples"]} == {3}
    assert not result["ready"] and result["focal_mm"] == [14., 15.]
    assert result["sizes"] == [[16, 32], [32, 16]]
    payload = json.dumps(result, allow_nan=False)
    assert "private" not in payload and str(tmp_path) not in payload


def test_first_mismatch_single_pass_on_sparse_headers():
    def records():
        for i in range(50000):
            yield i, (None if i < 25000 else "A" if i < 49999 else "B")

    assert api._first_mismatch(records(), 1) == 49999
    assert api._first_mismatch([(0, None), (1, "A"), (2, None)], 1) is None


def test_time_gaps_and_non_increasing_timestamps(tmp_path):
    paths = [_jpeg(tmp_path, str(i), t) for i, t in enumerate(
        ("00:00", "00:10", "00:20", "00:58", "01:08", "02:29", "02:29", "02:28"))]
    result = api.check(paths, {})
    assert result["cadence_seconds"] == 10 and result["gap_limit_seconds"] == 20
    assert result["issues"] == dict(time_gap=2, non_increasing_time=2)
    assert not result["ready"]
    assert [(e["previous"], e["index"], e["seconds"]) for e in result["examples"]] == [
        (2, 3, 38), (4, 5, 81), (5, 6, 0), (6, 7, -1)]
    assert api.check(paths, {"max_gap_seconds": 38})["issues"]["time_gap"] == 1
    # A missing frame is already a break and must not introduce a synthetic interval.
    omitted = api.check([paths[0], tmp_path / "lost.jpg", paths[3]], {"max_gap_seconds": 2})
    assert omitted["issues"] == {"missing": 1} and omitted["cadence_seconds"] is None


def test_burst_subseconds_and_corrupt_metadata(tmp_path):
    result = api.check([_jpeg(tmp_path, "1", "00:01", "12"),
                        _jpeg(tmp_path, "2", "00:01", "345")], {"deep": True})
    assert result["ready"] and result["deep"] and result["cadence_seconds"] == .225
    for focal in ("1/0", "nan", "-4", "1/2/3", "invalid"):
        assert api._metadata(" ", "0.0 unknown", focal, "invalid", "x", None) == (None,) * 4


def test_shallow_png_does_not_load_pixels_and_deep_detects_truncation(tmp_path):
    path = tmp_path / "header.png"
    Image.new("RGB", (512, 512)).save(path)
    data = path.read_bytes()
    path.write_bytes(data[:data.index(b"IDAT") + 5])
    assert api.check([path], {})["ready"]
    result = api.check([path], {"deep": True})
    assert result["issues"] == {"unreadable": 1} and not result["ready"]


@pytest.mark.parametrize("extension", ["NEF", "ARW"])
def test_raw_uses_native_reader_geometry_and_selected_exif(tmp_path, monkeypatch, extension):
    from hoshicore.component import exif, image_io

    path = tmp_path / ("image." + extension)
    path.touch()
    raw = MagicMock()
    raw.sizes = SimpleNamespace(width=3000, height=2000, flip=6, pixel_aspect=1.)
    reader = MagicMock()
    reader.return_value.__enter__.return_value = raw
    monkeypatch.setattr(image_io, "open_raw", reader)

    def tags(name, fields):
        assert name == str(path) and not any("Serial" in key for key in fields)
        return {"Exif.Photo.DateTimeOriginal": "2026:01:01 00:01:15",
                "Exif.Photo.FocalLength": "135/10", "Exif.Photo.LensModel": "private lens"}

    monkeypatch.setattr(exif, "read_exif_tags", tags)
    result = api.check([path], {"focal_length_mm": 13.5})
    raw.postprocess.assert_not_called()
    assert result["ready"] and result["sizes"] == [[2000, 3000]]
    assert result["counts"]["unknown_lens"] == result["counts"]["missing_time"] == 0
    assert result["focal_mm"] == [13.5] and "private" not in json.dumps(result)
    raw.postprocess.side_effect = ValueError("private file path")
    deep = api.check([path], {"deep": True})
    raw.postprocess.assert_called_once_with(half_size=True)
    assert deep["issues"] == {"unreadable": 1} and "private" not in json.dumps(deep)
