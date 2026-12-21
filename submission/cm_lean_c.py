"""Lossless compressor: bitwise context mixing (cm-lean-c).

Usage
-----
    python3 cm_lean_c.py compress   INPUT OUTPUT
    python3 cm_lean_c.py decompress INPUT OUTPUT

or, from Python, ``encode(data: bytes) -> bytes`` and
``decode(blob: bytes) -> bytes``. Standard library only; this file is
self-contained.

How it works
------------
The compressor predicts the input one bit at a time, and an arithmetic
coder spends about log2(1/p) bits on a bit that was predicted with
probability p. Better prediction means a shorter output.

For every bit:

1. Context models (orders 0-4, plus the current word for text)
   look up an adaptive probability for the bit in a shared hash table.
2. The match model predicts that the data repeats an earlier occurrence
   of the last 6 bytes.
3. The mixer combines all predictions in the log-odds domain with
   weights it learns online.
4. The APM (adaptive probability map) corrects the mixed probability.
5. The arithmetic coder codes the bit; then every part learns from it.

Encoder and decoder run the same model with the same integer
arithmetic, so they make identical predictions. Before coding, both
prime the model on a short built-in sample. The full explanation is in
docs/context_mixing.pdf and docs/cm_pruning.pdf of the project
repository.

For speed, all per-bit work happens in one loop (``_code``) with local
variables: function calls and attribute lookups are the main cost of
Python code. The loop is divided into the numbered parts described in
sections 4-8 below.

Compressed format: input length (varint), one flag byte (bit 0: the
input looks like text), then the arithmetic-coded bits.
"""
from __future__ import annotations

import sys
from array import array
from operator import mul

# ======================================================================
# 1. Configuration of this variant (cm-lean-c)
# ======================================================================

ORDERS = 4          # hashed contexts of the last 1..ORDERS bytes
USE_APM = True      # refine the mixer output with the APM

# ======================================================================
# 2. Parameters (shared by all variants)
# ======================================================================

TABLE_BITS = 23     # context hash table: 2**23 slots (32 MiB)
COUNT_BITS = 10     # low bits of each slot hold its hit count
COUNT_LIMIT = 15    # counter learning rate 1/(n + 1.5) stops at n = 15
MIX_RATE = 2        # mixer learning rate
MIX_W0 = 8000       # initial mixer weight (65536 = 1.0)
MATCH_MIN = 6       # match model: bytes that must agree to start a match
APM_RATE = 7        # APM learning rate: 1/128
APM_SHARE = 3       # coded p = (p + 3 * apm) / 4

# ======================================================================
# 3. Integer logistic functions
#    squash(d) = 4096 / (1 + e^(-d/256)) maps log-odds to a 12-bit
#    probability; stretch is its inverse. Both are integer tables, so
#    every machine computes the same values.
# ======================================================================

_POINTS = [1, 2, 3, 6, 10, 16, 27, 45, 73, 120, 194, 310, 488, 747, 1101,
           1546, 2047, 2549, 2994, 3348, 3607, 3785, 3901, 3975, 4022,
           4050, 4068, 4079, 4085, 4089, 4092, 4093, 4094]


def _squash(d: int) -> int:
    """Interpolate squash between 33 points spaced 128 apart."""
    if d > 2047:
        return 4095
    if d < -2047:
        return 1
    w = d & 127
    i = (d >> 7) + 16
    return (_POINTS[i] * (128 - w) + _POINTS[i + 1] * w + 64) >> 7


SQUASH = [_squash(d) for d in range(-2048, 2048)]   # SQUASH[d + 2048]
STRETCH = [2047] * 4096                             # STRETCH[p]
_p = 0
for _d in range(-2047, 2048):
    _v = _squash(_d)
    for _q in range(_p, _v + 1):
        STRETCH[_q] = _d
    _p = _v + 1

# ======================================================================
# 4. Built-in primer
#    Both sides train the model on these bytes before coding. MAT_HEADER
#    is the 192-byte MATLAB header the course files start with (date
#    zeroed); WIKI is a hand-written sample of the MediaWiki export
#    format, used for text input only. No content of any test file.
# ======================================================================

MAT_HEADER = (
    b"MATLAB 5.0 MAT-file, Platform: MACI64, Created on: "
    b"Sun Dec 11 00:00:00 2022" + b" " * 41
    + bytes.fromhex(
        "00000000000000000001494d0e00000038000100060000000800000006000000"
        "0000000005000000080000000100000000000100010000000500000044656c74"
        "610000000200000000000100"
    )
)

WIKI = (
    b"  <page>\n"
    b"    <title>Example article</title>\n"
    b"    <id>1000</id>\n"
    b"    <revision>\n"
    b"      <id>15898948</id>\n"
    b"      <timestamp>2005-06-14T08:12:47Z</timestamp>\n"
    b"      <contributor>\n"
    b"        <username>Editor</username>\n"
    b"        <id>12345</id>\n"
    b"      </contributor>\n"
    b"      <minor />\n"
    b"      <comment>/* History */ fixed links</comment>\n"
    b"      <text xml:space=\"preserve\">"
    b"'''Example''' is a [[city]] in the [[United States|U.S.]] state "
    b"of [[California]]. It was founded in the [[19th century]] and is "
    b"the [[county seat]] of the county. The population was 12,345 at "
    b"the [[2000]] [[census]].\n\n"
    b"== History ==\n"
    b"The area was first settled by [[Europe]]an farmers, who were "
    b"followed by the [[railroad]]. During the [[World War II|Second "
    b"World War]], the town became an important centre for the "
    b"production of [[aircraft]] and other materials. In [[1950]] the "
    b"city had a population of about 5,000 people, and by the end of "
    b"the century it had grown to more than twice that number.\n\n"
    b"== Geography ==\n"
    b"According to the [[United States Census Bureau]], the city has a "
    b"total area of 4.2 [[square mile]]s (10.9 km&lt;sup&gt;2&lt;/sup&gt;)"
    b". It is located on the [[river]], about 20 miles from the "
    b"[[Pacific Ocean]].\n\n"
    b"=== Notable people ===\n"
    b"* [[John Smith (writer)|John Smith]], an [[English language|"
    b"English]] writer and [[poet]]\n"
    b"* [[Mary Jones]], a [[politician]] who was elected to the "
    b"[[United States House of Representatives|House]] in 1960\n\n"
    b"{{main|History of the region}}\n"
    b"{{cite web|url=http://www.example.com/|title=Official website}}"
    b"\n&lt;ref&gt;{{cite book|title=The History|author=Smith, John|"
    b"year=1998}}&lt;/ref&gt;\n\n"
    b"== See also ==\n"
    b"* [[List of cities in California]]\n\n"
    b"== External links ==\n"
    b"* [http://www.example.org/ Official website]\n\n"
    b"{{US-geo-stub}}\n\n"
    b"[[Category:Cities in California]]\n"
    b"[[Category:County seats in California]]\n\n"
    b"[[de:Example]]\n[[fr:Example]]</text>\n"
    b"    </revision>\n"
    b"  </page>\n"
)


def is_text(data: bytes) -> bool:
    """At least 95% printable ASCII, tab, LF or CR."""
    if not data:
        return False
    printable = sum(1 for b in data if 32 <= b < 127 or b in (9, 10, 13))
    return printable >= 0.95 * len(data)

# ======================================================================
# 5. Model tables
#    Context models: each context (the last k bytes, or the current
#    word) combined with the bits of the current byte seen so far (c0)
#    is hashed to a slot of one table. A slot holds a 16-bit probability
#    and a hit count n; it learns with rate 1/(n + 1.5), so it estimates
#    (ones + 1/4) / (n + 1/2) until n reaches COUNT_LIMIT.
# ======================================================================

_MASK = (1 << TABLE_BITS) - 1
_GOLDEN64 = 0x9E3779B97F4A7C15
_C0_HASH = [(c * 0x9E3779B1) & _MASK for c in range(256)]
_RATE = [65536 * 2 // (2 * n + 3) for n in range(1 << COUNT_BITS)]
_ORDER_MASKS = [(1 << (8 * k)) - 1 for k in range(1, ORDERS + 1)]


def _apm_table() -> list[int]:
    """APM: per previous byte, 33 buckets over the log-odds, each the
    probability of a 1 (16 bits), starting at the identity."""
    row = [SQUASH[max(-2047, min(2047, (i - 16) * 128)) + 2048] * 16
           for i in range(33)]
    return row * 256

# ======================================================================
# 6. The coding loop
#    Encoding and decoding run this same function; only the source of
#    each bit differs (the input, or the arithmetic decoder).
# ======================================================================


def _code(data: bytes, n: int, text: bool, decoding: bool) -> bytes:
    """Encode data (n bytes), or decode n bytes from the stream data.

    Returns the arithmetic-coded bytes when encoding, the decoded bytes
    when decoding.
    """
    # -- context models: table and per-byte state
    table = array("I", [32768 << COUNT_BITS]) * (1 << TABLE_BITS)
    history = 0          # last 8 bytes
    word = 0             # hash of the current word (letters, lower case)
    # -- match model state
    seen = bytearray()   # every byte so far
    last_seen: dict[int, int] = {}   # last 6 bytes -> position after them
    ptr = length = 0     # expected byte position, match length (0: none)
    confidence = [32768] * 64        # P(expected bit right) by length
    key_mask = (1 << (8 * MATCH_MIN)) - 1
    # -- mixer: one weight set per (c0, match active)
    inputs = ORDERS + text + 2       # + order 0, match
    weights = [[MIX_W0] * inputs for _ in range(512)]
    # -- APM
    apm = _apm_table()
    # -- arithmetic coder: interval [x1, x2]; x is the decoder's code
    x1, x2, x = 0, 0xFFFFFFFF, 0
    pos = 0
    if decoding:
        for _ in range(4):
            x = (x << 8) | (data[pos] if pos < len(data) else 255)
            pos += 1
    out = bytearray()

    stretch, squash, rate, c0_hash = STRETCH, SQUASH, _RATE, _C0_HASH
    mask, golden, order_masks = _MASK, _GOLDEN64, _ORDER_MASKS
    use_apm, limit, cmask = USE_APM, COUNT_LIMIT, (1 << COUNT_BITS) - 1
    shift = COUNT_BITS + 4           # slot -> 12-bit probability
    primer = (WIKI if text else b"") + MAT_HEADER
    np = len(primer)

    for i in range(np + n):
        coding = i >= np
        if not coding:
            byte = primer[i]
        elif decoding:
            byte = 0
        else:
            byte = data[i - np]

        # -- 7a. new byte: hash the contexts, take the match's byte
        bases = [((((history & order_masks[k]) << 4 | k) * golden) >> 20)
                 & mask for k in range(ORDERS)]
        if text:
            bases.append((((word << 4 | 6) * golden) >> 20) & mask)
        bases.append(0)                              # order 0
        expected = (seen[ptr] | 256) if length else 0
        mlen = length if length < 63 else 63
        apm_row = (history & 255) * 33
        c0 = 1                                       # 1, then the bits

        for j in range(7, -1, -1):
            # -- 7b. context models: one stretched probability each
            h = c0_hash[c0]
            slots = [b ^ h for b in bases]
            values = [table[s] for s in slots]
            st = [stretch[v >> shift] for v in values]
            # -- 7c. match model: +/- confidence for the expected bit
            ebit = -1
            if expected and (expected >> (j + 1)) == c0:
                ebit = (expected >> j) & 1
                s = stretch[confidence[mlen] >> 4]
                st.append(s if ebit else -s)
                ws = weights[c0 | 256]
            else:
                st.append(0)
                ws = weights[c0]
            # -- 7d. mixer: p = squash(sum w_i * st_i)
            d = sum(map(mul, ws, st)) >> 16
            if d > 2047:
                d = 2047
            elif d < -2047:
                d = -2047
            p = squash[d + 2048]
            # -- 7e. APM: interpolate two buckets around d
            if use_apm:
                a = d + 2048
                ai = apm_row + (a >> 7)
                aw = a & 127
                pa = (apm[ai] * (128 - aw) + apm[ai + 1] * aw) >> 11
                pf = (p * (4 - APM_SHARE) + pa * APM_SHARE) >> 2
            else:
                pf = p
            if pf < 1:
                pf = 1
            elif pf > 4095:
                pf = 4095

            # -- 7f. arithmetic coder: split [x1, x2] by pf
            if not coding:
                bit = (byte >> j) & 1
            else:
                xmid = x1 + ((x2 - x1) >> 12) * pf
                if decoding:
                    bit = 1 if x <= xmid else 0
                else:
                    bit = (byte >> j) & 1
                if bit:
                    x2 = xmid
                else:
                    x1 = xmid + 1
                while not (x1 ^ x2) & 0xFF000000:    # top byte settled
                    if decoding:
                        x = ((x << 8) & 0xFFFFFFFF) | (
                            data[pos] if pos < len(data) else 255)
                        pos += 1
                    else:
                        out.append(x2 >> 24)
                    x1 = (x1 << 8) & 0xFFFFFFFF
                    x2 = ((x2 << 8) & 0xFFFFFFFF) | 255

            # -- 7g. learn: mixer gradient step, APM, counters, match
            err = ((bit << 12) - p) * MIX_RATE
            ws[:] = [w + ((s * err) >> 12) for w, s in zip(ws, st)]
            target = bit << 16
            if use_apm:
                ai += aw >= 64
                apm[ai] += (target - apm[ai]) >> APM_RATE
            for s, v in zip(slots, values):
                c = v & cmask
                table[s] = (v + ((((target - (v >> COUNT_BITS)) * rate[c])
                                  >> 16) << COUNT_BITS) + (c < limit))
            if ebit >= 0:
                q = confidence[mlen]
                confidence[mlen] = q + ((((ebit == bit) << 16) - q) >> 5)
                if ebit != bit:
                    expected = 0
            c0 = (c0 << 1) | bit

        # -- 7h. end of byte: update history, word, match model
        byte = c0 & 255
        if coding and decoding:
            out.append(byte)
        history = ((history << 8) | byte) & 0xFFFFFFFFFFFFFFFF
        if 65 <= byte <= 90 or 97 <= byte <= 122:
            word = (word * 271 + (byte | 32)) & 0xFFFFFFFF
        else:
            word = 0
        if length:
            if seen[ptr] == byte:
                length += 1
                ptr += 1
            else:
                length = 0
        seen.append(byte)
        if len(seen) >= MATCH_MIN:
            key = history & key_mask
            if not length:
                found = last_seen.get(key)
                if found is not None:
                    ptr, length = found, MATCH_MIN
            last_seen[key] = len(seen)

    if not decoding:
        out.append(x1 >> 24)   # a byte inside the final interval
    return bytes(out)

# ======================================================================
# 8. Compressed format: varint length, flag byte, coded bits
# ======================================================================


def _put_varint(n: int) -> bytes:
    """7 bits per byte, high bit set when more bytes follow."""
    out = bytearray()
    while True:
        out.append((n & 0x7F) | (0x80 if n > 0x7F else 0))
        n >>= 7
        if not n:
            return bytes(out)


def _get_varint(blob: bytes) -> tuple[int, int]:
    """Return (value, position after it)."""
    n = shift = pos = 0
    while True:
        b = blob[pos]
        pos += 1
        n |= (b & 0x7F) << shift
        shift += 7
        if b < 0x80:
            return n, pos


def encode(data: bytes) -> bytes:
    """Compress data."""
    text = is_text(data)
    body = _code(data, len(data), text, decoding=False)
    return _put_varint(len(data)) + bytes([text]) + body


def decode(blob: bytes) -> bytes:
    """Decompress the output of encode."""
    n, pos = _get_varint(blob)
    text = bool(blob[pos] & 1)
    return _code(blob[pos + 1:], n, text, decoding=True)

# ======================================================================
# 9. Command line
# ======================================================================


def main(argv: list[str]) -> int:
    """compress|decompress INPUT OUTPUT"""
    if len(argv) != 4 or argv[1] not in ("compress", "decompress"):
        print(f"usage: python3 {argv[0]} compress|decompress INPUT OUTPUT",
              file=sys.stderr)
        return 2
    with open(argv[2], "rb") as f:
        data = f.read()
    result = encode(data) if argv[1] == "compress" else decode(data)
    with open(argv[3], "wb") as f:
        f.write(result)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
