# Algorithm-first compression experiment

This experiment is **complete**: 3,220 successful measured trials in 86.01
minutes of recorded execution, with no decoding or recorded audit failures.
The terminal state is in [results/metadata.json](results/metadata.json). Open
[results/handoff.html](results/handoff.html) for definitions, matrices, and
matched feature-removal results. All 1,960 screening cells, 672 fresh-validation
cells, 336 conditional removal cells, and 252 selector/repeat cells completed.

The previous full selector remains the smallest validated finalist on fresh
text/general inputs: 804,546 bytes, versus 806,202 for the previous simple
selector and 858,711 for the selected five-stage BWT pipeline. Their compressed
bits per original bit are 0.32339, 0.32405, and 0.34516 respectively (lower is
better). These totals cover the same 40 fresh text/general inputs.

The five-stage pipeline is BWT, move-to-front, zero runs, adaptive arithmetic
coding, and selection. It earns a speed advantage, not a new compression win.
The previous simple selector reached 7.54 seconds during course screening,
despite faster later measurements, so it did not consistently pass the
five-second constraint. Fresh validation was not used to retune the selection.

The purpose is to find out whether changing the algorithm earns its complexity,
rather than sweeping more settings of the same LZ/Huffman implementation.
Everything is handwritten Python, including the entropy coders. No compression
library or external compressor is called. The previous competition submission
is preserved; this experiment does not replace it automatically.

## Why these comparisons

Earlier experiments favored byte-context and binary-context arithmetic coding.
Interleaved/split LZ preprocessing provided relatively small additive gains,
while Huffman before context coding often made results worse. Those findings
did not establish whether other parsing strategies, dictionary algorithms,
Huffman adaptation methods, or grammar representations would behave differently.
The previous evidence remains in
[the LZ/context study](../lz_context_family/README.md).

| Comparison | What changes | Why it matters |
| --- | --- | --- |
| Greedy / lazy / bit-cost LZ77 | Parsing decisions with the same bounded match search | Test whether better token decisions matter, independently of a bigger search window |
| LZ78 / LZW | Dictionary construction and emitted phrase representation | Test different dictionary algorithms, not LZ77 parameter settings |
| BWT + MTF + zero runs | Sorting and local symbol representation | Make repeated contexts easier for a simple entropy coder |
| Re-Pair | Repeated-pair grammar, including transmitted rules | Test hierarchical repetition rather than sliding-window copying |
| Static / FGK / Vitter Huffman | Transmitted static model versus synchronized adaptive trees | Compare adaptation and model overhead |
| Static / adaptive arithmetic | Fixed normalized counts versus learning counts online | Separate probability adaptation from coder choice |
| Static arithmetic / rANS | Entropy coding mechanism with identical normalized frequencies | Isolate coding and framing differences without changing the statistical model |
| PPM / binary / mixture | Predictive probability model | Test whether transformed data still benefits from context prediction |
| Block / conditional Huffman | Local blocks or token-field/previous-byte contexts | Test whether a better Huffman model earns its extra metadata |

**BWT** means Burrows–Wheeler transform; **MTF** means move-to-front;
**PPM** means prediction by partial matching; **rANS** means range asymmetric
numeral systems. Re-Pair repeatedly replaces the most frequent nonoverlapping
adjacent pair and transmits the resulting grammar. The report defines the
remaining names before displaying matrices.

## Registered matrix and ordering

1. **48** combinations: eight representations × six entropy coders.
2. **12** context-model combinations on original bytes, lazy LZ77, cost-parsed
   LZ77, and BWT/MTF/runs.
3. **6** alternative Huffman models on original bytes and two LZ77 parsers.
4. **4** controls: stored, earlier LZ/Huffman, current simple predictor menu,
   and full competition selector.

These **70 profiles × 28 inputs = 1,960 screening trials**. The screen contains
20 development text/general files, four development media files, and four
course targets. The course files are optimization targets, not pristine holdout
data. Parameters are fixed in [protocol.json](protocol.json).

There are also **45 registered conditional removal controls**, making
**115 configurations** in the catalog. These are not all compulsory screen rows:
the runner activates the relevant removals after finalist selection. Correctness
preparation covers all 115.

After screening, the runner freezes one finalist for each representation using
the 20 development text/general files, subject to the declared complexity and
runtime constraints. It includes the four controls and at most two explicitly
unconstrained challengers. [results/selection.json](results/selection.json) will
record those choices before fresh validation begins.

The **48 fresh validation inputs** comprise 32 literature/source-code excerpts,
eight local ELF executable excerpts, two complete speech WAV files, two PGM
stills, and four short raw grayscale Y4M clips. They cover **44 source groups**:
video-derived stills and related source-code/executable pairs are grouped.
The executable excerpts are local inputs, not downloaded benchmarks. Source
prefixes and prepared excerpts are labeled accurately in
[sources.json](sources.json), [local_sources.json](local_sources.json), and
[datasets.csv](datasets.csv). A sampled overlap diagnostic supplements source
group/hash checks but is not a proof of independence.

The runner then measures complete selectors, removing each retained branch in
turn. It also repeats finalists and complete menus on the four course targets
to obtain three measurements per relevant pair. The broad screen itself has
one timing per cell. No fresh validation result is used to retune the selector.

## Complexity and the five-stage constraint

Stage counts include distinct algorithmic mechanisms and the selector. BWT,
MTF, and runs are three mechanisms. Different LZ parsing algorithms count
separately when retained together. The three mixture predictors, their learned
weights, and arithmetic coding count separately. Two parameter configurations
of the same binary model share one mechanism, but the encoder's measured time
includes trying both configurations.

A stage count does not make a complicated algorithm simple. The report therefore
also explains the restricted dynamic-programming parser, grammar maintenance,
and adaptive Huffman tree updates. The complete menu is timed directly,
including failed/rejected candidate attempts. A projected time alone does not
establish the five-second gate.

## What each measurement means

For original length `N` and complete encoded length `C`:

```text
compressed bits per original bit = C / N          lower is better
saved bits per original bit      = 1 - C / N      higher is better
extra bits saved by a change     = (Cparent - C) / N
```

Aggregate ratios divide summed lengths, rather than averaging file ratios.
Matched effects use exactly the same files. These are empirical corpus results,
not an expected distribution-free gain on future files. Negative savings mean
expansion or regression.

All headers, dictionaries, codebooks, grammar rules, arithmetic/ANS state,
padding, and selection tags count. Native size is recorded separately from
the returned stream's raw fallback. Every successful worker verifies both
streams and invokes a fresh Python decoder that receives only native encoded
bytes. A fallback cannot conceal a broken native codec. The existing full
selector's native field describes its selected stream, not every internal
rejected attempt; that older implementation retains its prior checks.

Encoding plus returned decoding is the latency measure. Extra native and
fresh-process checks are outside that latency, but inside experimental wall
time. Worker peak RSS includes the interpreter/imports and is captured through
the first returned decoding. The machine is not CPU-frequency isolated.

## Correctness and evidence

[correctness.json](correctness.json) records the completed preparation:

- 1,380 native/returned round-trip pairs and deterministic repetitions.
- 3,889 malformed-stream/input-bound rejections.
- 49,152 adaptive-Huffman update checks, including tree invariants and optimal
  weighted path cost for the current counts, including the escape leaf.
- 640 independent reference comparisons for dictionary, grammar, and restricted
  cost-parsing behavior.
- Eight 1 MiB cases, including incompressible inputs and highly repetitive data.

The measured runtime source is frozen under [results/code](results/code).
Its hashes are recorded in metadata; a resume rejects changed runtime source.
[results/dependency_audit.json](results/dependency_audit.json) records the static
import audit. Utilities for files, hashing, timing, and process isolation are
allowed; compression backends are not.

| Artifact | Meaning |
| --- | --- |
| `results/trials.jsonl` | Durable per-cell evidence, hashes, native sizes, times, memory, verification |
| `results/coverage.csv` | Measured, failed, or pending required screen/validation cells |
| `results/cohorts.csv` | Complete or explicitly partial cohort totals |
| `results/paired_effects.csv` | Per-file matched size/runtime effects |
| `results/paired_summary.csv` | Aggregated matched effects with sample counts |
| `results/summary.json` | Report status and evidence checks |
| `results/handoff.html` | Terms, idea flowchart, matrices, feature effects, limitations |

Reports never treat pending cells as zero-byte output. Conditional controls that
are not selected for measurement are distinguished from unfinished screen cells.

## Reproduction

Use a separate checkout and preserve existing evidence before replacing
`results/`. Do not run simultaneous compression workers when collecting timing.

```sh
python3 -m experiments.algorithm_matrix.prepare
python3 -m experiments.algorithm_matrix.selfcheck --large
python3 -m experiments.algorithm_matrix.run_matrix --budget 10800
python3 -m experiments.algorithm_matrix.report
```

The 10,800-second limit is a three-hour execution ceiling, not a claim that the
run takes exactly three hours. It excludes implementation/correctness preparation.
Completed cells are durable. A resume uses the same cumulative budget and skips
recorded cells; it is not an independent repeat. A stopped run must be reported
as incomplete until remaining phases finish.

## Limits of the algorithm comparisons

- Cost parsing is optimal only on the declared restricted longest-match-prefix
  graph under fixed surrogate code costs, not over all possible final streams.
- LZ78, LZW, and Re-Pair use explicit byte-varint representations. This does not
  establish the best attainable bit-packed performance of those families.
- Vitter's update rules use explicit pointers and weight blocks; the optimized
  floating-tree data structure is not implemented. Runtime comparisons refer
  to this implementation.
- Fresh literature/source code is not representative of all text. The raw
  media crops do not establish performance on broad color-image/video workloads.
- The earlier library benchmarks remain historical evidence. This run does not
  invoke libraries or claim a fresh library comparison on different inputs.

Adaptive-Huffman reference: Jeffrey S. Vitter, *Design and Analysis of Dynamic
Huffman Codes*, JACM 34(4), 1987,
[paper](https://www.cs.utexas.edu/~plaxton/c/337/05f/projects/1/Vitter87.pdf).
Individual dataset provenance and terms links are in the source manifests.
