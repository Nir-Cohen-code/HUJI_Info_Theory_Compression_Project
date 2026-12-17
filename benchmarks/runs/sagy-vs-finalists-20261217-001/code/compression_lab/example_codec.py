"""Small handwritten RLE example for contributor onboarding, not a contender."""
from compression_lab.api import Encoded


def encode(data: bytes, use_runs: bool = True) -> Encoded:
    if type(data) is not bytes or len(data) > 1 << 20:
        raise ValueError("Expected bytes of at most 1 MiB")
    raw = b"\x00" + data
    if not use_runs:
        return Encoded(raw, raw)
    native = bytearray(b"\x01" + len(data).to_bytes(4, "big"))
    i = 0
    while i < len(data):
        j = i + 1
        while j < len(data) and j - i < 65535 and data[j] == data[i]:
            j += 1
        native.extend((j - i).to_bytes(2, "big"))
        native.append(data[i])
        i = j
    blob = bytes(native)
    return Encoded(blob if len(blob) < len(raw) else raw, blob)


def decode(blob: bytes) -> bytes:
    if not blob:
        raise ValueError("Empty frame")
    if blob[0] == 0:
        if len(blob) > (1 << 20) + 1:
            raise ValueError("Input bound exceeded")
        return blob[1:]
    if blob[0] != 1 or len(blob) < 5 or (len(blob) - 5) % 3:
        raise ValueError("Invalid RLE frame")
    size = int.from_bytes(blob[1:5], "big")
    if size > 1 << 20:
        raise ValueError("Input bound exceeded")
    out = bytearray()
    for i in range(5, len(blob), 3):
        count = int.from_bytes(blob[i:i+2], "big")
        if not count or len(out) + count > size:
            raise ValueError("Invalid run")
        out.extend(bytes([blob[i+2]]) * count)
    if len(out) != size:
        raise ValueError("Length mismatch")
    return bytes(out)
