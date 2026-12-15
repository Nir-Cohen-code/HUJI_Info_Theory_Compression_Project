# Static arithmetic coding for the split-stream experiment

`arithmetic.encode(symbols, freqs)` returns payload bytes;
`arithmetic.decode(payload, freqs, count)` returns the integer symbols. The
container must transmit the frequency model, decoded count, and payload extent.
Those container bytes must be included in complete-size comparisons. This
module uses no compression library and does not change the earlier codec.

## Model shared with ANS

`probability.normalize_counts(counts, total=4096)` preserves alphabet order and
zero frequencies. It reserves one unit for each observed symbol, distributes
the remaining units in proportion to the original counts, then allocates
leftovers by decreasing fractional remainder, breaking ties by symbol number.
All calculations use integers. The result sums to 4096 unless the entire model
is empty; an empty model stays all-zero. More observed symbols than available
units is rejected. `cumulative(freqs)` includes the leading zero and final sum.
This quantization is deterministic; it is not claimed to minimize coding loss
for every distribution. Using the same model lets arithmetic/ANS comparisons
isolate the coding mechanism. The arithmetic API also accepts smaller positive
integer totals, up to 4096.

## Interval update and renormalization

The inclusive state starts at `[low, high] = [0, 2^32-1]`. Let `C` be ascending
cumulative frequencies, `T = C[-1]`, and `r = high-low+1`. For symbol `s`, using
the old low in both expressions:

```
high = low + floor(r * C[s+1] / T) - 1
low  = low + floor(r * C[s]   / T)
```

E1 emits 0 when the interval is in the lower half. E2 emits 1 and subtracts the
half point when it is in the upper half. E3 subtracts the quarter point when
the interval is in the middle half, deferring one complement bit. Each case
doubles the interval, with `high = 2*high+1`; an E1/E2 emission flushes deferred
complements. The decoder maintains a 32-bit code value and performs matching
transformations. It finds a cumulative-frequency slot using
`floor(((code-low+1)*T-1)/r)` and a direct inverse-CDF table. This follows the
finite-precision method in [Witten, Neal and Cleary (1987), Figures 3 and 4](https://www.cs.umb.edu/~rvetro/vetroBioComp/compression/WittenACM87ArithmCoding.pdf).

## Exact local wire format and finalization

Bits are MSB first. A zero-symbol message has an empty payload. A nonempty
message resolves pending bits using the usual two-bit final interval choice:
increment pending once, then emit 0 plus complements if `low < 2^30`, otherwise
emit 1 plus complements. **This format then writes 30 actual zero guard bits**
and zero pads to the next byte. The paper's EOF symbol is replaced here by the
container-supplied decoded count; these guard/padding rules are local framing.

If there were `R` renormalizations, emitted data plus finalization contains
`R+2` bits. Adding the guard gives `R+32` bits. Decoder initialization consumes
32 bits and its matching renormalizations consume another `R`; at most seven
alignment bits remain. It never synthesizes input beyond the byte boundary.
The final decoder code must be exactly `2^30` when `low < 2^30`, otherwise
`2^31`, and any remaining bits must be zero. Extra whole bytes are rejected.
A nonempty singleton message therefore costs four bytes, `40 00 00 00`, even
though its known model/count carry all symbol information. Count/model metadata
is additional. The guard overhead is deliberate and included in payload sizes.

For the uniform binary model `[2048,2048]`, the wire is exactly the symbol bits,
then `01`, then 30 zeros, then byte padding. For `[1024,2048,1024]`, `n` copies
of middle symbol 1 force `n` consecutive E3 events: the wire begins with 0 and
`n+1` ones before the zero guard. These independently constructed wire vectors
test deferred-bit handling and byte-boundary behavior.

## Reconstruction, bounds, and limits of the checks

Every positive-frequency symbol receives a nonempty subinterval. Encoder and
decoder use identical integer partition endpoints; the inverse slot formula
selects the subinterval containing the code. E1/E2/E3 preserve this membership
under their corresponding affine transformations. The final chosen quarter
point belongs to the last normalized interval, which proves reconstruction
by induction backwards through the encoded intervals and forwards through
decoder updates. Count supplies termination; no original input is consulted.

After renormalization the range exceeds one quarter of the full state space.
The model total is at most 4096, leaving positive width for every used symbol.
State values stay within 32 bits; intermediate products use Python integers.
With fixed state/model bounds, work is linear in symbol count plus alphabet
size and the at-most-4096-entry inverse table. Output and decoded storage are
linear in symbol count. An 8,388,608-symbol cap bounds decoder allocation;
split distance-extra-bit streams can exceed the original input's byte count.
The enclosing codec additionally checks counts against original input size.

Run `python3 experiments/stream_coding/arithmetic.py --self-test` to regenerate
[arithmetic_checks.json](arithmetic_checks.json). It records source hashes,
seed, cases, exact round trips, deterministic output, independent wire vectors,
and expected rejections of invalid models, truncation, and bad final framing.
Large cases exercise 1,048,576 symbols. These are finite implementation
checks, not an exhaustive proof. Check-run timings are not comparative results.

The framing checks are **not a checksum**. Some changes to payload, model, or
count describe a different valid message. An external integrity mechanism
would be needed to make a separate claim about detecting arbitrary corruption.
