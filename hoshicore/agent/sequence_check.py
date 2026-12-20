"""Header-first sequence validation. Pixel decoding is opt-in and one file at a time."""
from collections import Counter
from datetime import datetime
import math
from pathlib import Path
from statistics import median
from sys import float_info

RAW = frozenset(".arw .srf .sr2 .arq .nef .nrw .dng .cr2 .cr3 .raf .rw2 .orf .pef .iiq .3fr".split())
IMAGE = RAW | frozenset(".jpg .jpeg .tif .tiff .png .bmp .webp".split())
INCOMPLETE = (".downloading", ".part", ".crdownload", ".tmp")


def _metadata(camera, lens, focal, original, subseconds, fallback):
    """Normalize PIL values and the EXIF reader's strings without exporting text."""
    camera = str(camera or "").strip() or None
    lens = str(lens or "").strip() or None
    if lens and lens.startswith("0.0 "):
        lens = None
    mm = stamp = None
    try:
        # EXIF backends return either numeric values or rationals such as 140/10.
        if isinstance(focal, str) and "/" in focal:
            numerator, denominator = focal.split("/")
            focal = float(numerator) / float(denominator)
        value = round(float(focal), 2)
        if math.isfinite(value) and value > 0:
            mm = value
    except (ValueError, TypeError, ZeroDivisionError, OverflowError):
        pass
    for value, fraction in ((original, subseconds), (fallback, None)):
        if not value:
            continue
        try:
            stamp = datetime.strptime(str(value).strip(), "%Y:%m:%d %H:%M:%S")
        except ValueError:
            continue
        digits = str(fraction or "").strip()[:6]
        if digits.isascii() and digits.isdecimal():
            stamp = stamp.replace(microsecond=int(digits.ljust(6, "0")))
        break
    return camera, lens, mm, stamp


def _header(path, deep):
    if path.suffix.lower() in RAW:
        from ..component.exif import CommonExifTags as Tags, read_exif_tags
        from ..component.image_io import open_raw, raw_rendered_size
        with open_raw(str(path)) as raw:
            size = raw_rendered_size(raw.sizes)
            if deep:
                raw.postprocess(half_size=True)
        fields = (Tags.Model, Tags.LensModel, Tags.FocalLength, Tags.DateTimeOriginal,
                  "Exif.Photo.SubSecTimeOriginal", "Exif.Image.DateTime")
        tags = read_exif_tags(str(path), fields)
        return (size, *_metadata(*(tags.get(key) for key in fields)))
    from PIL import Image
    with Image.open(path) as im:
        if deep:
            im.load()
        # Pillow searches PNG chunks after IDAT by decoding the entire raster.
        # Only inspect pre-IDAT metadata when the user requested a header scan.
        if not deep and im.format == "PNG" and "exif" not in im.info:
            return im.size, None, None, None, None
        meta = im.getexif()
        photo = meta.get_ifd(0x8769) if 0x8769 in meta else {}
        return (im.size, *_metadata(meta.get(272), photo.get(42036), photo.get(37386),
                                    photo.get(36867), photo.get(37521), meta.get(306)))


def _first_mismatch(rows, column):
    # Unknown values do not establish a baseline or count as a conflict.
    baseline = None
    for row in rows:
        value = row[column]
        if value is None:
            continue
        if baseline is None:
            baseline = value
        elif value != baseline:
            return row[0]
    return None


def check(paths, options):
    if not isinstance(options, dict) or set(options) - {"deep", "max_gap_seconds", "focal_length_mm", "limit"}:
        raise ValueError("Unknown sequence-check option")
    deep = options.get("deep", False)
    limit = options.get("limit", 10)
    if type(deep) is not bool or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Expected boolean deep and limit in 1..100")
    for key in ("max_gap_seconds", "focal_length_mm"):
        if key in options:
            v = options[key]
            if type(v) not in (int, float) or not 0 < v <= float_info.max:
                raise ValueError("Expected a positive value for " + key)
    rows, counts, examples = [], Counter(), []

    def issue(code, index, **extra):
        counts[code] += 1
        if len(examples) < limit:
            examples.append(dict(code=code, index=index, **extra))

    seen = set()
    for i, raw in enumerate(paths):
        path = Path(raw)
        if path in seen:
            issue("duplicate_path", i)
        seen.add(path)
        if path.name.lower().endswith(INCOMPLETE):
            issue("unfinished", i)
            continue
        try:
            if not path.is_file():
                issue("missing", i)
                continue
            if path.suffix.lower() not in IMAGE:
                issue("unsupported", i)
                continue
            size, camera, lens, focal, stamp = _header(path, deep)
        except Exception as exc:
            issue("unreadable", i, error_type=type(exc).__name__)
            continue
        rows.append((i, size, camera, lens, focal, stamp))
        if focal and "focal_length_mm" in options and round(abs(focal - options["focal_length_mm"]), 8) > 0.1:
            issue("focal_conflict", i)
    intervals = [(b[0], (b[-1]-a[-1]).total_seconds()) for a, b in zip(rows, rows[1:])
                 if b[0] == a[0]+1 and a[-1] and b[-1]]
    positive = [gap for _, gap in intervals if gap > 0]
    cadence = median(positive) if positive else None
    max_gap = options.get("max_gap_seconds", cadence * 2 if cadence else None)
    time_breaks = []
    for i, gap in intervals:
        if gap <= 0 or (max_gap is not None and gap > max_gap):
            time_breaks.append(dict(index=i, previous=i-1, seconds=gap))
            issue("non_increasing_time" if gap <= 0 else "time_gap", i, previous=i-1, seconds=gap)
    for k, name in enumerate(("size", "camera", "lens", "focal"), 1):
        index = _first_mismatch(rows, k)
        if index is not None:
            issue("mixed_" + name, index)
    return dict(counts=dict(frames=len(paths), readable=len(rows), failed=len(paths)-len(rows),
                            missing_time=sum(row[-1] is None for row in rows),
                            unknown_lens=sum(row[3] is None for row in rows)),
                time_breaks=time_breaks, cadence_seconds=cadence, gap_limit_seconds=max_gap,
                sizes=[list(x) for x in sorted({r[1] for r in rows})[:limit]],
                focal_mm=sorted({r[4] for r in rows if r[4]})[:limit],
                issues=dict(counts), examples=examples, deep=deep,
                ready=bool(rows) and len(rows)==len(paths) and not any(
                    key.startswith("mixed_") or key in ("duplicate_path", "focal_conflict",
                                                       "non_increasing_time") for key in counts))
