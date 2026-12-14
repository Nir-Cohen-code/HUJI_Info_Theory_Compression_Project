"""Integer arithmetic coder (Witten-Neal-Cleary) and adaptive counts.

A compressor = MODEL + CODER.

* The model predicts the next symbol: it gives the coder the symbol's
  slice [low, high) of a total count `total`, i.e. probability
  (high - low) / total.
* The coder turns that into ~ -log2((high - low) / total) bits.

The coder never changes, so schemes only write models. Encoder and
decoder must feed the coder the exact same (low, high, total) sequence,
so the model must be updated identically on both sides.

Encode::

    e = Encoder()
    e.encode(low, high, total)  # once per symbol
    blob = e.finish()

Decode::

    d = Decoder(blob)
    t = d.target(total)  # a count in [0, total)
    # find the symbol s whose slice [low, high) contains t, then:
    d.consume(low, high, total)

Binary decisions use BitModel with e.encode_bit / d.decode_bit.
"""
from __future__ import annotations

from lib.bitio import BitReader, BitWriter

P = 32
TOP = (1 << P) - 1
HALF = 1 << (P - 1)
QTR = 1 << (P - 2)


class Encoder:
    """Narrow [lo, hi] per symbol and emit bits as they become fixed."""

    def __init__(self) -> None:
        """Start with the full interval and no output."""
        self.lo, self.hi, self.pend = 0, TOP, 0
        self.w = BitWriter()

    def _out(self, b: int) -> None:
        self.w.bit(b)
        for _ in range(self.pend):
            self.w.bit(1 - b)
        self.pend = 0

    def encode(self, low: int, high: int, total: int) -> None:
        """Code a symbol owning [low, high) out of total."""
        rng = self.hi - self.lo + 1
        self.hi = self.lo + rng * high // total - 1
        self.lo = self.lo + rng * low // total
        while True:
            if self.hi < HALF:
                self._out(0)
            elif self.lo >= HALF:
                self._out(1)
                self.lo -= HALF
                self.hi -= HALF
            elif self.lo >= QTR and self.hi < 3 * QTR:
                self.pend += 1
                self.lo -= QTR
                self.hi -= QTR
            else:
                break
            self.lo <<= 1
            self.hi = (self.hi << 1) | 1

    def encode_bit(self, m: BitModel, y: int) -> None:
        """Code bit y with the adaptive binary model m, then update m."""
        c0 = m.c0
        total = c0 + m.c1
        if y:
            self.encode(c0, total, total)
        else:
            self.encode(0, c0, total)
        m.update(y)

    def finish(self) -> bytes:
        """Flush the bits that pin down the final interval."""
        self.pend += 1
        self._out(0 if self.lo < QTR else 1)
        return self.w.done()


class Decoder:
    """Mirror of Encoder: track the same interval while reading bits."""

    def __init__(self, data: bytes, start: int = 0) -> None:
        """Decode data, beginning at byte offset start."""
        self.r = BitReader(data, start)
        self.lo, self.hi = 0, TOP
        self.v = self.r.bits(P)

    def target(self, total: int) -> int:
        """Return the count in [0, total) that the next symbol covers."""
        rng = self.hi - self.lo + 1
        return ((self.v - self.lo + 1) * total - 1) // rng

    def decode_bit(self, m: BitModel) -> int:
        """Decode a bit coded with encode_bit, then update m."""
        c0 = m.c0
        total = c0 + m.c1
        y = 1 if self.target(total) >= c0 else 0
        if y:
            self.consume(c0, total, total)
        else:
            self.consume(0, c0, total)
        m.update(y)
        return y

    def consume(self, low: int, high: int, total: int) -> None:
        """Remove the decoded symbol's slice [low, high) from the input."""
        rng = self.hi - self.lo + 1
        self.hi = self.lo + rng * high // total - 1
        self.lo = self.lo + rng * low // total
        while True:
            if self.hi < HALF:
                pass
            elif self.lo >= HALF:
                self.lo -= HALF
                self.hi -= HALF
                self.v -= HALF
            elif self.lo >= QTR and self.hi < 3 * QTR:
                self.lo -= QTR
                self.hi -= QTR
                self.v -= QTR
            else:
                break
            self.lo <<= 1
            self.hi = (self.hi << 1) | 1
            self.v = (self.v << 1) | self.r.bit()


class Fenwick:
    """Adaptive counts over 256 symbols, all starting at 1 (Laplace).

    cum(s) is the sum of counts of symbols < s, so symbol s owns
    [cum(s), cum(s + 1)) out of tot.
    """

    __slots__ = ("t", "tot")

    def __init__(self) -> None:
        """Give every symbol a count of 1."""
        self.t = [0] + [i & -i for i in range(1, 257)]
        self.tot = 256

    def add(self, s: int, d: int) -> None:
        """Add d to the count of symbol s."""
        i = s + 1
        while i <= 256:
            self.t[i] += d
            i += i & -i
        self.tot += d

    def cum(self, s: int) -> int:
        """Return the sum of the counts of symbols < s."""
        i, r = s, 0
        while i:
            r += self.t[i]
            i -= i & -i
        return r

    def find(self, target: int) -> int:
        """Return the symbol s with cum(s) <= target < cum(s + 1)."""
        pos, bm = 0, 256
        while bm:
            n = pos + bm
            if n <= 256 and self.t[n] <= target:
                pos = n
                target -= self.t[n]
            bm >>= 1
        return pos


class BitModel:
    """Adaptive probability of one binary decision.

    KT estimator in integer form: counts start at 1 and grow by 2 per
    observation (the +1/2 prior, doubled). Halving both counts past
    LIMIT makes the model slowly forget, which suits changing data.
    """

    __slots__ = ("c0", "c1")
    LIMIT = 1024

    def __init__(self) -> None:
        """Start at probability 1/2."""
        self.c0 = 1
        self.c1 = 1

    def update(self, y: int) -> None:
        """Record one observation of bit y."""
        if y:
            self.c1 += 2
        else:
            self.c0 += 2
        if self.c0 + self.c1 > self.LIMIT:
            self.c0 = (self.c0 + 1) >> 1
            self.c1 = (self.c1 + 1) >> 1
