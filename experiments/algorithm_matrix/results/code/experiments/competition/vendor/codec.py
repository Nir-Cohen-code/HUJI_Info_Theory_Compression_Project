"""Homegrown LZ77 + static canonical Huffman; no library compression calls.

Raw: 0 || input. Compressed: flags || unsigned original length || codebooks || bits.
Flags: 1=compressed, 2=LZ tokens, 4=Huffman, 8=two literal contexts,
16=zero-run-packed code lengths. Encoder search knobs never enter the decoder.
"""
from .configs import BASE, Config
from .entropy import (BitReader, BitWriter, HuffmanDecoder, build_lengths,
                     canonical_codes, decode_uvarint, encode_uvarint,
                     pack_lengths, unpack_lengths)
from .lz77 import tokenize

MAX_BYTES = 1 << 20
WHITESPACE = frozenset((9, 10, 13, 32))


def context_id(data, position, enabled):
    return int(enabled and (position == 0 or data[position - 1] in WHITESPACE))


def _check(data, config):
    if not isinstance(data, bytes):
        raise TypeError("Input must be bytes")
    if len(data) > MAX_BYTES:
        raise ValueError("Input exceeds 1 MiB")
    if config.context and not config.entropy:
        raise ValueError("Literal contexts require Huffman coding")
    if not config.store and not config.lz and not config.entropy:
        raise ValueError("Use store for an unmodeled stream")


def encode_with_stats(data, config=BASE, raw_fallback=True):
    """Return the complete encoded stream plus explanatory counts/overhead."""
    _check(data, config)
    if config.store:
        encoded = b"\x00" + data
        return encoded, {"input_bytes": len(data), "native_bytes": len(encoded),
                         "output_bytes": len(encoded), "header_bytes": 1,
                         "body_bytes": len(data), "stored": True, "literal_count": len(data),
                         "match_count": 0, "matched_bytes": 0, "mean_match_length": 0.0,
                         "max_distance": 0, "hash_probes": 0}
    if config.lz:
        tokens, stats = tokenize(data, window=config.window, chain_limit=config.chain_limit,
                                 lazy=config.lazy, min_match=config.min_match,
                                 max_match=config.max_match)
    else:
        tokens = data
        stats = {"literal_count": len(data), "match_count": 0, "matched_bytes": 0,
                 "mean_match_length": 0.0, "max_distance": 0, "hash_probes": 0}
    flags = 1 | (2 if config.lz else 0) | (4 if config.entropy else 0)
    flags |= 8 if config.context else 0
    flags |= 16 if config.entropy and config.compact else 0
    header = bytearray([flags])
    header.extend(encode_uvarint(len(data)))
    literal_codes = []
    token_codes = distance_codes = None
    if config.entropy:
        literal_freqs = [[0] * 256 for _ in range(2 if config.context else 1)]
        token_freqs, distance_freqs = [0] * 257, [0] * 20
        position = 0
        for token in tokens:
            if isinstance(token, int):
                literal_freqs[context_id(data, position, config.context)][token] += 1
                token_freqs[0] += 1
                position += 1
            else:
                length, distance = token
                token_freqs[length - 2] += 1
                distance_freqs[distance.bit_length() - 1] += 1
                position += length

        def book(frequencies):
            lengths = build_lengths(frequencies)
            header.extend(pack_lengths(lengths, compact=config.compact))
            return canonical_codes(lengths)

        if config.lz:
            token_codes, distance_codes = book(token_freqs), book(distance_freqs)
        literal_codes = [book(frequencies) for frequencies in literal_freqs]

    writer = BitWriter()
    position = 0
    for token in tokens:
        if isinstance(token, int):
            if config.entropy:
                if config.lz:
                    writer.write(*token_codes[0])
                writer.write(*literal_codes[context_id(data, position, config.context)][token])
            else:
                writer.write(0, 1)
                writer.write(token, 8)
            position += 1
        else:
            length, distance = token
            slot = distance.bit_length() - 1
            if config.entropy:
                writer.write(*token_codes[length - 2])
                writer.write(*distance_codes[slot])
            else:
                writer.write(1, 1)
                writer.write(length - 3, 8)
                writer.write(slot, 5)
            writer.write(distance - (1 << slot), slot)
            position += length
    body = writer.finish()
    native = bytes(header) + body
    stored = raw_fallback and len(native) >= len(data) + 1
    encoded = b"\x00" + data if stored else native
    stats.update(input_bytes=len(data), native_bytes=len(native), output_bytes=len(encoded),
                 header_bytes=len(header), body_bytes=len(body), stored=stored)
    return encoded, stats


def encode(data: bytes, config=BASE) -> bytes:
    return encode_with_stats(data, config)[0]


def decode(encoded: bytes) -> bytes:
    if not isinstance(encoded, bytes) or not encoded:
        raise ValueError("Expected a nonempty encoded byte string")
    flags = encoded[0]
    if flags == 0:
        if len(encoded) - 1 > MAX_BYTES:
            raise ValueError("Stored input exceeds 1 MiB")
        return encoded[1:]
    if flags & ~31 or not flags & 1:
        raise ValueError("Unknown format flags")
    use_lz, entropy = bool(flags & 2), bool(flags & 4)
    context, compact = bool(flags & 8), bool(flags & 16)
    if (not use_lz and not entropy) or ((context or compact) and not entropy):
        raise ValueError("Invalid dependent format flags")
    size, offset = decode_uvarint(encoded, 1)
    if size > MAX_BYTES:
        raise ValueError("Decoded length exceeds 1 MiB")
    token_decoder = distance_decoder = None
    literal_decoders = []
    if entropy:
        def book(count):
            nonlocal offset
            lengths, offset = unpack_lengths(encoded, offset, count, compact=compact)
            return HuffmanDecoder(lengths) if any(lengths) else None
        if use_lz:
            token_decoder, distance_decoder = book(257), book(20)
        literal_decoders = [book(256) for _ in range(2 if context else 1)]

    def symbol(decoder):
        if decoder is None:
            raise ValueError("Empty Huffman book used by payload")
        return decoder.read(reader)

    reader = BitReader(encoded[offset:])
    output = bytearray()
    while len(output) < size:
        if not use_lz:
            is_literal, length = True, 0
        elif entropy:
            kind = symbol(token_decoder)
            is_literal, length = kind == 0, kind + 2
        else:
            is_literal = reader.read(1) == 0
            length = 0 if is_literal else reader.read(8) + 3
        if is_literal:
            if entropy:
                index = int(context and (not output or output[-1] in WHITESPACE))
                output.append(symbol(literal_decoders[index]))
            else:
                output.append(reader.read(8))
        else:
            slot = symbol(distance_decoder) if entropy else reader.read(5)
            if slot >= 20:
                raise ValueError("Distance slot exceeds input bound")
            distance = (1 << slot) + reader.read(slot)
            if distance > len(output) or len(output) + length > size:
                raise ValueError("Match exceeds reconstructed history or original size")
            start = len(output) - distance
            if length <= distance:
                output.extend(output[start:start + length])
            else:
                for _ in range(length):
                    output.append(output[-distance])
    reader.finish()
    return bytes(output)
