"""Content-addressed, non-overwriting all-sky render stage for sequence-run."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile

from ..engine.allsky import framing
from ..engine.meteor_placement import resolve_placement
from . import allsky_render
from .sequence_evidence import check_png, visibility


class _StagePolicy:
    """Narrow the renderer to pre-authorized inputs and one staged output."""

    def __init__(self, source_paths, output):
        self.inputs = set(source_paths)
        self.output = output

    def check(self, path, field=None):
        target = Path(path)
        if field == "output":
            if target != self.output:
                raise ValueError("Invalid all-sky output")
        elif target not in self.inputs or target.is_symlink() or not target.is_file():
            raise ValueError("Unexpected all-sky input")
        return str(target)


def _path(value, resolve):
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError("Expected an image path")
    path = Path(resolve(value))
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise ValueError("Use an authorized regular file")
    return path.resolve(strict=True)


def _inputs(paths, options, resolve):
    valid = {"input_space", "long_edge", "preset", "roll_deg", "meteor_layers", "sky_mask", "placement"}
    if len(paths) != 1 or not isinstance(options, dict) or set(options) - valid:
        raise ValueError("Expected a single all-sky source and known render options")
    space = options.get("input_space", "equirectangular")
    if space == "canvas":
        if set(options) & {"long_edge", "preset", "roll_deg"}:
            raise ValueError("Cannot reproject canvas input")
    elif space == "equirectangular":
        framing(options.get("preset", "allsky"))
        edge, roll = options.get("long_edge", 4000), options.get("roll_deg", 0)
        if type(edge) is not int or not 64 <= edge <= 8192:
            raise ValueError("Expected long_edge 64..8192")
        if type(roll) not in (int, float) or not -360 <= roll <= 360:
            raise ValueError("Expected roll_deg between -360 and 360")
    else:
        raise ValueError("Invalid input_space")

    # paths are already checked at the service boundary. Recheck all additional inputs.
    files = [_path(str(paths[0]), resolve)]
    request = dict(options, source=str(files[0]))
    if "sky_mask" in options:
        mask = _path(options["sky_mask"], resolve)
        request["sky_mask"] = str(mask)
        files.append(mask)
    layers = options.get("meteor_layers", [])
    if not isinstance(layers, list):
        raise ValueError("Expected a list of meteor layers")
    keys = set()
    request["meteor_layers"] = []
    for layer in layers:
        if (not isinstance(layer, dict) or set(layer) != {"id", "path"}
                or not isinstance(layer["id"], str) or not layer["id"].strip()
                or layer["id"] in keys):
            raise ValueError("Expected unique meteor layer ids and paths")
        keys.add(layer["id"])
        path = _path(layer["path"], resolve)
        request["meteor_layers"].append({"id": layer["id"], "path": str(path)})
        files.append(path)
    if "placement" in options:
        spec = options["placement"]
        if not isinstance(spec, dict):
            raise ValueError("Invalid placement object")
        # Validate IDs and offsets without decoding the canvas during a dry run.
        resolve_placement(spec, spec.get("reference_size"), keys)
    return request, files


def _report(result):
    rows = result["placements"]
    visible = sum(r["visible"] > 0 for r in rows)
    counts = dict(placement_count=len(rows), rendered=visible, outside=len(rows) - visible,
                  clipped_pixels=sum(r["clipped"] for r in rows),
                  uncovered_pixels=sum(r["uncovered"] for r in rows), errors=0)
    return dict(counts=counts, placements=rows, width=result["width"], height=result["height"],
                dtype=result["dtype"], input_space=result["input_space"])


def _check_render(image, data, request):
    bits = {"uint8": 8, "uint16": 16}[data["dtype"]]
    data["output_check"] = check_png(image, data["width"], data["height"], bits, data["sha256"])
    ids = [row["id"] for row in request["meteor_layers"]]
    data.update(visibility(data["placements"], ids, data["counts"]))
    data["counts"]["source_count"] = len(ids)


def render(paths, options, folder, resolve, resume, plan):
    """Plan or publish a full render folder. Never load a file path from a checkpoint."""
    from .sequence_run import _cached, _digest, _file

    root = Path(folder)
    if (type(plan) is not bool or type(resume) is not bool or root.is_symlink()
            or (os.path.lexists(root) and not root.is_dir())):
        raise ValueError("Invalid all-sky stage directory or flags")
    request, files = _inputs(paths, options, resolve)
    hashes = [_file(path) for path in files]
    key = _digest(["allsky-render-v1", request, hashes])
    target = root / ("render-" + key)
    image = target / "render.png"
    report = target / "report.json"
    if target.is_symlink() or image.is_symlink() or report.is_symlink():
        raise ValueError("Symlink in all-sky checkpoint")
    if target.exists():
        if not (resume or plan):
            raise FileExistsError("Render folder exists")
        if not image.is_file():
            raise ValueError("Missing cached render")
        data = _cached(report, key)
        if data.get("sha256") != _file(image):
            raise ValueError("Damaged cached render")
        _check_render(image, data, request)
        reused = True
    elif plan:
        return dict(state="pending", reused=False, key=key, rendered_file=None)
    else:
        with tempfile.TemporaryDirectory(prefix=".render-", dir=root) as tmp:
            stage = Path(tmp) / "bundle"
            stage.mkdir()
            staged_image = stage / "render.png"
            result = allsky_render.render(dict(request, output=str(staged_image)),
                                          _StagePolicy(files, staged_image))
            if any(path.is_symlink() or _file(path) != digest for path, digest in zip(files, hashes)):
                raise ValueError("Render input changed while running")
            data = _report(result)
            data["sha256"] = _file(staged_image)
            _check_render(staged_image, data, request)
            record = {"key": key, "data": data, "sha256": _digest(data)}
            (stage / "report.json").write_text(json.dumps(record, allow_nan=False), encoding="utf-8")
            if os.path.lexists(target):
                raise FileExistsError("Render folder exists")
            stage.rename(target)
        reused = False
    return dict(data, key=key, rendered_file=str(image.absolute()), state="ready", reused=reused)
