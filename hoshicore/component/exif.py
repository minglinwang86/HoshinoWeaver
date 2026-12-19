"""
EXIF 元数据读写
"""
from contextlib import contextmanager
from dataclasses import dataclass
import os
import struct
from typing import Optional

# [原代码] 修改前：
# import pyexiv2
# from loguru import logger
# from numpy.typing import NDArray
# from .utils import SUPPORT_COLOR_SPACE, SOFTWARE_NAME, VERSION
# [修改后]
import tifffile

from loguru import logger
from numpy.typing import NDArray
from .utils import (NIKON_RAW_SUFFIXES, RAW_SUFFIX, SONY_RAW_SUFFIXES,
                    SUPPORT_COLOR_SPACE, SOFTWARE_NAME, VERSION)

try:
    import pyexiv2
except (ImportError, OSError) as _error:
    # The macOS wheels link against Homebrew inih/brotli/gettext. A missing
    # dylib must only disable EXIF/ICC, not prevent the application starting.
    pyexiv2 = None
    logger.warning(f"pyexiv2 is unavailable, EXIF/ICC is disabled: {_error}")

# FocalPlaneResolutionUnit: EXIF 标准定义
_RESOLUTION_UNIT_FACTORS = {
    "2": 25.4,  # inch → mm
    "3": 10.0,  # cm → mm
    "4": 1.0,  # mm
    "5": 0.001,  # μm → mm
}

_EXIF_MANU_BLACKLIST = {
    "makernote", "sony", "canon", "nikon", "fujifilm", "olympus", "panasonic",
    "minolta", "samsung", "subimage"
}


# 常用属性的简称和全称映射，方便编辑属性
class CommonExifTags:
    ImageWidth = "Exif.Image.ImageWidth"
    ImageLength = "Exif.Image.ImageLength"
    BitsPerSample = "Exif.Image.BitsPerSample"
    Orientation = "Exif.Image.Orientation"
    Make = "Exif.Image.Make"
    Model = "Exif.Image.Model"
    XResolution = "Exif.Image.XResolution"
    YResolution = "Exif.Image.YResolution"
    Software = "Exif.Image.Software"
    InterColorProfile = "Exif.Image.InterColorProfile"
    ExposureTime = "Exif.Photo.ExposureTime"
    FNumber = "Exif.Photo.FNumber"
    ISOSpeedRatings = "Exif.Photo.ISOSpeedRatings"
    ExifVersion = "Exif.Photo.ExifVersion"
    DateTimeOriginal = "Exif.Photo.DateTimeOriginal"
    DateTimeDigitized = "Exif.Photo.DateTimeDigitized"
    OffsetTime = "Exif.Photo.OffsetTime"
    FocalLength = "Exif.Photo.FocalLength"
    FocalLengthIn35mmFilm = "Exif.Photo.FocalLengthIn35mmFilm"
    FocalPlaneXResolution = "Exif.Photo.FocalPlaneXResolution"
    FocalPlaneYResolution = "Exif.Photo.FocalPlaneYResolution"
    FocalPlaneResolutionUnit = "Exif.Photo.FocalPlaneResolutionUnit"
    LensSpecification = "Exif.Photo.LensSpecification"
    LensModel = "Exif.Photo.LensModel"
    WhiteBalance = "Exif.Photo.WhiteBalance"


def _is_in_blacklist(key: str) -> bool:
    """判断EXIF属性是否在黑名单中，通常是一些制造商特有的属性。

    这些属性可能包含大量数据或不稳定。
    """
    key_lower = key.lower()
    for black in _EXIF_MANU_BLACKLIST:
        if black in key_lower:
            return True
    return False


@dataclass(slots=True)
class ExifData:
    exif: dict[str, str]
    colorprofile: bytes
    raw_source: bool = False

    def rendered_copy(self, width, height):
        """Keep source EXIF for alignment while describing the actual output raster."""
        tags = self.exif.copy()
        if self.raw_source:
            # LibRaw applies orientation during development. IFD0 dimensions
            # can describe an embedded thumbnail rather than sensor pixels.
            tags.update({CommonExifTags.Orientation: '1',
                         CommonExifTags.ImageWidth: str(width),
                         CommonExifTags.ImageLength: str(height),
                         'Exif.Photo.PixelXDimension': str(width),
                         'Exif.Photo.PixelYDimension': str(height)})
            # The camera preview profile does not describe the ProPhoto
            # primaries and transfer curve used by the RAW developer.
            tags['Exif.Photo.ColorSpace'] = '65535'
            return ExifData(tags, b'')
        return ExifData(tags, self.colorprofile)

    def __repr__(self) -> str:
        ret = "ExifData(\n"
        colorspace_str = get_color_profile(self.colorprofile)
        for (k, v) in self.exif.items():
            # 长度大于20的exif简化显示
            if len(v) > 20:
                ret += f"  {k}: {v[:10]}...{v[-10:]}\n"
            else:
                ret += f"  {k}: {v}\n"
        ret += f"  colorprofile: {colorspace_str}\n)"
        return ret

    def set_exif(self, key: str, value: str):
        """设置EXIF属性。
        
        Args:
            key (str): EXIF属性的名称。
            value (str): 要设置的属性值。
        """
        if not key in self.exif:
            logger.warning(f"Trying to set a new EXIF tag {key} that does "
                           "not exist in the original image.")
        self.exif[key] = value

    def get_exif(self, key: str):
        """获取EXIF属性值。
        
        Args:
            key (str): EXIF属性的名称。
        
        Returns:
            str: 对应属性的值，如果属性不存在则返回None。
        """
        return self.exif.get(key, None)


# [原代码] 修改前：
# def read_exif_data(fname: str):
#     """Load EXIF and icc_profile information of the given image file.
#
#     Args:
#         fname (str): /path/to/the/image.file
#
#     Returns:
#         Optional[ExifData]: ExifData that stores EXIF information.
#         When exception occurs, None will be returned instead.
#     """
#     try:
#         with open(fname, mode='rb') as f:
#             with pyexiv2.ImageData(f.read()) as image_data:
#                 # 基础信息
#                 exifdata = image_data.read_exif()
#                 colorprofile = image_data.read_icc()
#                 return ExifData(exif=exifdata, colorprofile=colorprofile)
#     except (ImportError, OSError) as e:
#         logger.error(
#             f"Failed to load EXIF data and colorprofile because: {e}.")
# [修改后]
@contextmanager
def _open_metadata(path):
    """Prefer native path I/O, with a Python file read if native open fails."""
    try:
        image = pyexiv2.Image(os.fsdecode(path), encoding='mbcs' if os.name == 'nt' else 'utf-8')
    except (UnicodeEncodeError, RuntimeError) as exc:
        # Reopening from bytes helps native path failures, not a rejected directory.
        if _invalid_raw_directory(path, exc):
            raise
        with open(path, 'rb') as stream:
            image = pyexiv2.ImageData(stream.read())
    with image:
        yield image


def _invalid_raw_directory(path, exc):
    """Recover standard TIFF fields only for known rejected secondary directories."""
    if not isinstance(exc, RuntimeError) or ' entries considered invalid' not in str(exc):
        return False
    suffix = os.path.splitext(os.fsdecode(path))[1][1:].lower()
    if suffix == 'dng':
        return 'Directory Sony2 with ' in str(exc)
    # E.g. an A100 ARW can have an invalid SubImage1 but intact capture EXIF.
    return (suffix in NIKON_RAW_SUFFIXES + SONY_RAW_SUFFIXES
            and 'Directory SubImage' in str(exc) and ' with ' in str(exc))


_TIFF_RATIONAL_TAGS = frozenset((
    CommonExifTags.XResolution, CommonExifTags.YResolution, CommonExifTags.ExposureTime,
    CommonExifTags.FNumber, CommonExifTags.FocalLength, CommonExifTags.FocalPlaneXResolution,
    CommonExifTags.FocalPlaneYResolution, CommonExifTags.LensSpecification,
    'Exif.Photo.ApertureValue', 'Exif.Photo.BrightnessValue', 'Exif.Photo.DigitalZoomRatio',
    'Exif.Photo.ExposureBiasValue', 'Exif.Photo.MaxApertureValue',
    'Exif.Photo.ShutterSpeedValue', 'Exif.Photo.SubjectDistance',
))

# Use portable capture and image fields when returning a fallback record for
# downstream export. Tag-specific callers can still request other TIFF fields.
_TIFF_STANDARD_TAGS = sorted(_TIFF_RATIONAL_TAGS | {
    value for value in vars(CommonExifTags).values()
    if isinstance(value, str) and value.startswith('Exif.')
    and value != CommonExifTags.InterColorProfile
} | {
    'Exif.Image.Artist', 'Exif.Image.Copyright', 'Exif.Image.DateTime',
    'Exif.Photo.OffsetTimeOriginal', 'Exif.Photo.OffsetTimeDigitized',
    'Exif.Photo.BodySerialNumber', 'Exif.Photo.PixelXDimension', 'Exif.Photo.PixelYDimension',
    'Exif.Photo.ExposureProgram', 'Exif.Photo.ColorSpace', 'Exif.Photo.Flash',
    'Exif.Photo.MeteringMode', 'Exif.Photo.ExposureMode',
})
_METADATA_ERRORS = (ImportError, OSError, RuntimeError, ValueError)
_TIFF_METADATA_ERRORS = (*_METADATA_ERRORS, IndexError, TypeError, struct.error)


def _read_tiff_exif_tags(root, tags):
    """Read TIFF directories without interpreting DNGPrivateData as a MakerNote."""
    result = {}
    photo = root['ExifTag'].value if 'ExifTag' in root else {}
    if not isinstance(photo, dict):
        photo = {}
    for key in tags:
        group, _, name = key.rpartition('.')
        if group == 'Exif.Image' and name in root:
            value = root[name].value
        elif group == 'Exif.Photo':
            value = photo.get(name)
        else:
            continue
        if isinstance(value, tuple) and all(isinstance(item, int) for item in value):
            if key in _TIFF_RATIONAL_TAGS and len(value) % 2 == 0:
                value = ' '.join(f'{num}/{den}' for num, den in zip(value[::2], value[1::2]))
            else:
                value = ' '.join(str(item) for item in value)
        if isinstance(value, (str, int, float)) and value != '':
            result[key] = str(value)
    return result


def _read_tiff_metadata(path, tags, include_icc):
    exif = None
    icc = b''
    try:
        with tifffile.TiffFile(os.fsdecode(path)) as image:
            root = image.pages[0].tags
            try:
                exif = _read_tiff_exif_tags(root, _TIFF_STANDARD_TAGS if tags is None else tags)
            except _TIFF_METADATA_ERRORS as exc:
                logger.debug(f'Cannot recover standard EXIF from {path}: {exc}')
            if include_icc:
                try:
                    profile = root.get(34675)  # TIFF InterColorProfile
                    value = profile.value if profile is not None else None
                    if isinstance(value, bytes):
                        icc = value
                except _TIFF_METADATA_ERRORS as exc:
                    logger.debug(f'Cannot recover ICC from {path}: {exc}')
    except _TIFF_METADATA_ERRORS as exc:
        logger.debug(f'Cannot read TIFF metadata from {path}: {exc}')
    return ExifData(exif or {}, icc) if exif is not None or icc else None


def _read_metadata(path, *, tags=None, include_icc=False):
    """Read both requested payloads from one open handle per backend."""
    if pyexiv2 is None:
        return None
    exif = None
    icc = b''
    recover_tiff = False
    try:
        with _open_metadata(path) as image:
            try:
                exif = image.read_exif()
            except _METADATA_ERRORS as exc:
                recover_tiff = _invalid_raw_directory(path, exc)
                logger.debug(f'Cannot read EXIF from {path}: {exc}')
            if include_icc:
                try:
                    icc = image.read_icc() or b''
                except _METADATA_ERRORS as exc:
                    logger.debug(f'Cannot read ICC from {path}: {exc}')
    except _METADATA_ERRORS as exc:
        recover_tiff = recover_tiff or _invalid_raw_directory(path, exc)
        logger.debug(f'Cannot open metadata from {path}: {exc}')
    if recover_tiff:
        recovered = _read_tiff_metadata(path, tags, include_icc)
        if recovered is not None:
            return ExifData(recovered.exif, recovered.colorprofile or icc)
    return ExifData(exif or {}, icc) if exif is not None or icc else None


def read_exif_data(fname: str) -> Optional[ExifData]:
    """Load EXIF and ICC, retaining either payload when the other fails."""
    path = os.fspath(fname)
    data = _read_metadata(path, include_icc=True)
    if data is not None:
        data.raw_source = os.path.splitext(os.fsdecode(path))[1][1:].lower() in RAW_SUFFIX
    return data


def read_exif_tags(fname, tags):
    """Read selected EXIF fields, recovering standard TIFF tags on known RAW directory errors."""
    tags = tuple(tags)
    data = _read_metadata(os.fspath(fname), tags=tags)
    exif = data.exif if data is not None else {}
    return {key: exif[key] for key in tags if exif.get(key)}


def encode_exif_data(buf: NDArray,
                     exifdata: ExifData,
                     skip_blacklist: bool = True) -> bytes:
    """Write EXIF and icc_profile information to the given image file.

    Args:
        fname (str): /path/to/the/image.file
        exifdata (dict): a dict that stores EXIF information.
        colorprofile (bytes): a byte string that stores the color profile.
    """
    if pyexiv2 is None:
        return buf.tobytes()
    exifdata.set_exif(CommonExifTags.Software, f"{SOFTWARE_NAME} V{VERSION}")
    colorprofile = exifdata.colorprofile
    if skip_blacklist:
        exif = {
            k: v
            for k, v in exifdata.exif.items() if not _is_in_blacklist(k)
        }
    else:
        exif = exifdata.exif
    with pyexiv2.ImageData(buf.tobytes()) as image_data:
        if colorprofile is not None and colorprofile != b"":
            image_data.modify_icc(colorprofile)
        if exif is not None and len(exif) > 0:
            image_data.modify_exif(exif)
        return image_data.get_bytes()


def get_color_profile(color_bstring):
    color_profile = color_bstring.decode("latin-1", errors="ignore")
    if not color_profile: return None
    for color_space in SUPPORT_COLOR_SPACE:
        if color_space in color_profile:
            return color_space
    return NotImplementedError(
        "Unsupported color space. For now only these color spaces are supported: %s"
        % SUPPORT_COLOR_SPACE)


def _parse_rational(value: str) -> Optional[float]:
    """解析 EXIF 有理数字符串 (如 "50/1", "4.5") 为 float。"""
    if value is None:
        return None
    value = value.strip()
    if "/" in value:
        parts = value.split("/")
        try:
            return float(parts[0]) / float(parts[1])
        except (ValueError, ZeroDivisionError):
            return None
    try:
        return float(value)
    except ValueError:
        return None
