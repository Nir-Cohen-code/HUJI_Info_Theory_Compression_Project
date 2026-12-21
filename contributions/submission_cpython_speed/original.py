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

# ======================================================================
# 5. Context models
#    Each context (the last k bytes, or the current word), combined with
#    the bits of the current byte seen so far (c0), is hashed to a slot.
#    A slot holds a 16-bit probability and a hit count; it learns with
#    rate 1/(n + 1.5), i.e. it estimates (ones + 1/4) / (n + 1/2).
# ======================================================================

_MASK = (1 << TABLE_BITS) - 1
_GOLDEN64 = 0x9E3779B97F4A7C15
_C0_HASH = [(c * 0x9E3779B1) & _MASK for c in range(256)]
_RATE = [65536 * 2 // (2 * n + 3) for n in range(1 << COUNT_BITS)]


class ContextModels:
    """Hashed adaptive bit probabilities for several contexts."""

    def __init__(self, text: bool) -> None:
        self.text = text
        self.table = array("I", [32768 << COUNT_BITS]) * (1 << TABLE_BITS)
        self.bases: list[int] = []
        self.slots: list[int] = []
        self.values: list[int] = []

    def set_contexts(self, history: int, word: int) -> None:
        """At a byte boundary: hash orders 1-4 (and the word for text);
        order 0 has the constant base 0."""
        keys = [(history & 0xFF) << 4,
                (history & 0xFFFF) << 4 | 1,
                (history & 0xFFFFFF) << 4 | 2,
                (history & 0xFFFFFFFF) << 4 | 3]
        if self.text:
            keys.append(word << 4 | 6)
        self.bases = [((k * _GOLDEN64) >> 20) & _MASK for k in keys] + [0]

    def predict(self, c0: int) -> list[int]:
        """Stretched probability (log-odds) from every context."""
        h = _C0_HASH[c0]
        self.slots = [b ^ h for b in self.bases]
        table = self.table
        self.values = [table[s] for s in self.slots]
        shift = COUNT_BITS + 4
        return [STRETCH[v >> shift] for v in self.values]

    def update(self, bit: int) -> None:
        """Move every used slot towards the bit."""
        target = bit << 16
        cmask = (1 << COUNT_BITS) - 1
        table, rate = self.table, _RATE
        for s, v in zip(self.slots, self.values):
            n = v & cmask
            table[s] = (v + ((((target - (v >> COUNT_BITS)) * rate[n]) >> 16)
                             << COUNT_BITS) + (n < COUNT_LIMIT))

# ======================================================================
# 6. Match model
#    If the last MATCH_MIN bytes occurred before, expect the byte that
#    followed them. Its confidence is learned per match length.
# ======================================================================


class MatchModel:
    """Predict the next bit from the longest recent repeat."""

    def __init__(self) -> None:
        self.history = bytearray()
        self.last_seen: dict[int, int] = {}  # 6-byte key -> next position
        self.ptr = 0           # position of the expected byte
        self.length = 0        # current match length (0 = no match)
        self.expected = 0      # expected byte | 256, or 0 when silent
        self.confidence = [32768] * 64  # P(expected bit right), 16 bits
        self.ebit = -1         # expected bit, or -1 when silent

    def start_byte(self) -> None:
        """At a byte boundary: take the expected byte, if any."""
        self.expected = (self.history[self.ptr] | 256) if self.length else 0

    def predict(self, c0: int, j: int) -> int:
        """Stretched input for bit j: + for an expected 1, - for 0."""
        e = self.expected
        if e and (e >> (j + 1)) == c0:
            self.ebit = (e >> j) & 1
            s = STRETCH[self.confidence[min(self.length, 63)] >> 4]
            return s if self.ebit else -s
        self.ebit = -1
        return 0

    def update(self, bit: int) -> None:
        """Learn how often the expected bit is right; stop on a miss."""
        if self.ebit >= 0:
            i = min(self.length, 63)
            q = self.confidence[i]
            self.confidence[i] = q + ((((self.ebit == bit) << 16) - q) >> 5)
            if self.ebit != bit:
                self.expected = 0

    def end_byte(self, x: int, history: int) -> None:
        """Extend or end the match, then index the last 6 bytes."""
        if self.length:
            if self.history[self.ptr] == x:
                self.length += 1
                self.ptr += 1
            else:
                self.length = 0
        self.history.append(x)
        if len(self.history) >= MATCH_MIN:
            key = history & ((1 << (8 * MATCH_MIN)) - 1)
            if not self.length:
                found = self.last_seen.get(key)
                if found is not None:
                    self.ptr, self.length = found, MATCH_MIN
            self.last_seen[key] = len(self.history)

# ======================================================================
# 7. Mixer
#    p = squash(sum_i w_i * s_i): logistic regression on the models'
#    log-odds s_i. After each bit, w_i += rate * (bit - p) * s_i, a
#    gradient step on the code length. One weight set per (c0, match
#    active), so each situation learns its own trust in each model.
# ======================================================================


class Mixer:
    """Learned weighted sum of log-odds."""

    def __init__(self, inputs: int) -> None:
        self.weights = [[MIX_W0] * inputs for _ in range(512)]
        self.select = 0
        self.inputs: list[int] = []
        self.p = 2048

    def mix(self, inputs: list[int], select: int) -> tuple[int, int]:
        """Return (log-odds, probability) from the selected weights."""
        self.inputs, self.select = inputs, select
        w = self.weights[select]
        d = sum(a * b for a, b in zip(w, inputs)) >> 16
        d = max(-2047, min(2047, d))
        self.p = SQUASH[d + 2048]
        return d, self.p

    def update(self, bit: int) -> None:
        """Gradient step on the selected weight set."""
        err = ((bit << 12) - self.p) * MIX_RATE
        self.weights[self.select] = [
            w + ((s * err) >> 12)
            for w, s in zip(self.weights[self.select], self.inputs)]

# ======================================================================
# 8. APM (adaptive probability map)
#    Corrects the mixer's probability: for each previous byte, 33
#    buckets over the log-odds hold the observed probability of a 1.
# ======================================================================


class APM:
    """Calibrate a probability by previous byte and log-odds."""

    def __init__(self) -> None:
        row = [SQUASH[max(-2047, min(2047, (i - 16) * 128)) + 2048] * 16
               for i in range(33)]
        self.table = row * 256
        self.index = 0
        self.frac = 0

    def refine(self, d: int, prev_byte: int) -> int:
        """Interpolate between the two buckets around log-odds d."""
        a = d + 2048
        self.index = prev_byte * 33 + (a >> 7)
        self.frac = a & 127
        t, i, w = self.table, self.index, self.frac
        return (t[i] * (128 - w) + t[i + 1] * w) >> 11

    def update(self, bit: int) -> None:
        """Move the nearer bucket towards the bit."""
        i = self.index + (self.frac >= 64)
        self.table[i] += ((bit << 16) - self.table[i]) >> APM_RATE

# ======================================================================
# 9. Predictor: all parts together, one bit at a time
# ======================================================================


class Predictor:
    """P(next bit = 1) out of 4096, then learn the actual bit."""

    def __init__(self, text: bool) -> None:
        self.contexts = ContextModels(text)
        self.match = MatchModel()
        self.mixer = Mixer((5 if text else 4) + 2)  # + order 0, match
        self.apm = APM()
        self.history = 0   # last 8 bytes
        self.word = 0      # hash of the current word (letters, lower case)
        self.c0 = 1        # bits of the current byte, after a leading 1
        self.j = 7         # position of the next bit in the byte
        self.text = text
        self._start_byte()

    def _start_byte(self) -> None:
        self.contexts.set_contexts(self.history, self.word)
        self.match.start_byte()
        self.c0, self.j = 1, 7

    def predict(self) -> int:
        """Probability that the next bit is 1."""
        inputs = self.contexts.predict(self.c0)
        inputs.append(self.match.predict(self.c0, self.j))
        select = self.c0 | (self.match.ebit >= 0) << 8
        d, p = self.mixer.mix(inputs, select)
        pa = self.apm.refine(d, self.history & 255)
        return min(max((p * (4 - APM_SHARE) + pa * APM_SHARE) >> 2, 1), 4095)

    def update(self, bit: int) -> None:
        """Learn from the bit; at the end of a byte, move the contexts."""
        self.mixer.update(bit)
        self.apm.update(bit)
        self.contexts.update(bit)
        self.match.update(bit)
        self.c0 = (self.c0 << 1) | bit
        self.j -= 1
        if self.j < 0:
            x = self.c0 & 255
            self.history = ((self.history << 8) | x) & 0xFFFFFFFFFFFFFFFF
            if 65 <= x <= 90 or 97 <= x <= 122:
                self.word = (self.word * 271 + (x | 32)) & 0xFFFFFFFF
            else:
                self.word = 0
            self.match.end_byte(x, self.history)
            self._start_byte()


def _primed(text: bool) -> Predictor:
    """A predictor trained on the built-in primer."""
    model = Predictor(text)
    for x in (WIKI if text else b"") + MAT_HEADER:
        for j in range(7, -1, -1):
            model.predict()
            model.update((x >> j) & 1)
    return model

# ======================================================================
# 10. Compressed format: varint length, flag byte, coded bits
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
    model, coder = _primed(text), Encoder()
    for x in data:
        for j in range(7, -1, -1):
            bit = (x >> j) & 1
            coder.encode(bit, model.predict())
            model.update(bit)
    return _put_varint(len(data)) + bytes([text]) + coder.finish()


def decode(blob: bytes) -> bytes:
    """Decompress the output of encode."""
    n, pos = _get_varint(blob)
    text = bool(blob[pos] & 1)
    model, coder = _primed(text), Decoder(blob, pos + 1)
    out = bytearray()
    for _ in range(n):
        x = 0
        for _ in range(8):
            bit = coder.decode(model.predict())
            model.update(bit)
            x = (x << 1) | bit
        out.append(x)
    return bytes(out)

# ======================================================================
# 11. Command line
# ======================================================================


def main(argv: list[str]) -> int:
    """compress|decompress INPUT OUTPUT"""
    if len(argv) != 4 or argv[1] not in ("compress", "decompress"):
        print("usage: python3 cm_lean_c.py compress|decompress INPUT OUTPUT",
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
