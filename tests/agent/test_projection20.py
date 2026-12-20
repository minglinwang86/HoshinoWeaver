"""Reproject native single-frame composition reports into display pixels."""
import json

import numpy as np
from PIL import Image
import pytest

from hoshicore.agent.radiant_check import measure
from hoshicore.agent.sequence_service import execute


def case(turns=1):
    frame = dict(id="source", width=400, height=240, compute_turns=(-turns) % 4)
    detection = dict(id="a", frame_id="source", xywh=[60, 30, 280, 180])
    camera = dict(model_type="CameraModel", focal_length_mm=18., sensor_width_mm=36.,
                  sensor_height_mm=21.6, image_width_px=400, image_height_px=240,
                  principal_point_px=[200, 120], distortion_cv2=[0]*5)
    geo = dict(format="meteor.geometry.v1", frames=[frame], camera=camera,
               rotations={"source": np.eye(3).tolist()}, reference="source")
    report = dict(version=1, background_frame_id="source", width=400, height=240,
                  display_turns=turns, placements=[dict(candidate_id="a", offset=[7, -3])])
    doc = dict(format="meteor.detections.v1", frames=[frame], candidates=[detection])
    return dict(detections=doc, geometry=geo, tracks={"a": [[100, 120], [300, 120]]},
                composition=report)


@pytest.mark.parametrize("turns", range(4))
def test_display_matches_exporter(turns, tmp_path):
    opts = case(turns)
    report = tmp_path / "composition.json"
    report.write_text(json.dumps(opts["composition"]))
    opts["composition"] = str(report)
    mask = np.zeros((240, 400), dtype=np.uint8)
    mask[117, 107:308] = 255
    rotated = np.rot90(mask, turns)
    Image.fromarray(rotated).save(tmp_path / "mask.png")
    Image.new("L", rotated.shape[::-1], 120).save(tmp_path / "render.png")
    opts.update(main_image=str(tmp_path / "render.png"), sky_mask=str(tmp_path / "mask.png"))
    data = execute("radiant-check", dict(options=opts), str, str)
    assert data["main_frame_id"] == "source"
    row, = data["items"]
    assert row["main"]["location"] == "sky"
    y, x = np.where(rotated > 0)
    assert row["main"]["xy"] == pytest.approx([x.mean(), y.mean()])


def test_resize_placement_then_rotate_crop_resize():
    opts = case()
    opts["composition"].update(width=200, height=120)
    opts.update(display_crop_xywh=[10, 20, 100, 160], display_size=[200, 320])
    row, = measure([], opts)["items"]
    # (200,120) -> (99.75,59.75) -> (106.75,56.75) -> (56.75,92.25)
    assert row["main"]["xy"] == pytest.approx([94, 145])
    assert row["main"]["normalized_xy"] == pytest.approx([94/200, 145/320])


@pytest.mark.parametrize("patch", [dict(display_turns=2), dict(width=False), dict(version=2),
                                   dict(background_frame_id="other"), dict(projection="equidistant"),
                                   dict(placements=[dict(candidate_id="other", offset=[0, 0])])])
def test_mismatched_composition_is_rejected(patch):
    opts = case()
    opts["composition"].update(patch)
    with pytest.raises(ValueError, match="composition"):
        measure([], opts)


def test_never_infer_rotation_from_dimensions(tmp_path):
    opts = case()
    for name in ("main_image", "sky_mask"):
        opts[name] = str(tmp_path / (name+".png"))
        Image.new("L", (400, 240), 255).save(opts[name])
    with pytest.raises(ValueError, match="differs from composition"):
        measure([], opts)
    opts.update(display_crop_xywh=[0, 0, 241, 400])
    with pytest.raises(ValueError, match="display_crop_xywh"):
        measure([], opts)
    opts.pop("composition")
    with pytest.raises(ValueError, match="require composition"):
        measure([], opts)


def test_center_only_and_track_edge_cases():
    opts = case(0)
    opts["composition"]["placements"][0]["offset"] = [210, 0]
    row, = measure([], opts)["items"]
    assert row["main"]["location"] == "partial_canvas"
    assert row["main"]["sky_status"] == "no_mask"
    saved = opts.pop("tracks")
    data = measure([], opts)
    assert data["items"][0]["main"]["location"] == "center_outside"
    assert not data["suggested_reject"]
    opts["tracks"] = saved
    opts["composition"]["placements"][0]["offset"] = [350, 0]
    data = measure([], opts)
    assert data["items"][0]["main"]["location"] == "outside_canvas"
    assert data["suggested_reject"] == ["a"]


def test_unprojectable_does_not_count_as_outside():
    opts = case()
    opts["geometry"]["rotations"]["source"] = np.diag([-1, 1, -1]).tolist()
    data = measure([], opts)
    assert data["items"][0]["projection_status"] == "behind_camera"
    assert data["items"][0]["main"] is None
    assert not data["suggested_reject"]
    opts["geometry"]["rotations"].clear()
    assert measure([], opts)["items"][0]["projection_status"] == "missing_rotation"


def test_visibility_compares_native_canvases_on_selected_page():
    opts = case()
    opts["tracks"].clear()
    opts["detections"]["frames"].extend(dict(opts["detections"]["frames"][0], id=i)
                                        for i in ("right", "absent"))
    opts["geometry"]["frames"] = opts["detections"]["frames"]
    opts["detections"]["candidates"].append(dict(id="b", frame_id="source", xywh=[1, 1, 10, 10]))
    t = np.deg2rad(50)
    c, s = float(np.cos(t)), float(np.sin(t))
    opts["geometry"]["rotations"]["right"] = [[c, 0, s], [0, 1, 0], [-s, 0, c]]
    opts.update(background_frame_ids=["source", "right", "absent"], candidate_ids=["a"])
    data = measure([], opts)
    assert data["total"] == 1
    front, right, missing = data["background_visibility"]
    assert front["visible_ids"] == ["a"]
    assert right["outside_ids"] == right["center_only_ids"] == ["a"]
    assert missing["unknown_ids"] == ["a"]
    assert not data["suggested_reject"]


@pytest.mark.parametrize("field", ["candidate_ids", "background_frame_ids"])
@pytest.mark.parametrize("invalid", [[], "x", ["missing"], [True], [["a"]]])
def test_visibility_selection_is_validated(field, invalid):
    opts = case()
    opts[field] = invalid
    with pytest.raises(ValueError, match=field):
        measure([], opts)


def test_wrong_group_cannot_supply_composition():
    opts = case()
    opts["group_id"] = "active"
    opts["composition"]["group_id"] = "other"
    with pytest.raises(ValueError, match="composition group_id"):
        measure([], opts)


def test_partial_rotation_behind_camera_has_no_outside_verdict():
    opts = case()
    opts["geometry"]["rotations"]["source"] = [[0, 0, 1], [0, 1, 0], [-1, 0, 0]]
    data = measure([], opts)
    assert data["items"][0]["projection_status"] == "crosses_camera_plane"
    assert not data["suggested_reject"]
