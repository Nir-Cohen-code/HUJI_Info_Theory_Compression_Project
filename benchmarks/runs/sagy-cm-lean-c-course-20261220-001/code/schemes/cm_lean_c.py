"""Pruned bitwise context mixing: the lean-c coder.

The result of the pruning study (docs/cm_pruning.tex, runs
sagy-lean-loo-20261220-001 and sagy-lean-combo-20261220-001). It is
schemes.cm with the components that did not pay for themselves removed:

* kept: order-0 to order-4 contexts, the word context (text only), the
  match model, the 512 gated mixer weight sets, the APM, the 2**23-slot
  table and both primer parts (wiki sample for text, .mat header);
* removed: orders 5 and 6, the word-bigram and punctuation contexts and
  the whole text transform (token table and capital conversion);
* changed: the counter limit is 15 instead of 30, so slots forget faster.

Its coded body is byte-identical to schemes.cm_lean with the sagy.lean-c
parameters. The stream is shorter by 6 bytes: no configuration bytes and
no text-transform table.

Stream: varint n, flag byte (bit 0: text), coded body.
"""
from __future__ import annotations

from array import array
from operator import mul

from lib import prior, textprep
from lib.binarith import SQUASH, STRETCH, BinDecoder, BinEncoder
from lib.bitio import get_varint, put_varint

TBITS = 23        # shared table: 2**TBITS slots
LIMIT = 15        # counter adaptation rate 1 / (n + 1.5), n <= LIMIT
CB = 10           # bits of the hit count packed below each probability
LR = 2            # mixer learning rate (err multiplier)
W0 = 8000         # initial mixer weight (65536 = 1.0)
MINLEN = 6        # match model: bytes of context that must agree
APM_RATE = 7      # APM adaptation: p += (target - p) >> APM_RATE
APMW = 3          # final p = (p * (4 - APMW) + apm * APMW) / 4
# context ids (kept from schemes.cm so the hashes agree):
# 0-3 = orders 1-4, 6 = word
ORDER_CTXS = (0, 1, 2, 3)
TEXT_CTXS = (0, 1, 2, 3, 6)

RT = [65536 * 2 // (2 * n + 3) for n in range(1 << CB)]


def _apm_init() -> list[int]:
    """33 buckets over stretch(p) per context, starting at identity."""
    row = [SQUASH[min(max((i - 16) * 128, -2047), 2047) + 2048] * 16
           for i in range(33)]
    return row * 256


def _run(src: bytes, n: int, primer: bytes, is_text: bool,
         enc: BinEncoder | None, dec: BinDecoder | None) -> bytes:
    """Prime on primer, then code n bytes (from src when encoding).

    Encoder and decoder run this same function, so their models stay
    identical.
    """
    mask = (1 << TBITS) - 1
    mul64 = 0x9E3779B97F4A7C15
    scatter = [(c * 0x9E3779B1) & mask for c in range(256)]
    t = array("I", [32768 << CB]) * (1 << TBITS)  # p16 << CB | count
    nin = (5 if is_text else 4) + 2  # + order 0, match
    weights = [[W0] * nin for _ in range(512)]  # by (c0, match active)
    apm = _apm_init()
    mflag = [32768 << 4] * 64  # P(expected bit is right) by match length
    st, sq, rt = STRETCH, SQUASH, RT
    cmask = (1 << CB) - 1
    sh = CB + 4

    hist = bytearray()
    mtab: dict[int, int] = {}
    ptr = mlen = 0
    h = 0   # last 8 bytes
    wh = 0  # hash of the current word
    out = bytearray()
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
        if is_text:
            bases.append((((wh << 4 | 6) * mul64) >> 20) & mask)
        bases.append(0)  # order 0
        eb = (hist[ptr] | 256) if mlen else 0
        mi = min(mlen, 63)
        c1 = (h & 255) * 33
        c0 = 1
        for j in range(7, -1, -1):
            sc = scatter[c0]
            idx = [b ^ sc for b in bases]
            vs = [t[i] for i in idx]
            sts = [st[v >> sh] for v in vs]
            ebit = -1
            if eb and (eb >> (j + 1)) == c0:
                ebit = (eb >> j) & 1
                s = st[mflag[mi] >> 8]
                sts.append(s if ebit else -s)
            else:
                sts.append(0)
            wi = c0 | (ebit >= 0) << 8
            ws = weights[wi]
            dot = sum(map(mul, ws, sts)) >> 16
            if dot > 2047:
                dot = 2047
            elif dot < -2047:
                dot = -2047
            p = sq[dot + 2048]
            a = dot + 2048
            ai = c1 + (a >> 7)
            aw = a & 127
            pa = (apm[ai] * (128 - aw) + apm[ai + 1] * aw) >> 11
            pf = (p * (4 - APMW) + pa * APMW) >> 2
            pf = min(max(pf, 1), 4095)

            if not coding:
                bit = (x >> j) & 1
            elif enc is not None:
                bit = (x >> j) & 1
                enc.encode(bit, pf)
            else:
                assert dec is not None
                bit = dec.decode(pf)

            err = ((bit << 12) - p) * LR
            weights[wi] = [w + ((s * err) >> 12) for w, s in zip(ws, sts)]
            target = bit << 16
            if aw < 64:
                apm[ai] += (target - apm[ai]) >> APM_RATE
            else:
                apm[ai + 1] += (target - apm[ai + 1]) >> APM_RATE
            for i, v in zip(idx, vs):
                c = v & cmask
                t[i] = (v + ((((target - (v >> CB)) * rt[c]) >> 16) << CB)
                        + (c < LIMIT))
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
        if len(hist) >= MINLEN:
            key = h & ((1 << (8 * MINLEN)) - 1)
            if not mlen:
                cand = mtab.get(key)
                if cand is not None:
                    ptr, mlen = cand, MINLEN
            mtab[key] = len(hist)
    return bytes(out)


def _primer(is_text: bool) -> bytes:
    return (prior.WIKI if is_text else b"") + prior.MAT_HEADER


def encode(data: bytes) -> bytes:
    """Compress data."""
    is_text = textprep.is_text(data)
    e = BinEncoder()
    _run(data, len(data), _primer(is_text), is_text, e, None)
    return put_varint(len(data)) + bytes([is_text]) + e.finish()


def decode(blob: bytes) -> bytes:
    """Decompress the output of encode."""
    n, pos = get_varint(blob)
    is_text = bool(blob[pos] & 1)
    d = BinDecoder(blob, pos + 1)
    return _run(b"", n, _primer(is_text), is_text, None, d)
