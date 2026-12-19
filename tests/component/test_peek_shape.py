from types import SimpleNamespace
from unittest.mock import MagicMock

import cv2
import numpy as np
import pytest
import tifffile
from astropy.io import fits

# [原代码] 修改前：
# from hoshicore.component.image_io import load_tiff_preview, peek_shape
# [修改后]
from hoshicore.component.image_io import (UnreadableImagesError, UnsupportedRawError,
                                          load_fits_preview, load_img, load_tiff_preview,
                                          peek_shape, scan_all_exif)


class TestPeekShapeTiff:
    def test_uint8_rgb(self, tmp_path):
        path = str(tmp_path / "test.tif")
        data = np.zeros((100, 200, 3), dtype=np.uint8)
        tifffile.imwrite(path, data)
        shape, dtype_bytes = peek_shape(path)
        assert shape == (100, 200, 3)
        assert dtype_bytes == 1

    def test_uint16_rgb(self, tmp_path):
        path = str(tmp_path / "test.tif")
        data = np.zeros((50, 80, 3), dtype=np.uint16)
        tifffile.imwrite(path, data)
        shape, dtype_bytes = peek_shape(path)
        assert shape == (50, 80, 3)
        assert dtype_bytes == 2

    def test_grayscale(self, tmp_path):
        path = str(tmp_path / "gray.tif")
        data = np.zeros((64, 64), dtype=np.float32)
        tifffile.imwrite(path, data)
        shape, dtype_bytes = peek_shape(path)
        assert shape == (64, 64)
        assert dtype_bytes == 4


class TestLoadTiffPreview:
    @pytest.mark.parametrize("dtype", [np.uint8, np.uint16, np.uint32])
    def test_unsigned_rgb_uses_dtype_full_range(self, tmp_path, dtype):
        path = tmp_path / f"{np.dtype(dtype).name}_rgb.tif"
        max_value = np.iinfo(dtype).max
        data = np.array(
            [0, max_value // 2, max_value], dtype=dtype).reshape(1, 1, 3)
        tifffile.imwrite(path, data, photometric="rgb")

        preview = load_tiff_preview(str(path))

        assert preview.shape == data.shape
        assert preview.dtype == np.uint8
        assert preview.flags.c_contiguous
        np.testing.assert_array_equal(
            preview, np.array([0, 127, 255], dtype=np.uint8).reshape(1, 1, 3))

    def test_float32_grayscale_handles_nonfinite_values(self, tmp_path):
        path = tmp_path / "float32_gray.tif"
        data = np.linspace(-0.5, 1.5, 16, dtype=np.float32).reshape(4, 4)
        data[0, 0] = np.nan
        data[0, 1] = np.inf
        tifffile.imwrite(path, data)

        preview = load_tiff_preview(str(path))

        assert preview.shape == (4, 4, 3)
        assert preview.dtype == np.uint8
        np.testing.assert_array_equal(preview[:, :, 0], preview[:, :, 1])
        np.testing.assert_array_equal(preview[:, :, 1], preview[:, :, 2])


class TestPeekShapeCommon:
    def test_png_rgb(self, tmp_path):
        import PIL.Image
        path = str(tmp_path / "test.png")
        img = PIL.Image.new("RGB", (320, 240))
        img.save(path)
        shape, dtype_bytes = peek_shape(path)
        assert shape == (240, 320, 3)
        assert dtype_bytes == 1

    def test_jpg(self, tmp_path):
        import PIL.Image
        path = str(tmp_path / "test.jpg")
        img = PIL.Image.new("RGB", (640, 480))
        img.save(path)
        shape, dtype_bytes = peek_shape(path)
        assert shape == (480, 640, 3)
        assert dtype_bytes == 1


class TestPeekShapeErrors:
    def test_file_not_found(self):
        with pytest.raises(FileNotFoundError):
            peek_shape("/nonexistent/path.tif")

    def test_unsupported_format(self, tmp_path):
        path = str(tmp_path / "test.xyz")
        path_obj = tmp_path / "test.xyz"
        path_obj.write_text("dummy")
        with pytest.raises(ValueError):
            peek_shape(path)


# FITS: shape probing, channel order and preview

def write(path, data):
    fits.writeto(path, data, overwrite=True)
    return str(path)


@pytest.mark.parametrize("dtype", [np.uint8, np.int8, np.uint16, np.int16, np.uint32,
                                   np.int32, np.float32, np.float64])
@pytest.mark.parametrize("shape", [(20, 30), (1, 20, 30), (3, 20, 30), (4, 20, 30), (20, 30, 4)])
def test_peek_matches_decoded_image(tmp_path, dtype, shape):
    path = write(tmp_path / "a.fits", np.ones(shape, dtype=dtype))
    image = load_img(path)
    assert image.dtype == dtype and image.dtype.isnative
    assert peek_shape(path) == (image.shape, image.dtype.itemsize)


def test_peek_reports_scaled_integers_as_float(tmp_path):
    hdu = fits.PrimaryHDU(np.ones((20, 30), np.int16))
    hdu.header["BSCALE"] = 0.5
    path = str(tmp_path / "scaled.fits")
    hdu.writeto(path)
    assert peek_shape(path) == ((20, 30), load_img(path).dtype.itemsize)


@pytest.mark.parametrize("channels", [3, 4])
def test_color_planes_become_bgr(tmp_path, channels):
    planes = np.stack([np.full((20, 30), value, np.uint16)
                       for value in (1000, 2000, 3000, 4000)[:channels]])
    path = write(tmp_path / "color.fits", planes)
    image = load_img(path)
    assert image.shape == (20, 30, 3)
    np.testing.assert_array_equal(image[0, 0], [3000, 2000, 1000])


def test_preview_is_rgb_and_full_range(tmp_path):
    planes = np.stack([np.full((20, 30), value, np.uint16) for value in (65535, 32768, 0)])
    preview = load_fits_preview(write(tmp_path / "a.fts", planes))
    assert preview.dtype == np.uint8 and preview.flags.c_contiguous
    np.testing.assert_array_equal(preview[0, 0], [255, 128, 0])


def test_scan_accepts_uint16_and_lists_every_unreadable_file(tmp_path):
    good = write(tmp_path / "good.fits", np.ones((20, 30), np.uint16))
    assert scan_all_exif([good, good])[2]["mode_attr"] == 16
    broken = tmp_path / "broken.png"
    broken.write_bytes(b"x")
    with pytest.raises(UnreadableImagesError) as error:
        scan_all_exif([str(broken), good, str(tmp_path / "missing.tif")])
    assert [path for path, _ in error.value.failures] == [
        str(broken), str(tmp_path / "missing.tif")]


# Compressed TIFF must not depend on the optional imagecodecs package

NONE, LZW, DEFLATE = 1, 5, 8


@pytest.mark.parametrize("compression", [NONE, LZW, DEFLATE])
@pytest.mark.parametrize("dtype", [np.uint8, np.uint16])
@pytest.mark.parametrize("channels", [1, 3, 4])
def test_compressed_tiff_round_trip(tmp_path, compression, dtype, channels):
    shape = (40, 60) if channels == 1 else (40, 60, channels)
    image = np.random.default_rng(0).integers(0, np.iinfo(dtype).max, shape, dtype)
    path = str(tmp_path / "a.tif")
    assert cv2.imwrite(path, image, [cv2.IMWRITE_TIFF_COMPRESSION, compression])
    expected = image if channels == 1 else image[:, :, :3]
    loaded = load_img(path)
    assert loaded is not None and loaded.dtype == dtype
    np.testing.assert_array_equal(loaded, expected)

    rgb = np.dstack([expected] * 3) if channels == 1 else expected[:, :, ::-1]
    preview = load_tiff_preview(path)
    scale = np.iinfo(dtype).max / 255
    np.testing.assert_allclose(preview, rgb / scale, atol=1)


def test_damaged_lzw_tiff_is_still_an_error(tmp_path):
    path = tmp_path / "a.tif"
    image = np.random.default_rng(0).integers(0, 255, (40, 60, 3), np.uint8)
    assert cv2.imwrite(str(path), image, [cv2.IMWRITE_TIFF_COMPRESSION, LZW])
    path.write_bytes(path.read_bytes()[:50])
    assert load_img(str(path)) is None


def write_fake_raw(path):
    """LibRaw rejects this exactly like a camera it does not know."""
    path.write_bytes(b"II*\x00" + bytes(4096))
    return str(path)


def test_unsupported_raw_is_a_value_error_and_photoshop_may_still_decode_it(tmp_path):
    path = write_fake_raw(tmp_path / "DSC_0001.NEF")
    with pytest.raises(UnsupportedRawError):  # preflight only tolerates ValueError/OSError
        peek_shape(path)
    with pytest.raises(UnreadableImagesError) as error:
        scan_all_exif([path])
    assert isinstance(error.value.failures[0][1], UnsupportedRawError)
    assert all(item["other_dist"] == [] for item in scan_all_exif([path, path], "photoshop"))
    with pytest.raises(UnreadableImagesError):  # a missing file is always an error
        scan_all_exif([str(tmp_path / "gone.NEF")], "photoshop")


@pytest.mark.parametrize("flip, expected", [
    (0, (4000, 6000, 3)),
    (3, (4000, 6000, 3)),
    (5, (6000, 4000, 3)),
    (6, (6000, 4000, 3)),
])
def test_peek_raw_shape_matches_rendered_orientation(tmp_path, monkeypatch, flip, expected):
    path = tmp_path / "frame.CR3"
    path.touch()
    raw = MagicMock()
    raw.__enter__.return_value = raw
    raw.sizes = SimpleNamespace(width=6000, height=4000, flip=flip)
    monkeypatch.setattr("hoshicore.component.image_io.rawpy.imread", lambda _: raw)

    assert peek_shape(str(path)) == (expected, 2)
    raw.postprocess.assert_not_called()
    raw.extract_thumb.assert_not_called()


@pytest.mark.parametrize('aspect,flip,expected', [
    (.5, 0, (4024, 2648)), (.5, 6, (2648, 4024)),
    (1.25, 0, (5030, 1324)), (1., 5, (1324, 4024)),
])
def test_raw_non_square_pixels_match_developed_raster(aspect, flip, expected):
    from hoshicore.component.image_io import raw_rendered_size
    sizes = SimpleNamespace(width=4024, height=1324, pixel_aspect=aspect, flip=flip)
    assert raw_rendered_size(sizes) == expected
    assert raw_rendered_size(sizes, ignore_orientation=True) == (expected[::-1] if flip & 4 else expected)


def test_raw_file_stream_retry_uses_the_original_sensor_pixels(tmp_path, monkeypatch):
    from hoshicore.component import image_io
    path = tmp_path / '相机 星野.NEF'
    path.write_bytes(b'original')
    raw = MagicMock()
    raw.__enter__.return_value = raw
    raw.sizes = SimpleNamespace(width=2, height=1, flip=0)
    raw.postprocess.return_value = np.array([[[810, 410, 20], [310, 120, 302]]], dtype=np.uint16)
    opened = []

    def imread(source):
        if isinstance(source, str):
            raise image_io.rawpy.LibRawIOError(b"native path failed")
        assert source.read() == b'original'
        opened.append(source)
        return raw

    monkeypatch.setattr(image_io.rawpy, 'imread', imread)
    assert peek_shape(str(path)) == ((1, 2, 3), 2)
    np.testing.assert_array_equal(load_img(str(path)), raw.postprocess.return_value[..., ::-1])
    raw.extract_thumb.assert_not_called()
    assert len(opened) == 2 and all(f.closed for f in opened)


@pytest.mark.parametrize("dtype", [np.uint8, np.uint16])
@pytest.mark.parametrize("channels", [1, 3, 4])
def test_png_native_depth(tmp_path, dtype, channels):
    import cv2
    path = str(tmp_path / "stack.png")
    shape = (24, 32, channels) if channels > 1 else (24, 32)
    assert cv2.imwrite(path, np.full(shape, 42, dtype=dtype))
    assert peek_shape(path) == (shape, np.dtype(dtype).itemsize)


def test_workflow_image_pickers_include_camera_raw_variants():
    from pathlib import Path
    from hoshicore.component import utils
    required = set(utils.NIKON_RAW_SUFFIXES + utils.SONY_RAW_SUFFIXES)
    checked = 0
    for spec in (Path(utils.__file__).parents[1] / "dag").glob("*.ui.yaml"):
        for line in spec.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("accept:") and any(x in line for x in (".arw", ".nef")):
                options = line.split(":", 1)[1].strip().strip('"').split(",")
                assert required <= {s.strip().lstrip('.') for s in options}, spec
                checked += 1
    assert checked
