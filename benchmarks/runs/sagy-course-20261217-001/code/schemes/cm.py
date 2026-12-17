"""Bitwise context mixing, lite (text survey, sections 7 and 13).

Every byte is coded as 8 binary decisions, most significant bit first.
For each bit:

1. Models. Each context (orders 1-4 and 6, the current word, order 0)
   is hashed to a slot of one shared table, which holds an adaptive
   probability p_i = P(bit = 1) and a hit count. The slot also depends
   on the bits of the current byte seen so far (c0).
2. Match model. If the last MINLEN bytes occurred before, the byte that
   followed is expected; its next bit is predicted with a confidence
   learned per match length.
3. Logistic mixer. p = squash(sum_i w_i * stretch(p_i)). The weights
   are learned online by w_i += lr * (bit - p) * stretch(p_i), which is
   gradient descent on the code length (survey, Proposition 7.1). One
   weight set per value of c0.
4. APM (SSE). A table indexed by (order-1 context, quantized stretch(p))
   refines p, and the average of the two is coded.

Pure integer arithmetic, so encoder and decoder agree on any machine.
Text transforms (lib.textprep) and priming (lib.prior) are optional.
"""
from __future__ import annotations

from array import array
from operator import mul

from lib import prior, textprep
from lib.binarith import SQUASH, STRETCH, BinDecoder, BinEncoder
from lib.bitio import get_varint, put_varint

VARIANTS = {
    "orders": {"text_ctx": False, "prep": False, "prime": False},
    "text": {"text_ctx": True, "prep": False, "prime": False},
    "all": {"text_ctx": True, "prep": True, "prime": True},
}

TBITS = 23        # shared table: 2**TBITS slots
LIMIT = 30        # counter adaptation rate: 1 / (n + 1.5), n <= LIMIT
CB = 10           # bits of the hit count packed below each probability
LR = 2            # mixer learning rate (err multiplier)
W0 = 8000         # initial mixer weight (65536 = 1.0)
MINLEN = 6        # match model: bytes of context that must agree
APM_RATE = 7      # APM adaptation: p += (target - p) >> APM_RATE
APMW = 3          # final p = (p * (4 - APMW) + apm * APMW) / 4
# hashed contexts, by index into the list built per byte in _run:
# 0-5 = orders 1-6, 6 = word, 7 = word bigram, 8 = punctuation + order 2
ORDER_CTXS = (0, 1, 2, 3, 4, 5)
TEXT_CTXS = ORDER_CTXS + (6, 7, 8)  # only for input that looks like text

# RT[n] * 2**-16 ~ 1 / (n + 1.5): fast early learning, slower later
RT = [65536 * 2 // (2 * n + 3) for n in range(1 << CB)]


def _apm_init() -> list[int]:
    """33 buckets over stretch(p) per context, starting at identity."""
    row = [SQUASH[min(max((i - 16) * 128, -2047), 2047) + 2048] * 16
           for i in range(33)]
    return row * 256


def _run(src: bytes, n: int, primer: bytes, ctxs: tuple[int, ...],
         enc: BinEncoder | None, dec: BinDecoder | None) -> bytes:
    """Prime on primer, then code n bytes (from src when encoding).

    Returns the decoded bytes (or src when encoding). Encoder and
    decoder run this same function, so their models stay identical.
    """
    mask = (1 << TBITS) - 1
    # slot of (context, partial byte c0) = base ^ scatter[c0]
    scatter = [(c * 0x9E3779B1) & mask for c in range(256)]
    t = array("I", [32768 << CB]) * (1 << TBITS)  # p16 << CB | count
    nin = len(ctxs) + 2  # + order 0, match
    # one weight set per (c0, match model predicting)
    weights = [[W0] * nin for _ in range(512)]
    apm = _apm_init()
    mflag = [32768 << 4] * 64  # P(expected bit is right) by match length
    st, sq, rt = STRETCH, SQUASH, RT
    cmask = (1 << CB) - 1
    sh = CB + 4  # slot value -> 12-bit probability

    hist = bytearray()
    mtab: dict[int, int] = {}
    ptr = mlen = 0
    h = 0   # last 8 bytes
    wh = 0  # hash of the current word
    pwh = 0  # hash of the previous word
    lp = 0  # last byte that is not a letter, digit or space
    out = bytearray()
    np = len(primer)
    for pos in range(np + n):
        coding = pos >= np
        if not coding:
            x = primer[pos]
        elif enc is not None:
            x = src[pos - np]
        else:
            x = 0  # decoding: assembled bit by bit below
        cv = [h & 0xFF, h & 0xFFFF, h & 0xFFFFFF, h & 0xFFFFFFFF,
              h & 0xFFFFFFFFFF, h & 0xFFFFFFFFFFFF, wh, wh | pwh << 32,
              lp << 16 | (h & 0xFFFF)]
        bases = [(((cv[i] << 4 | i) * 0x9E3779B97F4A7C15) >> 20) & mask
                 for i in ctxs]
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
            # APM: interpolate between two buckets of (c1, stretch(p))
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

            # learn: mixer, APM, model counters, match confidence
            err = ((bit << 12) - p) * LR
            weights[wi] = [w + ((s * err) >> 12) for w, s in zip(ws, sts)]
            target = bit << 16
            if aw < 64:
                apm[ai] += (target - apm[ai]) >> APM_RATE
            else:
                apm[ai + 1] += (target - apm[ai + 1]) >> APM_RATE
            for i, v in zip(idx, vs):
                # p16 += (target - p16) / (count + 1.5); count += 1
                c = v & cmask
                t[i] = (v + ((((target - (v >> CB)) * rt[c]) >> 16) << CB)
                        + (c < LIMIT))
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

        # advance contexts and the match model
        h = ((h << 8) | x) & 0xFFFFFFFFFFFFFFFF
        if 97 <= x <= 122 or 65 <= x <= 90:
            wh = ((wh * 271) + (x | 32)) & 0xFFFFFFFF
        else:
            if wh:
                pwh = wh
            wh = 0
            if not (48 <= x <= 57 or x == 32):
                lp = x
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


def _primer(is_text: bool, t: textprep.Table, prime: bool) -> bytes:
    if not prime:
        return b""
    return textprep.forward(
        t, (prior.WIKI if is_text else b"") + prior.MAT_HEADER)


def _ctxs(is_text: bool, text_ctx: bool) -> tuple[int, ...]:
    return TEXT_CTXS if is_text and text_ctx else ORDER_CTXS


def encode(data: bytes, text_ctx: bool = True, prep: bool = True,
           prime: bool = True) -> bytes:
    """Compress data.

    The flag byte carries is_text (bit 0), text_ctx (bit 1) and prime
    (bit 2), so decode needs nothing but the stream. prep needs no
    flag: the textprep table is always written.
    """
    is_text = textprep.is_text(data)
    t = textprep.choose(data) if prep else textprep.IDENTITY
    body = textprep.forward(t, data)
    e = BinEncoder()
    _run(body, len(body), _primer(is_text, t, prime),
         _ctxs(is_text, text_ctx), e, None)
    flags = is_text | text_ctx << 1 | prime << 2
    return (put_varint(len(body)) + bytes([flags]) + textprep.write(t)
            + e.finish())


def decode(blob: bytes) -> bytes:
    """Decompress the output of encode, whatever its parameters."""
    n, pos = get_varint(blob)
    flags = blob[pos]
    is_text = bool(flags & 1)
    text_ctx = bool(flags & 2)
    prime = bool(flags & 4)
    t, pos = textprep.read(blob, pos + 1)
    d = BinDecoder(blob, pos)
    body = _run(b"", n, _primer(is_text, t, prime),
                _ctxs(is_text, text_ctx), None, d)
    return textprep.inverse(t, body)
