"""Resumable read-only analysis and delivery. A checkpoint never supplies executable inputs."""
import hashlib
import json
import os
from pathlib import Path
import tempfile

from .sequence_check import IMAGE
from .sequence_service import OPTIONS, _name, compute, prepare

VERSION = "sequence-work-v1"


def _digest(obj):
    return hashlib.sha256(json.dumps(obj, allow_nan=False, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode()).hexdigest()


def _file(p):
    hash_ = hashlib.sha256()
    with p.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024**2), b""):
            hash_.update(chunk)
    return hash_.hexdigest()


def _fingerprint(paths):
    rows = []
    for path in paths:
        p = Path(path)
        # Include order and file identity, not only basenames or timestamps.
        rows.append((str(p), _file(p) if p.is_file() else None))
    return _digest(rows)


def _cached(path, key):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 16*1024**2:
        raise ValueError("Invalid checkpoint")
    try:
        record = json.loads(path.read_bytes())
        if (record["key"] == key and record["sha256"] == _digest(record["data"]) and
                isinstance(record["data"], dict)):
            return record["data"]
    except (ValueError, KeyError, TypeError):
        pass
    raise ValueError("Damaged checkpoint. Use a fresh output directory.")


def _publish(path, key, data):
    # Publish only complete JSON. A concurrent writer never replaces an existing report.
    record = dict(key=key, sha256=_digest(data), data=data)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as f:
        temp = Path(f.name)
        try:
            json.dump(record, f, ensure_ascii=False, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.link(temp, path)
    except FileExistsError:
        _cached(path, key)
    finally:
        temp.unlink(missing_ok=True)


def run(paths, request, resolve, output_path):
    if set(request)-{"images", "stages", "source", "output", "resume", "summary", "plan"}:
        raise ValueError("Unknown sequence-run field")
    planned = request.get("plan", False)
    resume = request.get("resume", False)
    if type(resume) is not bool or type(planned) is not bool:
        raise ValueError("Expected boolean plan and resume")
    stages = request.get("stages")
    if not isinstance(stages, dict) or not stages or set(stages)-set(OPTIONS):
        raise ValueError("stages must map known sequence commands to options")
    if ("source" in request) != ("export-batch" in stages and "render" not in stages):
        raise ValueError("Use source only for export-batch without a render stage")
    target = Path(output_path(_name(request.get("output"))))
    if target.is_symlink() or not target.parent.is_dir():
        raise ValueError("Invalid output parent or symlink")
    if target.exists() and (not target.is_dir() or not (resume or planned)):
        raise FileExistsError(target)
    prepared = {name:prepare(name, stages[name], resolve) for name in OPTIONS if name in stages}
    if "export-batch" in prepared:
        from .sequence_output import export, _settings
        if "resume" in prepared["export-batch"]:
            raise ValueError("Use the top-level resume flag")
        _settings(prepared["export-batch"])
    if "source" in request:
        source = Path(resolve(_name(request["source"])))
        if not source.is_file() or source.suffix.lower() not in (".png", ".tif", ".tiff"):
            raise ValueError("Expected PNG or TIFF source")
    if "render" in prepared and any(Path(p).suffix.lower() not in IMAGE for p in paths):
        raise ValueError("Check unsupported or unfinished images with sequence-check")
    if not planned and not target.exists():
        target.mkdir(mode=0o700)
    inputs = _fingerprint(paths) if set(prepared) - {"render", "export-batch"} else None
    results, keys, reused = {}, {}, []
    for name, options in prepared.items():
        if name == "render":
            from .sequence_render import render
            data = render(paths, options, target, resolve, resume, planned)
            keys[name] = data["key"]
            results[name] = data
            if data["reused"]:
                reused.append(name)
            if data["state"] == "ready":
                source = Path(data["rendered_file"])
            elif "export-batch" in prepared:
                keys["export-batch"] = _digest([VERSION, "export-batch", data["key"], prepared["export-batch"]])
                results["export-batch"] = dict(state="pending")
                break
            continue
        delivery = name == "export-batch"
        fingerprint = (keys.get("render") or _fingerprint([source])) if delivery else inputs
        if name == "radiant-check" and "main_image" in options:
            extra = [options[k] for k in ("main_image", "sky_mask") if k in options]
            if "sky_mask" not in options:
                from .sky_region import model_path
                extra.append(model_path())
            fingerprint = _digest([fingerprint, _fingerprint(extra)])
        # Refresh analysis evidence without invalidating existing export and render keys.
        key = _digest([VERSION if delivery else "sequence-analysis-v2", name, fingerprint, options])
        keys[name] = key
        path = target / (name+"-"+key+("" if delivery else ".json"))
        if path.is_symlink():
            raise ValueError("Symlink in checkpoint directory")
        if delivery:
            if planned and not path.exists():
                results[name] = dict(state="pending")
                continue
            data = export([str(source)], dict(options, resume=resume or planned), str(path))
            if data["reused"]:
                reused.append(name)
            data["folder"] = path.name
        elif path.exists():
            data = _cached(path, key)
            reused.append(name)
        elif planned:
            data = dict(state="pending")
        else:
            data = compute(name, paths, options)
            _publish(path, key, data)
        results[name] = data
    from .sequence_report import identify, outcome
    return dict(source_ids=[identify(path)["source_id"] for path in paths],
                status=outcome(results, planned), run_id=_digest(keys), planned=planned, reused=reused, stages=results,
                pending=[k for k, v in results.items() if v.get("state") in ("pending", "needs_review", "extraction_failed")],
                counts=dict(stages=len(results), reused=len(reused)))
