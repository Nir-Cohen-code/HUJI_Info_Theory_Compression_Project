"""Adaptive order-k arithmetic coding.

One Fenwick count table per context of the k previous bytes.
"""
from __future__ import annotations

from lib.arith import Decoder, Encoder
from lib.bitio import get_varint, put_varint
from lib.orderk import OrderK

VARIANTS = {"o0": {"order": 0}, "o1": {"order": 1}, "o2": {"order": 2}}


def encode(data: bytes, order: int = 1) -> bytes:
    """Compress data with an order-`order` context model."""
    e, model = Encoder(), OrderK(order)
    for x in data:
        model.encode(e, x)
    return put_varint(len(data)) + e.finish()


def decode(blob: bytes, order: int = 1) -> bytes:
    """Decompress the output of encode with the same order."""
    n, pos = get_varint(blob)
    d, model = Decoder(blob, pos), OrderK(order)
    return bytes(model.decode(d) for _ in range(n))
