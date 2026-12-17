"""Adapters preserve the exact measured codecs and wire formats."""
from compression_lab.api import Encoded
from experiments.algorithm_matrix.codec import decode, encode_with_details


def encode(data: bytes, variant: str = "current_full") -> Encoded:
    returned, details = encode_with_details(data, variant)
    native = details.pop("_native")
    return Encoded(returned, native, details)


__all__ = ["encode", "decode"]
