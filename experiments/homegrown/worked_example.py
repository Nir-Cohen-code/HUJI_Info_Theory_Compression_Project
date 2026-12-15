#!/usr/bin/env python3
"""Generate a small, fully traced baseline example after the timed run finishes.

This is an illustration of the lz_huff reference configuration, not a claim that
it is the hour run's selected configuration. Every displayed size/code is computed
from the implementation, with native and fallback streams decoded and checked.
"""

import hashlib
import json
from pathlib import Path

from codec import decode, encode_with_stats
from configs import CONFIGS
from entropy import (BitWriter, build_lengths, canonical_codes, decode_uvarint,
                     unpack_lengths)
from lz77 import tokenize


HERE = Path(__file__).resolve().parent
DATA = b"abcabcabc "
EXPECTED_TOKENS = [97, 98, 99, (6, 3), 32]


def bit_string(value, width):
    return format(value, f"0{width}b") if width else ""


def symbol_label(book, symbol):
    if book == "token":
        return "literal" if symbol == 0 else f"match length {symbol + 2}"
    if book == "distance":
        return f"distance slot {symbol}"
    return repr(bytes([symbol]).decode("ascii"))


def make_book(name, frequencies):
    lengths = build_lengths(frequencies)
    codes = canonical_codes(lengths)
    entries = [
        {"symbol": symbol, "meaning": symbol_label(name, symbol),
         "count": frequency, "length": lengths[symbol],
         "canonical_bits": bit_string(*codes[symbol])}
        for symbol, frequency in enumerate(frequencies) if frequency
    ]
    return {"name": name, "alphabet_size": len(frequencies),
            "nonzero_entries": entries, "all_lengths": lengths}, codes


def write_identical(path, text):
    data = text.encode("utf-8")
    if path.exists() and path.read_bytes() != data:
        raise ValueError(f"Refusing to replace an edited example artifact: {path}")
    path.write_bytes(data)


def main():
    config = CONFIGS["lz_huff"]
    if not config.lz or not config.entropy or config.context or config.lazy:
        raise ValueError("This worked example requires the global, greedy lz_huff reference")
    tokens, token_stats = tokenize(
        DATA, window=config.window, chain_limit=config.chain_limit,
        lazy=config.lazy, min_match=config.min_match, max_match=config.max_match,
    )
    if tokens != EXPECTED_TOKENS:
        raise AssertionError(f"Manual token trace changed: {tokens!r}")

    frequencies = {"token": [0] * 257, "distance": [0] * 20, "literal": [0] * 256}
    records, overlap_trace = [], []
    reconstructed = bytearray()
    for token in tokens:
        position = len(reconstructed)
        if isinstance(token, int):
            frequencies["token"][0] += 1
            frequencies["literal"][token] += 1
            reconstructed.append(token)
            records.append({"offset": position, "kind": "literal", "byte": token,
                            "display": repr(chr(token)), "consumed_bytes": 1})
        else:
            length, distance = token
            slot = distance.bit_length() - 1
            frequencies["token"][length - 2] += 1
            frequencies["distance"][slot] += 1
            records.append({"offset": position, "kind": "match", "length": length,
                            "distance": distance, "distance_slot": slot,
                            "distance_remainder": distance - (1 << slot),
                            "consumed_bytes": length})
            for step in range(length):
                source = len(reconstructed) - distance
                byte = reconstructed[source]
                overlap_trace.append({
                    "step": step, "output_index": len(reconstructed), "source_index": source,
                    "byte": byte, "display": repr(chr(byte)),
                    "source_was_copied_in_this_match": source >= position,
                })
                reconstructed.append(byte)
    if bytes(reconstructed) != DATA:
        raise AssertionError("Independent literal/overlap-copy trace did not reconstruct input")

    books, codes = {}, {}
    for name, counts in frequencies.items():
        books[name], codes[name] = make_book(name, counts)

    native, native_stats = encode_with_stats(DATA, config, raw_fallback=False)
    returned, _ = encode_with_stats(DATA, config, raw_fallback=True)
    huff_native, huff_stats = encode_with_stats(DATA, CONFIGS["huff_only"], raw_fallback=False)
    stored, stored_stats = encode_with_stats(DATA, CONFIGS["store"], raw_fallback=False)
    for stream in (native, returned, huff_native, stored):
        if decode(stream) != DATA:
            raise AssertionError("An example stream failed exact decoding")
    expected_returned = native if len(native) < len(stored) else stored
    if returned != expected_returned:
        raise AssertionError("Returned stream does not follow the complete-size comparison")

    original_size, offset = decode_uvarint(native, 1)
    if original_size != len(DATA):
        raise AssertionError("Original-size field mismatch")
    size_field = native[1:offset]
    table_chunks = []
    for name in ("token", "distance", "literal"):
        start = offset
        lengths, offset = unpack_lengths(native, offset, books[name]["alphabet_size"],
                                         compact=config.compact)
        if lengths != books[name]["all_lengths"]:
            raise AssertionError(f"Transmitted {name} book differs from counted-symbol book")
        table_chunks.append({"book": name, "offset": start, "bytes": offset - start,
                             "hex": native[start:offset].hex()})
    if offset != native_stats["header_bytes"]:
        raise AssertionError("Header parser and encoder disagree on byte count")

    writer = BitWriter()
    body_trace = []
    for record in records:
        fields = []

        def field(name, value, width):
            writer.write(value, width)
            fields.append({"name": name, "value": value, "width": width,
                           "bits": bit_string(value, width)})

        if record["kind"] == "literal":
            field("token: literal", *codes["token"][0])
            field("literal byte", *codes["literal"][record["byte"]])
        else:
            field("token: match length", *codes["token"][record["length"] - 2])
            field("distance slot", *codes["distance"][record["distance_slot"]])
            field("distance low bits", record["distance_remainder"], record["distance_slot"])
        body_trace.append({"input_offset": record["offset"], "fields": fields,
                           "bits": "".join(item["bits"] for item in fields)})
    body_bits = writer.bit_count
    body = writer.finish()
    if body != native[offset:]:
        raise AssertionError("Independent symbol-field trace differs from native token body")

    comparisons = []
    for name, stream, stats in (
        ("Native LZ + Huffman", native, native_stats),
        ("Native literal-only Huffman", huff_native, huff_stats),
        ("Raw storage", stored, stored_stats),
        ("Returned LZ + Huffman with raw fallback", returned,
         stored_stats if returned == stored else native_stats),
    ):
        if stats["header_bytes"] + stats["body_bytes"] != len(stream):
            raise AssertionError("Header/body accounting mismatch")
        comparisons.append({"method": name, "header_bytes": stats["header_bytes"],
                            "body_bytes_including_padding": stats["body_bytes"],
                            "total_bytes": len(stream), "hex": stream.hex(), "roundtrip": True})

    flags = native[0]
    flag_names = [name for value, name in ((1, "compressed"), (2, "LZ tokens"),
                                         (4, "Huffman"), (8, "boundary context"),
                                         (16, "compact tables")) if flags & value]
    report = {
        "purpose": "Illustrative lz_huff baseline, not a claim about the hour run's selected configuration",
        "input": {"repr": repr(DATA), "hex": DATA.hex(), "bytes": len(DATA)},
        "profile": "lz_huff", "config": config.dictionary(), "tokens": records,
        "manual_tokens_verified": True, "token_statistics": token_stats,
        "overlap_copy": overlap_trace, "books": books,
        "framing": {"flags_decimal": flags, "flags_hex": f"{flags:02x}",
                    "flags_meanings": flag_names, "original_size": original_size,
                    "original_size_varint_hex": size_field.hex(), "tables": table_chunks,
                    "header_bytes": offset, "header_hex": native[:offset].hex()},
        "token_body": {"token_trace": body_trace, "unpacked_bits": "".join(row["bits"] for row in body_trace),
                       "data_bits": body_bits, "padding_zero_bits": (-body_bits) % 8,
                       "body_bytes": len(body), "hex": body.hex()},
        "comparisons": comparisons, "returned_is_raw": returned == stored,
        "all_roundtrips_passed": True,
        "source_sha256": {name: hashlib.sha256((HERE / name).read_bytes()).hexdigest()
                          for name in ("codec.py", "configs.py", "entropy.py", "lz77.py", "worked_example.py")},
    }

    lines = [
        "# Worked example: every token, code, and header byte", "",
        "This uses the **illustrative `lz_huff` baseline**, not the hour run's selected",
        "configuration. The input is deliberately tiny so the entire chain is visible.",
        "All sizes and bit strings below are computed by [worked_example.py](worked_example.py)",
        "and checked against the native encoder and decoder. No source corpus is used.", "",
        f"Input: `{DATA!r}` — **{len(DATA)} bytes**, including the final space.", "",
        "## 1. Parse literals and a backward match", "",
        "The tokens are `97, 98, 99, (length=6, distance=3), 32`.", "",
        "| Input offset | Token | Bytes consumed |", "| ---: | --- | ---: |",
    ]
    for row in records:
        description = (f"literal {row['byte']} ({row['display']})" if row["kind"] == "literal"
                       else f"copy length {row['length']}, distance {row['distance']}")
        lines.append(f"| {row['offset']} | {description} | {row['consumed_bytes']} |")
    lines.extend(["", "The output first becomes `abc`. The match then appends `abcabc`:", "",
                  "| Copy step | Read output index | Append at index | Byte | Reads a byte produced by this match? |",
                  "| ---: | ---: | ---: | --- | --- |"])
    for row in overlap_trace:
        lines.append(f"| {row['step']} | {row['source_index']} | {row['output_index']} | {row['display']} | "
                     f"{'yes' if row['source_was_copied_in_this_match'] else 'no'} |")
    lines.extend(["", "After the final literal space, the reconstructed input is exact.", "",
                  "## 2. Count symbols and construct canonical codes", "",
                  "Only used symbols are shown. Unused symbols have code length zero.",
                  "Token symbol 0 means literal; token symbol 4 means match length 6.",
                  "Distance 3 is slot 1 plus the one-bit remainder 1.", "",
                  "| Book | Symbol / meaning | Count | Code length | Canonical bits |",
                  "| --- | --- | ---: | ---: | --- |"])
    for name in ("token", "literal", "distance"):
        for row in books[name]["nonzero_entries"]:
            lines.append(f"| {name} | {row['symbol']}: {row['meaning']} | {row['count']} | "
                         f"{row['length']} | `{row['canonical_bits']}` |")
    lines.extend(["", "## 3. Write the token bits and complete framing", "",
                  "| Input offset | Fields in order | Concatenated bits |",
                  "| ---: | --- | --- |"])
    for row in body_trace:
        fields = "; ".join(f"{item['name']}: `{item['bits']}`" for item in row["fields"])
        lines.append(f"| {row['input_offset']} | {fields} | `{row['bits']}` |")
    lines.extend(["", f"The body has **{body_bits} data bits** and **{(-body_bits) % 8} zero padding bits**:",
                  f"`{report['token_body']['unpacked_bits']}` → hexadecimal `{body.hex()}`.", "",
                  f"Flags are `{flags:#04x}` ({', '.join(flag_names)}). The original-length varint is `{size_field.hex()}`.",
                  "The decoder knows each alphabet size from the format, so the code-length tables need no extra size fields.", "",
                  "| Header component | Bytes | Hexadecimal bytes |", "| --- | ---: | --- |",
                  f"| Flags | 1 | `{flags:02x}` |", f"| Original length | {len(size_field)} | `{size_field.hex()}` |"])
    for row in table_chunks:
        lines.append(f"| {row['book']} code-length table | {row['bytes']} | `{row['hex']}` |")
    lines.extend([f"| **Complete native header** | **{offset}** | `{native[:offset].hex()}` |", "",
                  "The decoder reads these tables, reconstructs canonical codes, decodes the fields",
                  "shown above, and copies earlier output bytes. The original-length field stops",
                  "decoding after the final space; only zero padding remains.", "",
                  "## 4. Count complete outputs before choosing", "",
                  "| Representation | Header bytes | Body bytes, including padding | Total bytes |",
                  "| --- | ---: | ---: | ---: |"])
    for row in comparisons:
        lines.append(f"| {row['method']} | {row['header_bytes']} | {row['body_bytes_including_padding']} | **{row['total_bytes']}** |")
    lines.extend(["", "Every representation was decoded and compared byte-for-byte with the input.",
                  ("Here raw storage wins. A match can reduce body bits while the transmitted models make the whole file larger."
                   if returned == stored else "The returned representation is chosen by complete length, including every model and padding byte."),
                  "This is why the experiment records native header/body sizes and tests raw fallback.",
                  "One tiny example explains the mechanism; the recorded matrix determines which features are useful on the actual workloads.", ""])
    write_identical(HERE / "worked_example.json", json.dumps(report, indent=2) + "\n")
    write_identical(HERE / "WORKED_EXAMPLE.md", "\n".join(lines))
    print(f"Wrote worked_example.json and WORKED_EXAMPLE.md; all four streams reconstruct {len(DATA)} bytes.")


if __name__ == "__main__":
    main()
