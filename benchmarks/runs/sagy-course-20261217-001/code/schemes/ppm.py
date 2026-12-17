"""PPMd-style coder (text survey, sections 5 and 13).

Prediction by partial matching, order D, with:

* exclusion: after escaping from a context, its symbols are removed
  from every lower-order distribution;
* PPMD escapes (symbol weight 2N - 1, escape weight q), or SEE: the
  escape is a binary event whose probability is learned per bucket of
  (order, q, total, came-from-higher-order);
* information inheritance: a symbol new to a context starts with (a
  damped version of) the probability it had in the context it was
  coded in, not with the minimum weight;
* update exclusion: only the coding context and the ones above it learn;
* a match model: the byte after the last occurrence of the current
  MINLEN-byte context is predicted first, with one binary flag;
* optional text transforms (lib.textprep) and priming (lib.prior).

Contexts are dict keys: the last k bytes as one integer, so there are no
hash collisions. Output: varint length, flags, textprep table, AC body.
"""
from __future__ import annotations

from typing import Protocol

from lib import prior, textprep
from lib.arith import Decoder, Encoder
from lib.bitio import get_varint, put_varint

FEATURES = ("see", "inherit", "match", "prep", "prime")


def _variant(order: int, n_on: int) -> dict[str, int]:
    """Order plus the first n_on FEATURES switched on."""
    v = {"order": order}
    v.update({f: i < n_on for i, f in enumerate(FEATURES)})
    return v


# A ladder: each o5 variant adds one feature to the one before it.
VARIANTS = {
    "o5": _variant(5, 0),
    "o5+see": _variant(5, 1),
    "o5+see+inh": _variant(5, 2),
    "o5+match": _variant(5, 3),
    "o5+prep": _variant(5, 4),
    "o5+all": _variant(5, 5),
    "o4+all": _variant(4, 5),
    "o6+all": _variant(6, 5),
}

INC = 2          # weight added on a hit (PPMD: 2N - 1)
MAXW = 60        # halve a context's weights when one exceeds this
INH_DIV = 4      # inheritance: damp the inherited weight by this factor
MINLEN = 16      # match model: bytes of context that must agree
MAXLEN = 32      # match model: longest length verified on lookup
PBITS = 12       # binary events are coded out of 2**PBITS
PSCALE = 1 << PBITS
SEE_LIMIT = 60   # adaptation rate of SEE / match counters: 1 / (n + 1.5)
MAX_CTX = 1 << 20  # stop creating contexts past this (bounds memory)


class Sink(Protocol):
    """Anything that takes (low, high, total) slices: Encoder or null."""

    def encode(self, low: int, high: int, total: int) -> None:
        """Code one slice."""


class _Null:
    """Sink that discards everything: used to prime the model."""

    def encode(self, low: int, high: int, total: int) -> None:
        """Do nothing."""


class Counter16:
    """Adaptive probability of a binary event, 16-bit, rate 1/(n+1.5)."""

    __slots__ = ("n", "p")

    def __init__(self, p: int) -> None:
        """Start at probability p / 65536."""
        self.p = p
        self.n = 0

    def p12(self) -> int:
        """Probability as a PBITS-bit integer in [1, PSCALE - 1]."""
        return min(max(self.p >> (16 - PBITS), 1), PSCALE - 1)

    def learn(self, bit: int) -> None:
        """Move towards bit (0 or 1)."""
        if self.n < SEE_LIMIT:
            self.n += 1
        self.p += (((bit << 16) - self.p) * 2) // (2 * self.n + 3)


class Model:
    """The PPM model; encode() and decode() keep identical state."""

    def __init__(self, order: int, see: bool, inherit: bool,
                 match: bool) -> None:
        """Create an empty order-`order` model."""
        self.order = order
        self.see = see
        self.inherit = inherit
        self.match = match
        # tabs[k][last k bytes] = {symbol: weight}
        self.tabs: list[dict[int, dict[int, int]]] = [
            {} for _ in range(order + 1)]
        self.masks = [(1 << (8 * k)) - 1 for k in range(order + 1)]
        self.h = 0  # last 8 bytes as an integer
        self.hm = 0  # last MINLEN bytes as an integer (match key)
        self.keys = [0] * (order + 1)
        self.see_tab: dict[int, Counter16] = {}
        self.nctx = 0  # contexts created so far
        # match model state
        self.hist = bytearray()
        self.mtab: dict[int, int] = {}
        self.ptr = 0
        self.mlen = 0
        self.mflag = [Counter16(3 << 14) for _ in range(MAXLEN + 1)]

    # -- shared helpers --------------------------------------------------

    def _contexts(self) -> list[dict[int, int] | None]:
        out: list[dict[int, int] | None] = []
        for k in range(self.order + 1):
            key = self.h & self.masks[k]
            self.keys[k] = key
            out.append(self.tabs[k].get(key))
        return out

    def _pred(self) -> int:
        return self.hist[self.ptr] if self.mlen else -1

    def _see(self, k: int, q: int, tot: int, deeper: bool) -> Counter16:
        b = (k << 8) | (min(q, 7) << 5) | (min(tot.bit_length(), 15) << 1)
        b |= deeper
        c = self.see_tab.get(b)
        if c is None:
            # start from the PPMD estimate q / (tot + q)
            c = self.see_tab[b] = Counter16((q << 16) // (tot + q))
        return c

    def _update(self, ctxs: list[dict[int, int] | None], x: int,
                found: int, pn: int, pd: int) -> None:
        """Learn x: bump it where found, add it to the contexts above."""
        if found >= 0:
            c = ctxs[found]
            assert c is not None
            w = c[x] + INC
            c[x] = w
            if w > MAXW:
                for s in c:
                    c[s] = (c[s] + 1) >> 1
        for k in range(found + 1, self.order + 1):
            c = ctxs[k]
            if c is None:
                if self.nctx >= MAX_CTX:
                    continue
                self.nctx += 1
                c = self.tabs[k][self.keys[k]] = {}
            w0 = 1
            if self.inherit and found >= 0:
                # give x the probability pn / pd it had where it was found
                rest = sum(c.values()) + len(c) + 1
                w0 = (pn * rest) // ((pd - pn) * INH_DIV)
                w0 = min(max(w0, 1), MAXW >> 1)
            c[x] = w0

    def _learn_silently(self, ctxs: list[dict[int, int] | None],
                        x: int) -> None:
        """Update for x coded by the match model, not by PPM."""
        for k in range(self.order, -1, -1):
            c = ctxs[k]
            if c is not None and x in c:
                self._update(ctxs, x, k, c[x], sum(c.values()) + len(c))
                return
        self._update(ctxs, x, -1, 1, 1)

    def _push(self, x: int, pred: int) -> None:
        """Append x to the history and advance the match model."""
        self.h = ((self.h << 8) | x) & 0xFFFFFFFFFFFFFFFF
        hist = self.hist
        hist.append(x)
        if not self.match:
            return
        self.hm = ((self.hm << 8) | x) & ((1 << (8 * MINLEN)) - 1)
        if self.mlen:
            if x == pred:
                self.mlen += 1
                self.ptr += 1
            else:
                self.mlen = 0
        n = len(hist)
        if n < MINLEN:
            return
        key = self.hm
        if not self.mlen:
            cand = self.mtab.get(key)
            if cand is not None:
                m = 0
                while (m < MAXLEN and m < cand
                       and hist[cand - 1 - m] == hist[n - 1 - m]):
                    m += 1
                self.ptr, self.mlen = cand, m
        self.mtab[key] = n

    # -- coding ----------------------------------------------------------

    def encode(self, e: Sink, x: int) -> None:
        """Code byte x and learn from it."""
        ctxs = self._contexts()
        excl: set[int] = set()
        pred = self._pred()
        if pred >= 0:
            flag = self.mflag[min(self.mlen, MAXLEN)]
            p = flag.p12()
            if x == pred:
                e.encode(0, p, PSCALE)
                flag.learn(1)
                self._learn_silently(ctxs, x)
                self._push(x, pred)
                return
            e.encode(p, PSCALE, PSCALE)
            flag.learn(0)
            excl.add(pred)

        found, pn, pd = -1, 1, 1
        for k in range(self.order, -1, -1):
            c = ctxs[k]
            if c is None:
                continue
            tot = q = 0
            lo = hi = -1
            for s, w in c.items():
                if s in excl:
                    continue
                if s == x:
                    lo, hi = tot, tot + w
                tot += w
                q += 1
            if not q:
                continue
            if self.see:
                sc = self._see(k, q, tot, bool(excl))
                pe = sc.p12()
                if lo >= 0:
                    e.encode(pe, PSCALE, PSCALE)
                    e.encode(lo, hi, tot)
                else:
                    e.encode(0, pe, PSCALE)
                sc.learn(lo < 0)
            elif lo >= 0:
                e.encode(lo, hi, tot + q)
            else:
                e.encode(tot, tot + q, tot + q)
            if lo >= 0:
                found, pn, pd = k, hi - lo, tot + q
                break
            excl.update(c)
        if found < 0:
            lo = x - sum(1 for s in excl if s < x)
            e.encode(lo, lo + 1, 256 - len(excl))
        self._update(ctxs, x, found, pn, pd)
        self._push(x, pred)

    def decode(self, d: Decoder) -> int:
        """Decode one byte and learn from it (mirror of encode)."""
        ctxs = self._contexts()
        excl: set[int] = set()
        pred = self._pred()
        if pred >= 0:
            flag = self.mflag[min(self.mlen, MAXLEN)]
            p = flag.p12()
            if d.target(PSCALE) < p:
                d.consume(0, p, PSCALE)
                flag.learn(1)
                self._learn_silently(ctxs, pred)
                self._push(pred, pred)
                return pred
            d.consume(p, PSCALE, PSCALE)
            flag.learn(0)
            excl.add(pred)

        found, pn, pd, x = -1, 1, 1, -1
        for k in range(self.order, -1, -1):
            c = ctxs[k]
            if c is None:
                continue
            tot = q = 0
            for s, w in c.items():
                if s not in excl:
                    tot += w
                    q += 1
            if not q:
                continue
            if self.see:
                sc = self._see(k, q, tot, bool(excl))
                pe = sc.p12()
                esc = d.target(PSCALE) < pe
                if esc:
                    d.consume(0, pe, PSCALE)
                else:
                    d.consume(pe, PSCALE, PSCALE)
                sc.learn(esc)
                t = -1 if esc else d.target(tot)
                total = tot
            else:
                total = tot + q
                t = d.target(total)
                if t >= tot:
                    d.consume(tot, total, total)
                    t = -1
            if t >= 0:
                lo = 0
                for s, w in c.items():
                    if s in excl:
                        continue
                    if t < lo + w:
                        d.consume(lo, lo + w, total)
                        found, pn, pd, x = k, w, tot + q, s
                        break
                    lo += w
                break
            excl.update(c)
        if found < 0:
            # order -1: uniform over the symbols not excluded
            total = 256 - len(excl)
            t = d.target(total)
            d.consume(t, t + 1, total)
            for s in range(256):
                if s not in excl:
                    if not t:
                        x = s
                        break
                    t -= 1
        self._update(ctxs, x, found, pn, pd)
        self._push(x, pred)
        return x


def _model(data_is_text: bool, t: textprep.Table, order: int, see: bool,
           inherit: bool, match: bool, prime: bool) -> Model:
    m = Model(order, see, inherit, match)
    if prime:
        primer = (prior.WIKI if data_is_text else b"") + prior.MAT_HEADER
        null = _Null()
        for x in textprep.forward(t, primer):
            m.encode(null, x)
    return m


def encode(data: bytes, order: int = 5, see: bool = True,
           inherit: bool = True, match: bool = True, prep: bool = True,
           prime: bool = True) -> bytes:
    """Compress data."""
    is_text = textprep.is_text(data)
    t = textprep.choose(data) if prep else textprep.IDENTITY
    body = textprep.forward(t, data)
    if not 0 <= order <= 7:
        raise ValueError("order must fit in 3 bits")
    m = _model(is_text, t, order, see, inherit, match, prime)
    e = Encoder()
    for x in body:
        m.encode(e, x)
    # One flag byte: is_text, see, inherit, match, prime (bits 0-4) and
    # the order (bits 5-7), so decode needs nothing but the stream.
    flags = (is_text | see << 1 | inherit << 2 | match << 3 | prime << 4
             | order << 5)
    return (put_varint(len(body)) + bytes([flags]) + textprep.write(t)
            + e.finish())


def decode(blob: bytes) -> bytes:
    """Decompress the output of encode, whatever its parameters."""
    n, pos = get_varint(blob)
    flags = blob[pos]
    is_text = bool(flags & 1)
    see, inherit = bool(flags & 2), bool(flags & 4)
    match, prime = bool(flags & 8), bool(flags & 16)
    order = flags >> 5
    t, pos = textprep.read(blob, pos + 1)
    m = _model(is_text, t, order, see, inherit, match, prime)
    d = Decoder(blob, pos)
    body = bytes(m.decode(d) for _ in range(n))
    return textprep.inverse(t, body)
