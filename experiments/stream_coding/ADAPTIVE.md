# Two fixed adaptive literal models

This experiment asks whether better prediction helps after the static coder
comparison saved little. The predeclared pair changes only literal coding:
adaptive zero-order versus 16 previous-symbol buckets. Other streams retain
the same configuration. Neither model is claimed to be tuned or optimal.

`encode(symbols, alphabet, contexts=1)` and
`decode(payload, alphabet, count, contexts=1)` use alphabet sizes 1..257,
contexts 1 or 16, and at most 8,388,608 symbols. The enclosing format transmits
these parameters and payload length. No observed frequency table is sent.
The earlier `arithmetic.py` is unchanged; this module reuses its bit framing
helpers and implements the same 32-bit E1/E2/E3 arithmetic updates.

## Exact models and update order

Raw global observation counts `G[s]` initially equal zero. For `contexts=1`,
the frequency of symbol `s` is `G[s]+1`; the total is `sum(G)+alphabet`.
The added one is Laplace smoothing, so every alphabet symbol is encodable.

For `contexts=16`, each local table `L[c][s]` also starts at zero. The preceding
**symbol in this literal stream**, initially 0, selects
`c = min(15, previous*16//alphabet)`. It is not the previous reconstructed byte
across an LZ match. Frequencies and cumulative lower bounds are exactly:

```
frequency(s) = 4*L[c][s] + G[s] + 1
cumulative(s) = 4*sum(L[c][:s]) + sum(G[:s]) + s
total = 4*sum(L[c]) + sum(G) + alphabet
```

Before coding a symbol, compute its selected context and total. While the
total exceeds 32768, replace every raw count in the global table and every
local table by its floor-divided-by-two value, then recompute the total.
Tables are halved independently: after rounding, global counts need not equal
the sum of local counts. This is part of the fixed model. Code the symbol
using the resulting frequencies; only afterwards increment its global and
selected local count and set `previous=s`. Zero-order increments global only.
The decoder follows the identical sequence, using only decoded symbols.

Counts use Fenwick trees. Encoding obtains cumulative prefixes in logarithmic
time. Decoding directly traverses a combined tree: a node's weight is global
count plus four times local count plus its number of Laplace-one leaves.
The zero-order traversal omits the local term. This changes lookup cost, not
probabilities or the compressed representation. Each rescale rebuilds trees
from the halved raw counts.

## Arithmetic bounds and wire termination

Both sides start with inclusive interval `[0,2^32-1]`, partition it by integer
cumulative frequencies, and apply E1/E2/E3 renormalization. The formulas and
source are documented in [ARITHMETIC.md](ARITHMETIC.md), following
[Witten, Neal and Cleary (1987)](https://www.cs.umb.edu/~rvetro/vetroBioComp/compression/WittenACM87ArithmCoding.pdf).
After renormalization, interval width exceeds `2^30`. A total no greater than
32768 therefore gives every positive-frequency symbol a nonempty interval
(at least 32768 integer points before renormalization). State remains 32 bits;
Python integers hold wider multiplication intermediates exactly.

The final choice resolves pending complements, then writes 30 real zero guard
bits and zero byte padding. After `R` renormalizations, encoder output before
byte padding is exactly `R+32` bits; decoding consumes 32 initial bits plus
`R` bits. The decoder requires the canonical final quarter/half-point and at
most seven zero alignment bits, and rejects missing bytes or trailing bytes.
It does not re-encode to validate. Empty messages use zero payload bytes;
nonempty alphabet-one messages use four. All framing overhead counts toward
the comparison, including enclosing headers.

Model-state induction establishes equal frequencies at each step: both sides
start empty, choose context from the same preceding symbol, rescale the same
tables, and update only after reconstructing the current symbol. Arithmetic
interval inversion then reconstructs each symbol. The supplied count provides
termination. The 32-bit state and finite model/count bounds ensure finite work;
speed requirements remain empirical, not consequences of this proof.

## Recorded verification and interpretation

`python3 experiments/stream_coding/adaptive.py --self-test` writes
[adaptive_checks.json](adaptive_checks.json), including source hashes and a
fixed seed. Checks cover empty/singleton, arbitrary bytes, all 257 token values,
random and skewed inputs, deterministic output, rescaling, independent uniform
initial-symbol wire vectors, and isolated fresh-process decoding. A separate
naive array/sum model checks the Fenwick model's intervals and inverse lookup
over 40,000 updates per mode, including actual rescaling. Invalid parameters,
truncations, padding, and trailing bytes receive expected-rejection checks.

These finite tests support the implementation; they are not an exhaustive
proof or a checksum. Some altered bytes or model parameters describe another
valid message. Fixture sizes/timings are verification data, not evidence that
either model wins the controlled corpus comparison. The comparison must count
adaptation cost, payload framing, and saved transmitted-model bytes together.
