"""Codec adapters return complete wire bytes; decoders receive bytes only."""
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Encoded:
    """Expose the native stream as well as a possible raw fallback."""

    returned: bytes
    native: bytes
    details: dict[str, Any] = field(default_factory=dict)


def validate_output(output: object, native_policy: str) -> Encoded:
    if isinstance(output, bytes) and native_policy == "no_fallback":
        output = Encoded(output, output)
    if not isinstance(output, Encoded):
        raise TypeError("Return Encoded, or bytes with native_policy=no_fallback")
    if type(output.returned) is not bytes or type(output.native) is not bytes:
        raise TypeError("Encoded.returned and Encoded.native must be bytes")
    return output
