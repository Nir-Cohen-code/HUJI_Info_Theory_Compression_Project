"""Deterministic integer probability tables shared by arithmetic and ANS.

Normalization reserves one unit for each observed symbol, then apportions the
remaining units in proportion to the original counts. Largest remainders win
the leftover units, with lower symbol numbers breaking ties. No float is used.
"""

DEFAULT_TOTAL = 4096


def _nonnegative_integers(values):
    values = list(values)
    if any(type(value) is not int or value < 0 for value in values):
        raise ValueError("Counts/frequencies must be nonnegative integers")
    return values


def normalize_counts(counts, total=DEFAULT_TOTAL):
    """Return frequencies summing to total, or all zeros for an empty model.

    The input alphabet/order is preserved; a symbol has positive frequency if
    and only if its original count is positive. More used symbols than total
    is impossible and rejected. This is an explicit quantization rule, not a
    claim of the entropy-optimal rounding for every distribution.
    """
    counts = _nonnegative_integers(counts)
    if type(total) is not int or total <= 0:
        raise ValueError("Normalization total must be a positive integer")
    used = [symbol for symbol, count in enumerate(counts) if count]
    if len(used) > total:
        raise ValueError("Too many observed symbols for normalization total")
    result = [0] * len(counts)
    count_sum = sum(counts)
    if not count_sum:
        return result
    remaining = total - len(used)
    remainders = []
    for symbol in used:
        quotient, remainder = divmod(counts[symbol] * remaining, count_sum)
        result[symbol] = 1 + quotient
        remainders.append((-remainder, symbol))
    missing = total - sum(result)
    for _, symbol in sorted(remainders)[:missing]:
        result[symbol] += 1
    return result


def cumulative(freqs):
    """Return ascending prefix sums, including leading zero and final total."""
    freqs = _nonnegative_integers(freqs)
    result = [0]
    for frequency in freqs:
        result.append(result[-1] + frequency)
    return result
