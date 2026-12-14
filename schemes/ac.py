"""Adaptive order-k arithmetic coding.

One Fenwick count table per context of the k previous bytes.
"""
from __future__ import annotations

from lib.arith import Decoder, Encoder, Fenwick
from lib.bitio import get_varint, put_varint

VARIANTS = {"o0": {"order": 0}, "o1": {"order": 1}, "o2": {"order": 2}}


def encode(data: bytes, order: int = 1) -> bytes:
    """Compress data with an order-`order` context model."""
    e, h = Encoder(), 0
    models: dict[int, Fenwick] = {}
    mask = (1 << (8 * order)) - 1
    for x in data:
        m = models.get(h & mask)
        if m is None:
            m = models[h & mask] = Fenwick()
        e.encode(m.cum(x), m.cum(x + 1), m.tot)
        m.add(x, 1)
        h = (h << 8 | x) & mask
    return put_varint(len(data)) + e.finish()


def decode(blob: bytes, order: int = 1) -> bytes:
    """Decompress the output of encode with the same order."""
    n, pos = get_varint(blob)
    d, h = Decoder(blob, pos), 0
    models: dict[int, Fenwick] = {}
    mask = (1 << (8 * order)) - 1
    out = bytearray()
    for _ in range(n):
        m = models.get(h & mask)
        if m is None:
            m = models[h & mask] = Fenwick()
        x = m.find(d.target(m.tot))
        d.consume(m.cum(x), m.cum(x + 1), m.tot)
        m.add(x, 1)
        out.append(x)
        h = (h << 8 | x) & mask
    return bytes(out)
