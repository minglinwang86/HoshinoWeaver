"""Contract shared by both independent application trees."""
import copy
import math

import pytest

from hoshicore.engine.ai_protocol import ServiceError, envelope
from hoshicore.engine.review_advice import review_page


def candidate(cid="a", score=0.8):
    context = dict(available=True, detection="succeeded")
    return dict(group_id="g", candidate_id=cid, frame_id="f", threshold=0.25, kind="auto",
                confidence=score, decision="keep" if score >= 0.25 else "reject",
                decision_source="threshold", frame_status="unreviewed",
                review_context=dict(**context, neighbors=[
                    dict(frame_id="left", offset=-1, **context),
                    dict(frame_id="right", offset=1, **context)]))


def page(*items):
    return envelope("candidates", dict(revision="v", items=list(items), next_cursor="next"))


def test_read_only_stable_ranking_and_summary():
    old = dict(candidate("old"), frame_status="reviewed")
    manual = dict(candidate("manual"), kind="manual", decision_source="manual", confidence=None)
    changed = dict(candidate("changed"), frame_status="needs_review")
    explicit = dict(candidate("override"), decision_source="explicit", decision="reject")
    flicker = candidate("repeat", 0.1)
    for n in flicker["review_context"]["neighbors"]:
        n["overlap_candidate_id"] = "spot-" + n["frame_id"]
    request = page(old, manual, explicit, candidate(), candidate("near", 0.3), changed, flicker)
    snapshot = copy.deepcopy(request)
    answer = review_page(request)
    assert request == snapshot
    assert answer["scope"] == "page" and answer["pixels_inspected"] is False
    assert answer["summary"] == {"keep": 1, "reject": 1, "unsure": 5}
    assert answer["next_cursor"] == "next"
    assert [r["candidate_id"] for r in answer["items"]] == [
        "changed", "near", "repeat", "a", "old", "manual", "override"]
    assert answer["items"][0]["reasons"] == ["confirmation_changed"]
    assert answer["items"][2]["evidence_frame_ids"] == ["f", "left", "right"]
    for row in answer["items"][-3:]:
        assert row["protected"] and row["suggestion"] == "unsure"
    assert answer["items"][-1]["decision"] == "reject"


@pytest.mark.parametrize("reason", ["context_missing", "image_missing", "detection_incomplete",
                                    "neighbor_detection_incomplete", "context_incomplete"])
def test_insufficient_evidence_never_becomes_a_decision(reason):
    row = candidate()
    if reason == "context_missing":
        del row["review_context"]
    elif reason == "image_missing":
        row["review_context"]["available"] = False
    elif reason == "detection_incomplete":
        row["review_context"]["detection"] = "failed"
    elif reason == "neighbor_detection_incomplete":
        row["review_context"]["neighbors"][0]["detection"] = "not_run"
    else:
        row["review_context"]["neighbors"].pop()
    result = review_page(page(row))["items"][0]
    assert result["suggestion"] == "unsure" and result["missing"] == [reason]


def test_score_alone_cannot_reject_and_margin_is_tunable():
    low = candidate("low", 0.01)
    assert review_page(page(low))["items"][0]["suggestion"] == "unsure"
    assert review_page(page(candidate()), margin=0.6)["items"][0]["reasons"] == ["near_threshold"]
    repeated = candidate()
    repeated["review_context"]["neighbors"][0]["overlap_candidate_id"] = "other"
    assert review_page(page(repeated))["items"][0]["suggestion"] == "unsure"


@pytest.mark.parametrize("value", [True, math.nan, math.inf, -0.5, 1.1, "0.5"])
def test_page_rejects_bad_values(value):
    with pytest.raises(ServiceError):
        review_page(page(candidate()), margin=value)
    with pytest.raises(ServiceError):
        review_page(page(dict(candidate(), confidence=value)))


@pytest.mark.parametrize("request_data", [None, {}, {"ok": False, "data": {}},
                                          page(*[candidate(str(i)) for i in range(101)]),
                                          page(candidate(), candidate()),
                                          page(dict(candidate(), decision="reject"))])
def test_rejects_invalid_page(request_data):
    with pytest.raises(ServiceError):
        review_page(request_data)


def test_suppressed_track_is_read_only_even_with_confident_target():
    track = [dict(frame_id=f"f{i}", weak=i == 2, score=.88 if i < 2 else .08,
                  available=i != 0) for i in range(3)]
    observation = dict(kind="suppressed", group_id="g", frame_id="f1", observation_id="o", track=track)
    row = review_page(page(observation))["items"][0]
    assert "candidate_id" not in row and row["protected"] and row["suggestion"] == "unsure"
    assert row["reasons"] == ["persistent_motion", "weak_witness"]
    assert row["missing"] == ["witness_unavailable"]
    with pytest.raises(ServiceError):
        review_page(page(dict(observation, track=track[:2])))
