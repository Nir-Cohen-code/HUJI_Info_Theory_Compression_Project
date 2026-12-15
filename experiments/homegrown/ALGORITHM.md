# Homegrown byte compressor: algorithm and format

This experiment implements its own match finder, token parser, canonical Huffman
coder, bit packing, model headers, and decoder in Python. It does not call Brotli,
zlib, LZMA, bzip2, or another compression backend. Standard containers, arithmetic,
and byte operations are implementation tools, not hidden compressors.

The motivation comes from the [preliminary experiments](../text_general/README.md):
dictionary-based codecs worked well on the text cohort; heavier search sometimes
helped; delta filtering harmed text; oversized dictionaries and extra container
framing did not help. Those results motivate a small family of experiments. They
do **not** prove that our new context model or parsing heuristic will help.

The format below is our own. It borrows the general ideas of backward matches
and canonical prefix codes, not the complete DEFLATE format. For a standard
reference to those ideas, see [RFC 1951](https://www.rfc-editor.org/rfc/rfc1951.html).
In particular, this format uses its own alphabets, headers, and MSB-first bit
packing; a DEFLATE decoder cannot read it.

## Encoder and decoder in one picture

```mermaid
flowchart LR
    X[Original bytes] --> P[Literal or backward-match tokens]
    P --> F[Count symbols in fixed alphabets]
    F --> H[Build canonical Huffman code lengths]
    H --> B[Emit flags, size, model tables, and coded tokens]
    X --> R[Raw tag plus original bytes]
    B --> S[Optional raw fallback: keep shorter complete stream]
    R --> S
    S --> Y[Encoded bytes]
    Y --> D[Read flags, size, and transmitted tables]
    D --> T[Decode literals and match lengths/distances]
    T --> O[Append literals or copy earlier output bytes]
    O --> X2[Exact original bytes]
```

The experiment switches individual mechanisms off. Literal-only modes skip
match finding; fixed-code modes skip Huffman model building. Encoder choices
such as search depth and lazy parsing change the token sequence, but the decoder
only needs the resulting tokens and their transmitted representation.

## 1. Find repeated byte strings

At position `i`, the parser can emit either:

- the literal byte `X[i]`; or
- a match `(length, distance)`, meaning copy `length` bytes from output beginning
  `distance` bytes before the current output position.

Lengths are 3 through 258. A match must refer to an earlier position and satisfy
the configured history window. The input limit is 1 MiB; no useful reference
can precede the beginning of the file.

The match finder hashes three-byte prefixes. A chain links positions having the
same hash bucket. The encoder follows at most `chain_limit` previous positions,
discarding those outside the window and checking actual bytes to reject hash
collisions. It chooses the longest legal match; equal lengths prefer the nearer
match. Positions skipped by a selected match are still inserted into the index,
so subsequent matches can refer to them.

Hash chains reduce search work; they do not alter the meaning of a match. With a
maximum match length of 258, a conservative search bound is proportional to
`input_length * chain_limit * 258`. Index storage is linear in input length plus
the fixed hash table. The measured settings determine the practical speed.

**Overlapping matches are valid.** Starting from output `abc`, `(6, 3)` appends
`abcabc`. The decoder copies one byte at a time from `output[-distance]`, so newly
appended bytes can become the source of later bytes in the same match.

## 2. Greedy versus one-byte lazy parsing

Greedy parsing takes the best current match immediately. Lazy parsing also asks
what match would be available one byte later. If that next match is longer than
the current match by more than one byte, the encoder emits the current byte as a
literal and lets the next iteration use the better match.

This is a local heuristic. A longer match does not necessarily minimize the final
Huffman-coded file, because token frequencies, distances, and model headers also
affect size. Likewise, more search or a larger window does not mathematically
guarantee a smaller output. These changes require measurements.

The minimum-match-length comparison, 3 versus 4, asks whether short references
cost more than the literals they replace. It changes a parser threshold, not
the decoding format: both profiles can use the same length alphabet.

## 3. Represent tokens using three small alphabets

When LZ matching and Huffman coding are both enabled:

| Alphabet | Symbols | Meaning |
| --- | --- | --- |
| Token kind/length | 257 | Symbol 0 means literal; symbols 1–256 mean match lengths 3–258 (`length = symbol + 2`). |
| Literal | 256 | Byte values 0–255. One global table or two context tables are used. |
| Distance slot | 20 | Slot `s = floor(log2(distance))`, followed by `s` uncoded low bits. |

For distance `d`, write slot `s` and remainder `d - 2^s`; reconstruct
`d = 2^s + remainder`. Distances 1, 2, and 3 therefore use slots 0, 1, and 1,
with remainders 0, 0, and 1. Twenty slots, numbered 0–19, suffice because a match
within an input of at most `2^20` bytes cannot start a full `2^20` bytes back.

The encoder counts token, literal, and distance-slot frequencies after parsing.
It then builds and transmits the required models before writing the token bits.
This is a **static, two-pass model for each input**, not a pretrained model and
not an adaptive model shared between files. The decoder needs code lengths,
not the original frequencies or the original input.

## 4. Canonical Huffman coding

Repeatedly merge the two least frequent active symbols to construct a binary
prefix tree. Its leaf depths become code lengths. Deterministic tie-breaking
makes repeated encodings reproducible. An unused symbol has length zero; a table
containing one used symbol gives that symbol a one-bit code.

Canonical codes are reconstructed by ordering symbols first by code length and
then by symbol value, assigning increasing binary codes at each length. Thus
the transmitted code lengths define the complete codebook; pointer-shaped trees
do not need to be serialized.

For example, lengths `A:1, B:2, C:2` give codes `A=0, B=10, C=11`. The string
`ABACA` becomes `0 10 0 11 0`, or seven bits. Our writer pads the final byte with
zero bits. The stored original length tells the decoder when the actual data
ends, so padding is not mistaken for another symbol.

Shorter codes go to common symbols, but the cost of transmitting the model must
also be paid. A Huffman file can be larger than its input, especially for short
or nearly uniform data. The raw fallback compares complete file sizes.

## 5. Optional literal context: word boundary versus other position

The context is determined entirely by already reconstructed bytes:

```text
context = 1 if this is the first output byte
          or the previous output byte is tab, newline, carriage return, or space
context = 0 otherwise
```

The byte values defining whitespace are exactly `{9, 10, 13, 32}`. This is not a
Unicode tokenizer or a word parser. It partitions literal frequencies into two
small byte models. The hypothesis is that a literal immediately after whitespace
has a different distribution from other literals.

With context disabled, all literals share one 256-symbol table. With it enabled,
each context has a separate table. Matches do not emit literal symbols, but they
still update the context: after copying a match, the next literal uses the last
byte of the reconstructed match. Encoder and decoder therefore select the same
model without sending a context identifier for each literal.

Two models can reduce literal-body bits while increasing header bytes. Measure
both quantities; body-bit savings alone do not establish a useful feature.

## 6. Transmit code lengths densely or with zero runs

The dense representation stores one byte per code length. The compact
representation stores each nonzero length directly, while a zero byte introduces
an unsigned-varint count of consecutive zero lengths. The decoder knows the
alphabet size, so it stops after reconstructing exactly that many entries.

For example, code lengths `[3, 0, 0, 0, 2]` become the bytes `[3, 0, 3, 2]`
when the zero-run count 3 fits in one varint byte. This mechanism compresses
**the model description**, not the input data and not the token body.

Dense versus compact headers must use identical tokens and code lengths. Their
body bits should be identical, so the measured size difference is attributable
to model serialization. An isolated zero can cost more in the compact form;
do not assume zero-run packing always saves bytes.

## Complete stream layout

Raw storage is one zero byte followed by the original bytes. Compressed streams
begin with a flags byte, then the original length as an unsigned varint, then
the enabled model tables and the bit payload. An unsigned varint writes seven
value bits per byte, low group first, with the high bit indicating continuation.

| Flag value | Meaning |
| ---: | --- |
| 1 | Compressed-stream marker; present for every compressed mode. |
| 2 | LZ token parsing is present. |
| 4 | Huffman coding is present. |
| 8 | Two literal contexts; meaningful only with Huffman coding. |
| 16 | Compact code-length tables; meaningful only with Huffman coding. |

When LZ and Huffman are enabled, table order is token lengths (257 entries),
distance-slot lengths (20 entries), then literal lengths (256 entries per
context, context 0 before context 1). Literal-only Huffman modes omit the token
and distance tables. No per-file search depth, window size, or lazy flag is
needed: those encoder choices have already been expressed in the tokens.

With Huffman disabled, LZ literals use flag bit 0 followed by eight literal bits.
Matches use flag bit 1, eight bits for `length - 3`, five bits for the distance
slot, and the slot's low bits. This is a deliberate fixed-code baseline. The
Huffman comparison changes coding, not the chosen match sequence.

All payload fields are written most-significant-bit first. Decoding stops only
after reconstructing the stored original byte count. Invalid flags, impossible
code tables, truncated fields, backward distances exceeding produced output,
and matches exceeding the declared output length must be rejected.

## What raw fallback guarantees

Let `C(X)` be a complete candidate stream, including every header and padding
byte, and `R(X) = 0x00 || X`. With fallback enabled:

```text
Enc(X) = the shorter of C(X) and R(X)
len(Enc(X)) <= len(X) + 1
```

The decoder dispatches using the first byte. It does not run the encoder,
consult a filename, open the corpus, or reproduce the candidate competition.
Reported diagnostics should retain the pre-fallback candidate size as well as
the returned size, since choosing raw storage can hide a poor model's expansion.

## What each ablation can establish

Compare LZ off/on while retaining the same literal model to test substring reuse.
Compare fixed/Huffman coding for the same parser to test entropy coding. Compare
one/two literal tables to test the boundary model. Compare greedy/lazy parsing,
search depth, minimum length, and history window while holding the coder fixed.
Compare dense/compact model headers without changing the token body.

Some switches have dependencies. Removing Huffman also removes its literal
contexts and table packing. Removing LZ makes lazy parsing and history settings
irrelevant. Label these as nested-package removals instead of claiming an
isolated one-feature effect. Any retained feature needs a measured net byte
benefit, acceptable runtime, and a decoder explanation the team can give.
