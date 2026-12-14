"""Order-k byte model: one adaptive count table per k-byte context.

Use the same OrderK instance for every byte of a stream, on one shared
arithmetic Encoder or Decoder.
"""
from __future__ import annotations

from lib.arith import Decoder, Encoder, Fenwick


class OrderK:
    """Predict each byte from the k bytes before it."""

    def __init__(self, order: int) -> None:
        """Start with no history and no contexts seen."""
        self.mask = (1 << (8 * order)) - 1
        self.h = 0  # the last `order` bytes
        self.models: dict[int, Fenwick] = {}

    def _model(self) -> Fenwick:
        m = self.models.get(self.h)
        if m is None:
            m = self.models[self.h] = Fenwick()
        return m

    def encode(self, e: Encoder, x: int) -> None:
        """Code byte x, then update the model."""
        m = self._model()
        e.encode(m.cum(x), m.cum(x + 1), m.tot)
        m.add(x, 1)
        self.h = (self.h << 8 | x) & self.mask

    def decode(self, d: Decoder) -> int:
        """Decode one byte, then update the model."""
        m = self._model()
        x = m.find(d.target(m.tot))
        d.consume(m.cum(x), m.cum(x + 1), m.tot)
        m.add(x, 1)
        self.h = (self.h << 8 | x) & self.mask
        return x
