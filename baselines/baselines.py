"""Baseline compressors from the course notes (Ordentlich, Ch. 3), unmodified.
Each codec is a pair enc(bytes)->bytes, dec(bytes)->bytes and is roundtrip-checked.
Run:  python3 baselines.py "<folder with Samp*.bin>"
"""
import sys, os, time, heapq, zlib, bz2, lzma, math
from collections import Counter

# ---------------- bit I/O ----------------
class BitWriter:
    def __init__(self): self.buf = bytearray(); self.acc = 0; self.n = 0
    def bit(self, b):
        self.acc = (self.acc << 1) | b; self.n += 1
        if self.n == 8: self.buf.append(self.acc); self.acc = 0; self.n = 0
    def bits(self, v, k):
        for i in range(k - 1, -1, -1): self.bit((v >> i) & 1)
    def done(self):
        if self.n: self.buf.append(self.acc << (8 - self.n)); self.acc = 0; self.n = 0
        return bytes(self.buf)
class BitReader:
    def __init__(self, data): self.d = data; self.p = 0
    def bit(self):
        i = self.p >> 3
        b = (self.d[i] >> (7 - (self.p & 7))) & 1 if i < len(self.d) else 0
        self.p += 1; return b
    def bits(self, k):
        v = 0
        for _ in range(k): v = (v << 1) | self.bit()
        return v

def put_len(n): return n.to_bytes(4, 'big')   # 4-byte original-length header
def get_len(b): return int.from_bytes(b[:4], 'big')

# ---------------- 1. static Huffman, order 0 ----------------
def huff_lengths(freq):
    heap = [(f, i, (s,)) for i, (s, f) in enumerate(freq.items())]
    heapq.heapify(heap); L = {s: 0 for s in freq}
    if len(heap) == 1: L[heap[0][2][0]] = 1; return L
    cnt = len(heap)
    while len(heap) > 1:
        f1, _, a = heapq.heappop(heap); f2, _, b = heapq.heappop(heap)
        for s in a + b: L[s] += 1
        heapq.heappush(heap, (f1 + f2, cnt, a + b)); cnt += 1
    return L
def canonical(L):
    code = {}; c = 0; prev = 0
    for s, l in sorted(L.items(), key=lambda t: (t[1], t[0])):
        c <<= (l - prev); code[s] = (c, l); c += 1; prev = l
    return code
def huff_enc(data):
    w = BitWriter()
    if not data: return put_len(0)
    L = huff_lengths(Counter(data))
    for s in range(256): w.bits(L.get(s, 0), 5)          # header: 256 x 5-bit code lengths
    code = canonical(L)
    for x in data: c, l = code[x]; w.bits(c, l)
    return put_len(len(data)) + w.done()
def huff_dec(blob):
    n = get_len(blob); r = BitReader(blob[4:])
    if n == 0: return b''
    L = {s: l for s in range(256) for l in [r.bits(5)] if l}
    inv = {v: s for s, v in canonical(L).items()}
    out = bytearray()
    while len(out) < n:
        c = 0; l = 0
        while True:
            c = (c << 1) | r.bit(); l += 1
            if (c, l) in inv: out.append(inv[(c, l)]); break
    return bytes(out)

# ---------------- 2. arithmetic coder (integer, Witten-Neal-Cleary) ----------------
P = 32; TOP = (1 << P) - 1; HALF = 1 << (P - 1); QTR = 1 << (P - 2)
class AEnc:
    def __init__(self): self.lo = 0; self.hi = TOP; self.pend = 0; self.w = BitWriter()
    def _out(self, b):
        self.w.bit(b)
        for _ in range(self.pend): self.w.bit(1 - b)
        self.pend = 0
    def encode(self, cl, ch, tot):
        rng = self.hi - self.lo + 1
        self.hi = self.lo + rng * ch // tot - 1; self.lo = self.lo + rng * cl // tot
        while True:
            if self.hi < HALF: self._out(0)
            elif self.lo >= HALF: self._out(1); self.lo -= HALF; self.hi -= HALF
            elif self.lo >= QTR and self.hi < 3 * QTR: self.pend += 1; self.lo -= QTR; self.hi -= QTR
            else: break
            self.lo <<= 1; self.hi = (self.hi << 1) | 1
    def finish(self):
        self.pend += 1; self._out(0 if self.lo < QTR else 1); return self.w.done()
class ADec:
    def __init__(self, data):
        self.r = BitReader(data); self.lo = 0; self.hi = TOP; self.v = self.r.bits(P)
    def target(self, tot):
        rng = self.hi - self.lo + 1; return ((self.v - self.lo + 1) * tot - 1) // rng
    def consume(self, cl, ch, tot):
        rng = self.hi - self.lo + 1
        self.hi = self.lo + rng * ch // tot - 1; self.lo = self.lo + rng * cl // tot
        while True:
            if self.hi < HALF: pass
            elif self.lo >= HALF: self.lo -= HALF; self.hi -= HALF; self.v -= HALF
            elif self.lo >= QTR and self.hi < 3 * QTR: self.lo -= QTR; self.hi -= QTR; self.v -= QTR
            else: break
            self.lo <<= 1; self.hi = (self.hi << 1) | 1; self.v = (self.v << 1) | self.r.bit()

class Fenwick:   # adaptive frequency table over 256 symbols, init all counts = 1 (Laplace)
    __slots__ = ('t', 'tot')
    def __init__(self):
        self.t = [0] + [i & -i for i in range(1, 257)]; self.tot = 256
    def add(self, s, d):
        i = s + 1
        while i <= 256: self.t[i] += d; i += i & -i
        self.tot += d
    def cum(self, s):          # sum of counts of symbols < s
        i = s; r = 0
        while i: r += self.t[i]; i -= i & -i
        return r
    def find(self, target):    # symbol s with cum(s) <= target < cum(s+1)
        pos = 0; bm = 256
        while bm:
            n = pos + bm
            if n <= 256 and self.t[n] <= target: pos = n; target -= self.t[n]
            bm >>= 1
        return pos

def ctx_of(hist, k): return hist & ((1 << (8 * k)) - 1)
def ac_enc(data, k=0):
    e = AEnc(); models = {}; h = 0
    for x in data:
        c = ctx_of(h, k); m = models.get(c)
        if m is None: m = models[c] = Fenwick()
        cl = m.cum(x); e.encode(cl, cl + m.cum(x + 1) - cl if False else cl + (m.cum(x + 1) - cl), m.tot)
        m.add(x, 1); h = ((h << 8) | x) & 0xFFFFFFFF
    return put_len(len(data)) + e.finish()
def ac_dec(blob, k=0):
    n = get_len(blob); d = ADec(blob[4:]); models = {}; h = 0; out = bytearray()
    for _ in range(n):
        c = ctx_of(h, k); m = models.get(c)
        if m is None: m = models[c] = Fenwick()
        x = m.find(d.target(m.tot)); cl = m.cum(x)
        d.consume(cl, m.cum(x + 1), m.tot); m.add(x, 1)
        out.append(x); h = ((h << 8) | x) & 0xFFFFFFFF
    return bytes(out)

# ---------------- 3. plain LZ77 triples (j, l, next) as in Sec. 3.4.1 ----------------
def elias_delta_w(w, k):          # k >= 1 ;  ~ log k + 2 log log k + O(1) bits  (eq. 3.40)
    n = k.bit_length(); nn = n.bit_length()
    w.bits(0, nn - 1); w.bits(n, nn); w.bits(k & ((1 << (n - 1)) - 1), n - 1)
def elias_delta_r(r):
    z = 0
    while r.bit() == 0: z += 1
    n = (1 << z) | r.bits(z)
    return (1 << (n - 1)) | r.bits(n - 1)
MINM = 3; CHAIN = 256
def lz77_enc(data):
    w = BitWriter(); N = len(data); i = 0; head = {}; prev = [-1] * N
    def ins(p):
        if p + MINM <= N:
            key = data[p:p + MINM]; prev[p] = head.get(key, -1); head[key] = p
    while i < N:
        bl = 0; bj = 0
        if i + MINM <= N:
            p = head.get(data[i:i + MINM], -1); steps = 0
            while p >= 0 and steps < CHAIN:
                l = 0
                while i + l < N - 1 and data[p + l] == data[i + l]: l += 1   # leave room for 'next'
                if l > bl: bl, bj = l, i - p
                p = prev[p]; steps += 1
        if bl < MINM: bl = 0; bj = 0
        elias_delta_w(w, bj + 1); elias_delta_w(w, bl + 1); w.bits(data[i + bl], 8)
        for q in range(i, i + bl + 1): ins(q)
        i += bl + 1
    return put_len(N) + w.done()
def lz77_dec(blob):
    n = get_len(blob); r = BitReader(blob[4:]); out = bytearray()
    while len(out) < n:
        j = elias_delta_r(r) - 1; l = elias_delta_r(r) - 1
        for _ in range(l): out.append(out[-j])
        out.append(r.bits(8))
    return bytes(out)

# ---------------- entropy references ----------------
def emp_cond_entropy(data, k):    # empirical H(X_t | X_{t-k}^{t-1}) in bits/byte
    joint = Counter(data[i - k:i + 1] for i in range(k, len(data)))
    ctx = Counter()
    for s, c in joint.items(): ctx[s[:k]] += c
    n = sum(joint.values())
    return -sum(c * math.log2(c / ctx[s[:k]]) for s, c in joint.items()) / n

CODECS = [
    ("Huffman (order-0, static)", huff_enc, huff_dec),
    ("Arithmetic adaptive order-0", lambda d: ac_enc(d, 0), lambda b: ac_dec(b, 0)),
    ("Arithmetic adaptive order-1", lambda d: ac_enc(d, 1), lambda b: ac_dec(b, 1)),
    ("Arithmetic adaptive order-2", lambda d: ac_enc(d, 2), lambda b: ac_dec(b, 2)),
    ("LZ77 plain triples (Elias-delta)", lz77_enc, lz77_dec),
    ("[ref] zlib -9 (LZ77+Huffman)", lambda d: zlib.compress(d, 9), zlib.decompress),
    ("[ref] bz2 -9 (BWT)", lambda d: bz2.compress(d, 9), bz2.decompress),
    ("[ref] lzma -9e (LZ77+range coder)", lambda d: lzma.compress(d, format=lzma.FORMAT_RAW, filters=[{"id": lzma.FILTER_LZMA2, "preset": 9 | lzma.PRESET_EXTREME}]),
        lambda b: lzma.decompress(b, format=lzma.FORMAT_RAW, filters=[{"id": lzma.FILTER_LZMA2, "preset": 9 | lzma.PRESET_EXTREME}])),
]

if __name__ == "__main__":
    folder = sys.argv[1]
    files = [f"Samp{i}.bin" for i in range(1, 5)]
    datas = {f: open(os.path.join(folder, f), 'rb').read() for f in files}
    print("file sizes:", {f: len(d) for f, d in datas.items()})
    for f, d in datas.items():
        print(f"{f}: H0={emp_cond_entropy(d,0):.3f}  H1={emp_cond_entropy(d,1):.3f}  H2={emp_cond_entropy(d,2):.3f} bits/byte"
              f"  -> n*H0/8={len(d)*emp_cond_entropy(d,0)/8:.0f} B")
    rows = []
    for name, enc, dec in CODECS:
        sizes = []; times = []
        for f, d in datas.items():
            t0 = time.time(); y = enc(d); t1 = time.time(); z = dec(y); t2 = time.time()
            assert z == d, f"ROUNDTRIP FAIL {name} {f}"
            sizes.append(len(y)); times.append((t1 - t0, t2 - t1))
        # edge cases
        for e in [b'', b'a', bytes(range(256)) * 3, b'ab' * 500]:
            assert dec(enc(e)) == e, f"edge FAIL {name} {e[:8]}"
        rows.append((name, sizes, max(a for a, _ in times), max(b for _, b in times)))
        print(f"{name:38s} " + " ".join(f"{s:7d}" for s in sizes) + f"  total={sum(sizes):7d}  max enc {rows[-1][2]:.2f}s dec {rows[-1][3]:.2f}s", flush=True)
