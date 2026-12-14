"""Python's built-in compressors, as reference points only.

REFERENCE = True means bench plots them hollow and they are never shipped.
"""
from __future__ import annotations

import bz2
import lzma
import zlib

REFERENCE = True
VARIANTS = {
    "zlib": {"algo": "zlib"},
    "bz2": {"algo": "bz2"},
    "lzma": {"algo": "lzma"},
}
_LZMA_FILTERS = [
    {"id": lzma.FILTER_LZMA2, "preset": 9 | lzma.PRESET_EXTREME},
]


def encode(data: bytes, algo: str = "lzma") -> bytes:
    """Compress data with the named stdlib algorithm."""
    if algo == "zlib":
        return zlib.compress(data, 9)
    if algo == "bz2":
        return bz2.compress(data, 9)
    return lzma.compress(
        data, format=lzma.FORMAT_RAW, filters=_LZMA_FILTERS
    )


def decode(blob: bytes, algo: str = "lzma") -> bytes:
    """Decompress the output of encode with the same algorithm."""
    if algo == "zlib":
        return zlib.decompress(blob)
    if algo == "bz2":
        return bz2.decompress(blob)
    return lzma.decompress(
        blob, format=lzma.FORMAT_RAW, filters=_LZMA_FILTERS
    )
