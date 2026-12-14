"""Bit-level I/O and the length header.

Files are made of bytes, but codes are made of bits: a Huffman codeword
may be 3 bits, an Elias code 11 bits. BitWriter packs a stream of bits
into bytes (most significant bit first, last byte zero-padded); BitReader
reads them back one bit at a time. Reading past the end returns 0s, which
the arithmetic decoder relies on.
"""
from __future__ import annotations


class BitWriter:
    """Accumulate bits and pack them into bytes."""

    def __init__(self) -> None:
        """Start with an empty buffer."""
        self.buf = bytearray()
        self.acc = 0  # bits not yet flushed, always < 2**n
        self.n = 0

    def bit(self, b: int) -> None:
        """Write one bit, 0 or 1."""
        self.acc = (self.acc << 1) | b
        self.n += 1
        if self.n == 8:
            self.buf.append(self.acc)
            self.acc = self.n = 0

    def bits(self, v: int, k: int) -> None:
        """Write the k low bits of v, most significant first."""
        self.acc = (self.acc << k) | (v & ((1 << k) - 1))
        self.n += k
        while self.n >= 8:
            self.n -= 8
            self.buf.append((self.acc >> self.n) & 0xFF)
        self.acc &= (1 << self.n) - 1

    def done(self) -> bytes:
        """Zero-pad the last byte and return everything written."""
        if self.n:
            self.buf.append(self.acc << (8 - self.n))
            self.acc = self.n = 0
        return bytes(self.buf)


class BitReader:
    """Read bits from a byte string, most significant bit first."""

    def __init__(self, data: bytes, start: int = 0) -> None:
        """Read from data, beginning at byte offset start."""
        self.d = data
        self.p = start * 8  # position in bits

    def bit(self) -> int:
        """Read one bit; 0 past the end of the data."""
        i = self.p >> 3
        b = (self.d[i] >> (7 - (self.p & 7))) & 1 if i < len(self.d) else 0
        self.p += 1
        return b

    def bits(self, k: int) -> int:
        """Read k bits as an unsigned integer, most significant first."""
        v = 0
        for _ in range(k):
            v = (v << 1) | self.bit()
        return v


def put_varint(n: int) -> bytes:
    """Encode a non-negative int, 7 bits per byte.

    The high bit of each byte is set when more bytes follow.
    """
    out = bytearray()
    while True:
        out.append((n & 0x7F) | (0x80 if n > 0x7F else 0))
        n >>= 7
        if not n:
            return bytes(out)


def get_varint(blob: bytes, pos: int = 0) -> tuple[int, int]:
    """Decode put_varint at pos; return (value, position after it)."""
    n = shift = 0
    while True:
        b = blob[pos]
        pos += 1
        n |= (b & 0x7F) << shift
        shift += 7
        if b < 0x80:
            return n, pos
