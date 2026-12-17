"""Stable entry point for the best measured size and simpler alternatives."""
from compression_lab.adapters import decode, encode as encode_details

PROFILES = {
    "best_size": "current_full",
    "simple": "current_simple",
    "five_stage": "bwt__adaptive_arithmetic",
}


def encode(data: bytes, profile: str = "best_size") -> bytes:
    return encode_details(data, variant=PROFILES[profile]).returned


__all__ = ["encode", "decode", "PROFILES"]
