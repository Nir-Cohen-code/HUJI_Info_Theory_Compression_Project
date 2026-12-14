"""Static order-0 Huffman. Header: varint length + 256 x 5-bit code lengths (canonical code)."""
import heapq
from collections import Counter

from lib.bitio import BitReader, BitWriter, get_varint, put_varint


def code_lengths(freq):
    heap = [(f, i, (s,)) for i, (s, f) in enumerate(freq.items())]
    heapq.heapify(heap)
    L = {s: 0 for s in freq}
    if len(heap) == 1:
        L[heap[0][2][0]] = 1
        return L
    cnt = len(heap)
    while len(heap) > 1:
        f1, _, a = heapq.heappop(heap)
        f2, _, b = heapq.heappop(heap)
        for s in a + b:
            L[s] += 1
        heapq.heappush(heap, (f1 + f2, cnt, a + b))
        cnt += 1
    return L


def canonical(L):
    """Code lengths -> {symbol: (codeword, length)}; decoder can rebuild it from lengths alone."""
    code, c, prev = {}, 0, 0
    for s, l in sorted(L.items(), key=lambda t: (t[1], t[0])):
        c <<= l - prev
        code[s] = (c, l)
        c += 1
        prev = l
    return code


def encode(data: bytes) -> bytes:
    if not data:
        return put_varint(0)
    L = code_lengths(Counter(data))
    w = BitWriter()
    for s in range(256):
        w.bits(L.get(s, 0), 5)
    code = canonical(L)
    for x in data:
        w.bits(*code[x])
    return put_varint(len(data)) + w.done()


def decode(blob: bytes) -> bytes:
    n, pos = get_varint(blob)
    if n == 0:
        return b""
    r = BitReader(blob, pos)
    L = {s: l for s in range(256) for l in [r.bits(5)] if l}
    inv = {v: s for s, v in canonical(L).items()}
    out = bytearray()
    while len(out) < n:
        c = l = 0
        while (c, l) not in inv:
            c = (c << 1) | r.bit()
            l += 1
        out.append(inv[(c, l)])
    return bytes(out)
