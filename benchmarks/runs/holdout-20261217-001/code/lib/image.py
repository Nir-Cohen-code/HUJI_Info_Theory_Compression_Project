"""LOCO-I style lossless coder for 8-bit grayscale pixels.

Implements the plan in the image survey (section "Recommendations"):

1. Predict each pixel from its neighbours with MED (JPEG-LS) or GAP
   (CALIC). The caller tries both and keeps the shorter result.
2. Bias cancellation (JPEG-LS): each of 365 gradient contexts learns an
   integer correction to the prediction, one number per context.
3. Zero flag: "is this pixel 0?", conditioned on how many neighbours are
   0. About 13% of Samp4's pixels are 0, scattered in small clusters.
4. The residual is binarized (exponent in unary, then mantissa bits) and
   each decision is coded with an adaptive BitModel, in one of 12
   activity contexts. Binary models have one parameter each, so many
   contexts cost little (the survey's "context dilution" lesson).

Neighbours of the current pixel x::

            nn  nne
        nw  n   ne
    ww  w   x
"""
from __future__ import annotations

from collections.abc import Sequence

from lib.arith import BitModel, Decoder, Encoder

GRAD_T = (3, 7, 21)  # JPEG-LS gradient thresholds for 8-bit pixels
N_GRAD = 365  # (9**3 + 1) / 2 contexts after merging each with its negation
RESET = 64  # halve the bias statistics after this many samples
ACT_T = (1, 3, 6, 10, 16, 24, 36, 54, 80, 120, 180)  # activity levels
LEVELS = len(ACT_T) + 1
EXP_BITS = 8  # residual magnitudes have bit length 0..8


def _grad_level(g: int) -> int:
    level = sum(abs(g) >= t for t in GRAD_T) + (g != 0)
    return level if g >= 0 else -level


GRAD_Q = [_grad_level(g) for g in range(-255, 256)]  # index g + 255
ACT_Q = [sum(a >= t for t in ACT_T) for a in range(1024)]


class _Model:
    """State shared by encoder and decoder, updated identically."""

    def __init__(self, width: int, gap: bool) -> None:
        self.width = width
        self.gap = gap
        self.bias = [0] * N_GRAD  # correction added to the prediction
        self.err = [0] * N_GRAD  # accumulated corrected error
        self.cnt = [0] * N_GRAD  # samples seen
        self.zero = [BitModel() for _ in range(16)]
        self.exp = [BitModel() for _ in range(LEVELS * EXP_BITS)]
        self.top = [BitModel() for _ in range(LEVELS * (EXP_BITS + 1))]
        self.low = [BitModel() for _ in range((EXP_BITS + 1) * EXP_BITS)]
        self.eprev = 0  # residual of the previous pixel
        # Context of the current pixel, set by context():
        self.pred = 0
        self.sign = 1
        self.q = 0
        self.lvl = 0
        self.zc = 0

    def context(self, px: Sequence[int], i: int) -> None:
        """Compute the prediction and contexts of pixel i."""
        width = self.width
        row, col = divmod(i, width)
        if row == 0:
            w = px[i - 1] if col else 0
            n = nw = ne = nn = ww = nne = w
        else:
            n = px[i - width]
            w = px[i - 1] if col else n
            nw = px[i - width - 1] if col else n
            ne = px[i - width + 1] if col < width - 1 else n
            nn = px[i - 2 * width] if row > 1 else n
            ww = px[i - 2] if col > 1 else w
            nne = px[i - 2 * width + 1] if row > 1 and col < width - 1 else ne
        p = self._gap(w, n, nw, ne, nn, ww, nne) if self.gap else \
            self._med(w, n, nw)

        g1, g2, g3 = ne - n, n - nw, nw - w
        q = (GRAD_Q[g1 + 255] * 9 + GRAD_Q[g2 + 255]) * 9 + GRAD_Q[g3 + 255]
        sign = 1
        if q < 0:  # symmetric context: flip the sign of the residual
            q, sign = -q, -1
        p += sign * self.bias[q]
        self.pred = 0 if p < 0 else min(p, 255)
        self.sign = sign
        self.q = q
        self.lvl = ACT_Q[abs(g1) + abs(g2) + abs(g3) + 2 * abs(self.eprev)]
        zeros = (w == 0) + (n == 0) + (nw == 0) + (ne == 0)
        self.zc = min(zeros, 3) * 4 + min(self.lvl, 3)

    @staticmethod
    def _med(w: int, n: int, nw: int) -> int:
        """Median edge detector: min/max of w, n at edges, else plane."""
        lo, hi = (w, n) if w < n else (n, w)
        if nw >= hi:
            return lo
        if nw <= lo:
            return hi
        return w + n - nw

    @staticmethod
    def _gap(w: int, n: int, nw: int, ne: int, nn: int, ww: int,
             nne: int) -> int:
        """Gradient-adjusted predictor of CALIC, in integer arithmetic."""
        dh = abs(w - ww) + abs(n - nw) + abs(n - ne)
        dv = abs(w - nw) + abs(n - nn) + abs(ne - nne)
        if dv - dh > 80:
            return w
        if dh - dv > 80:
            return n
        p4 = 2 * (w + n) + ne - nw  # 4 x ((w + n) / 2 + (ne - nw) / 4)
        if dv - dh > 32:
            p4 = (p4 + 4 * w) // 2
        elif dv - dh > 8:
            p4 = (3 * p4 + 4 * w) // 4
        elif dh - dv > 32:
            p4 = (p4 + 4 * n) // 2
        elif dh - dv > 8:
            p4 = (3 * p4 + 4 * n) // 4
        return (p4 + 2) >> 2

    def update(self, r: int) -> None:
        """Learn from residual r of the current pixel (JPEG-LS rule)."""
        q = self.q
        b = self.err[q] + r
        n = self.cnt[q] + 1
        if b <= -n:
            self.bias[q] -= 1
            b += n
            if b <= -n:
                b = -n + 1
        elif b > 0:
            self.bias[q] += 1
            b -= n
            b = min(b, 0)
        if n == RESET:
            b >>= 1
            n >>= 1
        self.err[q] = b
        self.cnt[q] = n
        self.eprev = r


def _residual(x: int, m: _Model) -> int:
    """Signed residual of x, reduced mod 256 to [-128, 127]."""
    return (((x - m.pred) * m.sign + 128) & 255) - 128


def encode_pixels(e: Encoder, px: bytes, width: int, gap: bool) -> None:
    """Code the pixels px (rows of `width`) onto e."""
    m = _Model(width, gap)
    for i, x in enumerate(px):
        m.context(px, i)
        e.encode_bit(m.zero[m.zc], x == 0)
        if x == 0:
            m.eprev = 0
            continue
        r = _residual(x, m)
        v = 2 * r if r >= 0 else -2 * r - 1  # 0, -1, 1, -2, ... -> 0, 1, 2
        k = v.bit_length()
        base = m.lvl * EXP_BITS
        for j in range(EXP_BITS):  # k in unary
            e.encode_bit(m.exp[base + j], k > j)
            if k <= j:
                break
        for t in range(k - 2, -1, -1):  # bits below the leading 1
            model = m.top[m.lvl * (EXP_BITS + 1) + k] if t == k - 2 else \
                m.low[k * EXP_BITS + t]
            e.encode_bit(model, (v >> t) & 1)
        m.update(r)


def decode_pixels(d: Decoder, count: int, width: int,
                  gap: bool) -> bytearray:
    """Decode `count` pixels coded by encode_pixels."""
    m = _Model(width, gap)
    px = bytearray(count)
    for i in range(count):
        m.context(px, i)
        if d.decode_bit(m.zero[m.zc]):
            m.eprev = 0
            continue
        base = m.lvl * EXP_BITS
        k = 0
        while k < EXP_BITS and d.decode_bit(m.exp[base + k]):
            k += 1
        v = 1 if k else 0
        for t in range(k - 2, -1, -1):
            model = m.top[m.lvl * (EXP_BITS + 1) + k] if t == k - 2 else \
                m.low[k * EXP_BITS + t]
            v = v << 1 | d.decode_bit(model)
        r = v >> 1 if v & 1 == 0 else -((v + 1) >> 1)
        px[i] = (m.pred + m.sign * r) & 255
        m.update(r)
    return px


def find_layout(data: bytes, min_width: int = 16,
                max_width: int = 2048) -> tuple[int, int] | None:
    """Guess (pixel offset, row width) of an image inside data, or None.

    The offset is just past a TIFF header if one is found, else 0. The
    width is the row length at which a byte most often shares its top 4
    bits with the byte one row up. Pixels in real images look like their
    neighbour above, so the true width stands out; all comparisons for
    one width run in C via one big-integer XOR. A wrong guess only costs
    compression: the caller keeps the shortest of all methods.
    """
    head = data[:4096]
    pos = max(head.find(b"II*\x00"), head.find(b"MM\x00*"))
    offset = pos + 8 if pos >= 0 else 0
    px = data[offset:]
    size = len(px)
    max_width = min(max_width, size // 4)
    if max_width < min_width:
        return None
    big = int.from_bytes(px, "big")
    mask = int.from_bytes(b"\xf0" * size, "big")
    scores: list[tuple[float, int]] = []
    for width in range(min_width, max_width + 1):
        diff = ((big >> (8 * width)) ^ big) & mask  # px[j] vs px[j - width]
        same = diff.to_bytes(size, "big")[width:].count(0)
        scores.append((same / (size - width), width))
    best, width = max(scores)
    median = sorted(s for s, _ in scores)[len(scores) // 2]
    return (offset, width) if best > 1.3 * median else None
