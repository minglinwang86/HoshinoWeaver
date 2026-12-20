"""Versioned JSON contract for CLI and local AI tools."""
import heapq
import math
from typing import Any, Iterable

SCHEMA_VERSION = "1"
EXIT_CODES = {
    "INTERNAL": 1, "USAGE": 2,
    "UNKNOWN_WORKFLOW": 10, "UNKNOWN_PARAM": 10, "INVALID_VALUE": 10,
    "MISSING_PARAM": 10, "INVALID_ROUTE": 10,
    "INPUT_NOT_FOUND": 11, "INPUT_UNREADABLE": 11, "INPUT_EMPTY": 11,
    "INPUT_INCONSISTENT": 11,
    "GROUP_REQUIRED": 10, "UNKNOWN_CANDIDATE": 10,
    "PREFLIGHT_BLOCKED": 12, "REVIEW_REQUIRED": 12, "STALE_ALIGNMENT": 12,
    "BACKEND_UNAVAILABLE": 14,
    "PROJECT_CHANGED": 23, "PLAN_STALE": 23, "REQUEST_CONFLICT": 23,
    "OUTPUT_EXISTS": 13, "OUTPUT_DIR_MISSING": 13, "OUTPUT_IS_INPUT": 13,
    "PATH_NOT_ALLOWED": 13,
    "FFMPEG_MISSING": 14, "MODEL_MISSING": 14, "PHOTOSHOP_MISSING": 14,
    "NODE_FAILED": 20, "TIMEOUT": 21, "BUSY": 22, "CANCELLED": 130,
}


class ServiceError(Exception):
    """调用方可以处理的失败。code 决定退出码，见 EXIT_CODES。"""

    def __init__(self, code: str, message: str, *, field: str | None = None,
                 hint: str | None = None, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code, self.message = code, message
        self.field, self.hint = field, hint
        self.details = details or {}

    @property
    def exit_code(self) -> int:
        return EXIT_CODES[self.code]

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "field": self.field,
                "hint": self.hint, "retryable": self.code == "BUSY",
                "details": self.details}

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ServiceError":
        return cls(payload["code"], payload["message"], field=payload.get("field"),
                   hint=payload.get("hint"), details=payload.get("details"))


def envelope(command: str, data: Any = None, *, warnings: Iterable[dict] = (),
             error: ServiceError | None = None, next: Iterable[str] = ()) -> dict[str, Any]:
    """全部子命令共用的结果外层。"""
    return {"schema_version": SCHEMA_VERSION, "command": command,
            "ok": error is None, "data": data, "warnings": list(warnings),
            "error": error.to_dict() if error else None, "next": list(next)}


def recent_jobs(records: Iterable[dict[str, Any]], limit: int) -> dict[str, Any]:
    """Keep only the newest authorized summaries. IDs break creation-time ties."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ServiceError("INVALID_VALUE", "limit 应为 1 到 100 之间的整数", field="limit")
    total = 0

    def valid():
        nonlocal total
        for record in records:
            timestamp = record.get("created")
            if type(timestamp) not in (int, float) or not math.isfinite(timestamp):
                continue
            total += 1
            yield record

    jobs = heapq.nlargest(limit, valid(), key=lambda job: (job["created"], job["job_id"]))
    return {"total": total, "jobs": jobs}
