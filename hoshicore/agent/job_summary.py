"""Small, read-only views of already authorized local job status records."""
from itertools import islice

from .ai_protocol import ServiceError


def validate_detail(detail):
    if detail not in ("full", "summary"):
        raise ServiceError("INVALID_VALUE", "detail 须为 full 或 summary", field="detail")


def _sample(value, depth=3):
    """Bound even nested diagnostics such as errors with per-frame details."""
    if isinstance(value, dict):
        if not depth:
            return {"size": len(value)}
        return {key[:80]: _sample(item, depth - 1)
                for key, item in islice(value.items(), 16)}
    if isinstance(value, (list, tuple)):
        return [_sample(item, depth - 1) for item in value[:1]] if depth else []
    if isinstance(value, str) and len(value) > 512:
        return value[:511] + "…"
    return value


def _first_failure(record, result, frames):
    error = record.get("job_error") or result.get("error")
    if error:
        return {"source": "error", "item": _sample(error)}
    for name in ("failed_frames", "failed_candidates", "missing", "uncovered", "errors"):
        rows = record.get(name)
        if isinstance(rows, dict) and rows:
            key = next(iter(rows))
            return {"source": name, "item": _sample({key: rows[key]})}
        if isinstance(rows, list) and rows:
            return {"source": name, "item": _sample(rows[0])}
    excluded = (frames.get("sky") or {}).get("excluded")
    if excluded:
        return {"source": "excluded", "item": _sample(excluded[0])}
    skipped = frames.get("skipped_files")
    if skipped:
        return {"source": "skipped_files", "item": _sample(skipped[0])}
    return None


def summarize_job(status):
    """Flatten final workflow envelopes and standalone job states without extra I/O."""
    result = status.get("result") or {}
    record = {**status, **(result.get("data") or {})}
    fields = ("job_id", "state", "operation", "workflow", "stage", "title", "done",
              "completed", "total", "percent", "elapsed_s", "created", "updated",
              "applied", "revision", "hint", "log", "report", "quality", "panorama",
              "placement_count", "camera_solve_mode", "camera_fallback_reason")
    summary = {k: _sample(record[k]) for k in fields if k in record}
    counts = dict(record.get("counts") or {})
    frames = record.get("frames") or {}
    for key in ("input", "skipped"):
        if key in frames:
            counts[key] = frames[key]
    sky = frames.get("sky") or {}
    for key in ("used", "excluded_count"):
        if key in sky:
            counts["sky_" + key] = sky[key]
    for key in ("outputs", "artifacts"):
        if key in record:
            counts.setdefault(key, len(record[key]))
            summary[key] = _sample(record[key])
    # Null means no counters available. Report explicit zeros verbatim.
    summary["counts"] = {k: _sample(v) for k, v in counts.items()} or None
    warnings = result.get("warnings") or record.get("warnings") or []
    summary["warning_count"] = len(warnings)
    summary["warnings"] = _sample(warnings)
    summary["first_failure"] = _first_failure(record, result, frames)
    return summary
