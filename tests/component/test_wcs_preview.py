"""Preview an offline budget without invoking the solver."""
import pytest
from hoshicore.wcs_preview import offline_preview


@pytest.mark.parametrize("budget,limit", [(-1, 512), (0, 32), (1, 1), (256, 256)])
def test_preview_budget(budget, limit, monkeypatch):
    monkeypatch.delenv("HNW_WCS_CACHE_DIR", raising=False)
    info = offline_preview(512, budget)
    assert info["solve_frame_limit"] == limit
    assert not info["cache_configured"]
    assert ("warning" in info) == (budget == -1)
    assert offline_preview(1, budget)["solve_frame_limit"] == 1
    assert "solve_frame_limit" not in offline_preview(512, None)


def test_offline_preview_hides_cache_path(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    monkeypatch.setenv("HNW_WCS_CACHE_DIR", "relative")
    assert not offline_preview(3, -1)["cache_configured"]
    monkeypatch.setenv("HNW_WCS_CACHE_DIR", str(cache))
    assert not offline_preview(3, -1)["cache_configured"] and not cache.exists()
    cache.mkdir()
    preview = offline_preview(3, -1)
    assert preview["cache_configured"] and str(cache) not in str(preview)
    assert not list(cache.iterdir())
