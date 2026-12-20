"""Exercise the advisory sequence probe without access to a private dataset."""
import json

import cv2
import numpy as np
import pytest

from hoshicore.agent import alignment_probe as api


@pytest.mark.parametrize("options", [
    {"budget": True}, {"budget": 0}, {"budget": 5}, {"sample_size": 1},
    {"lens_type": "unknown"}, {"optimize_focal": 1}, {"crop_factor": float("inf")},
    {"focal_length_mm": -2}, {"extra": "option"}
])
def test_probe_rejects_bad_options_before_observation(options):
    with pytest.raises(ValueError):
        api.probe(["one", "two"], options)


def test_locked_lens_and_projection_stay_fixed():
    settings = api._settings(dict(lens_type="fisheye", optimize_focal=False,
                                  optimize_principal_point=False, focal_length_mm=11))
    trials = api._trials(settings, "perspective", 24.)
    assert all(t["lens_type"] == "fisheye" and t["focal_length_mm"] == 11 and
               not t["optimize_principal_point"] and not t["optimize_focal"] for t in trials)
    free = api._trials(api._settings(dict(crop_factor=1.5)), "perspective", 24.)
    assert free[1]["focal_length_mm"] == 16.
    assert not free[1]["optimize_focal"]
    assert free[2]["lens_type"] == "fisheye"


def test_failed_read_reports_only_index(monkeypatch):
    def fail(path):
        raise ValueError(path)
    monkeypatch.setattr(api, "_read", fail)
    result = api.probe(["private_filename", "two"], {})
    assert result["status"] == "no_solution" and result["failed_index"] == 0
    assert "private_filename" not in json.dumps(result)


def test_real_synthetic_star_sequence(tmp_path):
    rng = np.random.default_rng(907)
    sky = np.zeros((768, 1152), np.float32)
    for x, y in rng.integers([35, 35], [1117, 733], size=(520, 2)):
        sky[y, x] = rng.uniform(250, 1850)
    sky = cv2.GaussianBlur(sky, (11, 11), 1.12)
    paths = []
    for i in range(3):
        p = tmp_path / f"private-{i}.png"
        matrix = cv2.getRotationMatrix2D((576., 384.), .18 * (i-1), 1.)
        frame = cv2.warpAffine(sky, matrix, (1152, 768))
        data = np.uint8(np.clip(frame + 13 + rng.normal(0, .6, frame.shape), 0, 255))
        p.write_bytes(cv2.imencode(".png", np.dstack((data+8, data+3, data)))[1].tobytes())
        paths.append(str(p))
    result = api.probe(paths, dict(budget=1, sample_size=2, focal_length_mm=15.,
                                   lens_type="perspective", optimize_focal=False,
                                   optimize_distortion=False, optimize_principal_point=False))
    assert "private-" not in json.dumps(result, allow_nan=False)
    assert result["sample_indices"] == [0, 2]
    assert len(result["attempts"]) == 1
    assert result["status"] == "ok", result
    assert result["recommended"]["focal_length_mm"] == 15.
    assert result["attempts"][0]["worst_pair_p90_px"] <= 2.
    assert result["attempts"][0]["min_matches"] >= 8


def test_retry_preserves_locked_options_and_observation_budget(monkeypatch):
    from types import SimpleNamespace
    from hoshicore.component import exif
    reads = []
    def read(path):
        reads.append(path)
        return (500, 800), SimpleNamespace(positions=np.zeros((20, 2)))

    monkeypatch.setattr(api, "_read", read)
    monkeypatch.setattr(exif, "read_exif_data", lambda path: None)
    monkeypatch.setattr(api, "_attempt", lambda *args: dict(passed=False, reason="reprojection"))
    out = api.probe([str(i) for i in range(10)],
                    dict(optimize_focal=False, focal_length_mm=15, sample_size=4, budget=1))
    assert len(out["attempts"]) == 1
    assert len(reads) == 4
    assert not out["retry_options"]["optimize_focal"]
    assert out["retry_options"]["focal_length_mm"] == 15
    assert out["retry_options"]["sample_size"] == 8
    assert out["recommended"] is None
    with pytest.raises(ValueError):
        api.probe(["same", "same"], {})


def test_tiny_overlap_does_not_pass_for_dense_star_fields():
    from types import SimpleNamespace
    from hoshicore.component.norma.types import CameraModel, Intrinsics, Distortion
    camera = CameraModel(Intrinsics(20., 36., 24., 1200, 800), Distortion())
    plan = SimpleNamespace(shared_camera=camera,
                           frame=lambda i: SimpleNamespace(rotation_ref_to_src=np.eye(3)))
    pts = np.random.default_rng(42).uniform(50, 320, size=(250, 2))
    shifted = pts.copy()
    shifted[10:, 0] += 500
    quality = api._quality(plan, [SimpleNamespace(positions=p) for p in (pts, shifted)])
    assert quality["required_matches"] == [25]
    assert quality["min_matches"] == 10
    assert not quality["passed"]
