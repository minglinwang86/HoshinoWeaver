"""Translate a human selection in an Argo thumbnail into an unsigned review draft."""
from .ai_protocol import ServiceError


def add_box_arguments(parser):
    parser.add_argument("--request", required=True, help="Argo preview 返回的 JSON，- 表示标准输入")
    parser.add_argument("--frame-id", required=True, help="目标帧 ID，不能选邻帧")
    parser.add_argument("--view", required=True, choices=("frame", "crop"))
    parser.add_argument("--xywh", required=True, type=int, nargs=4, metavar=("X", "Y", "W", "H"),
                        help="按预览 JPEG 的实际像素输入左上角和宽高")


def _require(valid, field):
    if not valid:
        raise ServiceError("INVALID_VALUE", "请使用当前帧的完整预览数据和图内选框", field=field)


def _ints(items, count, minimum):
    return (isinstance(items, list) and len(items) == count and
            all(type(n) is int and minimum <= n <= 1_000_000 for n in items))


def draft_box(request, frame_id, view, xywh):
    """Cover the selection using half-open bounds and exact per-axis integer ratios.

    No project path, authorization, confirmation, or executable instructions are
    taken from the preview. Only use the central image, never a neighbor.
    """
    _require(isinstance(request, dict), "request")
    if "ok" in request:
        _require(request["ok"] is True and isinstance(request.get("data"), dict), "request")
        request = request["data"]
    revision, images = request.get("revision"), request.get("images")
    _require(isinstance(revision, str) and revision.strip(), "revision")
    _require(isinstance(frame_id, str) and frame_id.strip(), "frame_id")
    _require(view in ("frame", "crop"), "view")
    _require(isinstance(images, list) and 1 <= len(images) <= 6 and
             all(isinstance(item, dict) for item in images), "images")
    selected = [item for item in images if item.get("frame_id") == frame_id and
                item.get("kind") == view and type(item.get("offset")) is int and item["offset"] == 0]
    _require(len(selected) == 1, "frame_id")
    image = selected[0]
    for name in ("origin", "size", "source_size"):
        _require(_ints(image.get(name), 2, 0 if name == "origin" else 1), name)
    _require(view == "crop" or image["origin"] == [0, 0], "origin")
    _require(_ints(xywh, 4, 0), "xywh")
    converted = []
    for axis, (base, size, source) in enumerate(zip(image["origin"], image["size"], image["source_size"])):
        start, length = xywh[axis], xywh[axis+2]
        _require(0 < length and start + length <= size <= source, "xywh")
        left = start * source // size
        right = ((start + length) * source + size - 1) // size
        converted.append((base + left, right - left))
    box = [converted[0][0], converted[1][0], converted[0][1], converted[1][1]]
    _require("candidate_id" in image, "candidate_id")
    candidate = image["candidate_id"]
    if candidate is None:
        decisions = {"add": [{"frame_id": frame_id, "xywh": box}]}
    else:
        _require(isinstance(candidate, str) and candidate.strip(), "candidate_id")
        decisions = {"redraw": [{"candidate_id": candidate, "xywh": box}]}
    return dict(expected_revision=revision, frame_id=frame_id, xywh=box, inputs={"decisions": decisions})

