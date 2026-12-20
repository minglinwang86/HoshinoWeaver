"""Visibility comes from the actual placement record and must match all selected IDs."""
import pytest

from hoshicore.agent.sequence_evidence import visibility


@pytest.mark.parametrize("pixels, code", [([0, 0], "NO_VISIBLE_PIXELS"),
                                           ([1, 0], "PARTIAL_VISIBILITY"), ([2, 1], None)])
def test_visibility(pixels, code):
    rows = [dict(candidate_id=key, visible=n) for key, n in zip("ab", pixels)]
    counts = dict(rendered=sum(n > 0 for n in pixels), outside=pixels.count(0))
    result = visibility(rows, ["b", "a"], counts)
    assert result["rendered_ids"] == [k for k, n in zip("ab", pixels) if n]
    assert result["outside_ids"] == [k for k, n in zip("ab", pixels) if not n]
    assert [w["code"] for w in result["warnings"]] == ([code] if code else [])
    with pytest.raises(ValueError):
        visibility(rows, ["a", "c"], counts)
    with pytest.raises(ValueError):
        visibility(rows, ["a", "b"], dict(counts, rendered=3))


def test_png_metadata_matches_display_grid(tmp_path):
    import hashlib
    from PIL import Image
    from hoshicore.agent.sequence_evidence import check_png

    path = tmp_path / "p.png"
    Image.new("I;16", (2, 4)).save(path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    check = check_png(path, 2, 4, 16, digest)
    assert check["status"] == "verified" and check["width"] == 2 and check["height"] == 4
    with pytest.raises(ValueError):
        check_png(path, 4, 2, 16, digest)
    with pytest.raises(ValueError):
        check_png(path, 2, 4, 8, digest)
    path.write_bytes(path.read_bytes()[:-12])
    with pytest.raises(ValueError):
        check_png(path, 2, 4, 16, digest)


@pytest.mark.parametrize("fmt", ["png", "tiff"])
def test_decline_wrong_encoder_depth_before_publication(tmp_path, monkeypatch, fmt):
    import cv2
    import numpy as np
    from PIL import Image
    from hoshicore.agent import sequence_output

    source = tmp_path / "p.png"
    Image.new("I;16", (12, 10)).save(source)
    target = tmp_path / "batch"

    def bad_encoder(pixels, fmt, options):
        return cv2.imencode("." + fmt, pixels.astype(np.uint8))[1]

    monkeypatch.setattr(sequence_output, "_encode", bad_encoder)
    with pytest.raises(ValueError, match="bit depth"):
        sequence_output.export([str(source)], dict(formats=[fmt]), str(target))
    assert not target.exists()
