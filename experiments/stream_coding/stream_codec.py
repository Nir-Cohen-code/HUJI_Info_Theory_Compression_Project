"""Self-contained streams around the frozen LZ parse; handwritten entropy coding.

0 || original is raw storage. Native tag 0x80/0x81 identifies this version;
0x81 Huffman-codes the internal header. Original size and header-wire size are
varints. The internal header supplies layout/model flags, then method, symbol
count, model size, payload size and model bytes for every known-order stream.
All stream payloads follow in that order. See FORMAT.md for the full protocol.
"""
import math
import sys
from collections import Counter
from dataclasses import asdict, dataclass

import arithmetic
import rans
import layouts
import model_headers
from probability import normalize_counts
from legacy import huffman as h, matcher, old_codec, SELECTED

MAX_BYTES = 1 << 20
METHODS = ("raw", "huffman", "arithmetic", "rans", "adaptive0", "adaptive16")
STYLES = ("rle", "gamma")


@dataclass(frozen=True)
class Config:
    layout: str = "combined"
    coder: str = "huffman"
    low_bits: str = "flat"
    low_coder: str = "raw"
    model_style: str = "rle"
    header_huffman: bool = False
    overrides: tuple = ()
    auto_methods: tuple = ("raw", "huffman", "arithmetic", "rans")
    legacy: bool = False

    def dictionary(self):
        return asdict(self)


DEFAULT = Config()


def from_dict(value):
    value = dict(value)
    value["overrides"] = tuple(tuple(pair) for pair in value.get("overrides", ()))
    value["auto_methods"] = tuple(value.get("auto_methods", ("raw", "huffman", "arithmetic", "rans")))
    return Config(**value)


def choose(native, original):
    return b"\x00" + original if len(native) >= len(original) + 1 else native


def _fixed_encode(symbols, alphabet):
    writer = h.BitWriter()
    width = (alphabet - 1).bit_length()
    for symbol in symbols:
        writer.write(symbol, width)
    return writer.finish(), len(symbols) * width


def _huff_encode(symbols, lengths):
    codes, writer = h.canonical_codes(lengths), h.BitWriter()
    for symbol in symbols:
        writer.write(*codes[symbol])
    return writer.finish(), writer.bit_count


def _huff_decode(payload, lengths, count):
    reader = h.BitReader(payload)
    decoder = h.HuffmanDecoder(lengths)
    result = [decoder.read(reader) for _ in range(count)]
    reader.finish()
    return result


def _pack_header(raw):
    counts = [0] * 256
    for byte in raw:
        counts[byte] += 1
    lengths = h.build_lengths(counts)
    model = h.pack_lengths(lengths, compact=True)
    body, _ = _huff_encode(raw, lengths)
    return h.encode_uvarint(len(raw)) + h.encode_uvarint(len(model)) + model + body


def _unpack_header(payload):
    count, pos = h.decode_uvarint(payload, 0)
    size, pos = h.decode_uvarint(payload, pos)
    if count > 65536 or pos + size > len(payload):
        raise ValueError("Invalid compressed header framing")
    lengths, end = h.unpack_lengths(payload[pos:pos + size], 0, 256, compact=True)
    if end != size:
        raise ValueError("Unused header model bytes")
    return bytes(_huff_decode(payload[pos + size:], lengths, count))


def encode_with_stats(data, config=DEFAULT, *, raw_fallback=True, profile=False):
    if not isinstance(data, bytes):
        raise TypeError("Input must be bytes")
    if len(data) > MAX_BYTES:
        raise ValueError("Input exceeds 1 MiB")
    if config.legacy:
        result, stats = old_codec.encode_with_stats(data, SELECTED, raw_fallback=raw_fallback)
        stats.update(native_header_bytes=stats["header_bytes"], native_body_bytes=stats["body_bytes"],
                     components=[], layout="legacy", header_raw_bytes=stats["header_bytes"],
                     model_raw_bytes=stats["header_bytes"] - 1 - len(h.encode_uvarint(len(data))),
                     header_structure_raw_bytes=1 + len(h.encode_uvarint(len(data))))
        return result, stats
    if config.coder not in (*METHODS, "auto") or config.low_coder not in (*METHODS, "auto"):
        raise ValueError("Unknown entropy coder")
    if not config.auto_methods or any(m not in METHODS for m in config.auto_methods):
        raise ValueError("Invalid automatic coder menu")
    layout_id = layouts.LAYOUTS.index(config.layout)
    low_id = layouts.LOW_BIT_MODES.index(config.low_bits)
    style_id = STYLES.index(config.model_style)
    tokens, stats = matcher.tokenize(data, window=32768, chain_limit=32, lazy=True,
                                    min_match=3, max_match=258)
    flat = layouts.split_tokens(tokens, config.layout)
    values = {record["name"]: record["symbols"] for record in flat}
    if config.low_bits == "position":
        values = layouts.partition_low_bits(values, config.layout)
    specs = layouts.stream_specs(config.layout, low_bits=config.low_bits)
    overrides = dict(config.overrides)
    if set(overrides) - {spec["name"] for spec in specs}:
        raise ValueError("Unknown stream override")
    header = bytearray([layout_id | (low_id << 2) | (style_id << 3)])
    payloads, components = [], []
    model_bytes = 0
    for spec in specs:
        name, alphabet = spec["name"], spec["alphabet"]
        symbols = values[name]
        method = overrides.get(name, config.low_coder if spec["kind"] == "bits" else config.coder)
        if method not in (*METHODS, "auto"):
            raise ValueError("Invalid stream method")
        counts = [0] * alphabet
        for symbol in symbols:
            counts[symbol] += 1
        def trial(candidate):
            bits = None
            if candidate == "raw":
                model = []
                payload, bits = _fixed_encode(symbols, alphabet)
            elif candidate == "huffman":
                model = h.build_lengths(counts)
                payload, bits = _huff_encode(symbols, model)
            elif candidate in ("adaptive0", "adaptive16"):
                import adaptive
                model = []
                payload = adaptive.encode(symbols, alphabet, contexts=1 if candidate == "adaptive0" else 16)
            else:
                model = normalize_counts(counts)
                payload = (arithmetic if candidate == "arithmetic" else rans).encode(symbols, model)
            packed = model_headers.pack(model, config.model_style) if model else b""
            framing = (bytes([METHODS.index(candidate)]) + h.encode_uvarint(len(symbols))
                       + h.encode_uvarint(len(packed)) + h.encode_uvarint(len(payload)))
            return model, payload, bits, packed, framing

        if method == "auto":
            options = [(candidate, trial(candidate)) for candidate in config.auto_methods]
            method, (model, payload, bits, packed, framing) = min(
                options, key=lambda item: (sum(len(item[1][i]) for i in (1, 3, 4)), METHODS.index(item[0])))
        else:
            model, payload, bits, packed, framing = trial(method)
            options = [(method, (model, payload, bits, packed, framing))]
        header.extend(framing)
        header.extend(packed)
        model_bytes += len(packed)
        payloads.append(payload)
        component = {"stream": name, "coder": method, "alphabet": alphabet,
                     "symbols": len(symbols), "used_symbols": sum(bool(n) for n in counts),
                     "model_raw_bytes": len(packed), "framing_raw_bytes": len(framing),
                     "payload_bytes": len(payload), "exact_data_bits": bits,
                     "attempted_coders": [{"coder": candidate,
                        "model_raw_bytes": len(parts[3]), "framing_raw_bytes": len(parts[4]),
                        "payload_bytes": len(parts[1]),
                        "local_complete_bytes": sum(len(parts[i]) for i in (1, 3, 4))}
                        for candidate, parts in options]}
        if profile:
            total = len(symbols)
            component["empirical_entropy_bits"] = sum(n * math.log2(total / n) for n in counts if n)
            component["normalized_cross_entropy_bits"] = (
                sum(n * math.log2(4096 / f) for n, f in zip(counts, model) if n)
                if method in {"arithmetic", "rans"} else None)
        components.append(component)
    header_raw = bytes(header)
    header_wire = _pack_header(header_raw) if config.header_huffman else header_raw
    prefix = bytes([0x80 + int(config.header_huffman)]) + h.encode_uvarint(len(data)) + h.encode_uvarint(len(header_wire))
    native = prefix + header_wire + b"".join(payloads)
    result = choose(native, data) if raw_fallback else native
    stats.update(input_bytes=len(data), native_bytes=len(native), output_bytes=len(result),
                 native_header_bytes=len(prefix) + len(header_wire),
                 native_body_bytes=sum(map(len, payloads)), header_raw_bytes=len(header_raw),
                 model_raw_bytes=model_bytes, header_structure_raw_bytes=len(header_raw) - model_bytes,
                 outer_framing_bytes=len(prefix), stored=result[:1] == b"\x00",
                 components=components, layout=config.layout)
    return result, stats


def encode(data, config=DEFAULT):
    return encode_with_stats(data, config)[0]


def decode(encoded):
    if not isinstance(encoded, bytes) or not encoded:
        raise ValueError("Expected nonempty encoded bytes")
    if encoded[0] not in (0x80, 0x81):
        return old_codec.decode(encoded)
    size, pos = h.decode_uvarint(encoded, 1)
    hsize, pos = h.decode_uvarint(encoded, pos)
    if size > MAX_BYTES or hsize > 65536 or pos + hsize > len(encoded):
        raise ValueError("Invalid frame sizes")
    header = encoded[pos:pos + hsize]
    pos += hsize
    if encoded[0] == 0x81:
        header = _unpack_header(header)
    if not header or header[0] & ~15 or (header[0] & 3) >= len(layouts.LAYOUTS):
        raise ValueError("Unknown stream layout")
    layout = layouts.LAYOUTS[header[0] & 3]
    low_mode = layouts.LOW_BIT_MODES[(header[0] >> 2) & 1]
    style = STYLES[(header[0] >> 3) & 1]
    specs = layouts.stream_specs(layout, low_bits=low_mode)
    hp, values = 1, {}
    for spec in specs:
        if hp >= len(header) or header[hp] >= len(METHODS):
            raise ValueError("Missing or invalid coder id")
        method = METHODS[header[hp]]
        hp += 1
        count, hp = h.decode_uvarint(header, hp)
        model_size, hp = h.decode_uvarint(header, hp)
        payload_size, hp = h.decode_uvarint(header, hp)
        if count > min(spec["max_symbols"], 20 * size + 20):
            raise ValueError("Impossible stream symbol count")
        if hp + model_size > len(header) or pos + payload_size > len(encoded):
            raise ValueError("Truncated stream/model")
        packed, payload = header[hp:hp + model_size], encoded[pos:pos + payload_size]
        hp += model_size
        pos += payload_size
        alphabet = spec["alphabet"]
        if method == "raw":
            if packed:
                raise ValueError("A raw stream cannot have a model")
            reader = h.BitReader(payload)
            symbols = [reader.read((alphabet - 1).bit_length()) for _ in range(count)]
            reader.finish()
        elif method in ("adaptive0", "adaptive16"):
            import adaptive
            if packed:
                raise ValueError("Adaptive models are implicit, not transmitted")
            symbols = adaptive.decode(payload, alphabet, count, contexts=1 if method == "adaptive0" else 16)
        else:
            model = model_headers.unpack(packed, alphabet, style)
            if method == "huffman":
                symbols = _huff_decode(payload, model, count)
            else:
                if sum(model) not in (0, 4096):
                    raise ValueError("Invalid normalized model total")
                symbols = (arithmetic if method == "arithmetic" else rans).decode(payload, model, count)
        values[spec["name"]] = symbols
    if hp != len(header) or pos != len(encoded):
        raise ValueError("Unused frame bytes")
    if low_mode == "position":
        values = layouts.merge_low_bits(values, layout)
    tokens = layouts.join_tokens(values, layout)
    result = matcher.detokenize(tokens)
    if len(result) != size:
        raise ValueError("Original size disagrees with decoded tokens")
    return result


if __name__ == "__main__":
    data = sys.stdin.buffer.read()
    if sys.argv[1:] != ["--decode"]:
        raise SystemExit("Use --decode; encoding configuration is selected explicitly by the experiment.")
    sys.stdout.buffer.write(decode(data))
