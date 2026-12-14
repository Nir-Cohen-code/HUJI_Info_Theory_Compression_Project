"""Adaptive order-k arithmetic coding: one Fenwick count table per context of the k previous bytes."""
from lib.arith import Decoder, Encoder, Fenwick
from lib.bitio import get_varint, put_varint

VARIANTS = {"o0": dict(order=0), "o1": dict(order=1), "o2": dict(order=2)}


def encode(data: bytes, order=1) -> bytes:
    e, models, h, mask = Encoder(), {}, 0, (1 << (8 * order)) - 1
    for x in data:
        m = models.get(h & mask)
        if m is None:
            m = models[h & mask] = Fenwick()
        e.encode(m.cum(x), m.cum(x + 1), m.tot)
        m.add(x, 1)
        h = (h << 8 | x) & mask
    return put_varint(len(data)) + e.finish()


def decode(blob: bytes, order=1) -> bytes:
    n, pos = get_varint(blob)
    d, models, h, mask = Decoder(blob, pos), {}, 0, (1 << (8 * order)) - 1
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
