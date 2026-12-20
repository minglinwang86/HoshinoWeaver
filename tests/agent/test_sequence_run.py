from pathlib import Path

import pytest
from PIL import Image

from hoshicore.agent.sequence_service import execute, ServiceError


def run(request):
    return execute("sequence-run", request, Path, Path)


def test_preview_replay_change_and_corruption(tmp_path):
    source = tmp_path / "frame.png"
    output = tmp_path / "out"
    Image.new("RGB", (80, 60)).save(source)
    request = dict(images=[str(source)], output=str(output), stages={"sequence-check": {}})
    plan = run(dict(request, plan=True))
    assert plan["pending"] == ["sequence-check"] and not output.exists()
    first = run(request)
    assert first["run_id"] == plan["run_id"]
    with pytest.raises(ServiceError):
        run(request)
    request.update(resume=True)
    again = run(request)
    assert again["reused"] == ["sequence-check"]
    Image.new("RGB", (80, 60), (5, 6, 7)).save(source)
    assert not run(request)["reused"]
    request["stages"]["sequence-check"]["deep"] = True
    assert not run(request)["reused"]
    for file in output.glob("*.json"):
        file.write_text("{}", encoding="utf-8")
    with pytest.raises(ServiceError):
        run(request)


@pytest.mark.parametrize("change", [{"plan": 1}, {"resume": "yes"}, {"stages": {"missing": {}}},
                                    {"source": "unused"}, {"stages": {"sequence-check": {"x": 1}}}])
def test_bad_request_does_not_create_output(tmp_path, change):
    output = tmp_path / "out"
    request = dict(output=str(output), stages={"sequence-check": {}})
    with pytest.raises(ServiceError):
        run(dict(request, **change))
    assert not output.exists()


def test_numeric_sort_keeps_inputs_local(tmp_path):
    for name in ("2.jpg", "11.jpg", "3.jpg.part"):
        (tmp_path / name).touch()
    result = execute("sequence-check", dict(images=str(tmp_path)), Path, Path)
    assert result["counts"]["failed"] == 3
    assert str(tmp_path) not in str(result)
