"""Static order-0 Huffman coding.

Header: varint length + 256 x 5-bit code lengths (canonical code).
"""
from __future__ import annotations

import heapq
from collections import Counter

from lib.bitio import BitReader, BitWriter, get_varint, put_varint


def code_lengths(freq: Counter[int]) -> dict[int, int]:
    """Return the Huffman codeword length of every symbol in freq."""
    heap: list[tuple[int, int, tuple[int, ...]]] = [
        (f, i, (s,)) for i, (s, f) in enumerate(freq.items())
    ]
    heapq.heapify(heap)
    lengths = {s: 0 for s in freq}
    if len(heap) == 1:
        lengths[heap[0][2][0]] = 1
        return lengths
    cnt = len(heap)
    while len(heap) > 1:
        f1, _, a = heapq.heappop(heap)
        f2, _, b = heapq.heappop(heap)
        for s in a + b:
            lengths[s] += 1
        heapq.heappush(heap, (f1 + f2, cnt, a + b))
        cnt += 1
    return lengths


def canonical(lengths: dict[int, int]) -> dict[int, tuple[int, int]]:
    """Map code lengths to {symbol: (codeword, length)}.

    The decoder can rebuild the same code from the lengths alone.
    """
    code: dict[int, tuple[int, int]] = {}
    c = prev = 0
    for s, n in sorted(lengths.items(), key=lambda t: (t[1], t[0])):
        c <<= n - prev
        code[s] = (c, n)
        c += 1
        prev = n
    return code


def encode(data: bytes) -> bytes:
    """Compress data."""
    if not data:
        return put_varint(0)
    lengths = code_lengths(Counter(data))
    w = BitWriter()
    for s in range(256):
        w.bits(lengths.get(s, 0), 5)
    code = canonical(lengths)
    for x in data:
        w.bits(*code[x])
    return put_varint(len(data)) + w.done()


def decode(blob: bytes) -> bytes:
    """Decompress the output of encode."""
    n, pos = get_varint(blob)
    if n == 0:
        return b""
    r = BitReader(blob, pos)
    lengths = {s: k for s in range(256) for k in [r.bits(5)] if k}
    inv = {v: s for s, v in canonical(lengths).items()}
    out = bytearray()
    while len(out) < n:
        c = length = 0
        while (c, length) not in inv:
            c = (c << 1) | r.bit()
            length += 1
        out.append(inv[(c, length)])
    return bytes(out)
