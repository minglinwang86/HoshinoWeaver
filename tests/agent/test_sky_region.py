import json

import cv2
import numpy as np
import pytest

from hoshicore.agent import sky_region


def image(path, source):
    ok, encoded = cv2.imencode(".png", source)
    assert ok
    encoded.tofile(path)
    return str(path)


@pytest.mark.parametrize("dtype", [np.uint8, np.uint16])
def test_horizon_border_and_empty_wedge(tmp_path, monkeypatch, dtype):
    values = np.full((96, 128, 3), 110, dtype)
    values[48:] = 20
    values[:, :20] = 0
    values[20, 2:14] = 220
    values[:, -5:] = 0
    path = image(tmp_path / "地平线.png", values)

    def predict(bgr):
        assert np.array_equal(bgr, values)
        odds = np.where(bgr[..., 1] > 80, .99, .01).astype(np.float32)
        odds[46:50] = .5
        return odds

    monkeypatch.setattr(sky_region, "_predict", predict)
    labels, info = sky_region.identify(path)
    assert labels.dtype == np.uint8 and labels.shape == (96, 128)
    assert (labels[:, :20] == 2).all() and (labels[:, -5:] == 2).all()
    assert (labels[:46, 20:-5] == 1).all()
    assert (labels[46:50] == 2).all()
    assert (labels[50:, 20:-5] == 0).all()
    assert info["counts"] == dict(ground=46*103, sky=46*103, unknown=96*25+4*103, invalid=96*25)
    json.dumps(info, allow_nan=False)


@pytest.mark.parametrize("white", [1, 255, 65535])
def test_supplied_mask_bypasses_model_and_honors_coverage(tmp_path, monkeypatch, white):
    monkeypatch.setattr(sky_region, "_predict", lambda image: pytest.fail("unexpected inference"))
    canvas = np.full((16, 20, 4), 255, np.uint8)
    canvas[:, 0, 3] = 0
    canvas[0, :, :3] = 0
    mask = np.full((16, 20), white, np.uint16 if white > 255 else np.uint8)
    mask[8:] = 0
    labels, info = sky_region.identify(image(tmp_path / "img.png", canvas), image(tmp_path / "sky.png", mask))
    assert info["method"] == "mask"
    assert (labels[0] == 2).all() and (labels[:, 0] == 2).all()
    assert (labels[1:8, 1:] == 1).all() and (labels[8:, 1:] == 0).all()


def test_explicit_gray_unknown_and_bad_mask_rejected(tmp_path):
    values = np.full((12, 14), 20, np.uint16)
    path = image(tmp_path / "src.png", values)
    mask = np.full((*values.shape, 3), 128, np.uint8)
    labels, _ = sky_region.identify(path, image(tmp_path / "mask.png", mask))
    assert (labels == 2).all()
    with pytest.raises(ValueError):
        sky_region.identify(path, image(tmp_path / "size.png", mask[:-1]))
    mask[..., 1] = 110
    with pytest.raises(ValueError):
        sky_region.identify(path, image(tmp_path / "color.png", mask))


def test_downsample_and_restore_full_grid(tmp_path, monkeypatch):
    path = image(tmp_path / "src.png", np.full((960, 1920), 20000, np.uint16))

    def predict(bgr):
        assert bgr.shape == (768, 1536, 3)
        return np.ones((768, 1536), np.float32)

    monkeypatch.setattr(sky_region, "_predict", predict)
    labels, _ = sky_region.identify(path)
    assert labels.shape == (960, 1920) and (labels == 1).all()


def test_unavailable_model_never_labels_ground(tmp_path, monkeypatch):
    path = image(tmp_path / "src.png", np.full((50, 80), 50, np.uint8))
    def fail(_):
        raise RuntimeError("no model")
    monkeypatch.setattr(sky_region, "_predict", fail)
    with pytest.raises(ValueError, match="mask"):
        sky_region.identify(path)
    empty = image(tmp_path / "empty.png", np.zeros((50, 80), np.uint8))
    labels, _ = sky_region.identify(empty)
    assert (labels == 2).all()
