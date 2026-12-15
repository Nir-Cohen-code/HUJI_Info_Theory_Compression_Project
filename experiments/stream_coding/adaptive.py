"""Two predeclared adaptive arithmetic models; no transmitted count tables.

contexts=1: global zero-order counts + Laplace one.
contexts=16: four times the previous-symbol-bucket counts, plus global counts,
plus Laplace one. The caller supplies alphabet, contexts, count and byte extent.
"""

if __package__:
    from .arithmetic import (_BitReader, _BitWriter, HALF, QUARTER,
                             STATE_BITS, THREE_QUARTERS, TOP)
else:
    from arithmetic import (_BitReader, _BitWriter, HALF, QUARTER,
                            STATE_BITS, THREE_QUARTERS, TOP)


MAX_SYMBOLS = 8 << 20
MAX_TOTAL = 32768


class _Counts:
    """Raw observation counts and a Fenwick prefix-sum tree."""

    def __init__(self, alphabet):
        self.values = [0] * alphabet
        self.tree = [0] * (alphabet + 1)
        self.total = 0

    def prefix(self, symbol):
        result = 0
        while symbol:
            result += self.tree[symbol]
            symbol -= symbol & -symbol
        return result

    def add(self, symbol):
        self.values[symbol] += 1
        self.total += 1
        index = symbol + 1
        while index < len(self.tree):
            self.tree[index] += 1
            index += index & -index

    def halve(self):
        self.values = [value // 2 for value in self.values]
        self.total = sum(self.values)
        self.tree = [0] + self.values.copy()
        for index in range(1, len(self.tree)):
            parent = index + (index & -index)
            if parent < len(self.tree):
                self.tree[parent] += self.tree[index]


class _Model:
    def __init__(self, alphabet, contexts):
        if type(alphabet) is not int or not 1 <= alphabet <= 257:
            raise ValueError("Adaptive alphabet must be in 1..257")
        if type(contexts) is not int or contexts not in (1, 16):
            raise ValueError("Adaptive context count must be 1 or 16")
        self.alphabet = alphabet
        self.global_counts = _Counts(alphabet)
        self.local_counts = [_Counts(alphabet) for _ in range(16)] if contexts == 16 else []
        self.rescales = 0

    def prepare(self, previous):
        context = min(15, previous * 16 // self.alphabet) if self.local_counts else 0
        local = self.local_counts[context] if self.local_counts else None
        total = self.global_counts.total + self.alphabet
        if local is not None:
            total += 4 * local.total
        while total > MAX_TOTAL:
            # Halve each table independently, including tables not selected now.
            self.global_counts.halve()
            for counts in self.local_counts:
                counts.halve()
            self.rescales += 1
            total = self.global_counts.total + self.alphabet
            if local is not None:
                total += 4 * local.total
        return context, total

    def interval(self, symbol, context):
        lower = self.global_counts.prefix(symbol) + symbol
        frequency = self.global_counts.values[symbol] + 1
        if self.local_counts:
            local = self.local_counts[context]
            lower += 4 * local.prefix(symbol)
            frequency += 4 * local.values[symbol]
        return lower, lower + frequency

    def find(self, slot, context):
        """Invert the weighted CDF by one Fenwick binary-lifting traversal."""
        global_tree = self.global_counts.tree
        local_tree = self.local_counts[context].tree if self.local_counts else None
        symbol, lower = 0, 0
        step = 1 << (self.alphabet.bit_length() - 1)
        while step:
            candidate = symbol + step
            if candidate <= self.alphabet:
                # This Fenwick node covers exactly 'step' Laplace-one leaves.
                weight = global_tree[candidate] + step
                if local_tree is not None:
                    weight += 4 * local_tree[candidate]
                if lower + weight <= slot:
                    symbol = candidate
                    lower += weight
            step >>= 1
        if symbol >= self.alphabet:
            raise ValueError("Adaptive slot outside model")
        frequency = self.global_counts.values[symbol] + 1
        if self.local_counts:
            frequency += 4 * self.local_counts[context].values[symbol]
        return symbol, lower, lower + frequency

    def update(self, symbol, context):
        self.global_counts.add(symbol)
        if self.local_counts:
            self.local_counts[context].add(symbol)


def encode(symbols, alphabet, contexts=1):
    """Encode integer symbols with an initially empty adaptive model."""
    model = _Model(alphabet, contexts)
    if hasattr(symbols, "__len__") and len(symbols) > MAX_SYMBOLS:
        raise ValueError("Adaptive symbol count exceeds 8 Mi")
    low, high, pending, previous, count = 0, TOP, 0, 0, 0
    writer = _BitWriter()
    for symbol in symbols:
        count += 1
        if count > MAX_SYMBOLS:
            raise ValueError("Adaptive symbol count exceeds 8 Mi")
        if type(symbol) is not int or not 0 <= symbol < alphabet:
            raise ValueError("Symbol outside adaptive alphabet")
        context, total = model.prepare(previous)
        lower, upper = model.interval(symbol, context)
        width = high - low + 1
        high = low + width * upper // total - 1
        low += width * lower // total
        while True:
            if high < HALF:
                writer.bit_and_follow(0, pending)
                pending = 0
            elif low >= HALF:
                writer.bit_and_follow(1, pending)
                pending = 0
                low -= HALF
                high -= HALF
            elif low >= QUARTER and high < THREE_QUARTERS:
                pending += 1
                low -= QUARTER
                high -= QUARTER
            else:
                break
            low <<= 1
            high = (high << 1) | 1
        model.update(symbol, context)
        previous = symbol
    if not count:
        return b""
    writer.bit_and_follow(0 if low < QUARTER else 1, pending + 1)
    for _ in range(STATE_BITS - 2):
        writer.bit(0)
    return writer.finish()


def decode(payload, alphabet, count, contexts=1):
    """Decode from payload/model parameters only, with strict local framing."""
    if type(count) is not int or not 0 <= count <= MAX_SYMBOLS:
        raise ValueError("Adaptive symbol count must be in 0..8*2^20")
    model = _Model(alphabet, contexts)
    if not isinstance(payload, (bytes, bytearray, memoryview)):
        raise ValueError("Adaptive payload must be bytes-like")
    payload = bytes(payload)
    if not count:
        if payload:
            raise ValueError("Empty adaptive message has a nonempty payload")
        return []
    if len(payload) < STATE_BITS // 8:
        raise ValueError("Truncated adaptive initial state")
    reader = _BitReader(payload)
    reader.position = STATE_BITS
    code = int.from_bytes(payload[:4], "big")
    low, high, previous = 0, TOP, 0
    result = []
    for _ in range(count):
        context, total = model.prepare(previous)
        if not low <= code <= high:
            raise ValueError("Adaptive code lies outside its interval")
        width = high - low + 1
        slot = ((code - low + 1) * total - 1) // width
        symbol, lower, upper = model.find(slot, context)
        result.append(symbol)
        high = low + width * upper // total - 1
        low += width * lower // total
        while True:
            if high < HALF:
                pass
            elif low >= HALF:
                low -= HALF
                high -= HALF
                code -= HALF
            elif low >= QUARTER and high < THREE_QUARTERS:
                low -= QUARTER
                high -= QUARTER
                code -= QUARTER
            else:
                break
            low <<= 1
            high = (high << 1) | 1
            code = (code << 1) | reader.bit()
        model.update(symbol, context)
        previous = symbol
    if code != (QUARTER if low < QUARTER else HALF):
        raise ValueError("Noncanonical adaptive final state")
    reader.finish()
    return result


def _self_test(output_path=None):
    """Focused reproducible validation, including a naive independent model."""
    import hashlib
    import json
    from pathlib import Path
    import random
    import subprocess
    import sys
    import time

    started = time.perf_counter()
    rng = random.Random(20261215)
    checks, rejections = 0, 0
    rows, oracle_rows = [], []

    def check(label, condition):
        nonlocal checks
        checks += 1
        if not condition:
            raise AssertionError(label)

    def rejected(label, call):
        nonlocal rejections
        try:
            call()
        except ValueError:
            rejections += 1
        else:
            raise AssertionError("Expected rejection: " + label)

    def digest(symbols):
        return hashlib.sha256(json.dumps(list(symbols), separators=(",", ":")).encode()).hexdigest()

    fixtures = [("empty", [], 256), ("singleton_alphabet", [0] * 40000, 1),
                ("one_symbol", [255], 256),
                ("all_bytes", list(range(256)) * 4, 256),
                ("all_tokens_257", list(range(257)) * 4, 257),
                ("random_4096", list(rng.randbytes(4096)), 256),
                ("context_cycle", list(b"abacabad abacabad \x00\xff") * 1000, 256),
                ("skew_rescaling", rng.choices([0, 1, 127, 255], [997, 1, 1, 1], k=45000), 256)]
    for contexts in (1, 16):
        for name, symbols, alphabet in fixtures:
            begin = time.perf_counter()
            payload = encode(symbols, alphabet, contexts)
            encode_seconds = time.perf_counter() - begin
            begin = time.perf_counter()
            decoded = decode(payload, alphabet, len(symbols), contexts)
            decode_seconds = time.perf_counter() - begin
            check(name + " roundtrip", decoded == symbols)
            check(name + " deterministic", encode(iter(symbols), alphabet, contexts) == payload)
            if alphabet == 1:
                check("singleton exact wire", payload == bytes.fromhex("40000000"))
            rows.append({"case": name, "contexts": contexts, "alphabet": alphabet,
                         "symbols": len(symbols), "payload_bytes": len(payload),
                         "input_json_sha256": digest(symbols),
                         "payload_sha256": hashlib.sha256(payload).hexdigest(),
                         "encode_seconds": encode_seconds, "decode_seconds": decode_seconds,
                         "roundtrip": True, "deterministic": True})
        for symbol in range(256):
            expected = bytes([symbol]) + b"\x40\0\0\0"
            check("uniform initial byte wire", encode([symbol], 256, contexts) == expected)
            check("uniform initial byte decode", decode(expected, 256, 1, contexts) == [symbol])
        for n in range(1, 20):
            symbols = [rng.randrange(17) for _ in range(n)]
            payload = encode(symbols, 17, contexts)
            for cut in range(len(payload)):
                rejected("all byte prefixes", lambda cut=cut: decode(payload[:cut], 17, n, contexts))
            rejected("trailing byte", lambda: decode(payload + b"\0", 17, n, contexts))
            damaged = payload[:-1] + bytes([payload[-1] | 1])
            rejected("bad guard/padding", lambda: decode(damaged, 17, n, contexts))

        # Ordinary lists and sums provide an oracle independent of Fenwick code.
        alphabet = 17
        model = _Model(alphabet, contexts)
        global_counts = [0] * alphabet
        local_counts = [[0] * alphabet for _ in range(16)]
        previous, rescale_count = 0, 0
        for position in range(40000):
            symbol = rng.randrange(alphabet) if position % 13 == 0 else (position // 1000) % alphabet
            context = min(15, previous * 16 // alphabet) if contexts == 16 else 0
            def weights():
                return [global_counts[s] + 1 + (4 * local_counts[context][s] if contexts == 16 else 0)
                        for s in range(alphabet)]
            frequencies = weights()
            while sum(frequencies) > MAX_TOTAL:
                global_counts = [value // 2 for value in global_counts]
                local_counts = [[value // 2 for value in row] for row in local_counts]
                frequencies = weights()
                rescale_count += 1
            actual_context, total = model.prepare(previous)
            check("oracle context/total", (actual_context, total) == (context, sum(frequencies)))
            lower = sum(frequencies[:symbol])
            upper = lower + frequencies[symbol]
            check("oracle encoding interval", model.interval(symbol, context) == (lower, upper))
            check("oracle lower inversion", model.find(lower, context) == (symbol, lower, upper))
            check("oracle upper inversion", model.find(upper - 1, context) == (symbol, lower, upper))
            model.update(symbol, context)
            global_counts[symbol] += 1
            local_counts[context][symbol] += 1
            previous = symbol
        check("rescaling exercised", model.rescales == rescale_count and rescale_count > 0)
        oracle_rows.append({"contexts": contexts, "symbols": 40000, "rescales": rescale_count,
                            "naive_model_matches": True})

    here = Path(__file__).resolve().parent
    fresh_checks = []
    child = ("import hashlib,json,sys;sys.path.insert(0,sys.argv[1]);import adaptive;"
             "r=json.load(sys.stdin);s=adaptive.decode(bytes.fromhex(r['payload']),r['alphabet'],r['count'],r['contexts']);"
             "print(hashlib.sha256(json.dumps(s,separators=(',',':')).encode()).hexdigest())")
    symbols = fixtures[5][1]
    for contexts in (1, 16):
        request = {"payload": encode(symbols, 256, contexts).hex(), "alphabet": 256,
                   "count": len(symbols), "contexts": contexts}
        completed = subprocess.run([sys.executable, "-I", "-c", child, str(here)],
                                   input=json.dumps(request), text=True, capture_output=True,
                                   check=True, timeout=15, cwd="/tmp")
        check("fresh decoder", completed.stdout.strip() == digest(symbols))
        fresh_checks.append({"contexts": contexts, "symbols": len(symbols), "isolated_decoder": True})
    for alphabet, contexts in ((0, 1), (258, 1), (True, 1), (256, 2), (256, True)):
        rejected("invalid model arguments", lambda alphabet=alphabet, contexts=contexts: encode([], alphabet, contexts))
    rejected("bad symbol", lambda: encode([257], 257))
    rejected("boolean symbol", lambda: encode([True], 2))
    rejected("oversized encoded input", lambda: encode(range(MAX_SYMBOLS + 1), 256))
    rejected("oversized decoded count", lambda: decode(b"", 256, MAX_SYMBOLS + 1))
    rejected("negative decoded count", lambda: decode(b"", 256, -1))
    rejected("empty message trailing data", lambda: decode(b"\0", 256, 0))
    rejected("invalid final state", lambda: decode(b"\0" * 4, 1, 1))
    result = {"status": "passed", "seed": 20261215, "checks": checks,
              "expected_rejections": rejections, "elapsed_seconds": time.perf_counter() - started,
              "source_sha256": {name: hashlib.sha256((here / name).read_bytes()).hexdigest()
                                for name in ("adaptive.py", "arithmetic.py", "probability.py")},
              "cases": rows, "independent_model_oracle": oracle_rows,
              "fresh_process_checks": fresh_checks,
              "limitations": "Finite implementation checks, not exhaustive proof or universal corruption detection. Fixture timings are not comparative experiment results."}
    destination = Path(output_path) if output_path else here / "adaptive_checks.json"
    destination.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    import argparse
    import json
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--output")
    args = parser.parse_args()
    if not args.self_test:
        parser.error("pass --self-test to run the focused checks")
    result = _self_test(args.output)
    print(json.dumps({key: result[key] for key in ("status", "checks", "expected_rejections", "elapsed_seconds")}, indent=2))
