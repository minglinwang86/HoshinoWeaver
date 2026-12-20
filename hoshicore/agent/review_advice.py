"""Read-only triage on an Argo candidate page. No filesystem, Qt or model access."""
from collections import Counter

from .ai_protocol import ServiceError


def _check(condition, field):
    if not condition:
        raise ServiceError("INVALID_VALUE", "审核数据无效", field=field)


def _identifier(value):
    return isinstance(value, str) and bool(value.strip())


def _score(value):
    return type(value) in (float, int) and 0 <= value <= 1


def validate_margin(margin):
    _check(_score(margin), "margin")


def _context(row):
    """Treat absent evidence as unknown, including pages from pre-assistant Argo."""
    context = row.get("review_context")
    if context is None:
        return None, ["context_missing"], []
    _check(isinstance(context, dict) and isinstance(context.get("neighbors"), list)
           and len(context["neighbors"]) <= 2, "review_context")
    missing, matches, neighbors = [], [], []
    ids = {row["frame_id"]}
    offsets = set()
    for entry in [context, *context["neighbors"]]:
        _check(isinstance(entry, dict) and type(entry.get("available")) is bool
               and entry.get("detection") in ("succeeded", "failed", "not_run"), "detection")
        if entry is not context:
            offset, fid = entry.get("offset"), entry.get("frame_id")
            _check(type(offset) is int and offset in (-1, 1) and offset not in offsets
                   and _identifier(fid) and fid not in ids, "neighbors")
            ids.add(fid)
            offsets.add(offset)
            match = entry.get("overlap_candidate_id")
            _check(match is None or (_identifier(match) and match != row["candidate_id"]
                                     and match not in matches), "overlap_candidate_id")
            if match:
                matches.append(match)
            neighbors.append(dict(frame_id=fid, offset=offset, overlap_candidate_id=match,
                                  available=entry["available"], detection=entry["detection"]))
        if not entry["available"]:
            missing.append("image_missing" if entry is context else "neighbor_missing")
        if entry["detection"] != "succeeded":
            missing.append("detection_incomplete" if entry is context else "neighbor_detection_incomplete")
    if len(neighbors) < 2:
        missing.append("context_incomplete")
    clean = dict(available=context["available"], detection=context["detection"], neighbors=neighbors)
    return clean, list(dict.fromkeys(missing)), matches


def _suppressed(row):
    """Historical observations are not current candidates. Keep separate IDs."""
    keys = ("group_id", "frame_id", "observation_id")
    _check(all(_identifier(row.get(k)) for k in keys), "observation_id")
    track = row.get("track")
    _check(isinstance(track, list) and len(track) == 3, "track")
    witnesses = []
    for item in track:
        _check(isinstance(item, dict) and _identifier(item.get("frame_id"))
               and _score(item.get("score")) and type(item.get("weak")) is bool
               and type(item.get("available")) is bool, "track")
        witnesses.append({k: item[k] for k in ("frame_id", "score", "weak", "available")})
    ids = [w["frame_id"] for w in witnesses]
    _check(len(set(ids)) == 3 and row["frame_id"] in ids, "track")
    target = witnesses[ids.index(row["frame_id"])]
    _check(not target["weak"], "track")
    missing = [] if all(w["available"] for w in witnesses) else ["witness_unavailable"]
    reasons = ["persistent_motion"]
    if any(w["weak"] for w in witnesses):
        reasons.append("weak_witness")
    return dict(kind="suppressed", **{k: row[k] for k in keys},
                evidence_frame_ids=ids, confidence=target["score"], track=witnesses,
                priority=2 if missing or "weak_witness" in reasons else 3,
                reasons=reasons, missing=missing, protected=True, suggestion="unsure")


def advise(row, margin):
    """Produce a suggestion, never a project decision. Smaller priority runs first."""
    validate_margin(margin)
    _check(isinstance(row, dict), "items")
    if row.get("kind") == "suppressed":
        return _suppressed(row)
    fields = ("group_id", "frame_id", "candidate_id")
    _check(all(_identifier(row.get(k)) for k in fields), "candidate_id")
    result = {key: row[key] for key in fields}
    source, state = row.get("decision_source"), row.get("frame_status")
    score, threshold = row.get("confidence"), row.get("threshold")
    decision = row.get("decision")
    _check(source in ("manual", "explicit", "threshold"), "decision_source")
    _check(state in ("reviewed", "unreviewed", "needs_review"), "frame_status")
    _check(_score(threshold) and (_score(score) if source != "manual" else score is None), "confidence")
    _check(row.get("kind") == ("manual" if source == "manual" else "auto"), "kind")
    _check(decision in ("keep", "weak_reject", "reject") and
           (source != "threshold" or decision == ("keep" if score >= threshold else "reject")),
           "decision")
    context, missing, matches = _context(row)
    reasons = []
    protected = source != "threshold" or state == "reviewed"
    changed = state == "needs_review"
    near = score is not None and abs(score-threshold) <= margin + 1e-12
    if changed:
        reasons.append("confirmation_changed")
    if protected:
        reasons.append("preserve_existing")
    if near:
        reasons.append("near_threshold")
    if matches:
        reasons.append("repeated_position")
    suggestion = "unsure"
    if not (protected or changed or near or missing):
        if not matches and score > threshold:
            suggestion = "keep"
            reasons.append("above_threshold_no_repeat")
        elif len(matches) == 2 and score < threshold:
            suggestion = "reject"
            reasons.append("below_threshold_both_neighbors_repeat")
    if not reasons and not missing:
        reasons.append("score_alone_insufficient")
    priority = 1 if changed else 4 if protected else 2 if near or matches or missing else 3
    result.update(kind=row["kind"], decision_source=source, frame_status=state,
                  confidence=score, threshold=threshold, decision=decision, protected=protected,
                  priority=priority, suggestion=suggestion, reasons=reasons, missing=missing,
                  review_context=context, evidence_frame_ids=[row["frame_id"]] +
                  [n["frame_id"] for n in context["neighbors"]] if context else [row["frame_id"]])
    return result


def summarize(rows):
    counts = Counter(r["suggestion"] for r in rows)
    return {key: counts[key] for key in ("keep", "reject", "unsure")}


def review_page(page, margin=0.05):
    """Rank one supplied candidates page. The caller follows Argo's original cursor."""
    validate_margin(margin)
    _check(isinstance(page, dict), "page")
    if "data" in page:
        _check(page.get("ok") is True and page.get("command") == "candidates"
               and page.get("schema_version") == "1" and isinstance(page["data"], dict), "page")
        page = page["data"]
    _check(_identifier(page.get("revision")), "revision")
    _check(isinstance(page.get("items"), list) and len(page["items"]) <= 100, "items")
    rows = [advise(item, margin) for item in page["items"]]
    identities = {("candidate", r["candidate_id"]) if "candidate_id" in r
                  else ("observation", r["frame_id"], r["observation_id"]) for r in rows}
    _check(len(identities) == len(rows), "candidate_id")
    cursor = page.get("next_cursor")
    _check(cursor is None or _identifier(cursor), "next_cursor")
    return dict(revision=page["revision"], scope="page", margin=margin, pixels_inspected=False,
                summary=summarize(rows), items=sorted(rows, key=lambda row: row["priority"]),
                next_cursor=cursor)
