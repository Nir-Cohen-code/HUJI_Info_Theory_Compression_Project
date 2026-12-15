# Why the homegrown codec reconstructs its input

This argument concerns byte inputs `X` with `0 <= len(X) <= 2^20` and the valid
registered configurations in [configs.py](configs.py). It explains losslessness
and termination; it is not a claim that finite tests constitute a formal proof
of the Python implementation or guarantee a runtime on every machine.

## 1. Every emitted token has an exact interpretation

The parser advances through the input from left to right. A literal is the next
input byte. A match at position `i` has length `L` and backward distance `d`, where
`3 <= L <= 258`, `1 <= d <= i`, and `i + L <= len(X)`. Actual byte comparisons
establish `X[i+k] == X[i-d+k]` for every `0 <= k < L`; a hash collision alone
never establishes a match. A smaller search budget can miss a useful match but
cannot make an accepted match incorrect.

Assume the decoder has already produced `X[:i]`. A literal extends this correct
prefix by one byte. For a match, the decoder copies from `output[-d]` and appends
the result repeatedly. At copy step `k`, the source index is `i+k-d`. If it is
before `i`, it belongs to the previously correct prefix. Otherwise it belongs to
an earlier step of this match, because `d >= 1`. Induction therefore gives the
correct byte at every step, including overlapping copies. The nonoverlapping
slice optimization applies only when `L <= d`, so its whole source already exists.

Every token consumes at least one input byte. The complete token sequence thus
partitions `X` and reconstructs exactly `X`. Greedy/lazy parsing, window size,
minimum match length, and search depth only choose among such valid sequences.

## 2. Token fields are reversible and bounded

The token alphabet has symbol 0 for a literal and symbols 1 through 256 for match
lengths 3 through 258: `L = symbol + 2`. The fixed-code alternative stores
`L - 3` in eight bits. These mappings are one-to-one on the permitted lengths.

For a distance `d`, let `s = floor(log2(d))` and `r = d - 2^s`. Then
`0 <= r < 2^s`, so `s` low bits suffice for `r`, and `d = 2^s + r` is the exact
inverse. A valid reference is strictly less than `2^20` bytes back, so slots
0 through 19 suffice. The decoder rejects distances beyond produced output and
matches that would exceed the declared original length.

## 3. Transmitted code lengths determine the Huffman books

Huffman merging creates a binary prefix tree. Unused symbols have length zero;
one used symbol receives a one-bit code. Sorting used symbols by length and then
symbol value assigns canonical codes without ambiguity. The decoder receives
those lengths and applies the same construction, so frequencies and encoder
state are unnecessary. Prefix codes let it identify each symbol's exact endpoint.

Dense tables directly transmit every length. Compact tables replace a positive
run of zero lengths by a zero marker and an unsigned run count. Known alphabet
sizes delimit the tables. Expanding each run reconstructs the identical lengths;
this representation changes header bytes, not the codebook or token body.
An empty book is never used by a valid encoder stream: no corresponding symbol
occurred. The decoder explicitly rejects an attempted read from such a book.

The 10-bit decoding lookup is only a faster implementation of the same prefix
code mapping. Longer codes use the canonical fallback. It does not introduce
another statistical model or change any compressed bytes.

**Why the 32-bit code-length limit is safe:** each book's total positive integer
frequency is at most `2^20`. Along a Huffman leaf-to-root path, let subtree weights
be `W0, W1, ...`. We have `W0 >= 1` and `W1 >= 2`. After a merge, every remaining
node weighs at least as much as either selected child; subsequent merges cannot
decrease that weight. Hence `Wk >= W(k-1) + W(k-2)` for `k >= 2`.
The weights grow at least as `F(k+2)`, with `F1 = F2 = 1`. Depth 29 would require
total weight at least `F31 = 1,346,269 > 1,048,576`. Thus generated lengths are
at most 28; a one-symbol book's explicit one-bit code also meets the 32-bit cap.

## 4. Encoder and decoder choose the same literal context

With context enabled, context 1 means the beginning of the output or a previous
byte in `{9, 10, 13, 32}`; all other positions use context 0. With context disabled,
both sides always use the single global book. By the prefix induction above, the
decoder's last reconstructed byte equals the encoder's previous original byte.
This remains true after matches, not just after literals. Both sides therefore
select the same transmitted literal book without per-literal context metadata.

## 5. Framing identifies the stream and its exact end

Raw storage begins with byte 0. A compressed stream has a nonzero flags byte that
identifies LZ/Huffman/context/table-packing choices, followed by the original
length as a reversible unsigned varint. The flags determine which fixed-size
alphabet tables follow. No filename, source bytes, search settings, or trained
state is needed by the decoder.

The decoder stops after producing exactly the original length. The encoder's
token partition ends at that same point. Its bit writer adds only zero padding
to the final byte; `BitReader.finish()` permits at most seven remaining zero bits
and rejects extra whole bytes. Empty input is supported without reading a symbol.

## 6. Raw fallback and termination

Both the native candidate `C(X)` and stored stream `R(X) = 0x00 || X` decode to
`X`. Returning the shorter complete stream preserves that property and gives
`len(Enc(X)) <= len(X) + 1`, including empty and incompressible inputs.

All loops are bounded: parsing advances, hash-chain probes are capped, each
Huffman merge reduces the active-node count, varints use at most ten bytes, and
table parsing advances toward a known alphabet size. Decoding appends at least
one byte per token and may not exceed the bounded original length. Valid inputs
therefore terminate. Matching has a conservative bound
`O(N * chain_limit * max_match)`; model building adds bounded-alphabet Huffman
work, and decoding is linear in output length with a bounded code length.
Index/output storage is linear in `N` plus fixed hash/code tables.

## What the recorded checks establish

[correctness.json](correctness.json) records finite boundary, malformed-stream,
feature, and round-trip checks; [pilot.json](pilot.json) records the small cost
pilot. The hour run adds native, returned-stream, repeated-hash, and fresh-process
checks. These test implementation mistakes in the reasoning above; they do not
enumerate every possible input. The five-second requirement is an **empirical
machine-level gate**, not a consequence of the asymptotic termination bound.
