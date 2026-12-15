"""Handwritten canonical Huffman coding and byte framing helpers.

Bits are stored most-significant first. Huffman lengths are transmitted, so a
decoder rebuilds the same canonical codes without frequencies or encoder state.
The optional zero-run table representation changes header size only; it does
not change the Huffman codes or the encoded payload bits.
"""

import heapq


MAX_CODE_BITS = 32


class BitWriter:
    """Append fields MSB first and pad the final byte with zero bits."""

    def __init__(self):
        self._output = bytearray()
        self._buffer = 0
        self._bits = 0
        self.bit_count = 0
        self._closed = False

    def write(self, value, nbits):
        if self._closed:
            raise ValueError("Cannot write after finish()")
        if not isinstance(nbits, int) or nbits < 0:
            raise ValueError("Invalid field width")
        if not isinstance(value, int) or value < 0 or value.bit_length() > nbits:
            raise ValueError("Value does not fit field width")
        self._buffer = (self._buffer << nbits) | value
        self._bits += nbits
        self.bit_count += nbits
        while self._bits >= 8:
            self._bits -= 8
            self._output.append((self._buffer >> self._bits) & 255)
        self._buffer &= (1 << self._bits) - 1

    def finish(self):
        if not self._closed:
            if self._bits:
                self._output.append(self._buffer << (8 - self._bits))
            self._buffer = self._bits = 0
            self._closed = True
        return bytes(self._output)


class BitReader:
    """Read MSB-first fields without inventing bits past the input boundary."""

    def __init__(self, data):
        self._data = data
        self._position = 0
        self._buffer = 0
        self._bits = 0
        self.bit_position = 0

    @property
    def bits_remaining(self):
        return 8 * len(self._data) - self.bit_position

    def peek(self, nbits):
        if not isinstance(nbits, int) or nbits < 0:
            raise ValueError("Invalid field width")
        if nbits > self.bits_remaining:
            raise ValueError("Truncated bit stream")
        while self._bits < nbits:
            self._buffer = (self._buffer << 8) | self._data[self._position]
            self._position += 1
            self._bits += 8
        return self._buffer >> (self._bits - nbits)

    def drop(self, nbits):
        # peek() also ensures that the requested bits have been buffered.
        self.peek(nbits)
        self._bits -= nbits
        self.bit_position += nbits
        self._buffer &= (1 << self._bits) - 1

    def read(self, nbits):
        value = self.peek(nbits)
        self._bits -= nbits
        self.bit_position += nbits
        self._buffer &= (1 << self._bits) - 1
        return value

    def finish(self):
        """After decoding the known symbol count, permit only zero byte padding."""
        remaining = self.bits_remaining
        if remaining > 7:
            raise ValueError("Unexpected trailing bytes")
        if self.read(remaining):
            raise ValueError("Nonzero padding bits")


def encode_uvarint(value):
    """Unsigned base-128 integer, limited to 64 bits; low groups first."""
    if not isinstance(value, int) or not 0 <= value < (1 << 64):
        raise ValueError("Unsigned varint must fit 64 bits")
    output = bytearray()
    while value >= 128:
        output.append((value & 127) | 128)
        value >>= 7
    output.append(value)
    return bytes(output)


def decode_uvarint(data, offset):
    if not isinstance(offset, int) or not 0 <= offset <= len(data):
        raise ValueError("Invalid varint offset")
    value = 0
    for group in range(10):
        if offset >= len(data):
            raise ValueError("Truncated varint")
        byte = data[offset]
        offset += 1
        if group == 9 and byte > 1:
            raise ValueError("Varint exceeds 64 bits")
        value |= (byte & 127) << (7 * group)
        if byte < 128:
            if group and byte == 0:
                raise ValueError("Noncanonical varint")
            return value, offset
    raise ValueError("Varint exceeds 64 bits")


def build_lengths(freqs):
    """Huffman tree lengths with deterministic ties by lowest subtree symbol."""
    if any(not isinstance(frequency, int) or frequency < 0 for frequency in freqs):
        raise ValueError("Frequencies must be nonnegative integers")
    lengths = [0] * len(freqs)
    # Leaf node indexes equal symbol numbers; internal nodes contain two indexes.
    nodes = [None] * len(freqs)
    heap = [(frequency, symbol, symbol) for symbol, frequency in enumerate(freqs) if frequency]
    heapq.heapify(heap)
    if not heap:
        return lengths
    if len(heap) == 1:
        lengths[heap[0][2]] = 1
        return lengths
    while len(heap) > 1:
        weight_a, symbol_a, node_a = heapq.heappop(heap)
        weight_b, symbol_b, node_b = heapq.heappop(heap)
        parent = len(nodes)
        nodes.append((node_a, node_b))
        heapq.heappush(heap, (weight_a + weight_b, min(symbol_a, symbol_b), parent))
    stack = [(heap[0][2], 0)]
    while stack:
        node, depth = stack.pop()
        if depth > MAX_CODE_BITS:
            raise ValueError("Huffman code exceeds 32 bits")
        if nodes[node] is None:
            lengths[node] = depth
        else:
            left, right = nodes[node]
            stack.append((right, depth + 1))
            stack.append((left, depth + 1))
    return lengths


def _length_counts(lengths):
    counts = [0] * (MAX_CODE_BITS + 1)
    for width in lengths:
        if not isinstance(width, int) or not 0 <= width <= MAX_CODE_BITS:
            raise ValueError("Invalid Huffman code length")
        if width:
            counts[width] += 1
    # At depth k there are twice as many available slots as at depth k-1.
    slots = 1
    for width in range(1, MAX_CODE_BITS + 1):
        slots = 2 * slots - counts[width]
        if slots < 0:
            raise ValueError("Oversubscribed Huffman lengths")
    return counts


def canonical_codes(lengths):
    """Assign consecutive codes by length, with symbol order breaking ties."""
    counts = _length_counts(lengths)
    next_code = [0] * len(counts)
    code = 0
    for width in range(1, len(counts)):
        code = (code + counts[width - 1]) << 1
        next_code[width] = code
    codes = []
    for width in lengths:
        if width:
            codes.append((next_code[width], width))
            next_code[width] += 1
        else:
            codes.append((0, 0))
    return codes


class HuffmanDecoder:
    """Canonical decoder with a 10-bit prefix table and a longer-code fallback."""

    def __init__(self, lengths):
        codes = canonical_codes(lengths)
        self._counts = _length_counts(lengths)
        self._max_width = max(lengths, default=0)
        self._lookup_width = min(10, self._max_width)
        self._lookup = [None] * (1 << self._lookup_width)
        self._first_code = [0] * (self._max_width + 1)
        self._first_symbol = [0] * (self._max_width + 1)
        self._symbols = sorted((symbol for symbol, width in enumerate(lengths) if width),
                               key=lambda symbol: (lengths[symbol], symbol))
        position = 0
        for width in range(1, self._max_width + 1):
            self._first_symbol[width] = position
            position += self._counts[width]
        for symbol, (code, width) in enumerate(codes):
            if not width:
                continue
            if symbol == self._symbols[self._first_symbol[width]]:
                self._first_code[width] = code
            if width <= self._lookup_width:
                start = code << (self._lookup_width - width)
                for index in range(start, start + (1 << (self._lookup_width - width))):
                    self._lookup[index] = (symbol, width)

    def read(self, reader):
        if not self._max_width:
            raise ValueError("Cannot decode an empty Huffman alphabet")
        code, width = 0, 1
        if reader.bits_remaining >= self._lookup_width:
            prefix = reader.peek(self._lookup_width)
            entry = self._lookup[prefix]
            if entry is not None:
                symbol, used = entry
                reader.drop(used)
                return symbol
            code = reader.read(self._lookup_width)
            width = self._lookup_width + 1
        for width in range(width, self._max_width + 1):
            code = (code << 1) | reader.read(1)
            offset = code - self._first_code[width]
            if 0 <= offset < self._counts[width]:
                return self._symbols[self._first_symbol[width] + offset]
        raise ValueError("Invalid Huffman code")


def pack_lengths(lengths, compact=True):
    """Serialize lengths densely, or replace each zero run by 0 + run varint."""
    _length_counts(lengths)
    if not compact:
        return bytes(lengths)
    output = bytearray()
    position = 0
    while position < len(lengths):
        width = lengths[position]
        if width:
            output.append(width)
            position += 1
        else:
            end = position + 1
            while end < len(lengths) and lengths[end] == 0:
                end += 1
            output.append(0)
            output.extend(encode_uvarint(end - position))
            position = end
    return bytes(output)


def unpack_lengths(data, offset, count, compact=True):
    if not isinstance(offset, int) or not 0 <= offset <= len(data):
        raise ValueError("Invalid table offset")
    if not isinstance(count, int) or count < 0:
        raise ValueError("Invalid alphabet size")
    if not compact:
        end = offset + count
        if end > len(data):
            raise ValueError("Truncated Huffman table")
        lengths = list(data[offset:end])
        offset = end
    else:
        lengths = []
        while len(lengths) < count:
            if offset >= len(data):
                raise ValueError("Truncated Huffman table")
            width = data[offset]
            offset += 1
            if width:
                lengths.append(width)
            else:
                run, offset = decode_uvarint(data, offset)
                if not 1 <= run <= count - len(lengths):
                    raise ValueError("Invalid zero run in Huffman table")
                lengths.extend([0] * run)
    _length_counts(lengths)
    return lengths, offset
