from base64 import b64encode
import os
from pathlib import Path
import struct
import tempfile
import zlib

import tautullby


LOGO_SIZE = 256
MAX_LOGO_BYTES = 64 * 1024
_PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'
_PNG_FORMATS = {0: (1, (1, 2, 4, 8, 16)), 2: (3, (8, 16)), 3: (1, (1, 2, 4, 8)),
                4: (2, (8, 16)), 6: (4, (8, 16))}
_ADAM7 = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
          (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))


def _logo_path():
    return Path(tautullby.DATA_DIR) / 'branding-logo.png'


def web_logo_url():
    if tautullby.DATA_DIR:
        try:
            version = _logo_path().stat().st_mtime_ns
        except FileNotFoundError:
            return ''
        return f'{tautullby.HTTP_ROOT}branding_logo?v={version}'
    return ''


def read_logo():
    if tautullby.DATA_DIR:
        try:
            return _logo_path().read_bytes()
        except FileNotFoundError:
            pass
    return b''


def newsletter_logo():
    png = read_logo()
    return 'data:image/png;base64,' + b64encode(png).decode('ascii') if png else ''


def save_logo(png):
    _validate_png(png)
    path = _logo_path()
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(png)
            file.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def reset_logo():
    _logo_path().unlink(missing_ok=True)


def _validate_png(png):
    if len(png) > MAX_LOGO_BYTES:
        raise ValueError(f'The logo must be {MAX_LOGO_BYTES:,} bytes or smaller.')

    invalid = ValueError('Choose a valid PNG image.')
    if len(png) < 33 or png[:16] != _PNG_SIGNATURE + b'\x00\x00\x00\x0dIHDR':
        raise invalid
    width, height, depth, color, compression, filtering, interlace = struct.unpack_from('>IIBBBBB', png, 16)
    if width != LOGO_SIZE or height != LOGO_SIZE:
        raise ValueError(f'The logo must be exactly {LOGO_SIZE} × {LOGO_SIZE} pixels.')
    channels, depths = _PNG_FORMATS.get(color, (0, ()))
    if depth not in depths or compression or filtering or interlace not in (0, 1):
        raise invalid

    offset = len(_PNG_SIGNATURE)
    compressed = bytearray()
    palette = False
    image_closed = False
    while offset + 12 <= len(png):
        length, kind = struct.unpack_from('>I4s', png, offset)
        data_end = offset + 8 + length
        if data_end + 4 > len(png):
            raise invalid
        crc, = struct.unpack_from('>I', png, data_end)
        if crc != zlib.crc32(png[offset + 4:data_end]):
            raise invalid
        payload = png[offset + 8:data_end]
        offset = data_end + 4
        if kind == b'IDAT':
            if image_closed or (color == 3 and not palette):
                raise invalid
            compressed.extend(payload)
        elif kind == b'IEND':
            if length or offset != len(png) or not compressed:
                raise invalid
            break
        else:
            image_closed = bool(compressed)
            if kind == b'PLTE':
                if palette or image_closed or length % 3 or not 0 < length <= 768 or color in (0, 4):
                    raise invalid
                palette = True
            elif kind[0] & 32 == 0 and (kind != b'IHDR' or offset != 33):
                raise invalid
    else:
        raise invalid

    # Check the complete zlib stream with an output limit derived from the PNG scanlines.
    passes = _ADAM7 if interlace else ((0, 0, 1, 1),)
    scanlines = []
    for x, y, x_step, y_step in passes:
        columns = (width - x + x_step - 1) // x_step
        rows = (height - y + y_step - 1) // y_step
        scanlines.extend([1 + (columns * channels * depth + 7) // 8] * rows)
    expected = sum(scanlines)
    try:
        decoder = zlib.decompressobj()
        pixels = decoder.decompress(compressed, expected + 1)
    except zlib.error:
        raise invalid from None
    if not decoder.eof or decoder.unused_data or len(pixels) != expected:
        raise invalid
    offset = 0
    for stride in scanlines:
        if pixels[offset] > 4:
            raise invalid
        offset += stride
