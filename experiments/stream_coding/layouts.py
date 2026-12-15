"""Reversible field layouts for an unchanged LZ77 token sequence.

No matching, probability model, entropy coder, or file framing lives here.
Tokens are literal integers or (length, backward_distance) tuples. The caller
must charge every model, symbol-count, stream-boundary, and padding byte.
"""

from collections.abc import Mapping


MAX_BYTES = 1 << 20
MAX_MATCHES = MAX_BYTES // 3
LAYOUTS = ("combined", "split", "sequence")
LOW_BIT_MODES = ("flat", "position")


def _spec(name, alphabet, maximum, description, count_rule, **extra):
    return {
        "name": name, "alphabet": alphabet, "kind": "symbols",
        "max_symbols": maximum, "description": description,
        "count_rule": count_rule, **extra,
    }


def _flat_specs(layout):
    if layout not in LAYOUTS:
        raise ValueError(f"Unknown token layout: {layout!r}")
    literal = _spec("literal", 256, MAX_BYTES, "Literal bytes in original token order.", "L")
    length = _spec("length", 256, MAX_MATCHES, "Match length minus 3 (0..255).", "M")
    distance = [
        _spec("dist_slot", 20, MAX_MATCHES, "floor(log2(backward distance)).", "M"),
        _spec("dist_low", 2, 19 * MAX_MATCHES,
              "Distance remainders, concatenated MSB first within each distance.",
              "sum(dist_slot)", kind="bits", widths_from="dist_slot", max_width=19),
    ]
    if layout == "combined":
        return [_spec("token", 257, MAX_BYTES, "0=literal; symbols 1..256 mean length=symbol+2.",
                      "L + M"), literal, *distance]
    if layout == "split":
        return [_spec("kind", 2, MAX_BYTES, "0=literal, 1=match, in original token order.", "L + M"),
                length, literal, *distance]
    return [
        _spec("run_slot", 21, MAX_MATCHES + 1,
              "floor(log2(literal run length + 1)); includes the final run.", "M + 1"),
        _spec("run_low", 2, MAX_BYTES,
              "Remainders of run length + 1, concatenated MSB first within each run.",
              "sum(run_slot)", kind="bits", widths_from="run_slot", max_width=20),
        literal, length, *distance,
    ]


def stream_specs(layout="combined", *, low_bits="flat"):
    """Return fresh descriptors in deterministic wire-stream order.

    ``L`` and ``M`` in count_rule mean literal and match counts. max_symbols
    are conservative input-cap bounds, not substitute transmitted counts.
    Position planes are ordered by increasing significance (b00 is the LSB).
    Descriptions/count rules are explanatory Python metadata, not wire headers.
    """
    if low_bits not in LOW_BIT_MODES:
        raise ValueError(f"Unknown low-bit layout: {low_bits!r}")
    specs = _flat_specs(layout)
    if low_bits == "flat":
        return specs
    result = []
    for spec in specs:
        if "widths_from" not in spec:
            result.append(spec)
            continue
        for position in range(spec["max_width"]):
            result.append(_spec(
                f"{spec['name']}_b{position:02d}", 2,
                MAX_MATCHES + int(spec["name"] == "run_low"),
                f"Weight-2^{position} bit of {spec['name']}, for widths exceeding {position}.",
                f"count({spec['widths_from']} > {position})", kind="bits",
                widths_from=spec["widths_from"], position=position,
                flat_stream=spec["name"],
            ))
    return result


def _integer(value, description):
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{description} must be an integer, not {type(value).__name__}")
    return value


def _tokens(tokens):
    """Validate legal references and the output bound; normalize to a list."""
    result = []
    produced = 0
    for token in tokens:
        if isinstance(token, int) and not isinstance(token, bool):
            if not 0 <= token < 256:
                raise ValueError("Literal is outside 0..255")
            produced += 1
        else:
            if not isinstance(token, tuple) or len(token) != 2:
                raise ValueError("A token must be a literal integer or (length, distance) tuple")
            length = _integer(token[0], "Match length")
            distance = _integer(token[1], "Match distance")
            if not 3 <= length <= 258:
                raise ValueError("Match length is outside 3..258")
            if not 1 <= distance <= produced:
                raise ValueError("Match points outside the reconstructed prefix")
            produced += length
        if produced > MAX_BYTES:
            raise ValueError("Token sequence reconstructs more than 1 MiB")
        result.append(token)
    return result


def _mapping(streams, specs):
    if not isinstance(streams, Mapping):
        raise TypeError("Streams must map each descriptor name to its symbols")
    expected = {spec["name"] for spec in specs}
    if set(streams) != expected:
        raise ValueError(f"Stream names disagree: missing={sorted(expected - set(streams))}, "
                         f"extra={sorted(set(streams) - expected)}")
    result = {}
    for spec in specs:
        values = []
        for value in streams[spec["name"]]:
            value = _integer(value, spec["name"] + " symbol")
            if not 0 <= value < spec["alphabet"]:
                raise ValueError(f"Symbol outside the alphabet for {spec['name']}")
            values.append(value)
            if len(values) > spec["max_symbols"]:
                raise ValueError(f"Too many symbols for {spec['name']}")
        result[spec["name"]] = values
    return result


def _append_bits(target, remainder, width):
    for position in range(width - 1, -1, -1):
        target.append((remainder >> position) & 1)


class _Cursor:
    def __init__(self, name, symbols):
        self.name = name
        self.symbols = symbols
        self.position = 0

    def take(self):
        if self.position >= len(self.symbols):
            raise ValueError(f"Truncated stream: {self.name}")
        result = self.symbols[self.position]
        self.position += 1
        return result

    def bits(self, width):
        result = 0
        for _ in range(width):
            result = (result << 1) | self.take()
        return result

    def finish(self):
        if self.position != len(self.symbols):
            raise ValueError(f"Unused symbols in {self.name}")


def split_tokens(tokens, layout="combined", *, low_bits="flat"):
    """Return descriptors with integer ``symbols`` lists for a legal parse.

    Tokenization is untouched. Zero-length streams are retained explicitly.
    The sequence layout always has M+1 runs, including a zero trailing run
    after a final match and a single zero run for an empty input.
    """
    specs = stream_specs(layout)
    streams = {spec["name"]: [] for spec in specs}
    tokens = _tokens(tokens)
    run = 0

    def emit_run(count):
        value = count + 1
        slot = value.bit_length() - 1
        streams["run_slot"].append(slot)
        _append_bits(streams["run_low"], value - (1 << slot), slot)

    for token in tokens:
        if isinstance(token, int):
            streams["literal"].append(token)
            if layout == "combined":
                streams["token"].append(0)
            elif layout == "split":
                streams["kind"].append(0)
            else:
                run += 1
            continue
        length, distance = token
        if layout == "combined":
            streams["token"].append(length - 2)
        else:
            streams["length"].append(length - 3)
            if layout == "split":
                streams["kind"].append(1)
            else:
                emit_run(run)
                run = 0
        slot = distance.bit_length() - 1
        streams["dist_slot"].append(slot)
        _append_bits(streams["dist_low"], distance - (1 << slot), slot)
    if layout == "sequence":
        emit_run(run)
    if low_bits == "position":
        streams = partition_low_bits(streams, layout)
    specs = stream_specs(layout, low_bits=low_bits)
    return [{**spec, "symbols": streams[spec["name"]]} for spec in specs]


def join_tokens(streams, layout="combined", *, low_bits="flat"):
    """Recover tokens with exact stream consumption and backreference checks.

    The enclosing byte decoder must ALSO check the reconstructed byte length
    against its transmitted original length and enforce complete frame use.
    """
    if low_bits == "position":
        streams = merge_low_bits(streams, layout)
    elif low_bits != "flat":
        raise ValueError(f"Unknown low-bit layout: {low_bits!r}")
    values = _mapping(streams, stream_specs(layout))
    cursors = {name: _Cursor(name, symbols) for name, symbols in values.items()}
    tokens = []
    produced = 0

    def literal():
        nonlocal produced
        tokens.append(cursors["literal"].take())
        produced += 1
        if produced > MAX_BYTES:
            raise ValueError("Token sequence reconstructs more than 1 MiB")

    def match(length):
        nonlocal produced
        slot = cursors["dist_slot"].take()
        distance = (1 << slot) + cursors["dist_low"].bits(slot)
        if distance > produced:
            raise ValueError("Match points outside the reconstructed prefix")
        produced += length
        if produced > MAX_BYTES:
            raise ValueError("Token sequence reconstructs more than 1 MiB")
        tokens.append((length, distance))

    if layout == "combined":
        for _ in values["token"]:
            token = cursors["token"].take()
            if token == 0:
                literal()
            else:
                match(token + 2)
    elif layout == "split":
        for _ in values["kind"]:
            if cursors["kind"].take() == 0:
                literal()
            else:
                match(cursors["length"].take() + 3)
    else:
        matches = len(values["length"])
        if len(values["run_slot"]) != matches + 1:
            raise ValueError("Sequence layout requires exactly M+1 literal runs")
        for index in range(matches + 1):
            slot = cursors["run_slot"].take()
            run = (1 << slot) + cursors["run_low"].bits(slot) - 1
            if produced + run > MAX_BYTES:
                raise ValueError("Literal run would exceed the 1 MiB output bound")
            if run > len(values["literal"]) - cursors["literal"].position:
                raise ValueError("Literal run exceeds remaining literal symbols")
            for _ in range(run):
                literal()
            if index < matches:
                match(cursors["length"].take() + 3)
    for cursor in cursors.values():
        cursor.finish()
    return tokens


def partition_low_bits(streams, layout="combined", mode="position"):
    """Replace each flat remainder stream with deterministic bit-position planes.

    Input and output are mappings, not descriptor lists. Each plane keeps match
    or run order. Plane b00 is weight 1, not the first transmitted MSB. No extra
    per-value widths or ordering metadata is needed beyond the existing slots.
    This helper validates symbols/bit counts; join_tokens validates token logic.
    """
    if mode != "position":
        raise ValueError("Only the explicit position partition is supported")
    specs = stream_specs(layout)
    values = _mapping(streams, specs)
    result = {}
    for spec in specs:
        name = spec["name"]
        if "widths_from" not in spec:
            result[name] = values[name]
            continue
        planes = [[] for _ in range(spec["max_width"])]
        source = _Cursor(name, values[name])
        for width in values[spec["widths_from"]]:
            for position in range(width - 1, -1, -1):
                planes[position].append(source.take())
        source.finish()
        result.update({f"{name}_b{position:02d}": symbols for position, symbols in enumerate(planes)})
    return result


def merge_low_bits(streams, layout="combined", mode="position"):
    """Invert partition_low_bits, rejecting truncated and unused plane symbols."""
    if mode != "position":
        raise ValueError("Only the explicit position partition is supported")
    values = _mapping(streams, stream_specs(layout, low_bits="position"))
    result = {}
    for spec in stream_specs(layout):
        name = spec["name"]
        if "widths_from" not in spec:
            result[name] = values[name]
            continue
        planes = [_Cursor(f"{name}_b{position:02d}", values[f"{name}_b{position:02d}"])
                  for position in range(spec["max_width"])]
        bits = []
        for width in values[spec["widths_from"]]:
            for position in range(width - 1, -1, -1):
                bits.append(planes[position].take())
        for plane in planes:
            plane.finish()
        result[name] = bits
    return result
