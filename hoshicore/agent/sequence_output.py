"""Local background selection and verified multi-format delivery.

The caller supplies authorized paths; never derive paths from embedded metadata.
Scores compare thumbnails from one fixed camera. They are review hints, not masks.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import tempfile

import cv2
import numpy as np
from PIL import Image

from .sequence_evidence import check_png


def _options(values, allowed):
    if not isinstance(values, dict) or set(values) - set(allowed):
        raise ValueError("Invalid or unknown sequence options")


def _integer(value, low, high, name):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{name} must be an integer in [{low}, {high}]")
    return value


def _number(value, low, high, name):
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError(f"{name} must be a number in [{low}, {high}]")
    return value


def _projected(boxes, count):
    """Estimate loss using normalized XYWH in each candidate output canvas."""
    if not isinstance(boxes, dict):
        raise ValueError("projected_boxes must be an index-to-boxes object")
    result = {}
    for key, group in boxes.items():
        if (not isinstance(key, str) or not key.isascii() or not key.isdecimal()
                or len(key) > 10 or int(key) >= count or key != str(int(key))
                or not isinstance(group, list)):
            raise ValueError("Invalid projected_boxes frame")
        kept = 0
        for box in group:
            if not isinstance(box, list) or len(box) != 4:
                raise ValueError("Expected normalized [x,y,width,height]")
            x, y, w, h = (_number(v, -1e6, 1e6, "box component") for v in box)
            if w <= 0 or h <= 0:
                raise ValueError("Expected positive box dimensions")
            if x >= 0 and y >= 0 and x + w <= 1 and y + h <= 1:
                kept += 1
        result[int(key)] = (kept, 1 - kept / len(group) if group else 0.)
    return result


def _thumbnail(path, edge):
    """Use reduced JPEG decoding. Keep at most three thumbnails live."""
    from .sequence_check import IMAGE, RAW
    suffix = Path(path).suffix.lower()
    if suffix in RAW:
        from rawpy import LibRawError
        from ..component.image_io import open_raw
        try:
            with open_raw(str(path)) as raw:
                rgb = raw.postprocess(half_size=True, output_bps=8, use_camera_wb=True)
        except LibRawError as exc:
            raise ValueError("Invalid RAW image") from exc
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    elif suffix in IMAGE:
        encoded = np.fromfile(path, dtype=np.uint8)
        mode = cv2.IMREAD_GRAYSCALE
        if suffix in (".jpg", ".jpeg"):
            from io import BytesIO
            with Image.open(BytesIO(encoded)) as header:
                factor = max(header.size) / edge
            for scale in (8, 4, 2):
                if factor >= scale:
                    mode = getattr(cv2, f"IMREAD_REDUCED_GRAYSCALE_{scale}")
                    break
        gray = cv2.imdecode(encoded, mode | cv2.IMREAD_IGNORE_ORIENTATION)
        if gray is None:
            raise ValueError("Invalid image")
    else:
        raise ValueError("Unsupported background image")
    h, w = gray.shape
    scale = min(1., edge / max(h, w))
    shape = (max(1, round(w * scale)), max(1, round(h * scale)))
    return cv2.resize(gray, shape, interpolation=cv2.INTER_AREA).astype(np.float32) / 255


def _thumb_or_none(path, edge):
    try:
        return _thumbnail(path, edge)
    except (OSError, ValueError, RuntimeError, Image.DecompressionBombError, cv2.error):
        return None


def _metrics(frame, before, after, ground_start):
    """Measure concentrated luminance changes below the assumed horizon."""
    y = min(frame.shape[0] - 1, int(ground_start * frame.shape[0]))
    smooth = cv2.GaussianBlur(frame, (3, 3), .8)
    motion = []
    for neighbor in (before, after):
        if neighbor is None or neighbor.shape != frame.shape:
            continue
        diff = frame[y:] - neighbor[y:]
        # Remove whole-frame brightness changes before scoring local motion.
        residual = np.maximum(0, np.abs(diff - np.median(diff)) - .025)
        patch = cv2.blur(residual, (9, 9))
        motion.append(float(patch.max()))
    return dict(sharpness=float(cv2.Laplacian(smooth, cv2.CV_32F).var()),
                exposure=float(np.median(frame)),
                dark_fraction=float((frame < .01).mean()),
                highlight_fraction=float((frame >= .98).mean()),
                peak_light=float(cv2.blur(frame, (9, 9)).max()),
                ground_motion=max(motion, default=None))


def _score(row, ref_sharp, ref_light):
    m = row["metrics"]
    sharp = min(1., m["sharpness"] / max(1e-10, ref_sharp))
    exposure = min(1., abs(math.log2((m["exposure"] + .01) / (ref_light + .01))))
    light = min(1., m["highlight_fraction"] * 100 + max(0., m["peak_light"] - .7) * 3)
    costs = {"soft": 16 * (1 - sharp), "exposure_shift": 16 * exposure,
             "bright_light": 30 * light, "dark_clipping": 25 * m["dark_fraction"],
             "ground_change": 28 * min(1., (m["ground_motion"] or 0.) * 6),
             "contains_candidate": 12 * bool(row["contains_candidate"]),
             "possible_crop": 45 * (row["crop_risk"] or 0.)}
    row["score"] = round(max(0., 100 - sum(costs.values())), 4)
    row["reasons"] = [name for name, loss in costs.items() if loss >= 3]
    for key, value in m.items():
        if value is not None:
            m[key] = round(value, 8)


def rank(paths: list[str], options: dict) -> dict:
    """Rank one camera group. Missing evidence is null, never a zero-risk claim."""
    _options(options, ("top_k", "thumbnail_edge", "ground_start", "candidate_frames", "projected_boxes"))
    if not paths:
        raise ValueError("Expected background images")
    top_k = _integer(options.get("top_k", 3), 1, 20, "top_k")
    edge = _integer(options.get("thumbnail_edge", 512), 128, 1024, "thumbnail_edge")
    start = _number(options.get("ground_start", .65), .1, .95, "ground_start")
    candidate_frames = options.get("candidate_frames", [])
    if not isinstance(candidate_frames, list):
        raise ValueError("candidate_frames must be a list of zero-based indices")
    present = {_integer(i, 0, len(paths) - 1, "candidate frame") for i in candidate_frames}
    projected = _projected(options.get("projected_boxes", {}), len(paths))
    rows, failed = [], []
    before, frame = None, _thumb_or_none(paths[0], edge)
    for i in range(len(paths)):
        after = _thumb_or_none(paths[i + 1], edge) if i + 1 < len(paths) else None
        if frame is None:
            failed.append(i)
        else:
            kept, risk = projected.get(i, (None, None))
            rows.append(dict(index=i, metrics=_metrics(frame, before, after, start),
                             contains_candidate=i in present if "candidate_frames" in options else None,
                             estimated_kept=kept, crop_risk=risk))
        before, frame = frame, after
    if not rows:
        raise ValueError("No readable background images")
    sharp = np.percentile([row["metrics"]["sharpness"] for row in rows], 90)
    light = np.median([row["metrics"]["exposure"] for row in rows])
    for row in rows:
        _score(row, sharp, light)
    rows.sort(key=lambda r: (-r["score"], abs(r["index"] - (len(paths) - 1) / 2), r["index"]))
    warnings = []
    if failed:
        warnings.append("unreadable_images")
    if any(row["crop_risk"] is None for row in rows):
        warnings.append("projection_unknown")
    if any(row["metrics"]["ground_motion"] is None for row in rows):
        warnings.append("ground_motion_unknown")
    if "candidate_frames" not in options:
        warnings.append("candidates_unknown")
    return dict(counts=dict(frames=len(paths), ranked=len(rows), errors=len(failed)),
                failed_indices=failed[:20], items=rows[:top_k], warnings=warnings)


_SUFFIXES = {"jpg": ".jpg", "png": ".png", "tiff": ".tiff"}


def _settings(options):
    _options(options, ("formats", "jpg_quality", "png_compressing", "input_transfer", "linear_scale", "resume"))
    formats = options.get("formats", ["jpg", "png"])
    if (not isinstance(formats, list) or not formats or
            not all(isinstance(f, str) and f in _SUFFIXES for f in formats)
            or len(set(formats)) != len(formats)):
        raise ValueError("formats must list unique jpg, png or tiff entries")
    if type(options.get("resume", False)) is not bool:
        raise ValueError("resume must be boolean")
    transfer = options.get("input_transfer", "srgb")
    if transfer not in ("srgb", "linear"):
        raise ValueError("Expected srgb or linear input transfer")
    scale = options.get("linear_scale", 65535)
    if ("linear_scale" in options and transfer != "linear") or (
            type(scale) not in (int, float) or scale not in (1, 65535)):
        raise ValueError("linear_scale must be 1 or 65535 for linear input")
    return dict(formats=sorted(formats), input_transfer=transfer, linear_scale=int(scale),
                jpg_quality=_integer(options.get("jpg_quality", 95), 1, 100, "jpg_quality"),
                png_compressing=_integer(options.get("png_compressing", 6), 0, 9, "png_compressing"))


def _develop(source, settings):
    """Produce display-referred uint16. Do not double-apply an sRGB curve."""
    if source.ndim != 2 and (source.ndim != 3 or source.shape[2] != 3):
        raise ValueError("Expected grayscale or three-channel image without alpha")
    if source.dtype not in (np.uint8, np.uint16, np.float32):
        raise ValueError("Expected unsigned 8/16-bit or float32 input")
    if settings["input_transfer"] == "srgb":
        if source.dtype == np.uint8:
            # Preserve the display values exactly, without claiming extra precision.
            return source.astype(np.uint16) * 257, 0, 0
        if source.dtype != np.uint16:
            raise ValueError("Float TIFF requires linear input transfer")
        return source, 0, 0
    if source.dtype == np.uint8:
        raise ValueError("Linear input must be uint16 or float32")
    scale = settings["linear_scale"]
    if scale == 1 and source.dtype != np.float32:
        raise ValueError("Unit linear scale requires float32 input")
    display = np.empty_like(source, dtype=np.uint16)
    low = high = 0
    for i in range(0, source.shape[0], 128):
        chunk = source[i:i+128].astype(np.float32) / scale
        if not np.isfinite(chunk).all():
            raise ValueError("Nonfinite linear input")
        low += int((chunk < 0).sum())
        high += int((chunk > 1).sum())
        np.clip(chunk, 0, 1, out=chunk)
        srgb = np.where(chunk <= .0031308, chunk * 12.92, 1.055 * chunk ** (1 / 2.4) - .055)
        display[i:i+128] = np.rint(srgb * 65535).astype(np.uint16)
    return display, low, high


def _encode(pixels, fmt, settings):
    args = []
    if fmt == "jpg":
        # Exact rounding from 16-bit display values without overflow.
        pixels = np.rint(pixels.astype(np.float32) / 257).astype(np.uint8)
        args = [cv2.IMWRITE_JPEG_QUALITY, settings["jpg_quality"]]
    elif fmt == "png":
        args = [cv2.IMWRITE_PNG_COMPRESSION, settings["png_compressing"]]
    elif fmt == "tiff":
        args = [cv2.IMWRITE_TIFF_COMPRESSION, 1]
    ok, encoded = cv2.imencode(_SUFFIXES[fmt], pixels, args)
    if not ok:
        raise ValueError("Image encoding failed")
    decoded = cv2.imdecode(encoded, cv2.IMREAD_UNCHANGED)
    if decoded is None or pixels.shape != decoded.shape or pixels.dtype != decoded.dtype:
        raise ValueError("Encoded image dimensions or bit depth changed")
    if fmt != "jpg" and not np.array_equal(decoded, pixels):
        raise ValueError("Lossless image verification failed")
    return encoded


def _regular(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("Expected a regular file")


def _resume(directory, expected):
    """Trust no paths in a manifest, and verify every listed file."""
    manifest = directory / "manifest.json"
    _regular(manifest)
    if manifest.stat().st_size > 65536:
        raise ValueError("Oversized export manifest")
    data = json.loads(manifest.read_text(encoding="utf-8"))
    formats = expected["settings"]["formats"]
    if (not isinstance(data, dict) or any(data.get(k) != v for k, v in expected.items())
            or not isinstance(data.get("files"), list) or len(data["files"]) != len(formats)):
        raise ValueError("Invalid manifest or incompatible export request")
    files = []
    for fmt, record in zip(formats, data["files"]):
        name = "final" + _SUFFIXES[fmt]
        path = directory / name
        _regular(path)
        if (not isinstance(record, dict) or record.get("name") != name
                or path.stat().st_size != record.get("bytes")):
            raise ValueError("Invalid export entry")
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        if digest.hexdigest() != record.get("sha256"):
            raise ValueError("Export checksum mismatch")
        if record.get("bits") != (8 if fmt == "jpg" else 16):
            raise ValueError("Invalid export bit depth")
        for field in ("width", "height"):
            _integer(record.get(field), 1, 2**31 - 1, field)
        if fmt == "png":
            check_png(path, record["width"], record["height"], record["bits"], record["sha256"])
        else:
            with Image.open(path) as header:
                if (header.size != (record["width"], record["height"])
                        or header.format != {"jpg": "JPEG", "tiff": "TIFF"}[fmt]):
                    raise ValueError("Export header mismatch")
                depths = (header.bits,) if fmt == "jpg" else header.tag_v2.get(258, ())
                if not depths or any(bit != record["bits"] for bit in depths):
                    raise ValueError("Export bit depth mismatch")
        files.append({k: record[k] for k in ("name", "width", "height", "bits", "bytes", "sha256")})
    source_bits = data.get("source_bits")
    if source_bits not in (8, 16, 32):
        raise ValueError("Invalid source bit depth")
    return dict(expected, files=files, source_bits=source_bits,
                negative_samples_clipped=_integer(data.get("negative_samples_clipped"), 0, 2**63 - 1, "low"),
                high_samples_clipped=_integer(data.get("high_samples_clipped"), 0, 2**63 - 1, "high"))


def _publish(source, target, info):
    try:
        pixels = cv2.imdecode(source, cv2.IMREAD_UNCHANGED)
    except cv2.error as exc:
        raise ValueError("Image decoding failed") from exc
    if pixels is None:
        raise ValueError("Image decoding failed")
    display, low, high = _develop(pixels, info["settings"])
    source_bits = pixels.dtype.itemsize * 8
    del pixels
    h, w = display.shape[:2]
    files = []
    with tempfile.TemporaryDirectory(prefix=".sequence-", dir=target.parent) as tmp:
        stage = Path(tmp) / "bundle"
        stage.mkdir()
        for fmt in info["settings"]["formats"]:
            name = "final" + _SUFFIXES[fmt]
            try:
                encoded = _encode(display, fmt, info["settings"])
            except cv2.error as exc:
                raise ValueError("Image encoding failed") from exc
            with (stage / name).open("xb") as stream:
                stream.write(encoded)
            files.append(dict(name=name, width=w, height=h, bits=8 if fmt == "jpg" else 16,
                              sha256=hashlib.sha256(encoded).hexdigest(), bytes=encoded.nbytes))
            del encoded
        data = dict(info, files=files, source_bits=source_bits, negative_samples_clipped=low,
                    high_samples_clipped=high)
        (stage / "manifest.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
        # A first export and a resume must pass the same checks before delivery.
        data = _resume(stage, info)
        # Sibling staging keeps the final directory publication on one filesystem.
        if os.path.lexists(target):
            raise FileExistsError("Export destination exists")
        stage.rename(target)
    return data


def export(paths: list[str], options: dict, output: str) -> dict:
    """Atomically publish a new output directory or verify a matching completed run."""
    settings = _settings(options)
    if len(paths) != 1 or not output:
        raise ValueError("Expected one rendered image and an output directory")
    path, target = Path(paths[0]), Path(output)
    if not target.parent.is_dir() or target.is_symlink():
        raise ValueError("Expected a safe output directory under an existing parent")
    _regular(path)
    if path.suffix.lower() not in (".png", ".tif", ".tiff"):
        raise ValueError("Expected PNG or TIFF input")
    reused = os.path.lexists(target)
    if reused and (not options.get("resume") or not target.is_dir()):
        raise FileExistsError("Export destination exists")
    source = np.fromfile(path, dtype=np.uint8)
    magic = source[:4].tobytes()
    if magic not in (b"\x89PNG", b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"):
        raise ValueError("Expected PNG or TIFF data")
    info = dict(format="sequence.export.v1", source_sha256=hashlib.sha256(source).hexdigest(),
                settings=settings)
    data = _resume(target, info) if reused else _publish(source, target, info)
    check = dict(status="verified", files=len(data["files"]),
                 checks=["format", "dimensions", "bits", "bytes", "sha256"])
    return dict(data, reused=reused, output_check=check, counts=dict(files=len(data["files"]), errors=0))
