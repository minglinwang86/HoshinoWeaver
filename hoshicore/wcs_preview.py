"""Offline WCS dry-run metadata, without reading image or cache data."""
import os
from pathlib import Path


def offline_preview(frame_count: int | None, budget: int | None) -> dict:
    """A missing budget denotes direct alignment, which has no bundle limit."""
    directory = Path(os.environ.get("HNW_WCS_CACHE_DIR", ""))
    try:
        configured = directory.is_absolute() and directory.is_dir()
    except OSError:
        configured = False
    info = {"cache_configured": configured}
    if budget is None:
        return info
    if budget == -1:
        info["warning"] = "将尝试所有符合条件的缺解帧，长序列首次离线求解可能非常耗时。"
    if frame_count is not None:
        info["solve_frame_limit"] = frame_count if budget == -1 else min(frame_count, budget or 32)
    return info
