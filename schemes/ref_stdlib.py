"""Python's built-in compressors, as reference points only (REFERENCE = never shipped)."""
import bz2
import lzma
import zlib

REFERENCE = True
VARIANTS = {"zlib": dict(algo="zlib"), "bz2": dict(algo="bz2"), "lzma": dict(algo="lzma")}
_LZMA = dict(format=lzma.FORMAT_RAW, filters=[{"id": lzma.FILTER_LZMA2, "preset": 9 | lzma.PRESET_EXTREME}])


def encode(data: bytes, algo="lzma") -> bytes:
    if algo == "zlib":
        return zlib.compress(data, 9)
    if algo == "bz2":
        return bz2.compress(data, 9)
    return lzma.compress(data, **_LZMA)


def decode(blob: bytes, algo="lzma") -> bytes:
    if algo == "zlib":
        return zlib.decompress(blob)
    if algo == "bz2":
        return bz2.decompress(blob)
    return lzma.decompress(blob, **_LZMA)
