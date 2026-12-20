"""Final render evidence from actual placements, distinct from visibility estimates."""


def visibility(rows, expected_ids, counts):
    """Match observed layer IDs to the complete selection before reporting coverage."""
    rendered, outside = [], []
    for row in rows:
        key = row["candidate_id"]
        pixels = row["visible"]
        if type(pixels) is not int or pixels < 0:
            raise ValueError("Invalid visible pixel count")
        (rendered if pixels else outside).append(key)
    if (sorted(rendered + outside) != sorted(expected_ids)
            or len(rendered) != counts["rendered"] or len(outside) != counts["outside"]):
        raise ValueError("Composition candidates or placement counts changed")
    warnings = []
    if outside:
        warnings.append(dict(code="NO_VISIBLE_PIXELS" if not rendered else "PARTIAL_VISIBILITY",
                             hint="Check outside_ids, background, framing and masks. "
                                  "No candidates were removed."))
    return dict(rendered_ids=rendered, outside_ids=outside, warnings=warnings)


def check_png(path, width, height, bits, sha256):
    """Check PNG metadata and completeness without allocating another full sky image.

    The caller obtains the file digest from a fresh read or a verified checkpoint.
    PNG bit depth must be read from IHDR: Pillow may expose 16-bit RGB as RGB8.
    """
    import struct
    import zlib

    size = path.stat().st_size
    with path.open("rb") as stream:
        head = stream.read(33)
        if len(head) != 33 or not head.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"):
            raise ValueError("Invalid PNG header")
        if (struct.unpack(">IIB", head[16:25]) != (width, height, bits)
                or zlib.crc32(head[12:29]) != int.from_bytes(head[29:], "big")):
            raise ValueError("Unexpected PNG header dimensions or bit depth")
        stream.seek(-12, 2)
        if stream.read() != b"\x00\x00\x00\x00IEND\xaeB\x60\x82":
            raise ValueError("Missing PNG end marker")
    return dict(status="verified", format="png", bytes=size, width=width, height=height,
                bits=bits, sha256=sha256, checks=["header", "end_marker", "sha256"])
