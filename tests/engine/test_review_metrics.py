import pytest
from hoshicore.engine.ai_protocol import ServiceError
from hoshicore.engine.review_metrics import evaluate_labels

A, B = [1, 2, 5, 6], [12, 12, 5, 6]


def frame(i='1', truth=None, detected=None, reviewed=None):
    return dict(frame_id=i, size=[20, 20], truth=truth or [],
                detected=detected or [], reviewed=reviewed or [])


def test_positive_negative_and_reviewed():
    result = evaluate_labels({"frames": [frame('1', [A, B], [A, A], [A, B]), frame('2', [], [A])]})
    assert result["negative_frames"] == 1
    assert result["detected"] == dict(tp=1, fp=2, fn=1, precision=1/3, recall=.5)
    assert result["reviewed"] == dict(tp=2, fp=0, fn=0, precision=1., recall=1.)
    assert result["items"][0]["detected"]["missed"] == [1]
    assert evaluate_labels({"frames": [frame()]})["reviewed"]["recall"] is None


def test_reassign_ambiguous_match():
    a, b = [0, 0, 10, 4], [4, 0, 10, 4]
    r = evaluate_labels({"frames": [frame("x", [a, b], [[2, 0, 10, 4], a])]})
    assert r["detected"]["tp"] == 2


@pytest.mark.parametrize("data", [
    {"frames": [frame(), frame()]}, {"frames": [frame()], "iou": True},
    {"frames": [frame(truth=[[19, 0, 3, 5]])]}, {"frames": [frame(reviewed=[[0, 1, 0, 1]])]},
    {"frames": [frame(detected=[[1, 1, float("nan"), 1]])]}, {"frames": [{}]}, {"frames": []},
])
def test_bad_labels(data):
    with pytest.raises(ServiceError):
        evaluate_labels(data)
