# Separate-stream layouts: isolate representation from entropy coding

The parser is fixed to the previous selected implementation: 32 KiB history,
32 chain probes, lazy lookahead, and match lengths 3–258. Every layout receives
the **same token sequence**. A literal is an integer in 0–255; a match is a
`(length, backward_distance)` tuple. Changing layout or entropy coder must not
change these tokens. This file proposes comparisons; it does not claim new
compression results before those comparisons run.

## What the existing measurements establish

The previous selected codec used three separate Huffman **models** for combined
token/length symbols, literal bytes, and distance slots. Their encoded symbols
and raw distance-remainder bits were interleaved in one bit payload. Therefore,
physically separating these same modeled streams is not automatically a new
compression model. First measure its framing/padding cost in a control.

Recorded native costs from
[the previous cohorts](../homegrown/results/hour_run/cohorts.csv) are:

| Non-stress cohort | Complete selected bytes | Native header bytes | Native body bytes |
| --- | ---: | ---: | ---: |
| Development text | 176,563 | 2,295 | 174,268 |
| Validation text | 315,040 | 3,702 | 311,338 |
| Development general | 225,004 | 2,185 | 222,819 |
| Validation general | 209,341 | 2,672 | 206,669 |

The old header is 1.18% of selected validation-text output. Additional stream
models must repay their own metadata. The old logs contain native totals and
token counts, **not separate token/literal/distance payload-bit totals**. The
new harness must measure those costs explicitly; they cannot be recovered from
the existing aggregate counts alone.

For example, Samp1's fixed parse contains 5,419 literals and 7,318 matches,
covering 60,309 matched bytes. Its previous complete output was 21,730 bytes:
371 header bytes and 21,359 body bytes. A sequence layout replaces 12,737
token-kind/combined-token events with 7,319 literal-run events plus 7,318
match lengths. Fewer events in one stream do not alone establish a smaller
complete encoding.

## Three reversible layouts

Let `L` be the number of literal tokens and `M` the number of matches.
Stream names, alphabets, and ordering are fixed by the layout.

| Layout | Streams in descriptor order | Information represented |
| --- | --- | --- |
| `combined` | `token:257`, `literal:256`, `dist_slot:20`, `dist_low:2` | Original combined literal marker / match-length alphabet, with distance low bits separated physically. |
| `split` | `kind:2`, `length:256`, `literal:256`, `dist_slot:20`, `dist_low:2` | Explicit literal/match type plus a separate match-length distribution. |
| `sequence` | `run_slot:21`, `run_low:2`, `literal:256`, `length:256`, `dist_slot:20`, `dist_low:2` | A literal run before each match, plus the final literal run; no per-token kind stream. |

`token=0` means a literal; symbols 1–256 mean match length `symbol+2`.
In layouts with a separate `length` stream, its symbol is `length−3`.
Literal and match fields preserve their original order within each category.

Splitting type from match length does not itself reduce ideal empirical
zero-order entropy. If `p=M/(L+M)` and `q` is the length distribution among
matches, the combined token entropy is `H(kind) + p*H(q)`. Thus
`(L+M)*H(combined) = (L+M)*H(kind) + M*H(length)`.
Practical differences can still come from integer Huffman code lengths,
frequency quantization, model headers, and stream finalization. The sequence
layout changes the modeled events to runs, so it can additionally describe
clustering of literal/match kinds. These are distinct hypotheses.

For each distance `d`, transmit slot `s = floor(log2(d))`, then the `s` low
bits of `d−2^s`. The value is reconstructed as `2^s + remainder`.
Distance one has slot zero and contributes **no remainder bits**.

For each literal-run length `r`, apply the same representation to `r+1`:
`s = floor(log2(r+1))`, followed by `s` low bits. Reconstruct
`r = 2^s + remainder − 1`. This represents a zero run without a separate flag
and avoids a million-symbol literal-run alphabet. The run-slot alphabet is
0–20 because a whole 1 MiB input can be one literal run.

The sequence layout always has **M+1 runs**, including the trailing run when
its length is zero. Empty input therefore has `run_slot=[0]` and all other
streams empty. Combined/split layouts have all streams empty for empty input.
Adjacent matches produce zero intervening runs. Overlapping matches retain
their normal LZ interpretation and require no special layout rule.

## Low bits: raw, one modeled stream, or significance planes

The flat `dist_low` and `run_low` streams are lists of binary symbols. Each
value contributes its remainder bits **most significant first**; values retain
match/run order. The corresponding slot stream determines each value's width.
Raw packing is an explicit coding choice: one bit per symbol, plus counted
end padding. The same symbols can instead be supplied to an arithmetic or ANS
coder to test whether their distribution repays model and finalization costs.

An optional position partition creates:

- `dist_low_b00` through `dist_low_b18`;
- `run_low_b00` through `run_low_b19`, when the layout has literal runs.

Position `j` means weight `2^j`, with **b00 the least significant bit**. A
slot `s` contributes one bit to every plane `j < s`; those planes retain
match/run order. Consequently, plane `j` contains exactly
`count(slot > j)` symbols. Empty planes remain explicit in the Python API.
No new per-value widths are needed: reconstruction walks the slots, reading
planes in descending position `s−1 ... 0` for each value.

For example, distances 3 and 6 have slots `[1, 2]`, remainders `[1, 2]`, and
flat bits `[1, 1, 0]`. Their plane b00 is `[1, 0]`, and plane b01 is `[1]`.
Merging those planes by the known slots recovers the flat sequence exactly.

Position partitioning changes the available distributions; it can also add
models and padding. Compare flat versus position coding with the same entropy
coder. Keep the distance and run partitions independently switchable so a
benefit in one does not conceal a loss in the other. The provided helper applies
the partition to both low-bit families present in a layout; the enclosing codec
may select individual families for an ablation, using these same width rules.

## API and validation

```python
from layouts import split_tokens, join_tokens, stream_specs

records = split_tokens(tokens, layout="sequence", low_bits="flat")
streams = {record["name"]: record["symbols"] for record in records}
assert join_tokens(streams, layout="sequence") == tokens

planes = split_tokens(tokens, layout="sequence", low_bits="position")
plane_streams = {record["name"]: record["symbols"] for record in planes}
assert join_tokens(plane_streams, "sequence", low_bits="position") == tokens
```

Each descriptor contains `name`, `alphabet`, `kind`, `max_symbols`,
`description`, and `count_rule`. Low-bit descriptors also identify their
`widths_from` stream; position descriptors identify their `position` and
`flat_stream`. `split_tokens` adds the integer `symbols` list. Descriptors are
explanatory API metadata: they are not silently serialized or omitted from
experimental byte accounting.

`stream_specs(layout, low_bits="flat"|"position")` returns fresh descriptors
in deterministic order. `partition_low_bits(mapping, layout, mode="position")`
and `merge_low_bits(...)` provide the reversible flat/plane transformation
without retokenizing. Those helpers validate symbol ranges and exact bit
consumption; `join_tokens` additionally validates token structure.

| Field | Exact symbol count | Conservative bound at the 1 MiB input cap |
| --- | --- | ---: |
| `token` / `kind` | `L+M` | 1,048,576 |
| `literal` | `L` | 1,048,576 |
| `length` / `dist_slot` | `M` | `floor(1,048,576/3)` |
| `dist_low` | `sum(dist_slot)` | `19 × floor(1,048,576/3)` |
| `run_slot` | `M+1` | `floor(1,048,576/3)+1` |
| `run_low` | `sum(run_slot)` | 1,048,576 |
| Low-bit plane `j` | `count(corresponding_slot > j)` | At most the corresponding value count |

The run-low bound follows from `floor(log2(r+1)) <= r`: the number of run
remainder bits cannot exceed the total number of literals. These are bounds,
not transmitted counts. A frame must delimit all independently coded payloads
and supply or derive their exact symbol counts. ANS/arithmetic termination
state is not a substitute for explicit stream-length rules.

`join_tokens` rejects missing/extra streams, out-of-alphabet values, booleans
used as integers, truncated or unused symbols/bits, incorrect run counts,
references beyond the already reconstructed prefix, and output beyond 1 MiB.
The enclosing decoder must still compare the reconstructed byte count with
the transmitted original size, decode actual LZ copies, and reject unused
frame bytes/padding. Reconstructing legal tokens alone does not validate an
arbitrary encoded frame.

Synthetic checks during implementation covered **278 layout round trips** and
**44 malformed-input rejections**, including empty input, final zero runs,
adjacent/overlapping matches, a full-1-MiB literal run, distance slot 19, and
flat/plane inversion. These checks invoked no compressor and report no
compression ratio or speed result.

## Focused experimental matrix

Begin with the same core inputs and their existing source groups. Preserve the
reused-validation caveat. Choose settings on development text, freeze before
new validation/course tests, and keep stress/general/extension results separate.
Record exact parser/token agreement across all new variants.

| Controlled comparison | Fixed factors | Question answered |
| --- | --- | --- |
| Old selected interleaved Huffman versus new `combined` separate Huffman, raw low bits | Exact tokens, symbol histograms, Huffman rules/model representation | What do independent stream framing and padding cost by themselves? |
| `combined` versus `split` versus `sequence`, all using Huffman for symbol fields and raw low bits | Parser, coder family, framing policy | Does separating type/length or representing literal runs improve complete size? |
| Three layouts × Huffman / arithmetic / ANS on non-bit symbol fields, low bits raw | Parser, layout within each paired comparison, declared static-model policy | Does fractional-bit entropy coding improve each representation enough to pay for its model/finalization? |
| Raw distance low bits versus arithmetic-flat / ANS-flat | All other streams and layout | Are distance remainders compressible after overhead? |
| Flat versus significance-plane distance low bits with the same coder | Same distance values, all other streams | Does conditioning by bit position repay extra models? |
| For sequence layout, repeat the previous two comparisons on run low bits alone | All distance coding and remaining streams | Does run-remainder coding help independently? |
| Enable the best justified distance/run remainder choices together, then remove each individually | Frozen remaining configuration | Are both still useful together? |
| Compact versus dense headers for identical transmitted models and identical payloads | Layout, counts, model values, coder states/body | Is header packing itself material? |

The nine layout/coder combinations are a small factorial comparison; remainder
experiments can be focused on development-selected finalists rather than
crossing every possible component option. Label any such narrowing explicitly:
it does not rule out interactions in untested combinations.

For the final candidate, directly turn entropy coding **off**, without dropping
information, one family at a time: token or kind, length, literal, distance slot,
distance low bits, run slot, and run low bits where present. Replace each with
its fixed-width/raw representation while preserving the layout and all other
coders. This shows the value of each coded component at the actual selected
settings. Unused families do not receive fictitious ablations.

A static binary Huffman control with both symbols present needs one bit per
symbol, so it cannot improve a raw binary payload before adding metadata. There
is no need to add it as another speculative feature. Arithmetic/ANS are the
relevant low-bit tests. If a coder has a special zero-payload constant-symbol
case, disclose and count its model/header; that is a separate representational
rule, not evidence that ordinary binary Huffman beats one raw bit per symbol.

## Required accounting for every component

For each stream and each successful trial, record its name/alphabet, symbol
count, coder, transmitted model bytes, payload bits or payload bytes, coder
finalization/state bytes, byte padding, and stream-boundary/count bytes.
Distinguish global frame bytes from per-stream costs, then assert that their
sum equals the complete native candidate size. Where a coder's payload already
includes termination or padding, label it as included rather than counting it
twice or inventing a separate exact bit length.

Report both complete native and returned sizes after raw fallback. Even an
input returned raw must decode its attempted native candidate during checking.
Runtime includes the fixed parser, stream extraction, model construction,
every attempted coder, header construction, and fallback selection. Frozen
per-stream coder choices must not silently turn into a per-file portfolio;
if multiple attempts are made, count all of them and their signaling.

Retain the declared whole-output materiality policy and measured sample-time
gate. An estimated entropy reduction, a lower payload-only total, or a win on
one course file is not sufficient to keep a feature. The objective is a smaller
explainable complete encoding, with exact with/without evidence for every
retained component.
