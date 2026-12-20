"""Sensor/display grid checks without proprietary input files."""
from contextlib import contextmanager
from types import SimpleNamespace

import numpy as np
from PIL import Image
import pytest
import rawpy

from hoshicore.agent.radiant_check import measure
from hoshicore.agent.sequence_review import _crop, review
from hoshicore.component import image_io


@pytest.mark.parametrize("turns,flip", [(0, 0), (1, 6), (2, 3), (3, 5)])
@pytest.mark.parametrize("extension", ["NEF", "arw"])
def test_raw_rotated_edge_crop(monkeypatch, turns, flip, extension):
    channel = np.arange(60 * 34, dtype=np.uint8).reshape(34, 60)
    display = np.rot90(np.repeat(channel[:, :, None], 3, axis=2), -turns)

    def decode(**options):
        assert options["output_bps"] == 8
        return display

    @contextmanager
    def opened(path):
        yield SimpleNamespace(sizes=SimpleNamespace(width=60, height=34, flip=flip), postprocess=decode)

    monkeypatch.setattr(image_io, "open_raw", opened)
    image, bounds = _crop("a." + extension, dict(width=60, height=34, compute_turns=turns), [43, 0, 17, 7])
    np.testing.assert_array_equal(image, channel[0:15, 35:])
    assert bounds == ((35, 0), (1, 1))


@pytest.mark.parametrize("problem", ["grid_mismatch", "raw_decode_failed", "unsupported_raw", "decode_failed"])
def test_review_failure_is_local_and_no_reject(tmp_path, monkeypatch, problem):
    bad = tmp_path / ("broken.png" if problem in ("grid_mismatch", "decode_failed") else "broken.nef")
    if problem == "grid_mismatch":
        Image.new("L", (40, 100)).save(bad)
    else:
        bad.write_bytes(b"corrupt")

    def fail(path):
        error = rawpy.LibRawFileUnsupportedError if problem == "unsupported_raw" else rawpy.LibRawIOError
        raise error("do not disclose native path")

    monkeypatch.setattr(image_io, "open_raw", fail)
    good = tmp_path / "readable.png"
    Image.new("L", (100, 40)).save(good)
    paths = [str(bad), str(good)]
    frames = [dict(id=str(i), width=100, height=40, path=p) for i, p in enumerate(paths)]
    rows = [dict(id=f["id"], frame_id=f["id"], xywh=[5, 5, 80, 20]) for f in frames]
    options = dict(pixel_budget=2, detections=dict(format="meteor.detections.v1", frames=frames, candidates=rows))
    for fn, key in [(measure, "counts"), (review, "summary")]:
        result = fn(paths, options)
        assert result[key]["pixel_checked"] == result[key]["pixel_unavailable"] == 1
        first, second = result["items"]
        assert first["pixel_error"] == problem and not first["pixel_checked"]
        assert second["pixel_checked"] and second["pixel_error"] is None
        assert not result.get("suggested_reject") and "do not disclose" not in repr(result)
        with pytest.raises(ValueError, match="ordered filenames"):
            fn(paths[::-1], options)


def test_direction_provenance_and_override():
    frames = [dict(id="f", width=80, height=60, path="frame.png")]
    rows = [dict(id=str(n), frame_id="f", xywh=[5, 5, 65, 50], confidence=1) for n in range(3)]
    for row in rows[:2]:
        row.update(observation_id="obs"+row["id"], observation_endpoints=[[15, 15], [55, 15]])
    doc = dict(format="meteor.detections.v1", frames=frames, candidates=rows)
    options = dict(detections=doc, tracks={"1": [[15, 15], [15, 45]]})
    result = measure([], options)
    assert [item["direction_source"] for item in result["items"]] == ["observation", "provided", "unknown"]
    assert [item["source_axis_deg"] for item in result["items"]] == [0, 90, None]
    counts = result["counts"]
    assert counts["direction_observation"] == counts["direction_provided"] == counts["direction_unknown"] == 1
    assert counts["direction_measured"] == 2 and counts["direction_estimated"] == 0
    rows[0]["observation_endpoints"][0][0] = 4
    with pytest.raises(ValueError, match="track outside box"):
        measure([], options)


def test_estimated_direction_is_not_an_observation(tmp_path):
    path = tmp_path / "frame.png"
    pixels = np.zeros((80, 140), dtype=np.uint8)
    pixels[35:38, 20:120] = 255
    Image.fromarray(pixels).save(path)
    frames = [dict(id="f", width=140, height=80, path=path.name)]
    rows = [dict(id="c", frame_id="f", xywh=[10, 10, 120, 55])]
    doc = dict(format="meteor.detections.v1", frames=frames, candidates=rows)
    result = measure([str(path)], dict(detections=doc, pixel_budget=1))
    assert result["counts"]["direction_estimated"] == 1
    assert result["items"][0]["direction_source"] == "estimated"
