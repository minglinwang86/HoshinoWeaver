"""CLI service tests. No private runs or saved detections are required."""
from pathlib import Path

from PIL import Image
import pytest

from hoshicore.agent.sequence_service import ServiceError, execute
from hoshicore.agent.sequence_report import outcome


def call(command, paths, **options):
    return execute(command, dict(images=list(map(str, paths)), options=options), Path, Path)


def test_source_ids_probe_overlap_and_duplicates(tmp_path):
    paths = [tmp_path/f"private-{i}.png" for i in range(5)]
    for p in paths:
        Image.new("RGB", (192, 128)).save(p)
    full = call("sequence-report", paths)
    sub = call("alignment-probe", paths[2:], sample_size=2, source_start=2)
    assert "private" not in str(sub) and "private" not in str(full)
    assert [s["source_index"] for s in sub["samples"]] == [2, 4]
    assert sub["samples"][0]["source_id"] == full["frames"][2]["source_id"]
    assert sub["sample_pairs"] == [{"source_indices": [2, 4], "required": 8}]
    assert call("alignment-probe", paths[:2], include_names=True)["samples"][1]["filename"] == paths[1].name

    runs = []
    for n in range(2):
        data = execute("sequence-run", dict(images=list(map(str, paths[n:n+3])),
                       output=str(tmp_path/str(n)), stages={"sequence-check": {}}), Path, Path)
        assert data["status"] == "analysis_complete"
        selected = [dict(id=str(n), xywh=[5+n, 6, 20, 10], frame_index=2-n)]
        data["stages"].update(render=dict(state="ready", completed=["alignment"],
                                          counts=dict(rendered=1, outside=0), selected_targets=selected))
        runs.append(dict(ok=True, command="sequence-run", data=data))
    out = call("sequence-report", paths, runs=runs)
    assert out["requires_overlap_review"] and out["untested_indices"] == [4]
    assert out["counts"]["overlapping"] == 2 and out["counts"]["represented"] == 4
    assert out["segments"][1]["alignment_completed"] and out["segments"][1]["source_indices"] == [1, 2, 3]
    assert out["possible_duplicates"] == [dict(index=2, runs=[0, 1], ids=["0", "1"])]
    for malformed in (dict(planned=True), dict(source_ids=["other"]), dict(source_ids=[])):
        with pytest.raises(ServiceError) as err:
            call("sequence-report", paths, runs=[dict(runs[0]["data"], **malformed)])
        assert err.value.code == "INVALID_VALUE"
    with pytest.raises(ServiceError):
        call("sequence-report", paths[::-1], runs=runs)


def test_states_and_help(tmp_path):
    assert outcome({"render": dict(state="needs_review", counts={"candidates": 0})}) == "no_candidates"
    assert outcome({"render": dict(state="needs_review", counts={"candidates": 1})}) == "needs_review"
    assert outcome({"render": dict(state="extraction_failed")}) == "extraction_failed"
    assert outcome({"render": dict(state="ready", counts=dict(placement_count=1, rendered=0))}) == "no_visible_targets"
    assert outcome({"render": dict(state="ready", counts=dict(rendered=1, outside=1)),
                    "export-batch": dict(files=[{}])}) == "delivered_with_outside"
    with pytest.raises(ServiceError, match="unknown option 'budget'"):
        call("sequence-check", [], budget=4)
    for name in ("a.png", "b.png"):
        Image.new("RGB", (192, 128)).save(tmp_path/name)
    for invalid in (-1, True, 1.5):
        with pytest.raises(ServiceError):
            call("alignment-probe", [tmp_path/"a.png", tmp_path/"b.png"], source_start=invalid)
