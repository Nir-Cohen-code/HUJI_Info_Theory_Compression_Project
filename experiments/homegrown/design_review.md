# Design review and interpretation rules

This note records design reasoning before the hour-long run. Actual results and
the exact executed matrix belong in the run's protocol, configuration, and result
files. It makes no claim that an unmeasured homegrown feature works.

## What the preliminary results support

The prior held-out text cohort contained 996,615 input bytes. Its complete
encodings totaled 307,744 bytes with DEFLATE 6, 284,166 with raw LZMA2, and
262,175 with Brotli 11. The prior study also found:

- Adding byte delta increased text output by 23.05% at distance 1 and 83.57% at
  distance 4. Omit it from the new text design.
- An 8 MiB LZMA2 dictionary saved no bytes over 1 MiB for the bounded inputs.
  Never search beyond the project's 1 MiB input limit.
- XZ framing added bytes with the same underlying LZMA2 filters. Keep the new
  stream description small and count every model/header byte.
- Adding LZMA2 to the Brotli text path saved no held-out text bytes. Begin with
  one explainable homegrown codec family, not a portfolio of opaque backends.

These comparisons motivate LZ matching plus entropy coding. They do not isolate
the reasons Brotli beats another codec. The new two-context model, lazy parsing,
and search settings are hypotheses requiring paired experiments.

## Planned sixteen-profile core

The core has a raw control, two literal-only Huffman models, two fixed-code LZ
parsers, the four lazy/context combinations for Huffman-coded LZ, and seven
controlled variants of the main LZ/Huffman reference:

| Contrast | Held fixed | Question |
| --- | --- | --- |
| Raw versus literal-only Huffman | Input bytes | Is unequal byte frequency enough to compress this input? |
| Literal-only global versus boundary context | No LZ parsing | Does this small local model help before substring matching? |
| Fixed-code greedy versus lazy LZ | Coding and search limits | Does one-byte lookahead improve parsing? |
| Fixed versus Huffman LZ | Exact parser settings | Do token/literal/distance distributions repay model overhead? |
| Greedy/lazy × global/context Huffman LZ | Search/window/header settings | Does a feature help alone, and does it interact with the other? |
| Dense versus zero-run code-length tables | Tokens, code lengths, body bits | Is model serialization overhead material? |
| Search chain 8/32/128 | Parser policy, window, coding | Is more matching effort worth its time? |
| History 8/32/128/1024 KiB | Search depth, parser, coding | Does extra available history earn its cost? |
| Minimum match 3 versus 4 | All remaining settings | Are very short matches paying for their references? |

The common reference is a 32 KiB window, chain limit 32, minimum match 3, greedy
parsing, one literal model, and compact headers. Exact profile identifiers must
be taken from the executable configuration rather than inferred from this table.

## Selection must favor an explainable text path

Use development **text** bytes as the primary objective. Report general controls,
edge cases, 1 MiB stress inputs, and course targets separately. An improvement on
images or numeric controls does not justify an added textual-path feature.

Use a declared 1% relative size policy to distinguish material changes from tiny
gains; this is an engineering complexity policy, not statistical significance.
Choose a simpler passing configuration within 1% of the best development-text
score, with the simplicity order recorded explicitly before selection.

Then test direct feature removals at that configuration's actual settings. Remove
one dispensable feature at a time and recompute the remaining removal effects.
Several individually small effects can add up, and one removal can change the
benefit of another. A simultaneous deletion of all apparently small features is
not justified by independent single-removal results.

Keep the original-length field and raw fallback because they define a valid,
bounded format. Header packing and other optional mechanisms still require net
byte savings after counting metadata. Record both candidate and returned sizes
when the raw fallback is enabled.

Freeze the selected configuration before any homegrown validation/course runs.
Do not retune it after seeing validation or extension results. A failed round trip
or sample-sized time gate is a failed candidate, not an inconvenient row to omit.

## Use the hour for measurements, not waiting

Start the 3,600-second wall-clock budget after implementation correctness checks
and a small cost pilot. Record both UTC timestamps and monotonic elapsed time.
There should be no idle padding or sleep used to manufacture an hour of testing.

Give mandatory comparisons priority:

1. Measure the sixteen core profiles on the fixed development matrix.
2. Measure direct feature removals, prune, and freeze the selected configuration.
3. Measure the same core profiles and selected removals on validation/course data.
4. Give the selected configuration and its direct removals three trials before
   spending remaining time repeating the entire broad matrix.
5. Use remaining time for balanced repeated core passes and stratified additional
   source slices/chunks, always pairing the selected codec with its ablations.

The pilot should establish whether this minimum work fits the hour. Reserve time
for validation and maximum-size stress cases before beginning optional extension
work. Run only one benchmark worker at a time. Input I/O and fresh-process startup
must be reported separately from encode/decode time, while their actual elapsed
cost still belongs to the hour's wall-clock accounting.

Stop starting work when the deadline is reached. Bound each job with a timeout,
record whether the last job was completed or terminated, and report the actual
elapsed run length. Never present a partially filled matrix as complete. For a
paired comparison, use only the explicitly reported common input/trial set and
report missing/time-out rows separately.

## Dataset and measurement limits

The existing development/validation source groups can be reused for comparability,
but the validation corpus has already been examined in the preliminary library
study. Call it reused validation, not a pristine unseen test of the overall idea.
The homegrown configuration must nevertheless be chosen without consulting its
validation compression measurements.

Additional beginning/middle/end slices and 1 MiB chunks from an existing source
are more observations from that same source. They are not independent new
documents. Preserve source groups and original offsets, avoid duplicate hashes,
and keep the expanded results separate from the fixed-core score.

Exact compressed sizes are deterministic outcomes. Three timing repetitions on
one non-isolated laptop are useful engineering evidence, not a universal runtime
guarantee. The five-second constraint concerns approximately 66 KiB inputs; still
report 1 MiB stress timings because the format must support that input size.

## Integration hazards worth checking

- The first literal uses the boundary context. The context after a match is
  derived from the final copied byte, not the most recent literal.
- Dense and compact table profiles must have identical token-body bits.
- Fixed and Huffman profiles must use identical tokenization for a clean coding
  ablation; Huffman models are built from that particular token stream.
- Lazy parsing must not insert a position into its hash chain twice.
- Backward copies may overlap their destination and must still reproduce bytes.
- Twenty distance slots suffice because valid distances are strictly below the
  1 MiB input bound; a literal at the final byte cannot introduce a later match.
- Canonical lengths must identify valid prefix codes; a missing/unused model
  must never be read when decoding a symbol that actually occurs.
- A decoder process receives encoded bytes only. Code lengths, context flags,
  and original length cannot be supplied through filenames or retained state.
- No Huffman, LZ, or framing code may secretly call an external compressor.
