"""Binary arithmetic coder and logistic helpers for bitwise models.

A bitwise model predicts p = P(bit = 1) as a 12-bit integer in
[1, 4095]; the coder spends about -log2 of the coded bit's probability.

squash(d) = 4096 / (1 + e^(-d/256)) and stretch = squash^-1 are built
from a 33-point integer table (as in lpaq1), so they give the same
results on every machine: no floating point is involved.
"""
from __future__ import annotations

_PTS = [1, 2, 3, 6, 10, 16, 27, 45, 73, 120, 194, 310, 488, 747, 1101,
        1546, 2047, 2549, 2994, 3348, 3607, 3785, 3901, 3975, 4022,
        4050, 4068, 4079, 4085, 4089, 4092, 4093, 4094]


def _squash(d: int) -> int:
    if d > 2047:
        return 4095
    if d < -2047:
        return 1
    w = d & 127
    i = (d >> 7) + 16
    return (_PTS[i] * (128 - w) + _PTS[i + 1] * w + 64) >> 7


# SQUASH[d + 2048] for d in [-2048, 2047]; STRETCH[p] for p in [0, 4095]
SQUASH = [_squash(d) for d in range(-2048, 2048)]
STRETCH = [0] * 4096
_pi = 0
for _x in range(-2047, 2048):
    _v = _squash(_x)
    for _j in range(_pi, _v + 1):
        STRETCH[_j] = _x
    _pi = _v + 1
for _j in range(_pi, 4096):
    STRETCH[_j] = 2047


class BinEncoder:
    """Carry-less 32-bit binary arithmetic coder (lpaq style)."""

    def __init__(self) -> None:
        """Start with the full interval."""
        self.x1: int = 0
        self.x2: int = 0xFFFFFFFF
        self.out = bytearray()

    def encode(self, bit: int, p: int) -> None:
        """Code bit, where p = P(bit = 1) out of 4096."""
        xmid = self.x1 + ((self.x2 - self.x1) >> 12) * p
        if bit:
            self.x2 = xmid
        else:
            self.x1 = xmid + 1
        while not (self.x1 ^ self.x2) & 0xFF000000:
            self.out.append(self.x2 >> 24)
            self.x1 = (self.x1 << 8) & 0xFFFFFFFF
            self.x2 = ((self.x2 << 8) & 0xFFFFFFFF) | 255

    def finish(self) -> bytes:
        """Flush the byte that pins down the final interval.

        The decoder reads 255s past the end, so x1's top byte followed
        by 255s lies inside [x1, x2].
        """
        self.out.append(self.x1 >> 24)
        return bytes(self.out)


class BinDecoder:
    """Mirror of BinEncoder."""

    def __init__(self, data: bytes, start: int = 0) -> None:
        """Decode data, beginning at byte offset start."""
        self.d = data
        self.pos = start
        self.x1: int = 0
        self.x2: int = 0xFFFFFFFF
        self.x: int = 0
        for _ in range(4):
            self.x = (self.x << 8) | self._byte()

    def _byte(self) -> int:
        b = self.d[self.pos] if self.pos < len(self.d) else 255
        self.pos += 1
        return b

    def decode(self, p: int) -> int:
        """Decode one bit coded with P(bit = 1) = p / 4096."""
        xmid = self.x1 + ((self.x2 - self.x1) >> 12) * p
        if self.x <= xmid:
            bit = 1
            self.x2 = xmid
        else:
            bit = 0
            self.x1 = xmid + 1
        while not (self.x1 ^ self.x2) & 0xFF000000:
            self.x1 = (self.x1 << 8) & 0xFFFFFFFF
            self.x2 = ((self.x2 << 8) & 0xFFFFFFFF) | 255
            self.x = ((self.x << 8) & 0xFFFFFFFF) | self._byte()
        return bit
