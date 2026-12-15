"""Two reversible representations of integer model vectors, with all bytes counted."""
from legacy import huffman as h


def pack(values, style="rle"):
    if any(type(v) is not int or v < 0 or v > 4096 for v in values):
        raise ValueError("Invalid model value")
    if style not in {"rle", "gamma"}:
        raise ValueError("Unknown model representation")
    output = bytearray()
    bits = h.BitWriter()

    def gamma(value):
        width = value.bit_length()
        bits.write(0, width - 1)
        bits.write(value, width)

    pos = 0
    while pos < len(values):
        value = values[pos]
        end = pos + 1
        if not value:
            while end < len(values) and not values[end]:
                end += 1
        if style == "rle":
            output.extend(h.encode_uvarint(value))
            if not value:
                output.extend(h.encode_uvarint(end - pos))
        else:
            bits.write(int(bool(value)), 1)
            gamma(value if value else end - pos)
        pos = end
    return bytes(output) if style == "rle" else bits.finish()


def unpack(payload, count, style="rle"):
    result, offset = [], 0
    reader = h.BitReader(payload)

    def gamma():
        zeros = 0
        while reader.read(1) == 0:
            zeros += 1
            if zeros > 12:
                raise ValueError("Oversized model integer")
        return (1 << zeros) + reader.read(zeros)

    while len(result) < count:
        if style == "rle":
            value, offset = h.decode_uvarint(payload, offset)
            run = 0
            if value == 0:
                run, offset = h.decode_uvarint(payload, offset)
        elif style == "gamma":
            positive = reader.read(1)
            number = gamma()
            value, run = (number, 0) if positive else (0, number)
        else:
            raise ValueError("Unknown model representation")
        if value:
            if value > 4096:
                raise ValueError("Oversized model value")
            result.append(value)
        else:
            if not 1 <= run <= count - len(result):
                raise ValueError("Invalid zero run")
            result.extend([0] * run)
    if style == "rle":
        if offset != len(payload):
            raise ValueError("Unused model bytes")
    else:
        reader.finish()
    return result

