"""Image and video format presets for OutputPanel.

Encodes physical constraints of each image format:
- Allowed dtypes (e.g. JPG only supports uint8)
- Format-specific extra parameters (jpg_quality, png_compressing)
- Default file extension

The intersection of these physical constraints with workflow constraints
declared in ui.yaml's ``outputs`` block determines the final selectable options.
"""
from __future__ import annotations

import fnmatch
import glob
import os
import string
from typing import Any


IMAGE_FORMAT_PRESETS: dict[str, dict[str, Any]] = {
    "JPG": {
        "ext": [".jpg", ".jpeg"],
        "default_ext": ".jpg",
        "allowed_dtypes": ["uint8"],
        "params": {
            "jpg_quality": {
                "label": "图像质量",
                "widget": "slider",
                "min": 1,
                "max": 100,
                "default": 85,
            },
        },
    },
    "PNG": {
        "ext": [".png"],
        "default_ext": ".png",
        "allowed_dtypes": ["uint8", "uint16"],
        "params": {
            "png_compressing": {
                "label": "压缩级别",
                "widget": "slider",
                "min": 1,
                "max": 9,
                "default": 7,
            },
        },
    },
    "TIFF": {
        "ext": [".tif", ".tiff"],
        "default_ext": ".tif",
        "allowed_dtypes": ["uint8", "uint16", "uint32","float32"],
        "params": {},
    },
}


_H264_PARAMS = frozenset({
    "video_codec",
    "video_fps", "video_width", "video_height", "video_chroma",
    "video_rate_control", "video_crf", "video_bitrate_kbps", "video_preset",
    "video_color_range", "video_input_color",
})
VIDEO_CODEC_PRESETS: dict[str, dict[str, Any]] = {
    "h264": {
        "label": "H.264",
        "description": "   H.264 · 8 位 · Rec.709 SDR",
        "params": _H264_PARAMS,
    },
    "raw_rgb": {
        "label": "无压缩 RGB",
        "description": "   无压缩 RGB8 · Full · Rec.709",
        "params": frozenset({"video_codec", "video_fps", "video_width",
                             "video_height", "video_input_color"}),
    },
}
VIDEO_FORMAT_PRESETS: dict[str, dict[str, Any]] = {
    "MP4": {
        "ext": [".mp4"],
        "default_ext": ".mp4",
        "description": "MP4",
        "codecs": ["h264"],
        "default_codec": "h264",
        "params": _H264_PARAMS,
    },
    "AVI": {
        "ext": [".avi"],
        "default_ext": ".avi",
        "description": "AVI",
        "codecs": ["h264", "raw_rgb"],
        "default_codec": "h264",
        "params": _H264_PARAMS,
    },
}


def all_format_keys() -> list[str]:
    return list(IMAGE_FORMAT_PRESETS.keys())


def with_format_extension(path: str, fmt: str, presets: dict | None = None) -> str:
    """Make path end with an extension of fmt.

    Only a known media extension is replaced, so dots inside the name
    ("trip.2026") are preserved, unlike ``Path.with_suffix``.
    """
    presets = IMAGE_FORMAT_PRESETS if presets is None else presets
    current = detect_format_by_path(path, presets)
    if current == fmt:
        return path
    if current is not None:
        path = path[:path.rindex(".")]
    return path + presets[fmt]["default_ext"]


def detect_format_by_path(path: str, presets: dict | None = None) -> str | None:
    """Return preset key matching the file extension, or None."""
    if not path:
        return None
    lower = path.lower()
    for fmt, preset in (IMAGE_FORMAT_PRESETS if presets is None else presets).items():
        for ext in preset["ext"]:
            if lower.endswith(ext):
                return fmt
    return None


def existing_sequence_outputs(directory: str, template: str) -> list[str]:
    """Files in the output directory that the name template could produce."""
    if not os.path.isdir(directory):
        return []
    try:
        fields = list(string.Formatter().parse(template))
    except ValueError:
        return []
    if all(field is None for _, field, _, _ in fields):
        # Mirrors _format_output_path: an index is inserted automatically.
        base, ext = os.path.splitext(template)
        pattern = f"{glob.escape(base)}_*{glob.escape(ext)}"
    else:
        pattern = "".join(glob.escape(literal) + ("" if field is None else "*")
                          for literal, field, _, _ in fields)
    return [os.path.join(directory, name) for name in sorted(os.listdir(directory))
            if fnmatch.fnmatch(name, pattern)]
