"""Minimal measured candidate for byte inputs of at most 1 MiB.

encode() is the text default: compare stored bytes with Brotli quality 11.
encode_general() additionally tries raw LZMA2. Each encoder returns the shortest
complete stream; ties prefer store, then Brotli, then LZMA2. The first byte selects
the decoder: 0 = store, 10 = Brotli, 5 = raw LZMA2. Every byte counts in its size.

These are wrappers around established codec implementations, not handwritten
implementations of their underlying algorithms. Only Brotli is an external
dependency. No filename, original data, MAT-specific transform, or trained state
is needed by the decoder.
"""

import lzma

import brotli


MAX_BYTES = 1 << 20


def _check_input(data):
    if not isinstance(data, bytes):
        raise TypeError("Input must be bytes")
    if len(data) > MAX_BYTES:
        raise ValueError("Input exceeds the assignment's 1 MiB limit")


def _lzma_filters():
    return [{"id": lzma.FILTER_LZMA2, "preset": 6, "dict_size": MAX_BYTES}]


def encode(data: bytes) -> bytes:
    """Text default: raw fallback plus Brotli, with at most one byte expansion."""
    _check_input(data)
    stored = b"\x00" + data
    compressed = b"\x0a" + brotli.compress(
        data, quality=11, lgwin=20, mode=brotli.MODE_GENERIC)
    return compressed if len(compressed) < len(stored) else stored


def encode_general(data: bytes) -> bytes:
    """Optional general path: also try raw LZMA2 and retain it only if smaller."""
    best = encode(data)
    compressed = b"\x05" + lzma.compress(
        data, format=lzma.FORMAT_RAW, filters=_lzma_filters())
    return compressed if len(compressed) < len(best) else best


def decode(encoded: bytes) -> bytes:
    """Reconstruct bytes using only the stored method tag and fixed settings."""
    if not isinstance(encoded, bytes):
        raise TypeError("Encoded input must be bytes")
    if not encoded:
        raise ValueError("Missing method tag")
    tag, payload = encoded[0], encoded[1:]
    if tag == 0:
        data = payload
    elif tag == 10:
        data = brotli.decompress(payload)
    elif tag == 5:
        data = lzma.decompress(payload, format=lzma.FORMAT_RAW, filters=_lzma_filters())
    else:
        raise ValueError(f"Unknown method tag: {tag}")
    if len(data) > MAX_BYTES:
        raise ValueError("Decoded input exceeds the assignment's 1 MiB limit")
    return data
