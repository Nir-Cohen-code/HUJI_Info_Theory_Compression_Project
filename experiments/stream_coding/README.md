# Separate-stream compression: test each component's contribution

**Completed: 2,178 successful trials, zero committed codec failures, and 1,914
fresh-decoder checks.** This experiment keeps the previous selected LZ77
parser fixed and tests what happens after parsing: separate streams, alternative
token layouts, Huffman/arithmetic/rANS coding, low-bit coding, and model/header
representations. Every stored byte and every attempted encoding counts.

The parser remains 32 KiB history, 32 chain probes, lazy lookahead, and matches
of 3–258 bytes. A codec change therefore receives the same literal/match parse.
The unchanged previous complete codec is measured again as `legacy_selected`.
This separates improvements in representation/coding from changes in matching.
Huffman builds its lengths from observed counts; static arithmetic and rANS
share a normalized 4096-count model. Their comparison with Huffman therefore
includes quantization and model serialization as well as the coding mechanism.

## Complete matrix results

For the declared **text objective**, retain the previous codec, available through
[homegrown/candidate.py](../homegrown/candidate.py). The best new text result
saves less than the predeclared 1% complexity allowance. General data shows a
different tradeoff: coding distance-remainder bit planes improves its complete
output by 4.75%, while making text output larger. That is a useful secondary
finding, not a configuration selected using the text development objective.

All sizes below count each input once and include every transmitted byte.

| Configuration | DEV text, 12 inputs | VAL text, 16 inputs | VAL general, 8 inputs |
| --- | ---: | ---: | ---: |
| Input bytes | 569,525 | 996,615 | 481,600 |
| **Previous selected codec** | **176,563** | **315,040** | **209,341** |
| Separate combined Huffman streams | 176,911 | 315,509 | 209,590 |
| Combined static arithmetic | 176,515 | 314,585 | 207,387 |
| Combined rANS | 176,484 | 314,544 | 207,366 |
| Sequence layout, all fields rANS | 176,253 | 314,227 | 202,758 |
| rANS + 16-context adaptive literals | **175,733** | **313,602** | 205,612 |
| Combined rANS + gamma model headers | 176,249 | 314,040 | 207,139 |
| Combined rANS + arithmetic-coded distance bit planes | 178,484 | 317,749 | **199,399** |
| Combined rANS + rANS-coded distance bit planes | 178,627 | 317,887 | 199,470 |
| Per-stream four-coder menu | 176,313 | 314,499 | 205,770 |

The smallest validation text output saves **1,438 bytes / 0.456%** versus the
legacy codec. The smallest general output saves **9,942 bytes / 4.749%**, but
costs **2,709 extra text bytes / 0.860%**. These are different variants. All 29
profiles, including single-component substitutions and rejected alternatives,
appear in [matrix_bytes.csv](results/main/matrix_bytes.csv) and the workbook.
Validation inputs were already used in the earlier studies; these figures are
measured comparisons on reused data, not a new external holdout estimate.

The bit-position result has a direct with/without check: holding the main rANS
streams and arithmetic low-bit coder fixed, changing flat low bits to position
planes reduces general output **205,802 → 199,399 bytes**, but increases text
output **314,571 → 317,749 bytes**. Splitting into planes without coding them
produces **208,160 general / 316,173 text bytes**, so the benefit comes from
coding their conditional distributions on these general inputs, not from
splitting alone. Every extra stream descriptor and model is included.

Coverage is **29 × 66 = 1,914** successful input/configuration pairs. The frozen
legacy codec and its separate-Huffman framing control each received three total
repetitions, adding **264** trials. Every first pair used a fresh decoder with
encoded bytes only; native candidates were also checked when raw fallback won.
All 66 legacy outputs exactly match the original homegrown study. Source hashes,
fixed parse statistics, model/payload accounting, frozen selection, complete
coverage, and the preserved interrupted journal prefix passed the
[final audit](results/main/audit_results.json).

The selected codec's worst observed encode-plus-decode time across all 43
65,728-byte cases and three repeats was **570.50 ms**; across all 29 profiles,
the worst observed sample time was **1,395.44 ms**. Both are below the sample
five-second gate. The selected codec's largest observed 1 MiB stress time was
**5,020.41 ms**; stress cases are reported separately from that sample-size gate.
Other profiles have one main-matrix timing repetition, so their timings have
less replication than the selected family.

Recorded active duration was **2,248.977 seconds (37.48 minutes)** across five
execution segments. One session exited with code 143 without a graceful end
record; all 1,391 records committed before it were preserved and verified.
The resumed run completed every planned cell. Active duration excludes gaps
and unknown uncommitted work after that session's last checkpoint. The
[recovery evidence](results/main/interruptions/session02_exit143.json) records
this separately from codec failures.

## Frozen development decision

For the text objective, keep `legacy_selected`, the previous handwritten LZ77 + canonical-Huffman
codec. The smallest measured development output is the rANS variant with
16-context adaptive arithmetic literals: **175,733 bytes versus 176,563 bytes**
for the legacy codec, a saving of **830 bytes / 0.470%**. The declared 1%
complexity allowance selects the simpler legacy codec. This is a preference
under that recorded policy, not a claim that legacy has the smallest output.
The objective covers 12 development text inputs totaling 569,525 bytes.

The following comparisons hold the LZ parse fixed. Positive changes mean more
complete output bytes; headers, models, termination, and fallback all count.

| Change | Matched parent | Parent bytes → changed bytes | Change |
| --- | --- | ---: | ---: |
| Separate the existing Huffman fields into streams | Legacy complete format | 176,563 → 176,911 | +348 B |
| Static arithmetic on the main streams | Combined separate Huffman | 176,911 → 176,515 | −396 B |
| rANS on the main streams | Combined separate Huffman | 176,911 → 176,484 | −427 B |
| Split token into kind and length | Combined rANS | 176,484 → 176,637 | +153 B |
| Use literal-run sequences | Combined rANS | 176,484 → 176,839 | +355 B |
| Code sequence remainder bits with rANS | Sequence rANS, raw remainder bits | 176,839 → 176,253 | −586 B |
| Code combined distance remainder bits with rANS | Combined rANS, raw remainder bits | 176,484 → 176,425 | −59 B |
| Partition remainder bits by position, then rANS | Combined rANS, raw flat remainder bits | 176,484 → 178,627 | +2,143 B |
| Gamma instead of varint model headers | Combined rANS | 176,484 → 176,249 | −235 B |
| Huffman-code the complete internal header | Combined rANS | 176,484 → 177,704 | +1,220 B |
| Try a per-stream menu of four coders | Combined rANS | 176,484 → 176,313 | −171 B |
| Adaptive zero-order literals | Combined rANS | 176,484 → 176,605 | +121 B |
| Add 16 literal contexts | Adaptive zero-order literals | 176,605 → 175,733 | −872 B |

Splitting into position planes and coding them changes two settings in that
row; separate raw-plane and flat-coded controls are present in the full matrix.
The final direct control reuses `combined_huffman`. Conditional removals for
new retained stream features were not triggered because no such feature was
selected. The previous study already measured the retained legacy features'
six direct removals. [selection.json](results/main/selection.json) records the
complete development scores and frozen decision before validation.

## What the payload and metadata measurements explain

These are actual native wire costs over the 16 validation text inputs, counted
once each. All of these cases returned their native compressed candidate, so
native size equals returned size here. The wire-header column includes all
framing, transmitted models, and any header-compression wrapper.

| Configuration | Wire header bytes | Payload bytes | Complete bytes |
| --- | ---: | ---: | ---: |
| Previous selected codec | 3,702 | 311,338 | 315,040 |
| Separate combined Huffman | 4,154 | 311,355 | 315,509 |
| Combined static arithmetic | 4,541 | 310,044 | 314,585 |
| Combined rANS | 4,541 | 310,003 | 314,544 |
| rANS + adaptive global literals | 2,779 | 312,094 | 314,873 |
| rANS + adaptive 16-context literals | 2,779 | 310,823 | 313,602 |
| rANS + gamma model headers | 4,037 | 310,003 | 314,040 |
| rANS + whole-header Huffman | 6,120 | 310,003 | 316,123 |
| Gamma models + whole-header Huffman | 7,225 | 310,003 | 317,228 |
| rANS + flat remainder-bit rANS | 4,605 | 309,953 | 314,558 |
| rANS + position-plane remainder rANS | 7,128 | 310,759 | 317,887 |
| Per-stream coder menu | 4,483 | 310,016 | 314,499 |

Replacing separate Huffman streams with rANS saves 1,352 payload bytes but
adds 387 header bytes: **965 bytes saved overall**. Arithmetic and rANS share
the same model headers here and differ by only 41 payload bytes. Gamma model
serialization saves 504 header bytes without changing the payload; compressing
the whole header with Huffman instead adds 1,579 bytes, including its wrapper.

Adaptive 16-context literals produce 820 more payload bytes than static rANS,
but their header is 1,762 bytes smaller, giving a 942-byte complete saving.
Compared with adaptive global literals, the 16-context version saves 1,271
payload bytes with the same header cost. These separate comparisons identify
the benefits of implicit models and of adding contexts. Similarly, coding flat
remainder bits with rANS saves 50 payload bytes but adds 64 header bytes,
making validation text 14 bytes larger overall.

The reproducible sources are [header_accounting.csv](results/main/header_accounting.csv),
[component_cohorts.csv](results/main/component_cohorts.csv), and
[cohorts.csv](results/main/cohorts.csv). Raw model sizes under a compressed header
are diagnostic values; they are not additional transmitted costs to add again.

## Why these particular experiments

The [previous measured codec](../homegrown/README.md) compressed validation text
to 315,040 bytes, including 3,702 header bytes and 311,338 body bytes. Its
literal, token/length, and distance-slot fields already had separate Huffman
models, although their bits shared one interleaved payload. Merely placing
those fields in separate buffers may add framing and padding; it needs a
control rather than an assumption of improvement.

The [new pilot](pilot.json) contains **two development samples only**, each
65,728 bytes: the pinned `alice29.txt` and `lcet10.txt` regions. These are
diagnostics, not the main comparison or independent validation.

| Complete output in the two-sample pilot | Alice bytes | lcet10 bytes |
| --- | ---: | ---: |
| Previous selected codec | 24,552 | 23,502 |
| Combined fields, separate Huffman streams | 24,582 | 23,531 |
| Combined fields, static arithmetic | 24,527 | 23,486 |
| Combined fields, static rANS | 24,524 | 23,484 |
| Sequence layout, all fields including low bits coded with rANS | 24,479 | 23,437 |
| Combined rANS, adaptive zero-order literals | 24,562 | 23,500 |
| Combined rANS, adaptive 16-context literals | 24,497 | 23,424 |

In the separate-Huffman control, the sum of actual field data bits exceeds
their empirical zero-order entropy by only **101.29 bytes for Alice** and
**97.58 bytes for lcet10**. This diagnostic gap excludes framing/model costs
and is not an achievable complete-file saving or a bound for richer models.
It explains why replacing a near-entropy prefix code with arithmetic/rANS may
save little once frequency tables and coder finalization are charged.

Raw distance remainders occupy **52.52% and 51.70% of those native payloads**.
Their large share does not establish that they are compressible: their marginal
binary entropies are only about 41 and 44 bits below raw storage in these
samples. The matrix therefore tests raw bits, coded bits, and significance
planes as distinct hypotheses rather than assuming “encode every part” means
every part must become smaller.

Limited zero-order coding slack also motivates the fixed adaptive-literal
pair: one global model versus 16 previous-literal-symbol buckets. They can
change prediction and avoid transmitted literal frequency tables. Their weight,
smoothing, context count, and rescale rule were fixed before the main matrix;
there is no parameter search hidden behind the two pilot examples. The modest
pilot gains do not establish that either feature earns a place on the full
development cohort.

## Controlled matrix and selection

The initial 20 profiles contain the legacy control; three layouts crossed with
three static coders; six one-component coder substitutions; two adaptive
literal controls; and two sequence profiles that also code remainder bits.

| Comparison | What stays fixed | What it tests |
| --- | --- | --- |
| Legacy versus separated combined-Huffman streams | Parse and Huffman model family | Complete stream-boundary/framing cost. |
| Combined token/length, split kind+length, literal-run sequence | Parse and coder family | Representation, including model overhead. |
| Huffman, arithmetic, rANS | Layout; shared normalized model for arithmetic/rANS | Coding mechanism and its complete overhead. |
| One component changed at a time | Every other field | Token, literal, and distance-slot contributions. |
| Raw/coded/position-plane low bits | Parse and remaining streams | Whether remainder distributions justify extra coding/models. |
| RLE-varint versus RLE-gamma model vectors; plain versus coded header | Integer models and payloads where applicable | Metadata costs. |
| Per-stream automatic coder menu and menu removals | Layout and parser | Whether an additional attempted coder earns its size and runtime cost. |

All 33 development inputs must pass exact reconstruction. The size objective
uses the 12 non-stress development text inputs; general, edge, stress, and
course results remain separate. The observed combined encode/decode time for
65,728-byte development cases must stay below five seconds. Within 1% of the
best eligible complete-size ratio, the recorded policy favors fewer coding
families/mechanisms, followed by encoder time. The threshold is an engineering
complexity policy, not statistical significance.

An exploration round follows the initial development anchor, then direct
removals are measured at the current selected settings. Settings freeze before
this experiment's validation/course measurements. All registered profiles
receive the 66-input matrix; the selected family receives three total timing
repetitions. This is a focused search, not every combination of predictors,
layouts, coders, and headers. The nine exploration profiles vary one initial
anchor (combined rANS if the legacy codec wins); they do not exhaust
interactions with adaptive literals or other layouts. Exact rules are in [protocol.json](protocol.json)
and [variants.py](variants.py).

The 66 pinned inputs and source groups are reused from the earlier studies.
Development and validation source groups remain separate here, but validation
has already been seen; it is **not an untouched external holdout**. This is a
finite follow-up matrix, not another fixed-duration hour. Sessions checkpoint
between workers; actual coverage and recorded active duration are given above.

## How to read component costs

The new frame transmits layout flags, a method ID/count/model/payload extent for
each stream, all needed static models, and all payloads. Wire method IDs are
0=raw, 1=Huffman, 2=static arithmetic, 3=rANS, 4=adaptive zero-order, and
5=adaptive 16-context. Raw and adaptive streams send no frequency vector.
Static arithmetic and rANS use the same normalized total of 4096; adaptive
probabilities evolve deterministically instead. [FORMAT.md](FORMAT.md) specifies
the complete format and reconstruction path.

Native header plus native payloads always equals native size. If the whole
internal header is Huffman-coded, **raw per-stream model/framing bytes are not
individual transmitted costs**; only the actual combined wire header is
additive. Returned raw storage has one tag byte, while native statistics still
describe the attempted compressed candidate.

The automatic menu tries raw/Huffman/arithmetic/rANS and records each attempted
local model+descriptor+payload cost. All attempts count in encode latency.
Local selection does not guarantee the best subsequently compressed global
header. Repetition counts affect timing summaries, never cohort byte totals.

## Evidence and code guide

Derived reports are generated from the completed journal. Missing diagnostic
values remain blank; they are never converted into measured zeros.

| Artifact | Purpose |
| --- | --- |
| [test_matrix.xlsx](results/main/test_matrix.xlsx) | Filterable sizes, selected-feature checks, component costs, coder attempts, timings, and coverage. |
| [comparison.png](results/main/comparison.png), [component_costs.png](results/main/component_costs.png) | Layout/coder comparison, final direct changes, and native component/header costs. |
| [matrix_bytes.csv](results/main/matrix_bytes.csv), [matrix_native_bytes.csv](results/main/matrix_native_bytes.csv) | Every measured complete returned/native size, including the legacy reference. |
| [cohorts.csv](results/main/cohorts.csv), [ablations.csv](results/main/ablations.csv), [selected_features.csv](results/main/selected_features.csv) | Separate cohort totals and matched with/without effects, with coverage. |
| [components_measured.csv](results/main/components_measured.csv), [coder_options.csv](results/main/coder_options.csv), [header_accounting.csv](results/main/header_accounting.csv) | What each component and model costs; what automatic selection actually tried. |
| [measured.csv](results/main/measured.csv), [failures.csv](results/main/failures.csv), [summary.json](results/main/summary.json) | Per-case repetitions, medians/maxima, errors, source hashes, and the observed timing gate. |
| [trial_records.jsonl](results/main/trial_records.jsonl) | Authoritative committed trial journal; CSV/component views can be rebuilt after interruptions. |
| [audit_results.json](results/main/audit_results.json), [workbook_checks.json](results/main/workbook_checks.json) | Independent final coverage/provenance/selection checks and verification of exported spreadsheet cells and units. |
| [selection.json](results/main/selection.json), [metadata.json](results/main/metadata.json), [configs.json](results/main/configs.json) | Frozen choice, actual configurations, environment, sessions, and runtime provenance. |
| [layouts.py](layouts.py), [LAYOUTS.md](LAYOUTS.md) | Exact token-field and remainder-plane transformations. |
| [stream_codec.py](stream_codec.py), [FORMAT.md](FORMAT.md), [model_headers.py](model_headers.py) | Framing, model serialization, complete-cost selection, and byte accounting. |
| [ARITHMETIC.md](ARITHMETIC.md), [RANS.md](RANS.md), [ADAPTIVE.md](ADAPTIVE.md) | Coding equations, probability models, termination, and correctness checks. |

Reporting performs no compression. After a completed run, regenerate the CSV,
PNG/SVG, and Excel artifacts from the repository root with:

```bash
MPLCONFIGDIR=/tmp/huji-stream-mpl python3 experiments/stream_coding/report.py --workbook
```
