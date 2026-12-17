"""Handwritten static 32-bit integer arithmetic coder, MSB-first wire bits.

The caller supplies the frequency table and decoded symbol count. Nonempty
payloads include a canonical two-bit final choice plus 30 actual zero guard
bits: decoding never synthesizes bits beyond the payload. See ARITHMETIC.md.
No compression library or existing entropy coder supplies this implementation.
"""

if __package__:
    from .probability import cumulative
else:
    from probability import cumulative


STATE_BITS = 32
FULL = 1 << STATE_BITS
TOP = FULL - 1
QUARTER = FULL >> 2
HALF = FULL >> 1
THREE_QUARTERS = QUARTER * 3
MAX_TOTAL = 4096
# A <=1 MiB input can produce >1 Mi distance-extra-bit symbols after splitting.
MAX_SYMBOLS = 8 << 20


class _BitWriter:
    def __init__(self):
        self.data = bytearray()
        self.buffer = 0
        self.width = 0

    def bit(self, value):
        self.buffer = (self.buffer << 1) | value
        self.width += 1
        if self.width == 8:
            self.data.append(self.buffer)
            self.buffer = self.width = 0

    def bit_and_follow(self, value, pending):
        self.bit(value)
        for _ in range(pending):
            self.bit(1 - value)

    def finish(self):
        if self.width:
            self.data.append(self.buffer << (8 - self.width))
        return bytes(self.data)


class _BitReader:
    def __init__(self, data):
        self.data = data
        self.position = 0

    def bit(self):
        position = self.position
        if position >= len(self.data) * 8:
            raise ValueError("Truncated arithmetic payload")
        self.position = position + 1
        return (self.data[position >> 3] >> (7 - (position & 7))) & 1

    def finish(self):
        remaining = len(self.data) * 8 - self.position
        if remaining > 7:
            raise ValueError("Trailing arithmetic payload bytes")
        for _ in range(remaining):
            if self.bit():
                raise ValueError("Nonzero arithmetic byte padding")


def _model(freqs):
    cumulative_freqs = cumulative(freqs)
    total = cumulative_freqs[-1]
    if total > MAX_TOTAL:
        raise ValueError("Arithmetic frequency total exceeds 4096")
    return cumulative_freqs, total


def encode(symbols, freqs):
    """Encode at most 8*2^20 integer symbols under the supplied static model.

    Frequencies may total 1..4096. An all-zero model is valid only for an empty
    message; all empty messages have the empty payload. A nonempty singleton
    message uses the same finalization as any other message (four bytes).
    """
    cdf, total = _model(freqs)
    if hasattr(symbols, "__len__") and len(symbols) > MAX_SYMBOLS:
        raise ValueError("Arithmetic symbol count exceeds 8 Mi")
    low, high, pending = 0, TOP, 0
    writer = _BitWriter()
    count = 0
    for symbol in symbols:
        count += 1
        if count > MAX_SYMBOLS:
            raise ValueError("Arithmetic symbol count exceeds 8 Mi")
        if type(symbol) is not int or not 0 <= symbol < len(cdf) - 1:
            raise ValueError("Symbol outside arithmetic alphabet")
        if cdf[symbol] == cdf[symbol + 1]:
            raise ValueError("Cannot encode a zero-frequency symbol")
        width = high - low + 1
        high = low + width * cdf[symbol + 1] // total - 1
        low += width * cdf[symbol] // total
        while True:
            if high < HALF:                         # E1: lower half
                writer.bit_and_follow(0, pending)
                pending = 0
            elif low >= HALF:                       # E2: upper half
                writer.bit_and_follow(1, pending)
                pending = 0
                low -= HALF
                high -= HALF
            elif low >= QUARTER and high < THREE_QUARTERS:  # E3: middle half
                pending += 1
                low -= QUARTER
                high -= QUARTER
            else:
                break
            low <<= 1
            high = (high << 1) | 1
    if not count:
        return b""
    # The final normalized interval contains Q1 if low<Q1, else HALF.
    # Resolve every deferred E3 bit and choose exactly that point.
    writer.bit_and_follow(0 if low < QUARTER else 1, pending + 1)
    for _ in range(STATE_BITS - 2):
        writer.bit(0)
    return writer.finish()


def decode(payload, freqs, count):
    """Decode exactly count symbols; reject truncation/noncanonical framing.

    Validation is not a checksum: a changed payload/table/count may describe a
    different valid message. No original symbols are consulted by this method.
    """
    if type(count) is not int or not 0 <= count <= MAX_SYMBOLS:
        raise ValueError("Arithmetic symbol count must be in 0..8*2^20")
    if not isinstance(payload, (bytes, bytearray, memoryview)):
        raise ValueError("Arithmetic payload must be bytes-like")
    payload = bytes(payload)
    cdf, total = _model(freqs)
    if not count:
        if payload:
            raise ValueError("Empty arithmetic message has a nonempty payload")
        return []
    if not total:
        raise ValueError("Nonempty arithmetic message has an empty model")
    if len(payload) < STATE_BITS // 8:
        raise ValueError("Truncated arithmetic initial state")
    # A 4096-entry direct inverse CDF avoids per-symbol alphabet searches.
    inverse = [0] * total
    for symbol in range(len(cdf) - 1):
        for slot in range(cdf[symbol], cdf[symbol + 1]):
            inverse[slot] = symbol
    reader = _BitReader(payload)
    code = int.from_bytes(payload[:4], "big")
    reader.position = STATE_BITS
    low, high = 0, TOP
    result = []
    for _ in range(count):
        if not low <= code <= high:
            raise ValueError("Arithmetic code lies outside its interval")
        width = high - low + 1
        slot = ((code - low + 1) * total - 1) // width
        symbol = inverse[slot]
        result.append(symbol)
        high = low + width * cdf[symbol + 1] // total - 1
        low += width * cdf[symbol] // total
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
    expected_code = QUARTER if low < QUARTER else HALF
    if code != expected_code:
        raise ValueError("Noncanonical arithmetic final state")
    reader.finish()
    return result


def _self_test(output_path=None):
    """Reproduce focused coder checks; does not run on module import."""
    import array
    import hashlib
    import json
    from pathlib import Path
    import random
    import sys
    import time
    if __package__:
        from .probability import normalize_counts
    else:
        from probability import normalize_counts

    started = time.perf_counter()
    rng = random.Random(20261214)
    checks = 0
    rejection_checks = 0
    rows = []

    def check(label, condition):
        nonlocal checks
        checks += 1
        if not condition:
            raise AssertionError(label)

    def rejected(label, operation):
        nonlocal rejection_checks
        try:
            operation()
        except ValueError:
            rejection_checks += 1
        else:
            raise AssertionError("Expected rejection: " + label)

    def packed_bits(bits):
        padded = bits + "0" * (-len(bits) % 8)
        return bytes(int(padded[i:i + 8], 2) for i in range(0, len(padded), 8))

    def case(name, symbols, alphabet, explicit_freqs=None):
        counts = [0] * alphabet
        for symbol in symbols:
            counts[symbol] += 1
        freqs = normalize_counts(counts) if explicit_freqs is None else explicit_freqs
        before = time.perf_counter()
        payload = encode(symbols, freqs)
        encode_seconds = time.perf_counter() - before
        before = time.perf_counter()
        decoded = decode(payload, freqs, len(symbols))
        decode_seconds = time.perf_counter() - before
        check(name + " roundtrip", decoded == list(symbols))
        check(name + " deterministic", payload == encode(iter(symbols), freqs))
        packed = array.array("H", symbols)
        if sys.byteorder != "little":
            packed.byteswap()
        rows.append({"case": name, "symbols": len(symbols), "alphabet": alphabet,
                     "used_symbols": sum(bool(x) for x in counts),
                     "frequency_total": sum(freqs), "payload_bytes": len(payload),
                     "symbols_u16le_sha256": hashlib.sha256(packed.tobytes()).hexdigest(),
                     "payload_sha256": hashlib.sha256(payload).hexdigest(),
                     "encode_seconds": encode_seconds, "decode_seconds": decode_seconds,
                     "roundtrip": True, "deterministic": True})
        return payload, freqs

    check("empty model", normalize_counts([]) == [])
    check("zero model", normalize_counts([0] * 257) == [0] * 257)
    check("tie order", normalize_counts([1, 1, 1]) == [1366, 1365, 1365])
    check("sparse singleton", normalize_counts([0, 7, 0]) == [0, 4096, 0])
    check("cumulative sparse", cumulative([0, 2, 0, 3]) == [0, 0, 2, 2, 5])
    for _ in range(100):
        counts = [rng.randrange(20) if rng.randrange(3) else 0
                  for _ in range(rng.randrange(300))]
        freqs = normalize_counts(counts)
        check("normalization total", sum(freqs) == (4096 if any(counts) else 0))
        check("normalization support", [bool(v) for v in counts] == [bool(v) for v in freqs])
        check("normalization deterministic", freqs == normalize_counts(counts))
    case("empty_alphabet", [], 0)
    case("empty_257", [], 257)
    case("empty_nonzero_model", [], 3, [1, 2, 1])
    payload, _ = case("sparse_singleton", [211] * 4096, 256)
    check("singleton exact wire", payload == bytes.fromhex("40000000"))
    case("every_byte", list(range(256)) * 16, 256)
    case("every_token_257", list(range(257)) * 12, 257)
    case("random_bytes_16k", rng.randbytes(16384), 256)
    sparse = rng.choices([17, 93, 255], weights=[4096, 100, 1], k=8192)
    case("sparse_skewed", sparse, 256)
    skewed = [0] * 16000 + [128] * 17 + [255] * 113
    rng.shuffle(skewed)
    case("rare_symbols", skewed, 256)
    middle, _ = case("4096_consecutive_E3", [1] * 4096, 3, [1024, 2048, 1024])
    check("independent E3 wire", middle == packed_bits("0" + "1" * 4097 + "0" * 30))
    literal = b"abcabcabc \x00\xff"
    uniform_model = [16] * 256
    check("independent uniform byte wire", encode(literal, uniform_model) == literal + b"\x40\0\0\0")
    check("independent uniform byte decoding", decode(literal + b"\x40\0\0\0", uniform_model, len(literal)) == list(literal))
    for length in range(1, 34):
        bits = [rng.randrange(2) for _ in range(length)]
        expected = packed_bits("".join(map(str, bits)) + "01" + "0" * 30)
        payload = encode(bits, [2048, 2048])
        check("independent binary wire", payload == expected)
        check("independent binary decoding", decode(expected, [2048, 2048], length) == bits)
        for cut in range(len(payload)):
            rejected("every byte truncation", lambda cut=cut: decode(payload[:cut], [2048, 2048], length))
        rejected("trailing zero byte", lambda: decode(payload + b"\0", [2048, 2048], length))
        # The last bit is either guard data or alignment padding; both are zero.
        corrupted = payload[:-1] + bytes([payload[-1] | 1])
        rejected("nonzero guard/padding", lambda: decode(corrupted, [2048, 2048], length))
    for counts, total in (([1, 1, 1], 2), ([-1], 4096), ([True], 4096), ([1], 0), ([0.5], 4096)):
        rejected("invalid normalization", lambda counts=counts, total=total: normalize_counts(counts, total))
    for freqs in ([-1], [4097], [0.5], [True]):
        rejected("invalid encoder model", lambda freqs=freqs: encode([], freqs))
        rejected("invalid decoder model", lambda freqs=freqs: decode(b"", freqs, 0))
    rejected("zero-frequency symbol", lambda: encode([1], [4096, 0]))
    rejected("symbol beyond alphabet", lambda: encode([2], [4096, 0]))
    rejected("negative symbol", lambda: encode([-1], [4096]))
    rejected("boolean symbol", lambda: encode([True], [2048, 2048]))
    rejected("empty nonempty wire", lambda: decode(b"\0", [4096], 0))
    rejected("empty model nonempty count", lambda: decode(b"\0" * 4, [0], 1))
    rejected("negative decoded count", lambda: decode(b"", [], -1))
    rejected("excessive decoded count", lambda: decode(b"", [4096], MAX_SYMBOLS + 1))
    rejected("noncanonical final point", lambda: decode(b"\0" * 4, [4096], 1))
    test_symbols = 1 << 20
    case("1mi_symbols_singleton", [0] * test_symbols, 1)
    case("1mi_symbols_random_bytes", rng.randbytes(test_symbols), 256)
    rejected("excessive encoded count", lambda: encode(range(MAX_SYMBOLS + 1), [4096]))
    here = Path(__file__).resolve().parent
    result = {"status": "passed", "seed": 20261214,
              "checks": checks, "expected_rejections": rejection_checks,
              "maximum_symbols_limit": MAX_SYMBOLS,
              "largest_symbols_tested": test_symbols,
              "elapsed_seconds": time.perf_counter() - started,
              "limitations": "Finite checks, not exhaustive proof or universal corruption detection. Timings are one local check, not comparative benchmarks.",
              "source_sha256": {name: hashlib.sha256((here / name).read_bytes()).hexdigest()
                                for name in ("arithmetic.py", "probability.py")},
              "cases": rows}
    destination = Path(output_path) if output_path else here / "arithmetic_checks.json"
    destination.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    import argparse
    import json
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true", help="run recorded focused checks")
    parser.add_argument("--output", help="optional checks JSON path")
    args = parser.parse_args()
    if not args.self_test:
        parser.error("pass --self-test to run the focused checks")
    result = _self_test(args.output)
    print(json.dumps({key: result[key] for key in ("status", "checks", "expected_rejections", "elapsed_seconds")}, indent=2))
