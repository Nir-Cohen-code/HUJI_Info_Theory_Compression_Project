"""Universal wrapper: try every method, keep the shortest output.

As suggested at the end of the image survey: the first byte names the
method, so the choice costs one byte and the result is lossless for any
input, because the generic method always applies.

The first byte is one of::

    0  generic: order-1 arithmetic coding of all bytes
    1  image with the MED predictor (lib/image.py)
    2  image with the GAP predictor

Image layout: method, varint n, varint offset, varint width, then one
arithmetic stream holding the `offset` header bytes (order-1 model)
followed by the pixels.
"""
from __future__ import annotations

from lib.arith import Decoder, Encoder
from lib.bitio import get_varint, put_varint
from lib.image import decode_pixels, encode_pixels, find_layout
from lib.orderk import OrderK

GENERIC, IMAGE_MED, IMAGE_GAP = 0, 1, 2


def _generic(data: bytes) -> bytes:
    e, model = Encoder(), OrderK(1)
    for x in data:
        model.encode(e, x)
    return bytes([GENERIC]) + put_varint(len(data)) + e.finish()


def _image(data: bytes, offset: int, width: int, gap: bool) -> bytes:
    e, head = Encoder(), OrderK(1)
    for x in data[:offset]:
        head.encode(e, x)
    encode_pixels(e, data[offset:], width, gap)
    header = put_varint(len(data)) + put_varint(offset) + put_varint(width)
    return bytes([IMAGE_GAP if gap else IMAGE_MED]) + header + e.finish()


def encode(data: bytes) -> bytes:
    """Compress data with whichever method gives the shortest output."""
    candidates = [_generic(data)]
    layout = find_layout(data)
    if layout is not None:
        offset, width = layout
        candidates += [_image(data, offset, width, g) for g in (False, True)]
    return min(candidates, key=len)


def decode(blob: bytes) -> bytes:
    """Decompress the output of encode."""
    method = blob[0]
    n, pos = get_varint(blob, 1)
    if method == GENERIC:
        d, model = Decoder(blob, pos), OrderK(1)
        return bytes(model.decode(d) for _ in range(n))
    offset, pos = get_varint(blob, pos)
    width, pos = get_varint(blob, pos)
    d, head = Decoder(blob, pos), OrderK(1)
    out = bytearray(head.decode(d) for _ in range(offset))
    out += decode_pixels(d, n - offset, width, method == IMAGE_GAP)
    return bytes(out)
