import argparse
import copy
import pytest

from hoshicore.engine.ai_protocol import ServiceError
from hoshicore.engine.review_box import add_box_arguments, draft_box


def payload():
    image = dict(origin=[100, 8], size=[6, 3], source_size=[11, 5], frame_id="target",
                 candidate_id=None, kind="crop", offset=0)
    return dict(revision="revision", images=[image, dict(image, frame_id="other", offset=1)])


def test_draft_add_from_envelope_rounds_outwards_on_each_axis():
    data = payload()
    original = copy.deepcopy(data)
    result = draft_box({"ok": True, "data": data}, "target", "crop", [2, 1, 3, 1])
    assert result == dict(expected_revision="revision", frame_id="target", xywh=[103, 9, 7, 3],
                          inputs={"decisions": {"add": [{"frame_id": "target", "xywh": [103, 9, 7, 3]}]}})
    assert original == data


def test_redraw_does_not_confirm_or_change_decision():
    data = payload()
    data["images"][0].update(candidate_id="C", kind="frame", origin=[0, 0])
    data["inputs"] = {"decisions": {"confirm": ["other"]}}
    result = draft_box(data, "target", "frame", [0, 0, 6, 3])
    assert result["inputs"] == {"decisions": {"redraw": [{"candidate_id": "C", "xywh": [0, 0, 11, 5]}]}}
    assert "project" not in result


@pytest.mark.parametrize("fid,view,box", [
    ("other", "crop", [0, 0, 1, 1]), ("target", "frame", [0, 0, 1, 1]),
    ("target", "crop", [0, 0, 0, 1]), ("target", "crop", [1, 1, 6, 1]),
    ("target", "crop", [0, -1, 6, 1]), ("target", "crop", [0, 0, 1, True]),
])
def test_bad_box_and_neighbors_refused(fid, view, box):
    with pytest.raises(ServiceError):
        draft_box(payload(), fid, view, box)


@pytest.mark.parametrize("error", ["mixed", "missing", "ambiguous", "invalid", "failed"])
def test_malformed_previews(error):
    data = payload()
    image = data["images"][0]
    if error == "mixed":
        image["offset"] = False
    if error == "missing":
        image.pop("candidate_id")
    if error == "ambiguous":
        data["images"].append(dict(image))
    if error == "invalid":
        image["source_size"] = [5, 3]
    if error == "failed":
        data = {"ok": False, "data": data}
    with pytest.raises(ServiceError):
        draft_box(data, "target", "crop", [0, 0, 1, 1])


def test_parse_selection():
    parser = argparse.ArgumentParser()
    add_box_arguments(parser)
    parsed = parser.parse_args("--request - --frame-id target --view crop --xywh 1 1 2 2".split())
    assert parsed.xywh == [1, 1, 2, 2] and parsed.request == "-"

