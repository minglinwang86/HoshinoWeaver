"""Sequence APIs shared by CLI and MCP. Authority is provided by the caller, never by JSON."""
from pathlib import Path
import json
import re

from .ai_protocol import ServiceError
from .sequence_check import IMAGE, INCOMPLETE

COMMANDS = {
    "sequence-report": "Map executed runs to original frames, time gaps, overlap and delivery checks.",
    "radiant-check": "Compare angular direction, sky overlap, main pixels and optional ICRS coordinates. Advisory only.",
    "seam-check": "Measure residual shift between two already projected layers in a shared ground region.",
    "sequence-check": "Check image headers, download state, sizes, focal inconsistencies and time gaps.",
    "alignment-probe": "Compare bounded camera trials on sampled stars without changing a project.",
    "sequence-review": "Rank repeated and suspicious candidates from a detections document, without writing.",
    "background-rank": "Score backgrounds using small thumbnails and optional projected boxes.",
    "export-batch": "Write multiple formats to a fresh folder, or verify an exact resume.",
    "sequence-run": "Checkpoint a sequence analysis and optional delivery, or resume verified stages.",
}
WRITE = {"sequence-run", "export-batch"}
OPTIONS = {
    "radiant-check": "detections geometry tracks reference_xy threshold_deg pixel_budget offset limit composition display_crop_xywh display_size candidate_ids background_frame_ids main_image sky_mask main_frame_id main_tracks sky_reference",
    "seam-check": "roi_xywh threshold_px reference_index",
    "sequence-check": "deep limit max_gap_seconds focal_length_mm",
    "alignment-probe": "source_start include_names budget sample_size lens_type focal_length_mm crop_factor optimize_focal optimize_distortion optimize_principal_point",
    "sequence-review": "detections geometry window radius_px max_gap_seconds offset limit flagged_only pixel_budget detail",
    "background-rank": "top_k thumbnail_edge ground_start candidate_frames projected_boxes",
    "render": "preset long_edge roll_deg input_space meteor_layers sky_mask placement",
    "export-batch": "formats jpg_quality png_compressing input_transfer linear_scale resume",
}


REPORT_OPTIONS = ["runs", "include_names", "max_gap_seconds"]


def describe():
    return {k: {"description": v, "writes": k in WRITE,
                "options": OPTIONS[k].split() if k in OPTIONS else (REPORT_OPTIONS if k == "sequence-report" else []),
                **({"stages": {s: opts.split() for s, opts in OPTIONS.items()}} if k=="sequence-run" else {}),
                "fields": (["images", "stages", "source", "output", "resume", "plan", "summary"]
                           if k == "sequence-run" else ["images", "options", "summary"] +
                           (["output"] if k in WRITE else []))}
            for k, v in COMMANDS.items()}


def _document(value, resolve):
    if isinstance(value, dict):
        return value
    path = Path(resolve(_name(value)))
    if path.suffix.lower() != ".json" or not path.is_file() or path.stat().st_size > 64*1024**2:
        raise ValueError("Expected a JSON document up to 64 MiB")
    obj = json.loads(path.read_bytes())
    if not isinstance(obj, dict):
        raise ValueError("Expected an object")
    return obj


def _name(value):
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError("Expected a non-empty local path")
    return value


def _images(value, resolve):
    if isinstance(value, str):
        folder = Path(resolve(_name(value)))
        if not folder.is_dir():
            raise ValueError("images must be a directory or ordered path list")
        # Numeric order within one directory. Recheck every member, including symlinks.
        def key(p):
            return ([int(s) if i % 2 else s for i, s in enumerate(re.split(r"([0-9]+)", p.name.casefold()))],
                    p.name)
        value = [str(p) for p in sorted(folder.iterdir(), key=key)
                 if p.suffix.lower() in IMAGE or p.name.lower().endswith(INCOMPLETE)]
    if not isinstance(value, list) or len(value) > 50000:
        raise ValueError("Expected at most 50000 ordered image paths")
    result = []
    for item in value:
        path = Path(resolve(_name(item))).resolve()
        if path.exists() and not path.is_file():
            raise ValueError("Expected regular files")
        result.append(str(path))
    return result


def prepare(command, options, resolve):
    if command not in OPTIONS or not isinstance(options, dict):
        raise ValueError("Expected known sequence command and options object")
    allowed = OPTIONS[command].split()
    unknown = sorted(set(options) - set(allowed))
    if unknown:
        raise ValueError(f"{command}: unknown option {unknown[0]!r}. Allowed: {', '.join(allowed)}")
    data = dict(options)
    if command == "radiant-check":
        if "composition" in data:
            data["composition"] = _document(data["composition"], resolve)
        for key in ("main_image", "sky_mask"):
            if key in data:
                path = Path(resolve(_name(data[key])))
                if not path.is_file() or path.suffix.lower() not in IMAGE:
                    raise ValueError("Expected authorized image file")
                data[key] = str(path)
    if command in ("sequence-review", "radiant-check"):
        if "detections" not in data:
            raise ValueError("Missing detections")
        for field in ("detections", "geometry"):
            if field in data:
                data[field] = _document(data[field], resolve)
    return data


def compute(command, paths, options):
    if command not in ("sequence-review", "radiant-check") and not paths:
        raise ServiceError("INPUT_EMPTY", "No images in this sequence")
    if command == "sequence-check":
        from .sequence_check import check
        return check(paths, options)
    if any(not Path(p).is_file() or Path(p).suffix.lower() not in IMAGE for p in paths):
        raise ValueError("Check missing, unsupported or unfinished images with sequence-check")
    if command == "radiant-check":
        from .radiant_check import measure
        return measure(paths, options)
    if command == "seam-check":
        from .seam_check import measure
        return measure(paths, options)
    if command == "alignment-probe":
        from .alignment_probe import probe
        return probe(paths, options)
    if command == "sequence-review":
        from .sequence_review import review
        return review(paths, options)
    if command == "background-rank":
        from .sequence_output import rank
        return rank(paths, options)
    raise ValueError("Unsupported analysis stage")


def compact(data):
    """Strip large arrays while retaining actionable counters and quality failures."""
    if not isinstance(data, dict):
        return data
    result = {k: v for k, v in data.items() if k not in {
        "source_ids", "items", "attempts", "placements", "examples", "images", "frames", "candidates", "artifacts",
        "suggested_reject", "protected_review", "changes", "writes", "stages", "events", "errors", "failed_frames", "result", "files"}}
    for key in ("attempts", "items", "examples", "placements", "errors", "files"):
        if isinstance(data.get(key), (list, dict)):
            result[key+"_count"] = len(data[key])
    if isinstance(data.get("items"), list) and data["items"] and "index" in data["items"][0] and "score" in data["items"][0]:
        result["best_index"] = data["items"][0]["index"]
    if isinstance(data.get("background_visibility"), list):
        result["background_visibility"] = [{k: v for k, v in row.items() if not k.endswith("_ids")}
                                           for row in data["background_visibility"]]
    if isinstance(data.get("stages"), dict):
        result["stages"] = {name: compact(row) for name, row in data["stages"].items()}
    return result


def execute(command, request, resolve, output_path, summary=False):
    """Resolve all caller-controlled files against the program's existing path policy."""
    try:
        if not isinstance(request, dict) or type(request.get("summary", False)) is not bool:
            raise ValueError("Expected object and boolean summary")
        paths = _images(request.get("images", []), resolve)
        if command == "sequence-run":
            from .sequence_run import run
            result = run(paths, request, resolve, output_path)
        else:
            allowed = {"images", "options", "summary"}
            if command == "export-batch":
                allowed.add("output")
            if set(request)-allowed:
                raise ValueError("Unknown request field")
            if command == "sequence-report":
                from .sequence_report import report
                options = request.get("options", {})
                if not isinstance(options, dict) or set(options)-set(REPORT_OPTIONS):
                    raise ValueError("sequence-report expects runs, include_names and max_gap_seconds")
                runs = options.get("runs", [])
                if not isinstance(runs, list) or len(runs) > 64:
                    raise ValueError("Expected up to 64 run results")
                docs = []
                remaining = 64 * 1024**2
                for run in runs:
                    doc = _document(run, resolve)
                    remaining -= len(json.dumps(doc, allow_nan=False).encode())
                    if remaining < 0:
                        raise ValueError("Run reports exceed 64 MiB")
                    docs.append(doc)
                result = report(paths, dict(options, runs=docs))
                return compact(result) if summary or request.get("summary") else result
            options = prepare(command, request.get("options", {}), resolve)
            if command == "export-batch":
                from .sequence_output import export
                target = output_path(_name(request.get("output")))
                result = export(paths, options, str(target))
            else:
                result = compute(command, paths, options)
        return compact(result) if summary or request.get("summary") else result
    except ServiceError:
        raise
    except FileExistsError as exc:
        raise ServiceError("OUTPUT_EXISTS", "Output already exists. Verify before resuming.") from exc
    except FileNotFoundError as exc:
        raise ServiceError("INPUT_NOT_FOUND", "Missing sequence input or output parent") from exc
    except (ValueError, TypeError, KeyError, OverflowError) as exc:
        raise ServiceError("INVALID_VALUE", str(exc)[:280]) from exc
    except OSError as exc:
        raise ServiceError("INPUT_UNREADABLE", "Sequence I/O failed") from exc
    except Exception as exc:
        raise ServiceError("NODE_FAILED", "Sequence stage failed: "+type(exc).__name__) from exc
