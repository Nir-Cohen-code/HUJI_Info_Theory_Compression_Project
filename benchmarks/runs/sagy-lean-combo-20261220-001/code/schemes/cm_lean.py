"""Configurable copy of schemes.cm for pruning (ablation) studies.

schemes.cm is recorded evidence and stays unchanged. This module runs
the same coder, with the same integer arithmetic, but every component
can be switched off or shrunk through encoder parameters:

* contexts: any subset of orders 1-6, and (text only) word, word
  bigram and punctuation contexts; the order-0 input;
* match model, APM;
* mixer gating: one weight set per (c0, match active), per c0, or one;
* table size (2**tbits slots) and counter limit;
* text transform: tokens and capital conversion separately;
* primer: the wiki sample and the .mat header separately.

With every component on (the defaults), the arithmetic-coded body is
byte-identical to schemes.cm with text_ctx, prep and prime on; the
stream is 4 bytes longer because the configuration is written in it.

Stream: varint n, flags byte, context mask (2 bytes), tbits, limit,
textprep table, coded body. decode needs nothing else.
"""
from __future__ import annotations

from array import array
from operator import mul

from lib import prior, textprep
from lib.binarith import SQUASH, STRETCH, BinDecoder, BinEncoder
from lib.bitio import get_varint, put_varint

CB = 10           # bits of the hit count packed below each probability
LR = 2            # mixer learning rate (err multiplier)
W0 = 8000         # initial mixer weight (65536 = 1.0)
MINLEN = 6        # match model: bytes of context that must agree
APM_RATE = 7      # APM adaptation: p += (target - p) >> APM_RATE
APMW = 3          # final p = (p * (4 - APMW) + apm * APMW) / 4

# context indices, as in schemes.cm: 0-5 = orders 1-6, 6 = word,
# 7 = word bigram, 8 = punctuation + order 2
TEXT_NAMES = {"word": 6, "bigram": 7, "punct": 8}
GATES = ("none", "c0", "c0match")

RT = [65536 * 2 // (2 * n + 3) for n in range(1 << CB)]


def _apm_init() -> list[int]:
    """33 buckets over stretch(p) per context, starting at identity."""
    row = [SQUASH[min(max((i - 16) * 128, -2047), 2047) + 2048] * 16
           for i in range(33)]
    return row * 256


def _run(src: bytes, n: int, primer: bytes, ctxs: tuple[int, ...],
         cfg: dict, enc: BinEncoder | None,
         dec: BinDecoder | None) -> bytes:
    """Prime on primer, then code n bytes (from src when encoding)."""
    tbits = cfg["tbits"]
    limit = cfg["limit"]
    use_o0 = cfg["order0"]
    use_match = cfg["match"]
    use_apm = cfg["apm"]
    gate = cfg["gate"]
    mask = (1 << tbits) - 1
    scatter = [(c * 0x9E3779B1) & mask for c in range(256)]
    t = array("I", [32768 << CB]) * (1 << tbits)
    nin = len(ctxs) + use_o0 + use_match
    weights = [[W0] * nin for _ in range(512)]
    apm = _apm_init()
    mflag = [32768 << 4] * 64
    st, sq, rt = STRETCH, SQUASH, RT
    cmask = (1 << CB) - 1
    sh = CB + 4

    hist = bytearray()
    mtab: dict[int, int] = {}
    ptr = mlen = 0
    h = 0
    wh = 0
    pwh = 0
    lp = 0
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
        cv = [h & 0xFF, h & 0xFFFF, h & 0xFFFFFF, h & 0xFFFFFFFF,
              h & 0xFFFFFFFFFF, h & 0xFFFFFFFFFFFF, wh, wh | pwh << 32,
              lp << 16 | (h & 0xFFFF)]
        bases = [(((cv[i] << 4 | i) * 0x9E3779B97F4A7C15) >> 20) & mask
                 for i in ctxs]
        if use_o0:
            bases.append(0)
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
            if use_match:
                if eb and (eb >> (j + 1)) == c0:
                    ebit = (eb >> j) & 1
                    s = st[mflag[mi] >> 8]
                    sts.append(s if ebit else -s)
                else:
                    sts.append(0)
            if gate == 2:
                wi = c0 | (ebit >= 0) << 8
            elif gate == 1:
                wi = c0
            else:
                wi = 0
            ws = weights[wi]
            dot = sum(map(mul, ws, sts)) >> 16
            if dot > 2047:
                dot = 2047
            elif dot < -2047:
                dot = -2047
            p = sq[dot + 2048]
            if use_apm:
                a = dot + 2048
                ai = c1 + (a >> 7)
                aw = a & 127
                pa = (apm[ai] * (128 - aw) + apm[ai + 1] * aw) >> 11
                pf = (p * (4 - APMW) + pa * APMW) >> 2
            else:
                pf = p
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
            if use_apm:
                if aw < 64:
                    apm[ai] += (target - apm[ai]) >> APM_RATE
                else:
                    apm[ai + 1] += (target - apm[ai + 1]) >> APM_RATE
            for i, v in zip(idx, vs):
                c = v & cmask
                t[i] = (v + ((((target - (v >> CB)) * rt[c]) >> 16) << CB)
                        + (c < limit))
            if ebit >= 0:
                m = mflag[mi]
                m16 = m >> 4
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
            if wh:
                pwh = wh
            wh = 0
            if not (48 <= x <= 57 or x == 32):
                lp = x
        if use_match:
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


def _primer(is_text: bool, t: textprep.Table, prime_text: bool,
            prime_header: bool) -> bytes:
    raw = ((prior.WIKI if is_text and prime_text else b"")
           + (prior.MAT_HEADER if prime_header else b""))
    return textprep.forward(t, raw) if raw else b""


def encode(data: bytes, orders: tuple[int, ...] | list[int] = (1, 2, 3, 4, 5, 6),
           text: tuple[str, ...] | list[str] = ("word", "bigram", "punct"),
           order0: bool = True, match: bool = True, apm: bool = True,
           gate: str = "c0match", tbits: int = 23, limit: int = 30,
           tokens: bool = True, caps: bool = True, prime_text: bool = True,
           prime_header: bool = True) -> bytes:
    """Compress data with the chosen components."""
    if not 16 <= tbits <= 24 or not 1 <= limit <= 255:
        raise ValueError("tbits must be 16..24 and limit 1..255")
    if any(not 1 <= k <= 6 for k in orders):
        raise ValueError("orders are 1..6")
    is_text = textprep.is_text(data)
    ctxs = sorted({k - 1 for k in orders}
                  | ({TEXT_NAMES[s] for s in text} if is_text else set()))
    full = textprep.choose(data) if tokens or caps else textprep.IDENTITY
    t = textprep.Table(full.tokens if tokens else [],
                       full.cap if caps else -1)
    body = textprep.forward(t, data)
    g = GATES.index(gate)
    cfg = {"tbits": tbits, "limit": limit, "order0": order0,
           "match": match, "apm": apm, "gate": g}
    e = BinEncoder()
    _run(body, len(body), _primer(is_text, t, prime_text, prime_header),
         tuple(ctxs), cfg, e, None)
    flags = (is_text | prime_text << 1 | prime_header << 2 | order0 << 3
             | match << 4 | apm << 5 | g << 6)
    cmask = sum(1 << i for i in ctxs)
    return (put_varint(len(body))
            + bytes([flags, cmask & 255, cmask >> 8, tbits, limit])
            + textprep.write(t) + e.finish())


def decode(blob: bytes) -> bytes:
    """Decompress the output of encode, whatever its parameters."""
    n, pos = get_varint(blob)
    flags, lo, hi, tbits, limit = blob[pos:pos + 5]
    cmask = lo | hi << 8
    ctxs = tuple(i for i in range(9) if cmask >> i & 1)
    is_text = bool(flags & 1)
    cfg = {"tbits": tbits, "limit": limit, "order0": bool(flags & 8),
           "match": bool(flags & 16), "apm": bool(flags & 32),
           "gate": flags >> 6}
    t, pos = textprep.read(blob, pos + 5)
    d = BinDecoder(blob, pos)
    body = _run(b"", n, _primer(is_text, t, bool(flags & 2),
                                bool(flags & 4)), ctxs, cfg, None, d)
    return textprep.inverse(t, body)
