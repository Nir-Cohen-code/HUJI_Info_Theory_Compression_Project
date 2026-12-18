"""Instrumented cm-all with independent switches and a constant-size envelope.

All-zero switches reproduce the collaborator's exact original stream after the
12-byte experiment envelope. No raw fallback conceals expansion.
"""
from array import array
from operator import mul
from compression_lab.api import Encoded
from lib import prior, textprep
from lib.binarith import SQUASH, STRETCH, BinEncoder, BinDecoder
from lib.bitio import get_varint, put_varint
from .options import MAGIC, OPTION_BYTES, mask, active

TBITS, LIMIT, CB, LR, W0, MINLEN, APM_RATE, APMW = 23, 30, 10, 2, 8000, 6, 7, 3
RT = [65536 * 2 // (2 * n + 3) for n in range(1 << CB)]
REVERSE = tuple(int(f'{i:08b}'[::-1], 2) for i in range(256))
SUFFIX = {b'tion', b'ing ', b'ed '}


def token_group(token):
    if token in SUFFIX:
        return 'suffix'
    if any(c in token for c in (b'<', b'>', b'[', b']', b'{', b'}', b'&', b"'", b'=', b'http:')):
        return 'markup'
    return 'word'


def choose(data, off, is_text):
    if 'no_text_transform' in off or not is_text:
        return textprep.IDENTITY
    used = set(data)
    free = [b for b in list(range(255, 127, -1)) + list(range(1, 32))
            if b not in used and b not in (9, 10, 13)]
    if not free:
        return textprep.IDENTITY
    cap = free.pop()
    tokens = []
    current = data
    indices = range(len(textprep.TOKENS))
    if 'token_reverse_order' in off:
        indices = reversed(indices)
    threshold = 1 if 'token_no_count_threshold' in off else textprep.MIN_COUNT
    for i in indices:
        if not free:
            break
        token = textprep.TOKENS[i]
        if current.count(token) >= threshold:
            code = free.pop(0)
            current = current.replace(token, bytes([code]))
            tokens.append((i, code))
    # Drop selected transformations without reallocating the other feature's
    # codes. This keeps one-at-a-time removals from changing code selection too.
    tokens = [(i, c) for i, c in tokens if 'no_tokens' not in off
              and 'no_'+token_group(textprep.TOKENS[i])+'_tokens' not in off]
    return textprep.Table(tokens, -1 if 'no_capitals' in off else cap)


def primer(is_text, table, off):
    if 'no_priming' in off:
        return b''
    source = (prior.WIKI if is_text and 'no_wiki_primer' not in off else b'')
    source += prior.MAT_HEADER if 'no_header_primer' not in off else b''
    return source if 'no_primer_transform' in off else textprep.forward(table, source)


class ExactEncoder(BinEncoder):
    def encode(self, bit, p):
        mid = self.x1 + (((self.x2 - self.x1) * p) >> 12)
        if bit:
            self.x2 = mid
        else:
            self.x1 = mid + 1
        while not (self.x1 ^ self.x2) & 0xFF000000:
            self.out.append(self.x2 >> 24)
            self.x1 = (self.x1 << 8) & 0xFFFFFFFF
            self.x2 = ((self.x2 << 8) & 0xFFFFFFFF) | 255


class ExactDecoder(BinDecoder):
    def decode(self, p):
        mid = self.x1 + (((self.x2 - self.x1) * p) >> 12)
        if self.x <= mid:
            bit = 1
            self.x2 = mid
        else:
            bit = 0
            self.x1 = mid + 1
        while not (self.x1 ^ self.x2) & 0xFF000000:
            self.x1 = (self.x1 << 8) & 0xFFFFFFFF
            self.x2 = ((self.x2 << 8) & 0xFFFFFFFF) | 255
            self.x = ((self.x << 8) & 0xFFFFFFFF) | self._byte()
        return bit


class PackedEncoder:
    def __init__(self):
        self.out = bytearray()
        self.partial = self.count = 0

    def encode(self, bit, p):
        self.partial = (self.partial << 1) | bit
        self.count += 1
        if self.count == 8:
            self.out.append(self.partial)
            self.partial = self.count = 0

    def finish(self):
        if self.count:
            raise ValueError('Only whole bytes expected')
        return bytes(self.out)


class PackedDecoder:
    def __init__(self, blob, start):
        self.blob, self.pos = blob, start * 8

    def decode(self, p):
        if self.pos >= len(self.blob)*8:
            raise ValueError('Truncated bit stream')
        result = (self.blob[self.pos//8] >> (7-self.pos%8)) & 1
        self.pos += 1
        return result


def run(src, n, priming, ctxs, off, enc=None, dec=None):
    table_mask = (1 << TBITS) - 1
    scatter = [(c * 0x9E3779B1) & table_mask for c in range(256)]
    table = array('I', [32768 << CB]) * (1 << TBITS)
    order0 = 'no_order0' not in off
    model_ids = list(ctxs) + ([9] if order0 else [])
    nin = len(model_ids) + 1
    weights = [[W0] * nin for _ in range(512)]
    initial = [SQUASH[min(max((i-16)*128, -2047), 2047)+2048]*16 for i in range(33)]
    apm = ([32768] * 33 if 'apm_flat_initialization' in off else initial) * 256
    confidence = [32768 << 4] * 64
    st, sq, rt = STRETCH, SQUASH, RT
    cmask, shift = (1 << CB)-1, CB+4
    match_on = 'no_match' not in off
    banks = 'separate_model_banks' in off
    partial = 'no_partial_byte_context' not in off
    learn_counts = 'no_counter_learning' not in off
    constant_rate = 'constant_counter_rate' in off
    count_cap = cmask if 'no_counter_cap' in off else LIMIT
    learn_weights = not off.intersection(('no_weight_learning','mixer_equal_logodds','mixer_probability_mean'))
    mean_logits, mean_probs = 'mixer_equal_logodds' in off, 'mixer_probability_mean' in off
    global_weights = 'mixer_global_weights' in off
    weight_match, weight_prefix = 'mixer_no_match_context' not in off, 'mixer_no_prefix_context' not in off
    sign_gradient = 'mixer_sign_gradient' in off
    apm_on = 'no_apm' not in off
    apm_learn = 'no_apm_learning' not in off
    apm_global = 'apm_global_context' in off
    apm_nearest = 'apm_nearest_bucket' in off
    apm_blend = 4 if 'apm_only' in off else APMW
    update_both = 'apm_update_both' in off
    match_global, match_fixed = 'match_global_confidence' in off, 'match_fixed_confidence' in off
    prefix_gate = 'match_no_prefix_gate' not in off
    cancel_bit = 'match_no_bit_cancel' not in off
    continuation = 'match_no_continuation' not in off
    first_match = 'match_first_occurrence' in off
    word_fold = 'case_sensitive_words' not in off
    lsb = 'least_significant_bit_first' in off
    coarse = 'probability_eight_bits' in off
    prime_counts = 'no_primer_counter_updates' not in off
    prime_weights = 'no_primer_weight_updates' not in off
    prime_apm = 'no_primer_apm_updates' not in off
    prime_match = 'no_primer_match_updates' not in off
    hist, mtab = bytearray(), {}
    ptr = mlen = h = wh = pwh = lp = 0
    out = bytearray()
    np = len(priming)
    for pos in range(np+n):
        coding = pos >= np
        if pos == np and 'reset_primer_history' in off:
            hist, mtab = bytearray(), {}
            ptr = mlen = h = wh = pwh = lp = 0
        x = priming[pos] if not coding else src[pos-np] if enc is not None else 0
        if lsb:
            x = REVERSE[x]
        cv = [h & 255, h & 65535, h & 0xFFFFFF, h & 0xFFFFFFFF,
              h & 0xFFFFFFFFFF, h & 0xFFFFFFFFFFFF, wh, wh | pwh << 32,
              lp << 16 | (h & 65535)]
        bases = [(((cv[i] << 4 | i) * 0x9E3779B97F4A7C15) >> 20) & table_mask for i in ctxs]
        if order0:
            bases.append(0)
        eb = ((REVERSE[hist[ptr]] if lsb else hist[ptr]) | 256) if mlen and match_on else 0
        mi = 0 if match_global else min(mlen, 63)
        c1 = 0 if apm_global else (h & 255) * 33
        c0 = 1
        for j in range(7, -1, -1):
            sc = scatter[c0 if partial else 1 << (7-j)]
            idx = [b ^ sc for b in bases]
            if banks:
                idx = [(model << 19) | (i & ((1 << 19)-1)) for model, i in zip(model_ids, idx)]
            vs = [table[i] for i in idx]
            sts = [st[v >> shift] for v in vs]
            ebit = -1
            if eb and (not prefix_gate or (eb >> (j+1)) == c0):
                ebit = (eb >> j) & 1
                s = st[confidence[mi] >> 8]
                sts.append(s if ebit else -s)
            else:
                sts.append(0)
            wi = 0 if global_weights else ((c0 if weight_prefix else 0) | (((ebit >= 0) << 8) if weight_match else 0))
            ws = weights[wi]
            dot = sum(sts)//nin if mean_logits else sum(map(mul, ws, sts)) >> 16
            dot = min(max(dot, -2047), 2047)
            p = sq[dot+2048]
            if mean_probs:
                probs = [v >> shift for v in vs]
                mp = confidence[mi] >> 8
                probs.append(mp if ebit == 1 else 4096-mp if ebit == 0 else 2048)
                p = min(max(sum(probs)//nin, 1), 4095)
                dot = st[p]
            if apm_on:
                a = dot + 2048
                ai, aw = c1 + (a >> 7), a & 127
                pa = apm[ai + (aw >= 64)] >> 4 if apm_nearest else (apm[ai]*(128-aw)+apm[ai+1]*aw) >> 11
                pf = (p*(4-apm_blend)+pa*apm_blend) >> 2
            else:
                pf = p
            pf = min(max(pf, 1), 4095)
            if coarse:
                pf = min(max(((pf+8) >> 4) << 4, 1), 4095)
            if not coding:
                bit = (x >> j) & 1
            elif enc is not None:
                bit = (x >> j) & 1
                enc.encode(bit, pf)
            else:
                bit = dec.decode(pf)
            if learn_weights and (coding or prime_weights):
                err = ((bit << 12)-p)*LR
                if sign_gradient:
                    weights[wi] = [w + (((256 if s > 0 else -256 if s < 0 else 0)*err) >> 12) for w, s in zip(ws, sts)]
                else:
                    weights[wi] = [w + ((s*err) >> 12) for w, s in zip(ws, sts)]
            target = bit << 16
            if apm_on and apm_learn and (coding or prime_apm):
                if update_both:
                    apm[ai] += ((target-apm[ai])*(128-aw)) >> (APM_RATE+7)
                    apm[ai+1] += ((target-apm[ai+1])*aw) >> (APM_RATE+7)
                elif aw < 64:
                    apm[ai] += (target-apm[ai]) >> APM_RATE
                else:
                    apm[ai+1] += (target-apm[ai+1]) >> APM_RATE
            if learn_counts and (coding or prime_counts):
                for i, v in zip(idx, vs):
                    c = v & cmask
                    rate = rt[LIMIT] if constant_rate else rt[c]
                    table[i] = v + ((((target-(v >> CB))*rate) >> 16) << CB) + (c < count_cap)
            if ebit >= 0:
                if not match_fixed and (coding or prime_match):
                    m16 = confidence[mi] >> 4
                    m16 += (((ebit == bit) << 16)-m16) >> 5
                    confidence[mi] = m16 << 4
                if ebit != bit and cancel_bit:
                    eb = 0
            c0 = (c0 << 1) | bit
        x = REVERSE[c0 & 255] if lsb else c0 & 255
        if coding:
            out.append(x)
        h = ((h << 8) | x) & 0xFFFFFFFFFFFFFFFF
        if 97 <= x <= 122 or 65 <= x <= 90:
            wh = ((wh*271)+(x | 32 if word_fold else x)) & 0xFFFFFFFF
        else:
            if wh:
                pwh = wh
            wh = 0
            if not (48 <= x <= 57 or x == 32):
                lp = x
        if match_on:
            if mlen:
                if hist[ptr] == x:
                    mlen += 1
                    ptr += 1
                else:
                    mlen = 0
            hist.append(x)
            if not continuation:
                mlen = 0
            if len(hist) >= MINLEN:
                key = h & ((1 << (8*MINLEN))-1)
                if not mlen:
                    candidate = mtab.get(key)
                    if candidate is not None:
                        ptr, mlen = candidate, MINLEN
                if not first_match or key not in mtab:
                    mtab[key] = len(hist)
    return bytes(out)


def contexts(is_text, off):
    selected = [] if 'no_byte_contexts' in off else [i for i in range(6) if 'no_order'+str(i+1) not in off]
    if is_text and 'no_text_contexts' not in off:
        selected += [i for i, name in ((6,'no_current_word'),(7,'no_word_pair'),(8,'no_punctuation')) if name not in off]
    return tuple(selected)


def encode(data: bytes, disable=()) -> Encoded:
    if type(data) is not bytes or len(data) > 1 << 20:
        raise ValueError('Expected bytes <=1 MiB')
    config = mask(disable)
    off = active(config)
    is_text = 'force_text_detection' in off or textprep.is_text(data)
    t = choose(data, off, is_text)
    body = textprep.forward(t, data)
    priming = primer(is_text, t, off)
    encoder = PackedEncoder() if 'no_arithmetic' in off else ExactEncoder() if 'coder_exact_multiply' in off else BinEncoder()
    run(body, len(body), priming, contexts(is_text, off), off, enc=encoder)
    if 'coder_four_byte_finish' in off and 'no_arithmetic' not in off:
        coded = bytes(encoder.out) + encoder.x1.to_bytes(4, 'big')
    else:
        coded = encoder.finish()
    old_flags = int(is_text) | int('no_text_contexts' not in off) << 1 | int('no_priming' not in off) << 2
    header = put_varint(len(body)) + bytes([old_flags]) + textprep.write(t)
    wire = MAGIC + config.to_bytes(OPTION_BYTES, 'little') + header + coded
    return Encoded(wire, wire, {'experiment_header_bytes':len(MAGIC)+OPTION_BYTES,
        'model_header_bytes':len(header), 'entropy_payload_bytes':len(coded),
        'transformed_bytes':len(body), 'primer_replayed_bytes':len(priming),
        'selected_tokens':len(t.tokens), 'capital_conversion':t.cap >= 0,
        'text_detected':bool(is_text), 'contexts':list(contexts(is_text, off)),
        'disabled_or_replaced':list(disable), 'scope':'No raw fallback. Static primer and token dictionary are shared implementation assets, not transmitted per file.'})


def decode(blob: bytes) -> bytes:
    if not blob.startswith(MAGIC) or len(blob) < 12:
        raise ValueError('Invalid experiment frame')
    off = active(int.from_bytes(blob[4:12], 'little'))
    n, pos = get_varint(blob, 12)
    if n > 2 << 20:
        raise ValueError('Transformed input bound exceeded')
    is_text = bool(blob[pos] & 1)
    t, pos = textprep.read(blob, pos+1)
    decoder = PackedDecoder(blob, pos) if 'no_arithmetic' in off else ExactDecoder(blob, pos) if 'coder_exact_multiply' in off else BinDecoder(blob, pos)
    body = run(b'', n, primer(is_text, t, off), contexts(is_text, off), off, dec=decoder)
    result = textprep.inverse(t, body)
    if len(result) > 1 << 20:
        raise ValueError('Decoded input bound exceeded')
    return result
