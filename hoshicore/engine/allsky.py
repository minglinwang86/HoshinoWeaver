"""Portable all-sky framing. Angles are full-axis fields of view in degrees."""
import math

PRESETS = {"allsky": ("equidistant", 240.), "allsky_stereo": ("stereographic", 212.)}
ASPECT = 3846 / 4000


def framing(preset):
    if not isinstance(preset, str) or preset not in PRESETS:
        raise ValueError("未知全天域构图预设")
    projection, horizontal = PRESETS[preset]
    vertical = horizontal * ASPECT
    if projection == "stereographic":
        vertical = math.degrees(4 * math.atan(ASPECT * math.tan(math.radians(horizontal) / 4)))
    return {"panorama_projection": projection, "panorama_fov": [horizontal, vertical]}
