"""One chosen still, stored as pixels only. Validation needs no display libraries."""

import base64
import struct
import zlib


MAX_SOURCE = 16_000_000
WIDTH, HEIGHT = 1200, 760
_HEADER = struct.Struct(">4sHHB")
_MAGIC = b"FST1"
# Allow for the zlib wrapper and incompressible data at the maximum dimensions.
MAX_TEXT = 4 * ((_HEADER.size + WIDTH * HEIGHT * 4 + 2048 + 2) // 3)
_ERROR = "Invalid still image."


def _require(valid):
    if not valid:
        raise ValueError(_ERROR)


def _pack(width, height, channels, pixels):
    header = _HEADER.pack(_MAGIC, width, height, channels)
    return zlib.compress(header + pixels, 6)


def _read(value):
    _require(type(value) is str and 0 < len(value) <= MAX_TEXT and len(value) % 4 == 0)
    stream = base64.b64decode(value, validate=True)
    _require(base64.b64encode(stream).decode("ascii") == value)
    decoder = zlib.decompressobj()
    header = decoder.decompress(stream, _HEADER.size)
    magic, width, height, channels = _HEADER.unpack(header)
    _require(magic == _MAGIC and 0 < width <= WIDTH and 0 < height <= HEIGHT and channels in (3, 4))
    size = width * height * channels
    # A single extra byte detects overrun. Never flush an unfinished stream.
    pixels = decoder.decompress(decoder.unconsumed_tail, size + 1)
    _require(len(pixels) == size and decoder.eof and not decoder.unused_data and not decoder.unconsumed_tail)
    _require(stream == _pack(width, height, channels, pixels))
    return width, height, channels, pixels


def check(value):
    """Check the complete canonical stream, returning only its dimensions."""
    try:
        return _read(value)[:2]
    except Exception:
        raise ValueError(_ERROR) from None


def _library():
    import gi

    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf, GLib

    return GdkPixbuf, GLib


def _fit(w, h):
    if w <= WIDTH and h <= HEIGHT:
        return w, h
    if w * HEIGHT >= h * WIDTH:
        return WIDTH, max(1, (h * WIDTH + w // 2) // w)
    return max(1, (w * HEIGHT + h // 2) // h), HEIGHT


def encode(pixbuf):
    """Fit once with bilinear filtering. Never retain source options or row padding."""
    try:
        lib, _ = _library()
        _require(isinstance(pixbuf, lib.Pixbuf))
        w, h = pixbuf.get_width(), pixbuf.get_height()
        channels = pixbuf.get_n_channels()
        _require(
            w > 0
            and h > 0
            and w * h <= MAX_SOURCE
            and pixbuf.get_colorspace() == lib.Colorspace.RGB
            and pixbuf.get_bits_per_sample() == 8
            and channels == (4 if pixbuf.get_has_alpha() else 3)
        )
        stride = pixbuf.get_rowstride()
        _require(stride >= w * channels and (h - 1) * stride + w * channels <= 4 * MAX_SOURCE)
        width, height = _fit(w, h)
        if (width, height) != (w, h):
            pixbuf = pixbuf.scale_simple(width, height, lib.InterpType.BILINEAR)
        row = width * channels
        stride = pixbuf.get_rowstride()
        pixels = pixbuf.get_pixels()
        _require(stride >= row and len(pixels) >= (height - 1) * stride + row)
        # A subpixbuf's stride can include unrelated pixels from its parent.
        packed = b"".join(pixels[y * stride : y * stride + row] for y in range(height))
        return base64.b64encode(_pack(width, height, channels, packed)).decode("ascii")
    except Exception:
        raise ValueError(_ERROR) from None


def decode(value):
    """Create a fresh pixbuf from bounded packed pixels without an image loader."""
    try:
        width, height, channels, pixels = _read(value)
        lib, glib = _library()
        result = lib.Pixbuf.new_from_bytes(
            glib.Bytes.new(pixels), lib.Colorspace.RGB, channels == 4, 8, width, height, width * channels
        )
        _require(isinstance(result, lib.Pixbuf))
        return result
    except Exception:
        raise ValueError(_ERROR) from None
