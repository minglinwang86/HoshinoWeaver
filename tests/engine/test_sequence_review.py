"""Read-only review of complete ordered detection documents."""
import copy
import json
import numpy as np
from PIL import Image, ImageDraw
import pytest

from hoshicore.agent.sequence_review import review


def _doc(xs=(90, 90, 90)):
    frames = [dict(id=str(n), width=400, height=240, path=f"/ignored/{n}.png",
                   exif={"Exif.Photo.DateTimeOriginal": f"2026:01:01 00:00:{n*3:02d}"})
              for n in range(len(xs))]
    rows = [dict(id=f"c{n}", frame_id=str(n), xywh=[x, 65, 20, 33], confidence=.35)
            for n, x in enumerate(xs)]
    return dict(format="meteor.detections.v1", frames=frames, candidates=rows, errors={})


def _geometry(doc, angle=0):
    camera = dict(model_type="CameraModel", focal_length_mm=15, sensor_width_mm=36,
                  sensor_height_mm=21.6, image_width_px=400, image_height_px=240,
                  principal_point_px=[200, 120], distortion_cv2=[0]*5)
    rotations = {}
    for i, f in enumerate(doc["frames"]):
        s, c = float(np.sin(i*angle)), float(np.cos(i*angle))
        rotations[f["id"]] = [[c, 0, s], [0, 1, 0], [-s, 0, c]]
    return dict(format="meteor.geometry.v1", frames=doc["frames"], camera=camera, rotations=rotations)


def test_no_io_preserves_manual_across_pages(monkeypatch):
    monkeypatch.setattr(Image, "open", lambda *a, **k:pytest.fail("unexpected pixel access"))
    doc = _doc()
    doc["candidates"][1].update(decision="keep", decision_source="explicit")
    saved = copy.deepcopy(doc)
    data = review([], dict(detections=doc, limit=1, offset=1))
    assert data["total"] == 3 and data["next_offset"] == 2
    row, = data["items"]
    assert row["repeat_frames"] == 2 and row["protected"] and row["decision"] == "keep"
    assert row["evidence_frame_ids"] == ["0", "2"]
    assert doc == saved and "ignored" not in json.dumps(data)
    brief = review([], dict(detections=doc, detail="summary"))
    assert not brief["items"] and brief["summary"]["flagged"] == 3


def test_time_gap_and_duplicate_boxes():
    doc = _doc()
    doc["frames"][-1]["exif"]["Exif.Photo.DateTimeOriginal"] = "2026:01:01 00:24:00"
    doc["candidates"].append(dict(doc["candidates"][0], id="duplicate"))
    data = review([], dict(detections=doc, max_gap_seconds=12, flagged_only=True))
    assert data["total"] == 0 and data["summary"]["segments"] == 2


def test_calibrated_repetition_and_motion():
    doc = _doc()
    data = review([], dict(detections=doc, geometry=_geometry(doc)))
    assert data["summary"]["reasons"] == dict(repeated_position=3, sky_repeat=3)
    reasons = review([], dict(detections=doc, geometry=_geometry(doc, .09)))["summary"]["reasons"]
    assert reasons["sensor_fixed_suspect"] == 3 and "sky_repeat" not in reasons
    data = review([], dict(detections=_doc([90, 120, 150]), flagged_only=True))
    assert data["total"] == 1 and data["items"][0]["reasons"] == ["consistent_motion"]


@pytest.mark.parametrize("option", [dict(limit=0), dict(offset=False), dict(radius_px=float("nan")),
                                    dict(detail="bad"), dict(pixel_budget=1), dict(other=1)])
def test_bad_options(option):
    with pytest.raises(ValueError):
        review([], dict(detections=_doc(), **option))


def test_bad_frames(tmp_path):
    doc = _doc()
    with pytest.raises(ValueError, match="ordered filenames"):
        review(["bad.png"]*3, dict(detections=doc))
    geo = _geometry(doc)
    geo["frames"] = geo["frames"][::-1]
    with pytest.raises(ValueError, match="geometry order"):
        review([], dict(detections=doc, geometry=geo))
    doc["candidates"][0]["xywh"][0] = -1
    with pytest.raises(ValueError, match="bounds"):
        review([], dict(detections=doc))


def test_parallel_and_budget(tmp_path):
    doc = _doc()
    a = Image.new("L", (400, 240))
    for y in (20, 65):
        ImageDraw.Draw(a).line((20, y, 371, y+100), fill=235, width=3)
    paths = [tmp_path/f"{i}.png" for i in range(3)]
    a.save(paths[0])
    doc["candidates"][0]["xywh"] = [15, 16, 360, 158]
    data = review(paths, dict(detections=doc, pixel_budget=1))
    assert data["summary"]["pixel_checked"] == 1
    assert "parallel_ridges" in data["items"][0]["reasons"]
    assert data["items"][0]["priority"] == "high"
    data = review(paths, dict(detections=doc, pixel_budget=2))
    assert data["summary"]["reasons"]["pixel_unavailable"] == 1
    Image.new("L", (240, 400)).save(paths[0])
    failed = review(paths, dict(detections=doc, pixel_budget=1))
    assert failed["summary"]["pixel_unavailable"] == 1
    assert failed["total"] == data["total"]
    assert [item["pixel_error"] for item in failed["items"] if item["pixel_error"]] == ["grid_mismatch"]


def test_rotated_arc(tmp_path):
    doc = _doc([20])
    doc["frames"][0]["compute_turns"] = 1
    doc["candidates"][0]["xywh"] = [0, 0, 400, 240]
    a = Image.new("L", (400, 240))
    ImageDraw.Draw(a).line([(i, round(90+80*(i/200-1)**2)) for i in range(400)], fill=255, width=3)
    a.transpose(Image.Transpose.ROTATE_270).save(tmp_path/"0.png")
    data = review([tmp_path/"0.png"], dict(detections=doc, pixel_budget=1))
    assert "curved_ridge" in data["items"][0]["reasons"]
