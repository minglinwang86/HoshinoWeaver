"""Known sky directions, independent controls and held-out lens verification."""
import numpy as np
import pytest
from astropy.coordinates import ICRS
from astropy.io import fits
from scipy.spatial import cKDTree
from scipy.spatial.transform import Rotation

from hoshicore.component.norma import wcs_lens as lens, wcs_assist as wc
from hoshicore.component.queue import CancellationError


@pytest.mark.parametrize("fish",[False,True])
def test_one_lens_multiple_pointings(fish):
    shape = (1000, 1500)
    params = np.array([1300., 4., -3., -.012, .002])
    camera = lens._camera(shape, params, fish)
    # A coarse but invertible sky map, offset enough to need a correction.
    guess = lens._camera(shape, params + [0.,1.,-.7,.001,0.], fish)
    rng = np.random.default_rng(42)
    x,y = np.meshgrid(np.linspace(80,1420,12), np.linspace(80,920,9))
    xy = np.column_stack((x.ravel(),y.ravel())) + rng.normal(size=(len(x.ravel()),2))
    fixed = None
    for angle in [0., 75.]:
        basis = Rotation.from_euler('y',angle,degrees=True).as_matrix()
        catalog = cKDTree(camera.unproject(xy) @ basis)
        coarse = wc._RaySolution(guess, shape, ICRS(), basis)
        result = lens.fit(coarse,xy,catalog,guess,fixed)
        assert result is not None
        cam, pose, fitted, stats = result
        assert stats['regions'] == 9 and stats['held_out'] > 9
        assert stats['after_median_px_equiv'] < .05
        np.testing.assert_allclose(cam.project(catalog.data @ pose.T),xy,atol=.05)
        if fixed is not None:
            np.testing.assert_array_equal(fitted, fixed)
        fixed = fitted
        assert lens.fit(coarse,xy[:10],catalog,guess) is None
        with pytest.raises(CancellationError):
            lens.fit(coarse,xy,catalog,guess,cancel=lambda:True)
        exact = wc._RaySolution(camera, shape, ICRS(), basis)
        assert lens.fit(exact,xy,catalog,camera) is None


def test_catalog_is_optional_and_bounded(tmp_path, monkeypatch):
    monkeypatch.setenv("HNW_WCS_CATALOG","relative.fits")
    assert lens.catalog() is None
    p=tmp_path/"sky.fits"
    monkeypatch.setenv("HNW_WCS_CATALOG",str(p))
    assert lens.catalog() is None
    cols=[fits.Column(name=name,format="D",array=np.arange(24)) for name in ("RA","DEC")]
    fits.BinTableHDU.from_columns(cols).writeto(p)
    assert lens.catalog().n == 24


def test_sky_identities_cross_zero_and_require_unambiguous_neighbors():
    from astropy.wcs import WCS
    w = WCS(naxis=2)
    w.wcs.crval = [359.99,85.]
    w.wcs.crpix = [120.,80.]
    w.wcs.cdelt = [-.02,.02]
    w.wcs.ctype = ["RA---TAN","DEC--TAN"]
    w.array_shape = (160,240)
    xy = np.array([[10.,10.],[20.,80.],[40.,60.],[220.,50.],[45.,150.]])
    indices = wc.sky_candidates(w,w,xy,xy[::-1])
    np.testing.assert_array_equal(indices[1],np.arange(len(xy))[::-1])
    assert wc.sky_candidates(w,w,xy,np.repeat(xy,2,axis=0)) is None

