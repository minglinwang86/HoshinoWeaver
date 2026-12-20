"""Reproject a leveled 360x180 equirectangular panorama around its zenith."""
import math
from pathlib import Path

import cv2
import numpy as np

from .ai_protocol import ServiceError
from hoshicore.engine.allsky import ASPECT, framing
from hoshicore.engine.meteor_placement import add_layer, resolve_placement


def reproject(image, preset, long_edge, roll_deg):
    # All azimuths meet at the zenith. Longitude zero points down at zero roll.
    view = framing(preset)
    horizontal = math.radians(view["panorama_fov"][0])
    stereo = view["panorama_projection"] == "stereographic"
    scale = (4 * math.tan(horizontal / 4) if stereo else horizontal) / long_edge
    height = round(long_edge * ASPECT)
    target = np.empty((height, long_edge, *image.shape[2:]), dtype=image.dtype)
    x = (np.arange(long_edge, dtype=np.float64) + .5 - long_edge / 2) * scale
    h, w = image.shape[:2]
    # Wrap only longitude. Clamp latitude at the poles before sampling.
    for start in range(0, height, 128):
        stop = min(height, start + 128)
        y = (np.arange(start, stop, dtype=np.float64)[:, None] + .5 - height / 2) * scale
        radius = np.hypot(x, y)
        theta = 2 * np.arctan(radius / 2) if stereo else radius
        azimuth = np.arctan2(x, y) + math.radians(roll_deg % 360)
        u = ((azimuth / math.tau + .5) % 1) * w - .5
        v = np.clip(theta * h / math.pi - .5, 0, h - 1)
        cv2.remap(image, u.astype(np.float32), v.astype(np.float32), cv2.INTER_LINEAR,
                  dst=target[start:stop], borderMode=cv2.BORDER_WRAP)
    return target


def _composite(request, policy, pixels):
    layers = request.get("meteor_layers", [])
    if not isinstance(layers, list):
        raise ServiceError("INVALID_VALUE", "meteor_layers 须为数组")
    paths = {}
    for item in layers:
        if (not isinstance(item, dict) or set(item) != {"id", "path"} or
                not all(isinstance(v, str) and v.strip() for v in item.values()) or item["id"] in paths):
            raise ServiceError("INVALID_VALUE", "每个流星层需要唯一 id 和 path")
        paths[item["id"]] = policy.check(item["path"], "meteor_layers")
    size = pixels.shape[:2][::-1]
    try:
        placement = resolve_placement(request.get("placement", {"reference_size": list(size)}), size, paths)
    except ValueError as exc:
        raise ServiceError("INVALID_VALUE", str(exc), field="placement") from exc
    coverage = None
    if "sky_mask" in request:
        path = request["sky_mask"]
        if not isinstance(path, str) or not path.strip():
            raise ServiceError("INVALID_VALUE", "需要天空蒙版路径")
        coverage = cv2.imdecode(np.fromfile(policy.check(path, "sky_mask"), np.uint8), cv2.IMREAD_UNCHANGED)
        if coverage is None or coverage.shape != pixels.shape[:2] or coverage.dtype not in (np.uint8, np.uint16):
            raise ServiceError("INVALID_VALUE", "天空蒙版须为输出同尺寸的单通道整数图")
    reports = []
    for key, path in paths.items():
        layer = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_UNCHANGED)
        if layer is None or layer.shape != pixels.shape or layer.dtype != pixels.dtype:
            raise ServiceError("INVALID_VALUE", "独立流星层的尺寸、通道和位深须与输出相同")
        reports.append(add_layer(pixels, layer, (0, 0), key, placement, coverage=coverage))
    return reports


def render(request, policy):
    from .service import _check_single_output, _write_image_bytes

    if not isinstance(request, dict) or request.keys() - {
            "source", "output", "preset", "long_edge", "roll_deg", "input_space",
            "meteor_layers", "sky_mask", "placement"}:
        raise ServiceError("USAGE", "未知全景请求字段")
    for key in ("source", "output"):
        if not isinstance(request.get(key), str) or not request[key].strip():
            raise ServiceError("USAGE", "需要非空路径", field=key)
    space = request.get("input_space", "equirectangular")
    if space not in ("equirectangular", "canvas") or (
            space == "canvas" and request.keys() & {"preset", "long_edge", "roll_deg"}):
        raise ServiceError("INVALID_VALUE", "canvas 使用原尺寸，不能指定重投影参数", field="input_space")
    preset = request.get("preset", "allsky")
    try:
        view = framing(preset)
    except ValueError as exc:
        raise ServiceError("INVALID_VALUE", str(exc), field="preset") from exc
    edge = request.get("long_edge", 4000)
    roll = request.get("roll_deg", 0)
    if type(edge) is not int or not 64 <= edge <= 8192:
        raise ServiceError("INVALID_VALUE", "长边须为 64–8192 整数", field="long_edge")
    if type(roll) not in (int, float) or not -360 <= roll <= 360:
        raise ServiceError("INVALID_VALUE", "旋转须在 ±360 度内", field="roll_deg")
    source = policy.check(request["source"], "source")
    output = _check_single_output(request["output"], (".png", ".tif", ".tiff"), source,
                                  policy, False, "output")
    if not Path(source).is_file():
        raise ServiceError("INPUT_NOT_FOUND", "找不到全景图", field="source")
    try:
        image = cv2.imdecode(np.fromfile(source, np.uint8), cv2.IMREAD_UNCHANGED)
        if (image is None or image.dtype not in (np.uint8, np.uint16)
                or (space == "equirectangular" and (image.shape[1] != 2 * image.shape[0] or image.shape[1] >= 32767))
                or (space == "canvas" and max(image.shape[:2]) > 30000)
                or (image.ndim == 3 and image.shape[2] != 3)):
            raise ServiceError("INVALID_VALUE", "需要 8/16 位灰度或 RGB 图，球图比例 2:1 且宽 < 32767，canvas 长边 ≤ 30000",
                               field="source")
        if space == "canvas":
            view, pixels = {}, image
        else:
            pixels = reproject(image, preset, edge, roll)
        placements = _composite(request, policy, pixels)
        ok, encoded = cv2.imencode(Path(output).suffix.lower(), pixels)
        if not ok:
            raise ServiceError("INTERNAL", "全景编码失败")
    except (OSError, cv2.error) as exc:
        raise ServiceError("INPUT_UNREADABLE", "全景读入或投影失败") from exc
    _write_image_bytes(output, encoded.tobytes(), False)
    return dict(view, output=output, input_space=space, placements=placements, width=pixels.shape[1], height=pixels.shape[0],
                dtype=str(pixels.dtype), roll_deg=roll)
