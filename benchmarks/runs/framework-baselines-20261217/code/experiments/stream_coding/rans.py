"""Handwritten static byte-rANS; probability-model serialization is external.

Wire format: uint32 little-endian final state followed by reversed encoder
renormalization bytes. The caller supplies the same model and symbol count
to decode. See RANS.md for equations, framing, rationale, and test evidence.
No compression library is used.
"""

from collections.abc import Iterable


SCALE_BITS = 12
TOTAL = 1 << SCALE_BITS
LOWER_BOUND = 1 << 23
_MASK = TOTAL - 1
_RENORM_FACTOR = (LOWER_BOUND >> SCALE_BITS) << 8


def _model(freqs: Iterable[int]) -> tuple[tuple[int, ...], list[int], int]:
    frequencies = tuple(freqs)
    cumulative = []
    total = 0
    for frequency in frequencies:
        if type(frequency) is not int or frequency < 0:
            raise ValueError("frequencies must be nonnegative integers")
        cumulative.append(total)
        total += frequency
    if total not in (0, TOTAL):
        raise ValueError("frequencies must sum to 4096, or zero for empty input")
    return frequencies, cumulative, total


def encode(symbols: Iterable[int], freqs: Iterable[int]) -> bytes:
    """Encode integer symbols using provided frequencies summing to 4096.

    Zero-frequency symbols cannot occur. An empty/all-zero frequency model is
    accepted only for empty input. Empty streams still contain the four-byte
    state, so their storage cost is not hidden from the enclosing experiment.
    """
    frequencies, cumulative, total = _model(freqs)
    symbols = tuple(symbols)
    if symbols and total == 0:
        raise ValueError("nonempty input requires a nonzero model")

    state = LOWER_BOUND
    emitted = bytearray()
    alphabet_size = len(frequencies)
    for symbol in reversed(symbols):
        if type(symbol) is not int or not 0 <= symbol < alphabet_size:
            raise ValueError("symbol outside the model alphabet")
        frequency = frequencies[symbol]
        if not frequency:
            raise ValueError("cannot encode a zero-frequency symbol")

        # Pop low bytes before adding this symbol, preserving a 31-bit state.
        threshold = _RENORM_FACTOR * frequency
        while state >= threshold:
            emitted.append(state & 255)
            state >>= 8
        quotient, remainder = divmod(state, frequency)
        state = (quotient << SCALE_BITS) + remainder + cumulative[symbol]

    emitted.reverse()
    return state.to_bytes(4, "little") + emitted


def decode(payload: bytes, freqs: Iterable[int], count: int) -> list[int]:
    """Decode exactly count symbols and require exact stream termination.

    Rejects short state headers, truncated/unused renormalization bytes,
    invalid initial states, and a terminal state different from LOWER_BOUND.
    These are framing checks, not an integrity checksum. The caller must
    validate externally stored counts before allocating potentially large data.
    """
    if not isinstance(payload, (bytes, bytearray, memoryview)):
        raise TypeError("payload must be bytes-like")
    if type(count) is not int or count < 0:
        raise ValueError("count must be a nonnegative integer")
    frequencies, cumulative, total = _model(freqs)
    if count and total == 0:
        raise ValueError("nonempty output requires a nonzero model")
    if len(payload) < 4:
        raise ValueError("truncated rANS state")

    state = int.from_bytes(payload[:4], "little")
    if not LOWER_BOUND <= state < LOWER_BOUND << 8:
        raise ValueError("rANS state outside the normalization interval")

    # Fixed-size direct lookup avoids an alphabet search for every symbol.
    lookup = [0] * TOTAL if count else []
    if count:
        for symbol, frequency in enumerate(frequencies):
            start = cumulative[symbol]
            lookup[start:start + frequency] = [symbol] * frequency

    decoded = []
    position = 4
    payload_length = len(payload)
    for _ in range(count):
        slot = state & _MASK
        symbol = lookup[slot]
        decoded.append(symbol)
        state = frequencies[symbol] * (state >> SCALE_BITS) + slot - cumulative[symbol]
        while state < LOWER_BOUND:
            if position == payload_length:
                raise ValueError("truncated rANS renormalization bytes")
            state = (state << 8) | payload[position]
            position += 1

    if position != payload_length:
        raise ValueError("unused trailing rANS bytes")
    if state != LOWER_BOUND:
        raise ValueError("rANS terminal state mismatch")
    return decoded
