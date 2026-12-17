"""Plain LZ77 triples (distance, length, next byte).

Distances and lengths are Elias-delta coded.
"""
from __future__ import annotations

from lib.bitio import BitReader, BitWriter, get_varint, put_varint

MIN_MATCH = 3
CHAIN = 256  # max candidates tried per position


def delta_write(w: BitWriter, k: int) -> None:
    """Elias-delta code k >= 1 in ~ log k + 2 log log k bits."""
    n = k.bit_length()
    nn = n.bit_length()
    w.bits(0, nn - 1)
    w.bits(n, nn)
    w.bits(k, n - 1)


def delta_read(r: BitReader) -> int:
    """Read one Elias-delta coded integer."""
    z = 0
    while r.bit() == 0:
        z += 1
    n = (1 << z) | r.bits(z)
    return (1 << (n - 1)) | r.bits(n - 1)


def encode(data: bytes) -> bytes:
    """Compress data."""
    w, size, i = BitWriter(), len(data), 0
    # hash chains over MIN_MATCH-byte keys
    head: dict[bytes, int] = {}
    prev = [-1] * size

    def insert(p: int) -> None:
        if p + MIN_MATCH <= size:
            key = data[p:p + MIN_MATCH]
            prev[p] = head.get(key, -1)
            head[key] = p

    while i < size:
        best_len = best_dist = 0
        if i + MIN_MATCH <= size:
            p, steps = head.get(data[i:i + MIN_MATCH], -1), 0
            while p >= 0 and steps < CHAIN:
                n = 0
                # stop one short of the end to leave room for 'next'
                while i + n < size - 1 and data[p + n] == data[i + n]:
                    n += 1
                if n > best_len:
                    best_len, best_dist = n, i - p
                p, steps = prev[p], steps + 1
        if best_len < MIN_MATCH:
            best_len = best_dist = 0
        delta_write(w, best_dist + 1)
        delta_write(w, best_len + 1)
        w.bits(data[i + best_len], 8)
        for q in range(i, i + best_len + 1):
            insert(q)
        i += best_len + 1
    return put_varint(size) + w.done()


def decode(blob: bytes) -> bytes:
    """Decompress the output of encode."""
    n, pos = get_varint(blob)
    r, out = BitReader(blob, pos), bytearray()
    while len(out) < n:
        dist = delta_read(r) - 1
        length = delta_read(r) - 1
        for _ in range(length):
            out.append(out[-dist])
        out.append(r.bits(8))
    return bytes(out)
