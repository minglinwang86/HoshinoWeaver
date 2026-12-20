"""Frame-level triage shared by offline Argo and HoshinoWeaver page review."""
from collections import Counter

from .ai_protocol import ServiceError

ISSUES = ("missing", "failed", "not_run", "zero_auto", "zero_candidates", "suppressed",
          "all_rejected", "has_candidates", "manual", "explicit", "redrawn", "pending",
          "needs_review", "confirmed", "panorama")
COUNT_KEYS = ("auto", "manual", "explicit", "redrawn", "kept", "rejected", "weak_rejected", "suppressed")
CHANGE_KEYS = ("added", "removed", "moved", "decisions")


def _check(condition, field):
    if not condition:
        raise ServiceError("INVALID_VALUE", "逐帧复核数据无效", field=field)


def _identifier(value):
    return isinstance(value, str) and bool(value.strip())


def _counts(values, keys):
    _check(isinstance(values, dict), "counts")
    for key in keys:
        _check(type(values.get(key)) is int and values[key] >= 0, key)
    return {k: values[k] for k in keys}


def assess_frame(data, revision):
    """Rebuild all recommendations from evidence, never trusting incoming actions."""
    _check(isinstance(data, dict), "items")
    for k in ("frame_id", "group_id"):
        _check(_identifier(data.get(k)), k)
    for k in ("available", "panorama"):
        _check(type(data.get(k)) is bool, k)
    _check(type(data.get("number")) is int and data["number"] > 0, "number")
    size = data.get("image_size")
    _check(isinstance(size, list) and len(size) == 2 and
           all(type(x) is int and x > 0 for x in size), "image_size")
    detection, status = data.get("detection"), data.get("frame_status")
    _check(detection in ("succeeded", "failed", "not_run"), "detection")
    _check(status in ("reviewed", "unreviewed", "needs_review"), "frame_status")
    counts = _counts(data.get("counts"), COUNT_KEYS)
    total = counts["auto"] + counts["manual"]
    _check(counts["redrawn"] <= counts["explicit"] <= counts["auto"] and
           total == counts["kept"] + counts["rejected"] + counts["weak_rejected"], "counts")
    changes = data.get("changes")
    if status == "unreviewed":
        _check(changes is None, "changes")
    else:
        changes = _counts(changes, CHANGE_KEYS)
        _check((status == "needs_review") == any(changes.values()) and
               changes["added"] + max(changes["moved"], changes["decisions"]) <= total, "changes")
    issues = []
    if not data["available"]:
        issues.append("missing")
    if data["panorama"]:
        _check(detection == "not_run" and status == "unreviewed" and not any(counts.values()), "panorama")
        issues.append("panorama")
        priority = 5
    else:
        if detection != "succeeded":
            issues.append(detection)
        elif not counts["auto"]:
            issues.append("zero_auto")
            if not total:
                issues.append("zero_candidates")
        if total:
            issues.append("has_candidates")
            if not counts["kept"]:
                issues.append("all_rejected")
        issues.extend(key for key in ("manual", "explicit", "redrawn", "suppressed") if counts[key])
        issues.append("confirmed" if status == "reviewed" else "pending")
        if status == "needs_review":
            issues.append("needs_review")
        if status == "needs_review" or detection == "failed":
            priority = 1
        elif status == "reviewed":
            priority = 4
        elif detection == "not_run" or not counts["kept"] or counts["suppressed"] or not counts["auto"]:
            priority = 2
        else:
            priority = 3
    if not data["available"]:
        priority = 1
    preview = (dict(frame_id=data["frame_id"], revision=revision, neighbors=True)
               if data["available"] else None)
    return dict(group_id=data["group_id"], frame_id=data["frame_id"], number=data["number"],
                image_size=size, available=data["available"], panorama=data["panorama"],
                detection=detection, frame_status=status, counts=counts, changes=changes,
                priority=priority, issues=issues, preview=preview)


def review_frames(page):
    """Validate a single page of frame evidence without opening any referenced file."""
    _check(isinstance(page, dict), "page")
    if "data" in page:
        _check(page.get("ok") is True and page.get("command") == "frames"
               and page.get("schema_version") == "1" and isinstance(page["data"], dict), "page")
        page = page["data"]
    revision = page.get("revision")
    _check(_identifier(revision), "revision")
    _check(isinstance(page.get("items"), list) and len(page["items"]) <= 100, "items")
    rows = [assess_frame(item, revision) for item in page["items"]]
    _check(len({r["frame_id"] for r in rows}) == len(rows), "frame_id")
    cursor = page.get("next_cursor")
    _check(cursor is None or _identifier(cursor), "next_cursor")
    return dict(revision=revision, scope="page", pixels_inspected=False,
                summary=dict(Counter(issue for r in rows for issue in r["issues"])),
                items=sorted(rows, key=lambda row: row["priority"]), next_cursor=cursor)
