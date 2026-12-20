"""One-to-one localization metrics for explicit, frame-complete human labels."""
from .ai_protocol import ServiceError


def _check(ok, field):
    if not ok:
        raise ServiceError("INVALID_VALUE", "请逐帧提供完整标注和有效的原图坐标", field=field)


def _boxes(seq, key, width, height):
    _check(isinstance(seq, list) and len(seq) <= 128, key)
    for box in seq:
        _check(isinstance(box, list) and len(box) == 4 and
               all(type(v) in (float, int) and 0 <= v <= 1_000_000 for v in box), key)
        x, y, w, h = box
        _check(w > 0 and h > 0 and x+w <= width and y+h <= height, key)
    return seq


def _iou(a, b):
    x, y, w, h = a
    u, v, s, t = b
    intersection = max(0, min(x+w, u+s)-max(x, u)) * max(0, min(y+h, v+t)-max(y, v))
    union = w*h + s*t - intersection
    return intersection / union if union else 0.


def _match(predictions, truth, threshold):
    # Maximum cardinality matching. Each prediction and label counts once,
    # even with overlapping objects or several boxes on the same trail.
    edges = []
    for box in predictions:
        scores = [_iou(box, target) for target in truth]
        edges.append(sorted((i for i, score in enumerate(scores) if score >= threshold),
                            key=scores.__getitem__, reverse=True))
    owner = {}

    def assign(index, visited):
        for target in edges[index]:
            if target not in visited:
                visited.add(target)
                if target not in owner or assign(owner[target], visited):
                    owner[target] = index
                    return True
        return False

    for index in range(len(edges)):
        assign(index, set())
    return dict(matches=[[i, j] for j, i in sorted(owner.items())],
                missed=sorted(set(range(len(truth))) - owner.keys()),
                extra=sorted(set(range(len(predictions))) - set(owner.values())))


def evaluate_labels(request):
    """Report automatic and current results only on explicitly labelled frames."""
    _check(isinstance(request, dict) and request.keys() <= {"iou", "frames"}, "request")
    minimum = request.get("iou", .5)
    _check(type(minimum) in (float, int) and 0 < minimum <= 1, "iou")
    rows = request.get("frames")
    _check(isinstance(rows, list) and 1 <= len(rows) <= 100, "frames")
    seen, items, boxes = set(), [], 0
    totals = {k: dict(tp=0, fp=0, fn=0) for k in ("detected", "reviewed")}
    for row in rows:
        _check(isinstance(row, dict) and row.keys() == {
            "frame_id", "size", "truth", "detected", "reviewed"}, "frames")
        fid, size = row["frame_id"], row["size"]
        _check(isinstance(fid, str) and fid.strip() and fid not in seen, "frame_id")
        seen.add(fid)
        _check(isinstance(size, list) and len(size) == 2 and
               all(type(x) is int and 0 < x <= 1_000_000 for x in size), "size")
        boxes += sum(len(v) for v in (row["truth"], row["detected"], row["reviewed"]) if isinstance(v, list))
        _check(boxes <= 4096, "frames")
        truth = _boxes(row["truth"], "truth", *size)
        item = {"frame_id": fid, "negative": not truth}
        for key, counts in totals.items():
            result = _match(_boxes(row[key], key, *size), truth, minimum)
            item[key] = result
            for metric, field in (("tp", "matches"), ("fp", "extra"), ("fn", "missed")):
                counts[metric] += len(result[field])
        items.append(item)
    for counts in totals.values():
        tp, fp, fn = counts["tp"], counts["fp"], counts["fn"]
        counts.update(precision=tp/(tp+fp) if tp+fp else None, recall=tp/(tp+fn) if tp+fn else None)
    return dict(labelled_frames=len(items), negative_frames=sum(t["negative"] for t in items),
                pixels_inspected=False, iou=minimum, items=items, **totals)
