from copy import deepcopy
import math

import cv2
import numpy as np
from PIL import Image, ImageDraw
import pytest

from hoshicore.agent.radiant_check import measure
from hoshicore.agent.sequence_service import execute


def case():
    camera = dict(model_type="CameraModel", focal_length_mm=18., sensor_width_mm=36.,
                  sensor_height_mm=21.6, image_width_px=400, image_height_px=240,
                  principal_point_px=[200, 120], distortion_cv2=[0]*5)
    frame = dict(width=400, height=240, id="f", path="image.png")
    rows = [dict(id="a", frame_id="f", xywh=[60, 30, 280, 180], confidence=.05)]
    doc = dict(format="meteor.detections.v1", frames=[frame], candidates=rows)
    geo = dict(format="meteor.geometry.v1", frames=[frame], camera=camera,
               rotations={"f": np.eye(3).tolist()}, reference="f")
    return dict(detections=doc, geometry=geo, reference_xy=[80, 120],
                sky_reference=dict(ra_deg=359., dec_deg=30., up_pa_deg=0, right="east"),
                tracks={"a": [[100, 120], [300, 120]]})


def test_main_frame_icrs_and_axis_are_not_flight_direction():
    options = case()
    data = measure([], options)
    row, = data["items"]
    assert row["icrs"]["ra_deg"] == pytest.approx(359)
    assert row["icrs"]["dec_deg"] == pytest.approx(30)
    assert row["icrs"]["axis_pa_deg"] == pytest.approx(90)
    assert row["icrs"]["endpoints"][1]["ra_deg"] < 45
    assert row["main"]["xy"] == pytest.approx([200, 120])
    assert row["main"]["normalized_xy"] == pytest.approx([.5, .5])
    assert row["source_axis_deg"] == pytest.approx(0)
    assert row["deviation_deg"] == 0 and not data["suggested_reject"]
    options["tracks"]["a"].reverse()
    assert measure([], options)["items"][0]["deviation_deg"] == 0
    options.pop("sky_reference")
    row, = measure([], options)["items"]
    assert row["icrs"] is None and row["reference_ray"] == pytest.approx([0, 0, 1])


def test_spherical_residual_uses_rotation_and_preserves_existing_decisions():
    options = case()
    theta = math.radians(15)
    c, s = math.cos(theta), math.sin(theta)
    options["geometry"]["rotations"]["f"] = [[c, 0, s], [0, 1, 0], [-s, 0, c]]
    options["reference_xy"] = [200, 40]
    data = measure([], options)
    row, = data["items"]
    assert row["main"]["xy"][0] < 200
    assert row["deviation_deg"] == pytest.approx(math.degrees(math.atan(.4)), abs=.001)
    assert data["suggested_reject"] == ["a"]
    for fields in (dict(decision="keep"), dict(kind="manual"), dict(previously_confirmed=True)):
        edited = deepcopy(options)
        edited["detections"]["candidates"][0].update(fields)
        data = measure([], edited)
        assert not data["suggested_reject"] and data["protected_review"] == ["a"]


def test_sky_and_ground_require_track_and_projection(tmp_path):
    opts = case()
    photo = tmp_path/"image.png"
    mask = tmp_path/"mask.png"
    Image.new("RGB", (400, 240), "grey").save(photo)
    region = Image.new("L", (400, 240))
    ImageDraw.Draw(region).rectangle((0, 0, 399, 90), 255)
    region.save(mask)
    opts.update(main_image=str(photo), sky_mask=str(mask))
    data = measure([], opts)
    assert data["suggested_reject"] == ["a"] and data["items"][0]["main"]["location"] == "ground"
    opts.pop("reference_xy")
    for segment, expected in (([[100, 50], [260, 50]], "sky"), ([[100, 50], [230, 160]], "crossing")):
        opts["tracks"]["a"] = segment
        data = measure([], opts)
        assert not data["suggested_reject"] and data["items"][0]["main"]["location"] == expected
    opts.pop("tracks")
    row, = measure([], opts)["items"]
    assert row["main"]["location"] == "unknown" and row["source_axis_deg"] is None
    opts.pop("geometry")
    assert measure([], opts)["items"][0]["main"] is None
    opts["main_tracks"] = {"a": [[90, 130], [220, 130]]}
    assert measure([], opts)["suggested_reject"] == ["a"]


def test_empty_hough_does_not_invent_direction(tmp_path, monkeypatch):
    photo = tmp_path/"image.png"
    Image.new("RGB", (400, 240), "grey").save(photo)
    options = case()
    options.pop("tracks")
    options.update(pixel_budget=1)
    monkeypatch.setattr(cv2, "HoughLinesP", lambda *a, **k: np.empty((0, 1, 4)))
    data = measure([str(photo)], options)
    assert data["items"][0]["reason"] == "insufficient_direction"
    assert not data["suggested_reject"]


def test_mask_fingerprint_is_part_of_plan(tmp_path):
    options = case()
    for name in ("main_image", "sky_mask"):
        path = tmp_path/(name+".png")
        Image.new("L", (400, 240), 255).save(path)
        options[name] = str(path)
    req = dict(stages={"radiant-check": options}, output=str(tmp_path/"out"))
    data = execute("sequence-run", req, str, str)
    assert not data["stages"]["radiant-check"]["suggested_reject"]
    req.update(resume=True)
    assert execute("sequence-run", req, str, str)["reused"] == ["radiant-check"]
    Image.new("L", (400, 240), 0).save(options["sky_mask"])
    result = execute("sequence-run", req, str, str)
    assert not result["reused"] and result["stages"]["radiant-check"]["suggested_reject"] == ["a"]
