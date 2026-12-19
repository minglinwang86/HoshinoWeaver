"""Incremental, read-only view over an already authorized job's JSONL events."""
import json
from .ai_protocol import ServiceError


def read_events(folder, cursor=0, limit=50):
    if (type(cursor) is not int or cursor < 0 or type(limit) is not int or not 1 <= limit <= 100):
        raise ServiceError("INVALID_VALUE", "事件游标须非负，数量须为 1–100")
    path = folder / "events.jsonl"
    if path.is_symlink() or folder.is_symlink():
        raise ServiceError("PATH_NOT_ALLOWED", "事件路径不能是链接")
    events = []
    end = 0
    if path.exists():
        with path.open("rb") as stream:
            end = stream.seek(0, 2)
            if cursor > end:
                raise ServiceError("INVALID_VALUE", "事件游标超出文件范围", field="cursor")
            if cursor:
                stream.seek(cursor-1)
                if stream.read(1) != b"\n":
                    raise ServiceError("INVALID_VALUE", "请使用该任务上次返回的事件游标", field="cursor")
            else:
                stream.seek(0)
            while len(events) < limit and stream.tell() < end:
                line = stream.readline(min(end-stream.tell(), 1024*1024+1))
                if len(line) > 1024*1024:
                    raise ServiceError("INPUT_UNREADABLE", "事件过长")
                if not line.endswith(b"\n"):
                    break  # Writer has not finished this record.
                try:
                    record = json.loads(line)
                    if not isinstance(record, dict):
                        raise ValueError
                except ValueError as exc:
                    raise ServiceError("INPUT_UNREADABLE", "无法读取事件记录") from exc
                events.append(record)
                cursor = stream.tell()
    elif cursor:
        raise ServiceError("INVALID_VALUE", "事件游标已失效", field="cursor")
    return dict(job_id=folder.name, events=events, next_cursor=cursor,
                has_more=len(events) == limit and cursor < end)
