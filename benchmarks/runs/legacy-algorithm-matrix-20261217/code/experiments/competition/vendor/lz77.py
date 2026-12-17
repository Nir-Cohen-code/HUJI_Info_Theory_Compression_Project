"""Bounded, handwritten LZ77 matching for the course's at-most-1-MiB inputs.

Tokens are literal integers (0..255) or ``(length, backward_distance)`` pairs.
Only this module chooses matches; it does not perform entropy coding. The search
visits the newest occurrences of a three-byte hash first, examines at most
``chain_limit`` candidates, and keeps the longest match found. Equal lengths keep
the nearer occurrence. This is bounded search, not globally optimal parsing.

The dictionary is a 65,536-entry head array plus one predecessor per input byte.
All positions inside a chosen match are inserted, so skipping output literals
does not hide their substrings from later searches. Lazy parsing asks only whether
waiting one byte produces a match longer by more than that one-byte cost.

Worst-case matching work is O(N * chain_limit * max_match), with at most one
additional next-position search per chosen match. Index storage is O(N + 65536)
integers; the input and output-token list are additional O(N) storage. No codec
library, external dictionary, or filename information is used.
"""

from array import array


MAX_INPUT = 1 << 20
HASH_SIZE = 1 << 16


def tokenize(data: bytes, *, window=32768, chain_limit=32, lazy=False,
             min_match=3, max_match=258):
    """Return ``(tokens, statistics)`` for an exact reversible LZ77 parse.

    ``window`` and ``chain_limit`` control search work/history, not decoding.
    ``lazy=False`` immediately takes the best current match. With ``lazy=True``,
    a literal is emitted instead when the next match is longer than the current
    match plus one. A cached lookahead prevents a repeated search on that step.
    Overlapping matches are legal: the decoder copies left to right.
    """
    if not isinstance(data, bytes):
        raise TypeError("Input must be bytes")
    size = len(data)
    if size > MAX_INPUT:
        raise ValueError("Input exceeds 1 MiB")
    if not isinstance(window, int) or not 1 <= window <= MAX_INPUT:
        raise ValueError("window must be between 1 and 1 MiB")
    if not isinstance(chain_limit, int) or chain_limit < 1:
        raise ValueError("chain_limit must be a positive integer")
    if not isinstance(min_match, int) or not isinstance(max_match, int) or not 3 <= min_match <= max_match <= 258:
        raise ValueError("Require 3 <= min_match <= max_match <= 258")

    heads = array("i", [-1]) * HASH_SIZE
    previous = array("i", [-1]) * size
    probes = 0

    def hash_at(position):
        triple = (data[position] << 16) | (data[position + 1] << 8) | data[position + 2]
        return ((triple * 2654435761) >> 16) & (HASH_SIZE - 1)

    def insert(position):
        if position + 2 < size:
            key = hash_at(position)
            previous[position] = heads[key]
            heads[key] = position

    def find_match(position):
        nonlocal probes
        if position + min_match > size:
            return 0, 0
        candidate = heads[hash_at(position)]
        oldest = max(0, position - window)
        limit = min(max_match, size - position)
        best_length, best_distance = min_match - 1, 0
        first, second, third = data[position:position + 3]
        examined = 0
        while candidate >= oldest and examined < chain_limit:
            examined += 1
            # The end-byte test rejects candidates that cannot improve the best
            # match. Traversal is newest first, so equal-length ties need no work.
            if (data[candidate] == first and data[candidate + 1] == second
                    and data[candidate + 2] == third
                    and data[candidate + best_length] == data[position + best_length]):
                length = 3
                while length < limit and data[candidate + length] == data[position + length]:
                    length += 1
                if length > best_length:
                    best_length = length
                    best_distance = position - candidate
                    if length == limit:
                        break
            candidate = previous[candidate]
        probes += examined
        return (best_length, best_distance) if best_distance else (0, 0)

    tokens = []
    position = 0
    cached = None
    literal_count = match_count = matched_bytes = largest_distance = 0
    while position < size:
        if cached is None:
            length, distance = find_match(position)
        else:
            length, distance = cached
            cached = None

        if length:
            insert_from = position
            if lazy and position + 1 < size:
                # Insert once before looking ahead; next-position matches may
                # legitimately refer to this byte, including distance-one runs.
                insert(position)
                next_match = find_match(position + 1)
                if next_match[0] > length + 1:
                    tokens.append(data[position])
                    literal_count += 1
                    position += 1
                    cached = next_match
                    continue
                insert_from += 1
            tokens.append((length, distance))
            match_count += 1
            matched_bytes += length
            largest_distance = max(largest_distance, distance)
            for skipped in range(insert_from, position + length):
                insert(skipped)
            position += length
        else:
            tokens.append(data[position])
            literal_count += 1
            insert(position)
            position += 1

    return tokens, {
        "literal_count": literal_count,
        "match_count": match_count,
        "matched_bytes": matched_bytes,
        "mean_match_length": matched_bytes / match_count if match_count else 0.0,
        "max_distance": largest_distance,
        "hash_probes": probes,
    }


def detokenize(tokens):
    """Simple independent reference reconstruction, including overlapping copies."""
    output = bytearray()
    for token in tokens:
        if isinstance(token, int):
            if not 0 <= token <= 255:
                raise ValueError("Literal is outside the byte alphabet")
            output.append(token)
        else:
            length, distance = token
            if not 3 <= length <= 258 or not 1 <= distance <= len(output):
                raise ValueError("Invalid match length or backward distance")
            for _ in range(length):
                output.append(output[-distance])
        if len(output) > MAX_INPUT:
            raise ValueError("Reconstructed input exceeds 1 MiB")
    return bytes(output)
