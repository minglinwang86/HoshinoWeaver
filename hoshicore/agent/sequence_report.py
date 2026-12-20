"""Read-only cross-run accounting. Never follow paths embedded in a run result."""
from hashlib import sha256
import os
from pathlib import Path


def identify(path, names=False):
    """A local identity across overlapping lists, not a content or celestial ID."""
    key = sha256(os.fsencode(os.path.normcase(os.path.abspath(path)))).hexdigest()[:32]
    return {"source_id": key, **({"filename": Path(path).name} if names else {})}


def outcome(stages, planned=False):
    """Separate an executed stage from a usable delivery."""
    render = stages.get("render", {})
    delivery = stages.get("export-batch", {})
    if planned:
        return "planned"
    if render.get("state") in ("extraction_failed", "pending"):
        return render["state"]
    counts = render.get("counts", {})
    if render.get("state") == "needs_review":
        return "needs_review" if counts.get("candidates") else "no_candidates"
    if counts.get("placement_count") and not counts.get("rendered"):
        return "no_visible_targets"
    if delivery.get("files"):
        return "delivered_with_outside" if counts.get("outside") else "delivered"
    if render.get("state") == "ready":
        return "rendered"
    return "analysis_complete"


def _overlap(a, b):
    x, y, w, h = a
    u, v, s, t = b
    intersection = max(0, min(x+w, u+s)-max(x, u))*max(0, min(y+h, v+t)-max(y, v))
    return intersection >= .8 * (w*h + s*t - intersection)


def report(paths, options):
    """Reindex native runs against the original list. All verification results are historical."""
    from .sequence_check import check

    names = options.get("include_names", False)
    runs = options.get("runs", [])
    if type(names) is not bool or not isinstance(runs, list) or len(runs) > 64:
        raise ValueError("Expected boolean include_names and up to 64 runs")
    frames = [dict(index=i, **identify(p, names)) for i, p in enumerate(paths)]
    index = {x["source_id"]: x["index"] for x in frames}
    if not index or len(index) != len(paths):
        raise ValueError("Supply the original ordered list of distinct images")
    preflight = check(paths, {k: options[k] for k in ("max_gap_seconds",) if k in options})
    used, seen, duplicates, segments = {}, {}, [], []
    budget = 1000000
    for n, doc in enumerate(runs):
        if not isinstance(doc, dict):
            raise ValueError("Expected a sequence-run result")
        if "data" in doc:
            if doc.get("ok") is not True or doc.get("command") != "sequence-run":
                raise ValueError("Expected a successful sequence-run response")
            doc = doc["data"]
        if not isinstance(doc, dict) or doc.get("planned") is not False:
            raise ValueError("Supply executed sequence runs, without summary")
        sources = doc.get("source_ids")
        if (not isinstance(sources, list) or not sources or len(sources) > len(index)
                or any(not isinstance(k, str) or k not in index for k in sources)):
            raise ValueError("Run input not found in original list. Check source_ids and order.")
        mapped = [index[k] for k in sources]
        if mapped != sorted(set(mapped)):
            raise ValueError("Run order differs from original sequence")
        for i in mapped:
            used.setdefault(i, []).append(n)
        stages = doc.get("stages")
        if not isinstance(stages, dict) or not all(isinstance(s, dict) for s in stages.values()):
            raise ValueError("Expected native stages")
        render, delivery = stages.get("render", {}), stages.get("export-batch", {})
        counts = render.get("counts", {})
        if not isinstance(counts, dict) or "files_count" in delivery:
            raise ValueError("Expected full render and delivery data")
        for target in render.get("selected_targets", []):
            if not isinstance(target, dict):
                raise ValueError("Expected a selected target")
            offset, box, cid = target.get("frame_index"), target.get("xywh"), target.get("id")
            if (type(offset) is not int or not 0 <= offset < len(mapped) or not isinstance(cid, str)
                    or not isinstance(box, list) or len(box) != 4
                    or any(type(x) not in (int, float) or not 0 <= x <= 1e7 for x in box)
                    or min(box[2:]) <= 0):
                raise ValueError("Invalid selected target identity")
            i = mapped[offset]
            others = seen.setdefault(i, [])
            budget -= len(others)
            if budget < 0:
                raise ValueError("Too many overlapping candidates. Split the report.")
            for other_run, other_id, other_box in others:
                if n != other_run and (cid == other_id or _overlap(box, other_box)):
                    duplicates.append(dict(index=i, runs=[other_run, n], ids=[other_id, cid]))
                    if len(duplicates) > 10000:
                        raise ValueError("Too many duplicate targets. Split the report.")
            others.append((n, cid, box))
        aligned = "alignment" in render.get("completed", [])
        segments.append(dict(run=n, source_indices=mapped, status=outcome(stages),
                             alignment_completed=aligned,
                             probe_status=stages.get("alignment-probe", {}).get("status"),
                             candidates=counts.get("candidates"), rendered=counts.get("rendered"),
                             outside=counts.get("outside"), outside_ids=render.get("outside_ids", []),
                             files=len(delivery.get("files", [])), output_check=delivery.get("output_check")))
    overlaps = [dict(index=i, runs=v) for i, v in sorted(used.items()) if len(v) > 1]
    return dict(frames=frames, time_breaks=preflight["time_breaks"], issues=preflight["issues"],
                segments=segments, overlap_frames=overlaps, possible_duplicates=duplicates,
                untested_indices=sorted(set(index.values())-set(used)),
                counts=dict(frames=len(paths), represented=len(used), overlapping=len(overlaps),
                            segments=len(segments), possible_duplicates=len(duplicates)),
                requires_overlap_review=bool(overlaps), advisory_only=True)
