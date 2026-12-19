import pytest
from hoshicore.engine.ai_protocol import ServiceError


def example():
    return dict(revision="rev", items=[dict(
        frame_id="a", group_id="g", number=1, image_size=[480, 360], available=True,
        detection="succeeded", frame_status="unreviewed", panorama=False,
        counts=dict(auto=0, manual=0, explicit=0, redrawn=0, kept=0, rejected=0,
                    weak_rejected=0, suppressed=0), changes=None, preview="spoof",
        issues=["confirmed"], priority=0, private="/outside")])


def test_page_does_not_trust_external_conclusions_or_paths():
    from hoshicore.engine.frame_review import review_frames
    page = example()
    data = review_frames(dict(ok=True, command="frames", schema_version="1", data=page))
    row, = data["items"]
    assert row["priority"] == 2 and "zero_candidates" in row["issues"]
    assert row["preview"] == dict(frame_id="a", neighbors=True, revision="rev")
    assert data["scope"] == "page" and data["pixels_inspected"] is False
    assert "private" not in row and page["items"][0]["priority"] == 0


@pytest.mark.parametrize("bad", [{"number": False}, {"detection": "pending"}, {"frame_id": ""},
                                  {"counts": []}, {"frame_status": "reviewed"}, {"available": 0},
                                  {"panorama": True}, {"changes": {}}, {"image_size": [1, 0]}])
def test_bad_row(bad):
    from hoshicore.engine.frame_review import review_frames
    page = example()
    page["items"][0].update(bad)
    with pytest.raises(ServiceError) as err:
        review_frames(page)
    assert err.value.code == "INVALID_VALUE"


def test_reject_inconsistent_pages():
    from hoshicore.engine.frame_review import review_frames
    page = example()
    row, = page["items"]
    for bad in (dict(page, items=[row, row]), dict(page, items=[row]*101), dict(page, next_cursor=3),
                dict(command="candidates", ok=True, data=page, schema_version="1")):
        with pytest.raises(ServiceError):
            review_frames(bad)
    row["counts"]["redrawn"] = 1
    with pytest.raises(ServiceError):
        review_frames(page)
