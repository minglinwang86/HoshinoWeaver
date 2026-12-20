from struct import pack
from unittest.mock import MagicMock, Mock

import pytest

from hoshicore.component import exif


def write_tiff_metadata(path):
    # IFD0 contains orientation, an EXIF IFD pointer, and an inline ICC payload.
    def entry(tag, dtype, value, count=1):
        payload = pack('<I', value) if isinstance(value, int) else value
        return pack('<HHI', tag, dtype, count) + payload

    path.write_bytes(b''.join((
        pack('<2sHI', b'II', 42, 8),
        pack('<H', 3), entry(274, 3, 1), entry(34665, 4, 50),
        entry(34675, 7, b'prof', count=4), pack('<I', 0),
        pack('<H', 2), entry(33434, 5, 80), entry(41987, 3, 0), pack('<I', 0),
        pack('<II', 8, 1),
    )))


@pytest.mark.parametrize('suffix', ['.DNG', '.ARW'])
def test_read_exif_tags_recovers_standard_fields_from_sony_dng(tmp_path, monkeypatch, suffix):
    path = tmp_path / f'sony{suffix}'
    write_tiff_metadata(path)
    error = RuntimeError('Directory Sony2 with 25665 entries considered invalid; not read.')
    monkeypatch.setattr(exif.pyexiv2, 'Image', Mock(side_effect=error))
    from_bytes = Mock(side_effect=error)
    monkeypatch.setattr(exif.pyexiv2, 'ImageData', from_bytes)
    tags = exif.CommonExifTags
    requested = iter((tags.Orientation, tags.ExposureTime, tags.WhiteBalance, tags.LensModel,
                      'Exif.Sony2.Quality'))

    recovered = exif.read_exif_tags(path, requested)

    if suffix == '.DNG':
        assert recovered == {tags.Orientation: '1', tags.ExposureTime: '8/1', tags.WhiteBalance: '0'}
        from_bytes.assert_not_called()
    else:
        assert recovered == {}
        from_bytes.assert_called_once()


def test_read_exif_data_recovers_exif_and_icc_from_one_tiff_open(tmp_path, monkeypatch):
    path = tmp_path / 'sony.dng'
    write_tiff_metadata(path)
    error = RuntimeError('Directory Sony2 with 25665 entries considered invalid; not read.')
    monkeypatch.setattr(exif.pyexiv2, 'Image', Mock(side_effect=error))
    tiff_open = Mock(wraps=exif.tifffile.TiffFile)
    monkeypatch.setattr(exif.tifffile, 'TiffFile', tiff_open)

    data = exif.read_exif_data(path)

    assert data.exif[exif.CommonExifTags.ExposureTime] == '8/1'
    assert data.exif[exif.CommonExifTags.WhiteBalance] == '0'
    assert data.colorprofile == b'prof'
    tiff_open.assert_called_once()


@pytest.mark.parametrize('failed', ['read_exif', 'read_icc'])
def test_read_exif_data_keeps_successful_payload_from_one_native_open(monkeypatch, failed):
    image = MagicMock()
    image.__enter__.return_value = image
    native_open = Mock(return_value=image)
    monkeypatch.setattr(exif.pyexiv2, 'Image', native_open)
    image.read_exif.return_value = {'Exif.Image.Model': 'Sony'}
    image.read_icc.return_value = b'profile'
    getattr(image, failed).side_effect = RuntimeError('parse failed')

    data = exif.read_exif_data('native.arw')

    assert data.exif == ({} if failed == 'read_exif' else {'Exif.Image.Model': 'Sony'})
    assert data.colorprofile == (b'' if failed == 'read_icc' else b'profile')
    native_open.assert_called_once()
    image.read_exif.assert_called_once()
    image.read_icc.assert_called_once()


def test_read_exif_data_keeps_native_icc_if_dng_exif_recovery_fails(tmp_path, monkeypatch):
    image = MagicMock()
    image.__enter__.return_value = image
    image.read_exif.side_effect = RuntimeError('Directory Sony2 with 25665 entries considered invalid; not read.')
    image.read_icc.return_value = b'profile'
    monkeypatch.setattr(exif.pyexiv2, 'Image', Mock(return_value=image))

    data = exif.read_exif_data(tmp_path / 'sony.dng')

    assert data.exif == {}
    assert data.colorprofile == b'profile'


@pytest.mark.parametrize('suffix', ['.ARW', '.NrW', '.NEF', '.sr2', '.srf', '.arq'])
def test_bad_raw_subimage_keeps_primary_exposure_and_orientation(tmp_path, monkeypatch, suffix):
    path = tmp_path / ('camera' + suffix)
    write_tiff_metadata(path)
    error = RuntimeError('Directory SubImage1 with 7520 entries considered invalid; not read.')
    monkeypatch.setattr(exif.pyexiv2, 'Image', Mock(side_effect=error))
    from_bytes = Mock(side_effect=error)
    monkeypatch.setattr(exif.pyexiv2, 'ImageData', from_bytes)
    tags = exif.CommonExifTags
    assert exif.read_exif_tags(path, (tags.Orientation, tags.ExposureTime)) == {
        tags.Orientation: '1', tags.ExposureTime: '8/1'}
    data = exif.read_exif_data(path)
    assert data.get_exif(tags.ExposureTime) == '8/1'
    assert data.colorprofile == b'prof'
    from_bytes.assert_not_called()


def test_raw_subimage_failure_does_not_invent_exif(tmp_path, monkeypatch):
    path = tmp_path / 'corrupt.ARW'
    path.write_bytes(b'Not TIFF')
    error = RuntimeError('Directory SubImage1 with 7520 entries considered invalid; not read.')
    monkeypatch.setattr(exif.pyexiv2, 'Image', Mock(side_effect=error))
    monkeypatch.setattr(exif.pyexiv2, 'ImageData', Mock(side_effect=error))
    assert exif.read_exif_data(path) is None


def test_exif_optional_without_native_library(tmp_path, monkeypatch):
    import numpy as np
    monkeypatch.setattr(exif, 'pyexiv2', None)
    assert exif.read_exif_data(tmp_path / 'a.NEF') is None
    data = np.array([1, 2, 3], np.uint8)
    assert exif.encode_exif_data(data, exif.ExifData({}, b'')) == data.tobytes()


@pytest.mark.parametrize('ext', ['tif', 'jpg', 'png'])
def test_raw_export_preserves_original_tags_without_double_rotation(tmp_path, monkeypatch, ext):
    import numpy as np
    from hoshicore.component.image_io import save_img
    tags = {'Exif.Image.Model': 'Camera', 'Exif.Image.Orientation': '6',
            'Exif.Image.ImageWidth': '160', 'Exif.Image.ImageLength': '120',
            'Exif.Photo.PixelXDimension': '48', 'Exif.Photo.PixelYDimension': '32'}
    with monkeypatch.context() as patch:
        native = MagicMock()
        native.__enter__.return_value = native
        native.read_exif.return_value = tags.copy()
        native.read_icc.return_value = b''
        patch.setattr(exif.pyexiv2, 'Image', Mock(return_value=native))
        source = exif.read_exif_data(tmp_path / 'portrait.ARW')
    path = tmp_path / ('portrait.' + ext)
    save_img(str(path), np.full((48, 32, 3), 100, np.uint8), exif=source)
    restored = exif.read_exif_data(path).exif
    assert restored['Exif.Image.Orientation'] == '1'
    assert restored['Exif.Photo.PixelXDimension'] == '32'
    assert restored['Exif.Photo.PixelYDimension'] == '48'
    assert source.exif == tags


@pytest.mark.parametrize('raw_source', [True, False])
def test_rendered_profile_is_only_inherited_for_rasters(raw_source):
    source = exif.ExifData({'Exif.Photo.ColorSpace': '1'}, b'preview ICC', raw_source)
    output = source.rendered_copy(64, 32)
    assert output.exif['Exif.Photo.ColorSpace'] == ('65535' if raw_source else '1')
    assert output.colorprofile == (b'' if raw_source else b'preview ICC')
    assert source.exif['Exif.Photo.ColorSpace'] == '1'
    assert source.colorprofile == b'preview ICC'
