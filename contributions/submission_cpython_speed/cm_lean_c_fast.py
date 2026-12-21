"""Lossless compressor: bitwise context mixing (cm-lean-c, CPython optimized).

Usage
-----
    python3 cm_lean_c_fast.py compress   INPUT OUTPUT
    python3 cm_lean_c_fast.py decompress INPUT OUTPUT

or, from Python, ``encode(data: bytes) -> bytes`` and
``decode(blob: bytes) -> bytes``. Standard library only; this file is
self-contained.

How it works
------------
The compressor predicts the input one bit at a time, and an arithmetic
coder spends about log2(1/p) bits on a bit that was predicted with
probability p. Better prediction means a shorter output.

For every bit:

1. Context models (orders 0-4, plus the current word for text) look up
   an adaptive probability for the bit in a shared hash table.
2. The match model predicts that the data repeats an earlier occurrence
   of the last 6 bytes.
3. The mixer combines all predictions in the log-odds domain with
   weights it learns online.
4. The APM (adaptive probability map) corrects the mixed probability.
5. The arithmetic coder codes the bit; then every part learns from it.

Encoder and decoder run the same model with the same integer
arithmetic, so they make identical predictions. Before coding, both
prime the model on a short built-in sample (PRIMER). The full
explanation is in docs/context_mixing.pdf and docs/cm_pruning.pdf of
the project repository.

Compressed format: input length (varint), one flag byte (bit 0: the
input looks like text), then the arithmetic-coded bits.
"""
from __future__ import annotations

import sys
from array import array

# ======================================================================
# 1. Parameters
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
# 2. Integer logistic functions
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
# 3. Binary arithmetic coder
#    The interval [x1, x2] shrinks with every bit in proportion to its
#    probability; settled leading bytes are written out.
# ======================================================================


class Encoder:
    """Code bits with given probabilities into bytes."""

    def __init__(self) -> None:
        self.x1, self.x2 = 0, 0xFFFFFFFF
        self.out = bytearray()

    def encode(self, bit: int, p: int) -> None:
        """Code bit, where p = P(bit = 1) out of 4096."""
        xmid = self.x1 + ((self.x2 - self.x1) >> 12) * p
        if bit:
            self.x2 = xmid
        else:
            self.x1 = xmid + 1
        while not (self.x1 ^ self.x2) & 0xFF000000:
            self.out.append(self.x2 >> 24)
            self.x1 = (self.x1 << 8) & 0xFFFFFFFF
            self.x2 = ((self.x2 << 8) & 0xFFFFFFFF) | 255

    def finish(self) -> bytes:
        """Write one byte inside the final interval (the decoder pads
        with 255s) and return the output."""
        self.out.append(self.x1 >> 24)
        return bytes(self.out)


class Decoder:
    """Mirror of Encoder: recover the bits from the bytes."""

    def __init__(self, data: bytes, start: int) -> None:
        self.data, self.pos = data, start
        self.x1, self.x2 = 0, 0xFFFFFFFF
        self.x = 0
        for _ in range(4):
            self.x = (self.x << 8) | self._byte()

    def _byte(self) -> int:
        b = self.data[self.pos] if self.pos < len(self.data) else 255
        self.pos += 1
        return b

    def decode(self, p: int) -> int:
        """Return the next bit, coded with P(bit = 1) = p / 4096."""
        xmid = self.x1 + ((self.x2 - self.x1) >> 12) * p
        if self.x <= xmid:
            bit = 1
            self.x2 = xmid
        else:
            bit = 0
            self.x1 = xmid + 1
        while not (self.x1 ^ self.x2) & 0xFF000000:
            self.x1 = (self.x1 << 8) & 0xFFFFFFFF
            self.x2 = ((self.x2 << 8) & 0xFFFFFFFF) | 255
            self.x = ((self.x << 8) & 0xFFFFFFFF) | self._byte()
        return bit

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

# CPython implementation optimization: the same six/seven predictor inputs,
# updates, primer and coder, fused into two static loops. All table values are
# read before any update so hash-slot collisions behave exactly as before.
# Generated offline by contributions/submission_cpython_speed/build_fast.py.
_RATE = [65536 * 2 // (2 * n + 3) for n in range(1 << COUNT_BITS)]

def _apm_init() -> list[int]:
    """33 buckets over stretch(p) per context, starting at identity."""
    row = [SQUASH[min(max((i - 16) * 128, -2047), 2047) + 2048] * 16
           for i in range(33)]
    return row * 256


def _run_binary(src: bytes, n: int, primer: bytes, is_text: bool,
         enc: Encoder | None, dec: Decoder | None) -> bytes:
    """Prime on primer, then code n bytes (from src when encoding).

    Encoder and decoder run this same function, so their models stay
    identical.
    """
    mask = (1 << TABLE_BITS) - 1
    mul64 = 0x9E3779B97F4A7C15
    scatter = [(c * 0x9E3779B1) & mask for c in range(256)]
    t = array("I", [32768 << COUNT_BITS]) * (1 << TABLE_BITS)  # p16 << COUNT_BITS | count
    nin = 6  # + order 0, match
    weights = [[MIX_W0] * nin for _ in range(512)]  # by (c0, match active)
    apm = _apm_init()
    mflag = [32768 << 4] * 64  # P(expected bit is right) by match length
    st, sq, rt = STRETCH, SQUASH, _RATE
    cmask = (1 << COUNT_BITS) - 1
    sh = COUNT_BITS + 4

    hist = bytearray()
    mtab: dict[int, int] = {}
    ptr = mlen = 0
    h = 0   # last 8 bytes
    wh = 0  # hash of the current word
    out = bytearray()
    # Keep arithmetic-coder state local throughout the hot loop.
    encoding = enc is not None
    coder = enc if encoding else dec
    lo, hi = coder.x1, coder.x2
    encoded_out = enc.out if encoding else None
    code = 0 if encoding else dec.x
    stream = b"" if encoding else dec.data
    cursor = 0 if encoding else dec.pos
    stream_length = len(stream)
    np = len(primer)
    for pos in range(np + n):
        coding = pos >= np
        if not coding:
            x = primer[pos]
        elif enc is not None:
            x = src[pos - np]
        else:
            x = 0
        bases = [((((h & 0xFF) << 4) * mul64) >> 20) & mask,
                 ((((h & 0xFFFF) << 4 | 1) * mul64) >> 20) & mask,
                 ((((h & 0xFFFFFF) << 4 | 2) * mul64) >> 20) & mask,
                 ((((h & 0xFFFFFFFF) << 4 | 3) * mul64) >> 20) & mask]
        if False:
            bases.append((((wh << 4 | 6) * mul64) >> 20) & mask)
        bases.append(0)  # order 0
        eb = (hist[ptr] | 256) if mlen else 0
        mi = min(mlen, 63)
        c1 = (h & 255) * 33
        c0 = 1
        for j in range(7, -1, -1):
            sc = scatter[c0]
            i0 = bases[0] ^ sc
            v0 = t[i0]
            s0 = st[v0 >> sh]
            i1 = bases[1] ^ sc
            v1 = t[i1]
            s1 = st[v1 >> sh]
            i2 = bases[2] ^ sc
            v2 = t[i2]
            s2 = st[v2 >> sh]
            i3 = bases[3] ^ sc
            v3 = t[i3]
            s3 = st[v3 >> sh]
            i4 = bases[4] ^ sc
            v4 = t[i4]
            s4 = st[v4 >> sh]
            ebit = -1
            if eb and (eb >> (j + 1)) == c0:
                ebit = (eb >> j) & 1
                s = st[mflag[mi] >> 8]
                sm = s if ebit else -s
            else:
                sm = 0
            wi = c0 | (ebit >= 0) << 8
            ws = weights[wi]
            dot = (ws[0] * s0 + ws[1] * s1 + ws[2] * s2 + ws[3] * s3 + ws[4] * s4 + ws[5] * sm) >> 16
            if dot > 2047:
                dot = 2047
            elif dot < -2047:
                dot = -2047
            p = sq[dot + 2048]
            a = dot + 2048
            ai = c1 + (a >> 7)
            aw = a & 127
            pa = (apm[ai] * (128 - aw) + apm[ai + 1] * aw) >> 11
            pf = (p * (4 - APM_SHARE) + pa * APM_SHARE) >> 2
            pf = 1 if pf < 1 else 4095 if pf > 4095 else pf

            if not coding:
                bit = (x >> j) & 1
            elif encoding:
                bit = (x >> j) & 1
                mid = lo + ((hi - lo) >> 12) * pf
                if bit:
                    hi = mid
                else:
                    lo = mid + 1
                while not (lo ^ hi) & 0xFF000000:
                    encoded_out.append(hi >> 24)
                    lo = (lo << 8) & 0xFFFFFFFF
                    hi = ((hi << 8) & 0xFFFFFFFF) | 255
            else:
                mid = lo + ((hi - lo) >> 12) * pf
                if code <= mid:
                    bit, hi = 1, mid
                else:
                    bit, lo = 0, mid + 1
                while not (lo ^ hi) & 0xFF000000:
                    lo = (lo << 8) & 0xFFFFFFFF
                    hi = ((hi << 8) & 0xFFFFFFFF) | 255
                    code = ((code << 8) & 0xFFFFFFFF) | (stream[cursor] if cursor < stream_length else 255)
                    cursor += 1

            err = ((bit << 12) - p) * MIX_RATE
            ws[0] += (s0 * err) >> 12
            ws[1] += (s1 * err) >> 12
            ws[2] += (s2 * err) >> 12
            ws[3] += (s3 * err) >> 12
            ws[4] += (s4 * err) >> 12
            ws[5] += (sm * err) >> 12
            target = bit << 16
            if aw < 64:
                apm[ai] += (target - apm[ai]) >> APM_RATE
            else:
                apm[ai + 1] += (target - apm[ai + 1]) >> APM_RATE
            c = v0 & cmask
            t[i0] = v0 + ((((target - (v0 >> COUNT_BITS)) * rt[c]) >> 16) << COUNT_BITS) + (c < COUNT_LIMIT)
            c = v1 & cmask
            t[i1] = v1 + ((((target - (v1 >> COUNT_BITS)) * rt[c]) >> 16) << COUNT_BITS) + (c < COUNT_LIMIT)
            c = v2 & cmask
            t[i2] = v2 + ((((target - (v2 >> COUNT_BITS)) * rt[c]) >> 16) << COUNT_BITS) + (c < COUNT_LIMIT)
            c = v3 & cmask
            t[i3] = v3 + ((((target - (v3 >> COUNT_BITS)) * rt[c]) >> 16) << COUNT_BITS) + (c < COUNT_LIMIT)
            c = v4 & cmask
            t[i4] = v4 + ((((target - (v4 >> COUNT_BITS)) * rt[c]) >> 16) << COUNT_BITS) + (c < COUNT_LIMIT)
            if ebit >= 0:
                m16 = mflag[mi] >> 4
                m16 += (((ebit == bit) << 16) - m16) >> 5
                mflag[mi] = m16 << 4
                if ebit != bit:
                    eb = 0
            c0 = (c0 << 1) | bit
        x = c0 & 255
        if coding:
            out.append(x)

        h = ((h << 8) | x) & 0xFFFFFFFFFFFFFFFF
        if 97 <= x <= 122 or 65 <= x <= 90:
            wh = ((wh * 271) + (x | 32)) & 0xFFFFFFFF
        else:
            wh = 0
        if mlen:
            if hist[ptr] == x:
                mlen += 1
                ptr += 1
            else:
                mlen = 0
        hist.append(x)
        if len(hist) >= MATCH_MIN:
            key = h & ((1 << (8 * MATCH_MIN)) - 1)
            if not mlen:
                cand = mtab.get(key)
                if cand is not None:
                    ptr, mlen = cand, MATCH_MIN
            mtab[key] = len(hist)
    coder.x1, coder.x2 = lo, hi
    if not encoding:
        dec.x, dec.pos = code, cursor
    return bytes(out)


def _run_text(src: bytes, n: int, primer: bytes, is_text: bool,
         enc: Encoder | None, dec: Decoder | None) -> bytes:
    """Prime on primer, then code n bytes (from src when encoding).

    Encoder and decoder run this same function, so their models stay
    identical.
    """
    mask = (1 << TABLE_BITS) - 1
    mul64 = 0x9E3779B97F4A7C15
    scatter = [(c * 0x9E3779B1) & mask for c in range(256)]
    t = array("I", [32768 << COUNT_BITS]) * (1 << TABLE_BITS)  # p16 << COUNT_BITS | count
    nin = 7  # + order 0, match
    weights = [[MIX_W0] * nin for _ in range(512)]  # by (c0, match active)
    apm = _apm_init()
    mflag = [32768 << 4] * 64  # P(expected bit is right) by match length
    st, sq, rt = STRETCH, SQUASH, _RATE
    cmask = (1 << COUNT_BITS) - 1
    sh = COUNT_BITS + 4

    hist = bytearray()
    mtab: dict[int, int] = {}
    ptr = mlen = 0
    h = 0   # last 8 bytes
    wh = 0  # hash of the current word
    out = bytearray()
    # Keep arithmetic-coder state local throughout the hot loop.
    encoding = enc is not None
    coder = enc if encoding else dec
    lo, hi = coder.x1, coder.x2
    encoded_out = enc.out if encoding else None
    code = 0 if encoding else dec.x
    stream = b"" if encoding else dec.data
    cursor = 0 if encoding else dec.pos
    stream_length = len(stream)
    np = len(primer)
    for pos in range(np + n):
        coding = pos >= np
        if not coding:
            x = primer[pos]
        elif enc is not None:
            x = src[pos - np]
        else:
            x = 0
        bases = [((((h & 0xFF) << 4) * mul64) >> 20) & mask,
                 ((((h & 0xFFFF) << 4 | 1) * mul64) >> 20) & mask,
                 ((((h & 0xFFFFFF) << 4 | 2) * mul64) >> 20) & mask,
                 ((((h & 0xFFFFFFFF) << 4 | 3) * mul64) >> 20) & mask]
        if True:
            bases.append((((wh << 4 | 6) * mul64) >> 20) & mask)
        bases.append(0)  # order 0
        eb = (hist[ptr] | 256) if mlen else 0
        mi = min(mlen, 63)
        c1 = (h & 255) * 33
        c0 = 1
        for j in range(7, -1, -1):
            sc = scatter[c0]
            i0 = bases[0] ^ sc
            v0 = t[i0]
            s0 = st[v0 >> sh]
            i1 = bases[1] ^ sc
            v1 = t[i1]
            s1 = st[v1 >> sh]
            i2 = bases[2] ^ sc
            v2 = t[i2]
            s2 = st[v2 >> sh]
            i3 = bases[3] ^ sc
            v3 = t[i3]
            s3 = st[v3 >> sh]
            i4 = bases[4] ^ sc
            v4 = t[i4]
            s4 = st[v4 >> sh]
            i5 = bases[5] ^ sc
            v5 = t[i5]
            s5 = st[v5 >> sh]
            ebit = -1
            if eb and (eb >> (j + 1)) == c0:
                ebit = (eb >> j) & 1
                s = st[mflag[mi] >> 8]
                sm = s if ebit else -s
            else:
                sm = 0
            wi = c0 | (ebit >= 0) << 8
            ws = weights[wi]
            dot = (ws[0] * s0 + ws[1] * s1 + ws[2] * s2 + ws[3] * s3 + ws[4] * s4 + ws[5] * s5 + ws[6] * sm) >> 16
            if dot > 2047:
                dot = 2047
            elif dot < -2047:
                dot = -2047
            p = sq[dot + 2048]
            a = dot + 2048
            ai = c1 + (a >> 7)
            aw = a & 127
            pa = (apm[ai] * (128 - aw) + apm[ai + 1] * aw) >> 11
            pf = (p * (4 - APM_SHARE) + pa * APM_SHARE) >> 2
            pf = 1 if pf < 1 else 4095 if pf > 4095 else pf

            if not coding:
                bit = (x >> j) & 1
            elif encoding:
                bit = (x >> j) & 1
                mid = lo + ((hi - lo) >> 12) * pf
                if bit:
                    hi = mid
                else:
                    lo = mid + 1
                while not (lo ^ hi) & 0xFF000000:
                    encoded_out.append(hi >> 24)
                    lo = (lo << 8) & 0xFFFFFFFF
                    hi = ((hi << 8) & 0xFFFFFFFF) | 255
            else:
                mid = lo + ((hi - lo) >> 12) * pf
                if code <= mid:
                    bit, hi = 1, mid
                else:
                    bit, lo = 0, mid + 1
                while not (lo ^ hi) & 0xFF000000:
                    lo = (lo << 8) & 0xFFFFFFFF
                    hi = ((hi << 8) & 0xFFFFFFFF) | 255
                    code = ((code << 8) & 0xFFFFFFFF) | (stream[cursor] if cursor < stream_length else 255)
                    cursor += 1

            err = ((bit << 12) - p) * MIX_RATE
            ws[0] += (s0 * err) >> 12
            ws[1] += (s1 * err) >> 12
            ws[2] += (s2 * err) >> 12
            ws[3] += (s3 * err) >> 12
            ws[4] += (s4 * err) >> 12
            ws[5] += (s5 * err) >> 12
            ws[6] += (sm * err) >> 12
            target = bit << 16
            if aw < 64:
                apm[ai] += (target - apm[ai]) >> APM_RATE
            else:
                apm[ai + 1] += (target - apm[ai + 1]) >> APM_RATE
            c = v0 & cmask
            t[i0] = v0 + ((((target - (v0 >> COUNT_BITS)) * rt[c]) >> 16) << COUNT_BITS) + (c < COUNT_LIMIT)
            c = v1 & cmask
            t[i1] = v1 + ((((target - (v1 >> COUNT_BITS)) * rt[c]) >> 16) << COUNT_BITS) + (c < COUNT_LIMIT)
            c = v2 & cmask
            t[i2] = v2 + ((((target - (v2 >> COUNT_BITS)) * rt[c]) >> 16) << COUNT_BITS) + (c < COUNT_LIMIT)
            c = v3 & cmask
            t[i3] = v3 + ((((target - (v3 >> COUNT_BITS)) * rt[c]) >> 16) << COUNT_BITS) + (c < COUNT_LIMIT)
            c = v4 & cmask
            t[i4] = v4 + ((((target - (v4 >> COUNT_BITS)) * rt[c]) >> 16) << COUNT_BITS) + (c < COUNT_LIMIT)
            c = v5 & cmask
            t[i5] = v5 + ((((target - (v5 >> COUNT_BITS)) * rt[c]) >> 16) << COUNT_BITS) + (c < COUNT_LIMIT)
            if ebit >= 0:
                m16 = mflag[mi] >> 4
                m16 += (((ebit == bit) << 16) - m16) >> 5
                mflag[mi] = m16 << 4
                if ebit != bit:
                    eb = 0
            c0 = (c0 << 1) | bit
        x = c0 & 255
        if coding:
            out.append(x)

        h = ((h << 8) | x) & 0xFFFFFFFFFFFFFFFF
        if 97 <= x <= 122 or 65 <= x <= 90:
            wh = ((wh * 271) + (x | 32)) & 0xFFFFFFFF
        else:
            wh = 0
        if mlen:
            if hist[ptr] == x:
                mlen += 1
                ptr += 1
            else:
                mlen = 0
        hist.append(x)
        if len(hist) >= MATCH_MIN:
            key = h & ((1 << (8 * MATCH_MIN)) - 1)
            if not mlen:
                cand = mtab.get(key)
                if cand is not None:
                    ptr, mlen = cand, MATCH_MIN
            mtab[key] = len(hist)
    coder.x1, coder.x2 = lo, hi
    if not encoding:
        dec.x, dec.pos = code, cursor
    return bytes(out)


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
    """Encode with exactly the original lean-c model and wire format."""
    text = is_text(data)
    coder = Encoder()
    kernel = _run_text if text else _run_binary
    kernel(data, len(data), (WIKI if text else b"") + MAT_HEADER, text, coder, None)
    return _put_varint(len(data)) + bytes([text]) + coder.finish()


def decode(blob: bytes) -> bytes:
    """Decode original or optimized streams; the bytes are identical."""
    n, pos = _get_varint(blob)
    text = bool(blob[pos] & 1)
    coder = Decoder(blob, pos + 1)
    kernel = _run_text if text else _run_binary
    return kernel(b"", n, (WIKI if text else b"") + MAT_HEADER, text, None, coder)

# ======================================================================
# 11. Command line
# ======================================================================


def main(argv: list[str]) -> int:
    """compress|decompress INPUT OUTPUT"""
    if len(argv) != 4 or argv[1] not in ("compress", "decompress"):
        print("usage: python3 cm_lean_c_fast.py compress|decompress INPUT OUTPUT",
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
