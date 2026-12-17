"""Adaptive order-k arithmetic coding.

One Fenwick count table per context of the k previous bytes.
"""
from __future__ import annotations

from lib.arith import Decoder, Encoder
from lib.bitio import get_varint, put_varint
from lib.orderk import OrderK

VARIANTS = {"o0": {"order": 0}, "o1": {"order": 1}, "o2": {"order": 2}}


def encode(data: bytes, order: int = 1) -> bytes:
    """Compress data with an order-`order` context model.

    Output: order byte, varint length, AC body.
    """
    if not 0 <= order <= 255:
        raise ValueError("order must fit in one byte")
    e, model = Encoder(), OrderK(order)
    for x in data:
        model.encode(e, x)
    return bytes([order]) + put_varint(len(data)) + e.finish()


def decode(blob: bytes) -> bytes:
    """Decompress the output of encode, whatever its order."""
    order = blob[0]
    n, pos = get_varint(blob, 1)
    d, model = Decoder(blob, pos), OrderK(order)
    return bytes(model.decode(d) for _ in range(n))
