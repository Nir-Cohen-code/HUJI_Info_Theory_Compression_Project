# Homegrown text/general compression: an hour of controlled experiments

**The frozen candidate is LZ77 + one-byte lazy parsing + canonical Huffman,
with compact code-length tables and raw fallback.** It uses a 32 KiB history
window, at most 32 hash-chain probes, and matches of 3–258 bytes. Everything in
the compression path is handwritten Python; no compression library or trained
model supplies the encoding.

**Completed: 3,600.007 seconds of active testing, 4,556 successful trials,
zero codec failures.** The core matrix contains **66 inputs × 19 configurations
× 3 successful repeats = 3,762 trials**. Another 794 successful trials cover
114 additional corpus regions. There were 2,048 fresh-process decoder checks.
The final deadline interrupted one additional trial; it is recorded separately
and excluded from measured results. Every reported native and returned stream
round-tripped exactly, and repeated stream sizes/hashes agreed.

Start with the filterable [Excel test matrix](results/hour_run/test_matrix.xlsx),
the direct-removal table below, and the [comparison figure](results/hour_run/comparison.png).

The original 3,600-second budget began on **14 December 2026 at 16:22:15
Asia/Jerusalem**, after correctness checks and the pilot. The execution session
later exited with code 143 (SIGTERM), leaving its metadata unfinalized. Its last
recorded progress was **1,478.574 seconds and 1,947 successful trials**, with no
recorded codec failures. The original uninterrupted deadline of 17:22:15 is
superseded. [resume_hour.py](resume_hour.py) preserved the recorded trials and
frozen selection, then continued the remaining phases in segments of up to
900 seconds, stopping between trials. A segment can exceed 900 seconds by the
duration of its last trial; its actual duration is counted. The cumulative
3,600-second limit stopped the final unfinished trial. The three resumed
segments contributed **900.603, 903.069, and 317.762 seconds**, respectively.

Uncredited time includes recovery/setup gaps and any unrecorded work in flight
when the first session was terminated. This is not one uninterrupted hour.
Recorded calendar timestamps span 16:22:15–19:43:29 Asia/Jerusalem; calendar and
monotonic durations also differ within segments. The logs do not establish the
cause of those differences. The claimed test budget uses recorded monotonic
active time, not the calendar span.
Pre-resume files, exact CSV prefixes, source hashes, and scheduling seeds are
preserved under [interruptions/](results/hour_run/interruptions/). Machine timestamps are recorded in UTC in
[metadata.json](results/hour_run/metadata.json).

## What the previous results justified

The [preliminary library-codec study](../text_general/README.md) supplies concrete
reasons to start with substring matching and entropy coding, and to leave out
unhelpful preprocessing. It does not establish that our new parsing or context
ideas work.

| Earlier observation | Consequence for this experiment |
| --- | --- |
| DEFLATE, LZMA2, and Brotli compressed the text cohort substantially. | Implement backward substring matches and entropy coding, then measure their separate contributions. |
| Delta distance 1 increased validation text output by 23.05%; distance 4 by 83.57%. | No delta transform in the new text path. |
| An 8 MiB LZMA2 dictionary saved no bytes over 1 MiB on bounded inputs. | Never search beyond the 1 MiB input limit; test smaller windows explicitly. |
| Extra XZ framing cost bytes with the same LZMA2 filters. | Count every framing/model byte; test compact model transmission. |
| Adding LZMA2 to the Brotli text path saved zero validation text bytes. | Use one homegrown codec family rather than another complete-compressor branch. |

Lazy parsing, two literal contexts, chain depth, and minimum match length were
new hypotheses. They receive controlled comparisons rather than inheriting
credit from a mature codec. The advance reasoning is in
[design_review.md](design_review.md); the executable plan is
[protocol.json](protocol.json) and [matrix_plan.csv](matrix_plan.csv).

## The whole algorithm

1. **Find repetitions.** Hash three-byte prefixes into chains of earlier
   positions. Check actual bytes, searching at most 32 candidates within 32 KiB.
   Emit a literal or a `(length, distance)` reference to earlier output.
2. **Choose the parse.** The selected lazy parser examines the next position.
   If its match is longer than the current match by more than one byte, emit
   the current literal first. Otherwise take the current match. This heuristic
   optimizes local match length, not the final Huffman bit cost.
3. **Code the tokens.** Count symbols and build canonical Huffman books for
   literal/match-length tokens, literal bytes, and logarithmic distance slots.
   Encode each distance's remaining low bits directly.
4. **Transmit the model.** Emit flags, original length, Huffman code lengths,
   then coded tokens. Zero runs in the code-length tables are packed compactly.
5. **Bound expansion.** Compare that complete native stream with
   `0x00 || original_bytes` and return the shorter one; ties use raw storage.
6. **Decode.** Read the supplied flags and tables, decode symbols, and append
   literals or copy earlier output. Overlapping matches copy byte by byte.
   Stop at the transmitted original length and validate the remaining padding.

The decoder needs only encoded bytes. Search settings, source filenames,
training data, and experiment result files are unnecessary. The custom format
is not DEFLATE-compatible. [ALGORITHM.md](ALGORITHM.md) specifies every alphabet,
flag, table, varint, bit order, and context rule; [CORRECTNESS.md](CORRECTNESS.md)
explains reconstruction, bounds, and termination. The generated
[worked example](WORKED_EXAMPLE.md) traces a short input through tokens,
canonical codes, header bytes, payload bits, and raw fallback;
[worked_example.py](worked_example.py) reproduces it.

Use [candidate.py](candidate.py) for the **frozen selected wrapper** with the
required `encode(data: bytes) -> bytes` and `decode(encoded: bytes) -> bytes`
interfaces. The more general [codec.py](codec.py) supports experiment switches;
its default configuration is the greedy reference, not this selected lazy
candidate. `candidate.py` fixes its configuration in source and does not load
`selection.json` at runtime. The wrapper reproduced the completed hour's exact
sizes and hashes on all 66 core inputs, passed 30 additional boundary/property
cases, and passed 97 fresh-process decoder checks, including the binary CLI.
These post-run checks are recorded in
[selected_checks.json](results/hour_run/selected_checks.json) and are outside
the timed hour.

## Complete-size results

These cohorts exclude 1 MiB stress files, edge cases, and course targets. The
validation text cohort contains 16 files / 16 source groups, totaling 996,615
input bytes; general controls contain 8 files / 8 groups, totaling 481,600 bytes.
Each input counts once, regardless of later timing repetitions. Lower is better.

| Configuration | Validation text bytes | Text size / original | Validation general bytes | General size / original |
| --- | ---: | ---: | ---: | ---: |
| Raw storage, including tag | 996,631 | 100.00% | 481,608 | 100.00% |
| Literal Huffman | 596,922 | 59.89% | 305,210 | 63.37% |
| Literal Huffman + boundary context | 576,304 | 57.83% | 303,806 | 63.08% |
| Greedy LZ + fixed codes | 436,379 | 43.79% | 277,596 | 57.64% |
| Lazy LZ + fixed codes | 418,441 | 41.99% | 269,923 | 56.05% |
| Greedy LZ + Huffman | 323,892 | 32.50% | 212,160 | 44.05% |
| Greedy LZ + Huffman + boundary context | 324,346 | 32.54% | 212,748 | 44.18% |
| **Selected: lazy LZ + Huffman** | **315,040** | **31.61%** | **209,341** | **43.47%** |
| Lazy LZ + Huffman + boundary context | 315,214 | 31.63% | 210,009 | 43.61% |

The selected codec saves **68.39% of validation text bytes**. The earlier
library study produced 307,744 bytes with DEFLATE 6 and 262,175 with Brotli 11
on the same text cohort. This handwritten candidate does not surpass those
mature codecs. Those earlier sizes are useful references; their C-backed
timings do not describe this Python implementation.

## Direct removals from the selected configuration

Each row changes the frozen selected configuration directly. Positive values
mean the removal makes the complete output larger:
`100 × (removed_size − selected_size) / selected_size`.
The development objective contains 12 text inputs / 11 source groups and
569,525 original bytes; the selected output is 176,563 bytes.

| Removed or reduced feature | Exact comparison variant | Development text change | Validation text change | Validation general change |
| --- | --- | ---: | ---: | ---: |
| Remove LZ and its dependent parser | `huff_only` | +143,308 B / +81.17% | +281,882 B / +89.47% | +95,869 B / +45.80% |
| Remove lazy lookahead | `lz_huff` | +5,358 B / +3.03% | +8,852 B / +2.81% | +2,819 B / +1.35% |
| Reduce chain probes 32 → 8 | `prune0_shallower_search` | +5,435 B / +3.08% | +10,156 B / +3.22% | +2,571 B / +1.23% |
| Reduce history 32 → 8 KiB | `prune0_smaller_window` | +11,699 B / +6.63% | +17,556 B / +5.57% | +4,170 B / +1.99% |
| Remove Huffman and its model tables; keep the lazy parse | `lz_fixed_lazy` | +59,365 B / +33.62% | +103,401 B / +32.82% | +60,582 B / +28.94% |
| Remove zero-run table packing; transmit dense tables | `prune0_without_compact_header` | +4,146 B / +2.35% | +4,890 B / +1.55% | +1,624 B / +0.78% |

Every direct removal exceeded the declared 1% **development-text** allowance,
so none was adopted. Smaller general-case effects do not override this textual
objective. These are aggregate comparisons: for example, a smaller window can
help individual inputs even when it harms the aggregate. Removing LZ also
removes its dependent lazy parser and token/distance books; removing Huffman
removes its dependent tables. These are explicitly defined package removals.

The rejected boundary model illustrates why body size alone is insufficient.
Adding it to the selected codec saved **1,250 payload bytes** on validation
text but added **1,424 header bytes**, making the full output **174 bytes
larger**. On development text it saved 585 payload bytes but added 925 header
bytes, a net loss of 340 bytes. Keep the single literal book. In contrast,
compact tables saved 4,890 validation text header bytes while leaving the
payload byte count unchanged.

The remaining search experiments were controlled changes around the **greedy**
LZ/Huffman reference, not around selected lazy parsing:

| Greedy-reference change | Development text size change | Validation text size change |
| --- | ---: | ---: |
| Chain probes 32 → 128 | −1.01% | −1.06% |
| History 32 → 128 KiB | −0.23% | −0.29% |
| History 32 KiB → 1 MiB | −0.23% | −0.29% |
| Minimum match 3 → 4 | −1.16% | −1.34% |

These results do not prove that the corresponding combinations with lazy
parsing are unhelpful. Minimum match length, deeper search, and larger windows
were not fully crossed with lazy parsing. The selected profile is the result
of the declared matrix and local-removal policy, not a global optimum or an
exhaustive interaction study. The six direct removals give stronger evidence
for the retained features at their actual selected settings.

## Raw fallback and header accounting

`native_bytes` is the complete attempted compressed stream, including flags,
original length, codebooks, body, and padding. `encoded_bytes` is the returned
stream after raw comparison. `native_header_bytes + native_body_bytes` always
equals `native_bytes`; these fields remain native statistics when raw wins.
Do not attribute the native header to the returned raw stream, whose overhead
is one byte.

The selected codec used raw fallback on 6 of the 66 first-pass core inputs,
saving 139,710 bytes against their native streams. It changed neither main
text nor main general cohort totals. Concrete examples:

| Input | Original bytes | Native bytes | Returned bytes |
| --- | ---: | ---: | ---: |
| Empty | 0 | 10 | 1 |
| One byte | 1 | 15 | 2 |
| All 256 byte values | 256 | 553 | 257 |
| Uniform-like 65,728-byte control | 65,728 | 74,087 | 65,729 |
| Uniform-like 1 MiB control | 1,048,576 | 1,177,428 | 1,048,577 |
| Course Samp3 | 65,728 | 67,912 | 65,729 |

This is an exact with/without-fallback **size** comparison from the same
attempted native stream, not a separately timed no-fallback implementation.
Measured encoding always includes producing the native candidate before the
raw decision. Fast decoding of a returned raw stream does not erase that cost.

## Course targets, excluded from selection

Every original course input is 65,728 bytes. All original bytes, including
the MAT-file prefix, are encoded; there is no type-specific preprocessing.

| Input | Selected returned bytes | Native header + body | Returned form |
| --- | ---: | ---: | --- |
| Samp1.bin | **21,730** | 371 + 21,359 | Compressed |
| Samp2.bin | 29,715 | 311 + 29,404 | Compressed |
| Samp3.bin | 65,729 | 375 + 67,537 | Raw |
| Samp4.bin | 44,374 | 211 + 44,163 | Compressed |

## Selection, data, and the hour budget

The fixed core has 66 inputs: 33 development, 29 validation, and 4 course
targets. It includes 43 inputs of 65,728 bytes, 12 smaller inputs, and 11
exact-1-MiB stress inputs. Prose, markup, code, structured text, general binary
controls, empty/tiny inputs, periodic data, and uniform-like data exercise
different reasons for compression success or failure.

Known source groups and identical hashes do not cross development/validation
splits. **The validation data were already used in the preliminary library
study.** This is a frozen homegrown comparison on reused validation data, not
an untouched external evaluation. The 631 available extension inputs are
additional byte regions of known sources; they are not 631 independent source
documents. Extension execution is time-limited and its actual coverage is
reported separately from the fixed core. Exact 1 MiB extension blocks belong
to the stress size group; partial source chunks use `partial_chunk`, separately
from sample-sized inputs. Their original `size_class` remains recorded.

The completed hour reached **114 of 631 available regions**: 70 sample-sized
regions, 29 exact 1 MiB blocks, and 15 partial chunks. All seven selected-family
variants completed on 113 regions. The final region had three successful
variants, one deadline-interrupted attempt, and three unattempted variants.
The selected codec itself completed on 113 regions; it was not reached on that
last input. This contributes 794 successful measurements; missing cells are
not estimated, and unmatched extension totals must not be compared.

Selection minimizes the development **non-stress text** aggregate ratio
`sum(encoded_bytes) / sum(input_bytes)`. All development inputs must pass
correctness, and the worst observed combined encode/decode time for a
65,728-byte development input must be below 5,000 ms. The simplest eligible
profile within 1% of the best ratio is preferred, followed by direct feature
removals. Simplicity counts enabled mechanisms, then favors shallower search
and smaller windows; exact tie rules are recorded in the protocol. This 1%
rule is an engineering complexity policy, not a significance test.

The selected profile was frozen at **16:30:50 Asia/Jerusalem**, before any
homegrown validation/course measurement. Its development ratio was 0.310018,
the best observed, and its development selection-time worst sample-sized
encode + decode was **342.965 ms**. This remained the worst observed time over
all three repeats of the 43 sample-sized core inputs; later timing checks did
not retune the choice. The full decision and six direct
comparisons are preserved in [selection.json](results/hour_run/selection.json).

| Priority within the actual hour | Work |
| --- | --- |
| 1 | One development pass for all 16 predefined profiles. |
| 2 | Direct removals at the selected settings, iterative pruning if justified, then freeze. |
| 3 | One validation/course pass for all 16 profiles and final direct removals. |
| 4 | Bring the selected profile and direct removals to three core trials each. |
| 5 | Bring the original 16 profiles to three core trials each. |
| 6 | Spend remaining time on deterministic source/split-stratified extension inputs. |

One sequential worker ran at a time. The cumulative monotonic 3,600-second
budget includes subprocess startup, integrity checks, and recording; it is not
a claim of 3,600 CPU seconds inside the encoder. There was no idle padding.
The original protocol described an uninterrupted run; recovery across the
original session and three resumed segments is a documented deviation.
Each worker has a 45-second ceiling, shortened to the remaining active budget.
An unfinished deadline trial is recorded as `budget_interrupted` and excluded
from size/time statistics; other timeouts or errors remain visible. Actual CSV
coverage and repeat counts determine what completed, rather than phase-complete
flags alone. Recovery preserved the selection and original CSV prefixes exactly.

## Correctness and measured time

Before the clock started, [correctness.json](correctness.json) recorded 144
native round trips, 144 returned-stream round trips, and 32 fresh decoders,
all passing. [pilot.json](pilot.json) records a separate development-only cost
pilot. Every successful hour trial checks the exact native and returned bytes;
the first successful trial of each input/configuration pair additionally runs
a fresh decoder with encoded stdin only and an empty working directory.
Repeated outputs must have identical encoded and native SHA-256 hashes.
These finite checks supplement the algorithm argument; they do not exhaust
all possible inputs up to 1 MiB.

The environment is **Intel Core Ultra 7 155H, WSL2 Linux, Python 3.12.3**.
Per-trial encode/decode measurements exclude input I/O. The extra native decode
when fallback wins and fresh-process startup/checks belong to the wall budget
and are outside returned-stream decode latency. Timing is sequential but not
CPU-isolated; report medians and maxima with actual repetition counts.

The run recorded **3,594.910 seconds in worker intervals**, including process
startup, input checks, native-stream verification, and fresh decoders. Timed
encoding accounted for 2,106.452 seconds and returned-stream decoding for
585.655 seconds across successful trials; these do not include the extra
verification work.

| Selected codec timing, three repeats per core input | Median encode | Median decode | Median combined | Maximum combined |
| --- | ---: | ---: | ---: | ---: |
| Samp1 | 146.274 ms | 31.835 ms | 178.406 ms | 189.595 ms |
| Samp2 | 226.829 ms | 38.675 ms | 265.504 ms | 287.334 ms |
| Samp3 (raw returned) | 186.650 ms | 0.013 ms | 186.659 ms | 204.012 ms |
| Samp4 | 201.238 ms | 64.053 ms | 265.291 ms | 286.905 ms |

Combined medians are computed from the actual encode-plus-decode trial times;
they need not equal the sum of the separately computed medians. Across the
43 sample-sized core inputs, the median of per-input combined medians was
200.768 ms and the maximum trial was **342.965 ms**, passing the observed
five-second gate. Across the 11 core 1 MiB stress inputs, the corresponding
values were 2,868.151 ms and 4,786.308 ms. These are observations on this machine,
not universal runtime guarantees. Final counts, exact prefix preservation,
and source hashes were independently checked in [audit.json](results/hour_run/audit.json).

After the timed experiment, [check_selected.py](check_selected.py) passed all
66 recorded core cases, 30 boundary/property cases, and 97 fresh-process checks.
The [worked example](WORKED_EXAMPLE.md) also verified all four illustrated
representations of its ten-byte input. These checks supplement the timed matrix
without being counted as hour-run trials.

## Reading the recorded matrix

The raw records and derived tables retain every measured status and actual
repeat count. The workbook is the easiest starting point; CSV/JSON files are
the authoritative records.

| Artifact | Question answered |
| --- | --- |
| [test_matrix.xlsx](results/hour_run/test_matrix.xlsx) | Filterable workbook: direct feature removals, per-input sizes, timings/repeats, cohorts, runtime sessions, and source hashes. Row colors compare methods on the same input only. |
| [core_datasets.csv](core_datasets.csv), [extension_datasets.csv](extension_datasets.csv) | Which exact bytes, source groups, sizes, and SHA-256 hashes were scheduled? |
| [configs.json](results/hour_run/configs.json), [matrix_plan.csv](matrix_plan.csv) | Which switches changed, and what question did each variant test? |
| [trials.csv](results/hour_run/trials.csv) | What happened in each actual timed attempt, including failure status? |
| [matrix_bytes.csv](results/hour_run/matrix_bytes.csv), [matrix_native_bytes.csv](results/hour_run/matrix_native_bytes.csv) | What are complete returned and native sizes for every core cell? |
| [measured.csv](results/hour_run/measured.csv) | Per-input sizes, hashes, native header/body, repetition counts, medians, and maxima. |
| [cohorts.csv](results/hour_run/cohorts.csv) | Separate core/extension, split, family, and size-group aggregates and coverage. |
| [ablations.csv](results/hour_run/ablations.csv) | Paired size changes, payload/header changes, file wins/losses, and common-case coverage. |
| [decision_matrix.csv](results/hour_run/decision_matrix.csv), [selection_pruning.csv](results/hour_run/selection_pruning.csv) | Observed 1% effects versus the actual frozen pruning decisions. |
| [failures.csv](results/hour_run/failures.csv), [summary_metadata.json](results/hour_run/summary_metadata.json) | Errors/interruptions, source hashes, and the repeated observed timing gate. |
| [comparison.png](results/hour_run/comparison.png), [comparison.svg](results/hour_run/comparison.svg) | Validation size ratios and direct selected-feature removals. |
| [metadata.json](results/hour_run/metadata.json), [events.jsonl](results/hour_run/events.jsonl), [code/](results/hour_run/code/) | Environment, timestamps, phase history, and the exact frozen runtime sources. |
| [audit.json](results/hour_run/audit.json), [workbook_checks.json](results/hour_run/workbook_checks.json) | Independent coverage/source/prefix checks and workbook values checked against the CSVs. |

Ratios are complete encoded/original bytes; zero-length input has no individual
ratio. Paired comparisons use common successful inputs and expose missing
coverage. Repetitions never multiply cohort byte totals. A median of per-file
median latencies is not throughput or the latency of an average-sized file.

## Reproduce or use the candidate

The codec needs only Python's standard library. Summary plots additionally use
Matplotlib, and the Excel export uses openpyxl. From the repository root, the
frozen candidate's binary CLI is:

```bash
python3 experiments/homegrown/candidate.py < input.bin > encoded.bin
python3 experiments/homegrown/candidate.py --decode < encoded.bin > restored.bin
cmp input.bin restored.bin
```

For a portable codec folder, keep `candidate.py`, `codec.py`, `configs.py`,
`entropy.py`, and `lz77.py` together. No dataset or result files are needed to
encode or decode. The accepted original input size is at most 1 MiB.

To regenerate summaries without recompressing anything:

```bash
python3 experiments/homegrown/summarize.py
```

After the completed run has been summarized, export the readable workbook
without recompressing inputs; `--include-raw` adds every original trial row:

```bash
python3 experiments/homegrown/workbook.py --include-raw
```

For another full hour, use a separate experiment copy so existing evidence
is preserved. The data and generated preliminary input fixtures are shared
read-only by convention; these scripts do not modify them. Run the following
setup from the original repository root:

```bash
experiment_copy=$(mktemp -d /tmp/huji-homegrown-XXXXXX)
mkdir -p "$experiment_copy/experiments/homegrown" "$experiment_copy/experiments/text_general"
cp experiments/homegrown/*.py experiments/homegrown/protocol.json \
  "$experiment_copy/experiments/homegrown/"
cp experiments/text_general/datasets.csv "$experiment_copy/experiments/text_general/"
ln -s "$(pwd)/data" "$experiment_copy/data"
ln -s "$(pwd)/experiments/text_general/inputs" "$experiment_copy/experiments/text_general/inputs"
cd "$experiment_copy"

python3 experiments/homegrown/datasets.py
python3 experiments/homegrown/check_codec.py
python3 experiments/homegrown/run_hour.py --seconds 3600 --run hour_run
python3 experiments/homegrown/summarize.py
python3 experiments/homegrown/check_selected.py
```

The hour starts after setup and the correctness/pilot work. Run directories
refuse replacement. A rerun can finish a different number of optional trials
because of machine speed. `check_selected.py` requires a completed core run,
checks that the fixed wrapper matches that run's selection, and verifies its
exact recorded streams; it deliberately fails if the rerun selected a different
configuration rather than silently changing the provided candidate.

If an execution session is interrupted after the complete first pass, the
separate `resume_hour.py` driver can restore recorded state without retuning.
It requires the observed interruption reason/exit code on its first recovery,
archives the old evidence, and pauses between trials after each segment.
It refuses incomplete first-pass matrices and already completed runs; see
`python3 experiments/homegrown/resume_hour.py --help` for its arguments.
