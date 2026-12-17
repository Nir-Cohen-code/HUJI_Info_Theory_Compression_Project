# Competition codec experiments

This branch targets the four course sample lengths, with independent media
controls to explain where improvements generalize. All candidate compression
and decompression are handwritten Python. The previous library-codec results
are historical references; they are never invoked as backends.

The verified submission produces **140,558 bytes total**, versus **161,548**
for the previous handwritten baseline: **12.993% smaller**.

| Course sample | Previous bytes | Final bytes |
| --- | ---: | ---: |
| Samp1 | 21,730 | 19,717 |
| Samp2 | 29,715 | 21,435 |
| Samp3 | 65,729 | 62,905 |
| Samp4 | 44,374 | 36,501 |

The final selector and a direct baseline were verified on all **93 inputs**.
The slowest measured full encode-plus-decode below 70,000 input bytes was
**3.385 seconds** on the recorded machine. Three course repetitions produced
identical encodings. The extracted submission passed **44 independent-process
round trips**, including three 1 MiB inputs.

There are **2,855 recorded benchmark cells** across the screens, selector
versions and controls, charged **112.84 minutes** of the 120-minute budget.
The broad registered matrix has **2,370/3,570 measured cells**; its 1,200
unrun cells are explicitly marked, alongside format exclusions. The complete
final-selector coverage is separate from that partial broad sweep.

The authorized benchmark budget is two hours after implementation and
correctness preparation. `results/metadata.json` records actual execution,
coverage and the stopping condition. Completed cells are durable in
`results/trials.jsonl`; missing cells are never interpreted as zero bytes.

## Evidence and reproduction

The final general menu is lazy LZ/Huffman, BWT/MTF/zero-runs with Huffman,
order-5 byte-context arithmetic coding, and two complementary bit-model
settings: 16 preceding-byte buckets with 2 positional lanes, and 256 buckets
with 1 lane. Candidates are alternatives; the output contains only the smallest
complete stream, and the decoder runs only that stream's inverse pipeline.
Recognized raw media use the separately selected specialist menus alongside
LZ and BWT. Every container byte is preserved.

The first selector passed round trips but took more than five seconds on two
development binaries. Orders 1 and 3 were subsequently removed from the generic
menu, the discounted probability replacement was dropped, and the second bit
model was verified. The revision's decisions use targets/development; all
validation inputs are then rechecked. `results/selector_v1/` preserves the first
selector, its failures and its complete measurements.

- `protocol.json`: confirmed scope, constraints and primary objective.
- `variants.py` and `results/configs.json`: exact registered settings and parents.
- `datasets.csv`: input hashes, source groups, split, origin and preparation.
- `input_metadata.csv`: dimensions, frame counts, PCM bit depth and channels.
- `media_sources.json`: source URLs, source terms links, acquisition results and hashes.
- `correctness.json`: native/returned round trips, deterministic encodings,
  malformed-stream checks, fresh decoders and dependency audit.
- `pilot*.json*`: preliminary course-target observations. Pilot timings are not
  isolated from correctness preparation and do not establish the runtime gate.
- `results/trials.jsonl`: sequential timed cells, complete byte counts and hashes.
- `results/not_applicable.json`: explicit format/channel precondition exclusions.
- `results/code/`: the source snapshot for the main matrix.
- `results/code_phase_two/`: the frozen selector and second-stage source snapshot.
- `results/code_final/`: source for the simplified final selector.
- `results/handoff.html`: readable handoff, terms, full matrices and feature effects.
- `results/final_summary.json`: final selector results, coverage and limitations.
- `submission/project.zip`: self-contained submission, built only after passing checks.

```sh
python3 -m experiments.competition.fetch_media
python3 -m experiments.competition.fetch_more_audio
python3 -m experiments.competition.prepare_data
python3 -m experiments.competition.check_correctness
python3 -m experiments.competition.run_matrix --budget 5400
```

For a fresh bounded reproduction, reserve time for the later stages: use
`--budget 5400` for the first matrix, then run the following commands. The
second stage deducts the first stage's recorded execution time from 7,200
seconds. The original run's actual allocation and stopping condition remain
in `results/metadata.json`; the files in `results/code/` are its source snapshot.
Do not run two compression workers simultaneously when reproducing timings.

```sh
cp experiments/competition/selector_proposal.py experiments/competition/selector.py
python3 -m experiments.competition.phase_two --total-budget 7200
python3 -m experiments.competition.refine_selection
python3 -m experiments.competition.complete_baselines
python3 -m experiments.competition.build_submission
python3 -m experiments.competition.report
python3 -m experiments.competition.final_report
```

Use a separate working copy and move its existing `results/` directory aside
before a new measurement run; a checkout already contains the recorded results.
The first
runner's journal skips already committed cells and is not a second independent
repeat. Preserve the supplied evidence before replacing it. Packaging checks
are separate from the timed benchmark budget. The ZIP uses stored entries;
archive compression is not used even for packaging.

To verify the shipped artifact without rerunning model selection, run
`python3 -m experiments.competition.build_submission` in the unchanged final
checkout. It checks the frozen source hashes, extracts a stored ZIP outside the
repository, and tests independent encoder/decoder processes, including all four
targets and three 1 MiB inputs.

Existing source downloads are hash-recorded. The fetch script records errors
rather than treating absent files as successful inputs. Initial Columbia WAV
URLs returned HTTP 403; the actual audio matrix uses downloaded spoken digits
and sample music, plus explicitly synthetic signals. Source terms differ; the
manifest links them without asserting a single common license.

## What the new mechanisms test

The earlier LZ/Huffman candidate is the control. Deeper lazy search and a larger
window test an interaction the earlier greedy controls did not establish.
Sparse PPM-style byte contexts use explicit escapes and exclusion, with
synchronized updates; the model itself is not transmitted. The decoder learns
only from reconstructed bytes. Context order and escape frequency are paired
separately. Deterministic periodic resets bound memory.

Image predictors use left, above or the median-edge predictor. Color transforms
are reversible byte arithmetic. WAV prediction uses orders 0–4, with reversible
stereo differences. All container bytes, padding and trailing data survive.
The Rice comparison codes transformed bytes in blocks; it is not an optimized
sample-width FLAC implementation. The arithmetic residual comparison changes
both coding and context modeling, so it is a package comparison.

Video compares independently predicted planes with previous-frame prediction,
a per-frame spatial/temporal choice, and bounded 8×8 motion prediction. Motion
search checks displacements within ±4 pixels using sampled absolute error;
every emitted residual and vector is included. Frame reset uses a residual
magnitude proxy, not an assertion of globally optimal encoded size. All frame
headers and the first frame are retained. No external frame is needed to decode.

The first course pilot motivated two additional registered hypotheses:
bit-plane grouping and block sorting (cyclic BWT), followed by move-to-front and
zero-run representation. All those transforms and their inverses are handwritten.
These are new complete pipeline comparisons; the recorded removal rows specify
which component effects are isolated and which remain combined.

`binary_context.py` is a second-stage hypothesis, separate from the frozen first
matrix. Its status and any measurements must be recorded before it can enter a
selected submission. It must not be counted among first-stage tested variants.

`context_discount.py` is another controlled second-stage hypothesis motivated
by the winning byte-context models. Orders 1, 3 and 5 are compared with the
same baseline orders, changing only probability weights. Context histories,
updates, arithmetic coding, reset interval and header length stay fixed.
Its twelve course-file measurements and the eight estimated replacement menus
are distinguished in `results/discount_pilot.jsonl` and
`results/discount_selection.json`. Replacement needs at least 64 bytes/0.25%
of incremental course savings and a projected combined time below 4.5 seconds.
Direct removal of the replacement model then checks its actual selector effect.

The optional binary model must save at least the larger of 64 bytes or 0.25%
of the reference-selector course total. Its projected combined runtime must
stay below 4.5 seconds; direct full-selector measurements then establish the
five-second gate. Specialist candidates are selected greedily on development
inputs, with the same 64-byte/0.25% incremental family-size threshold and a
4.5-second projected encoding-plus-decoding ceiling on inputs up to 70,000 bytes. These
engineering thresholds are frozen before second-stage selection, not tuned on
new validation sources. Three full-selector timings are collected per course
file; the large first-stage matrix has one timed run per cell.

Specialist retention must also pass that size threshold on real development
files alone. Synthetic-only improvements do not earn a new media candidate.
First-stage real-music evidence motivated allowing already registered bit-plane,
two-byte delta, byte-lane and BWT/context profiles into audio selection. Raw-image
selection may compare bit-plane and BWT/context coding; raw-video selection may
compare BWT/context coding. Those candidates are alternatives to media prediction,
not additional compulsory layers. Their direct selector removals are measured.

`feature_size_effects.csv` derives exact drop-one byte effects from the actual
candidate outputs attempted by the final selector. It does not infer timing.
`selector_direct_removals.csv` contains separately executed matched removals
for timing and routing effects. The BWT component controls at the retained
Huffman settings are recorded separately from the earlier PPM-coded controls.

The final revision repeats every full-selector case, the course repetitions,
the changed generic-model removals, and both routing-gate removals. Media
predictors are unchanged: their complete outputs and attempted candidate lists
are checked identical between versions. Their removal comparisons retain the
original paired timings and are explicitly labeled as version-1 evidence.

## Interpretation

The four course files are optimization targets, not pristine validation. Prior
corpus validation is explicitly marked `validation_reused`. New video, audio and
image validation sources are grouped separately: all frames/crops from a source
stay on the same side. Video-derived stills are not independent image sources.
Synthetic tones, graphics and scenes test mechanisms but do not establish gains
on real recordings. Actual compressed PNG/JPEG/WebP and MP4 inputs are opaque
original-byte controls, never transcoded through media libraries.

The primary measurement is the full returned byte string. `native_header_bytes`
is the outer frame/header; a nested entropy-coded body can contain its own model
headers. Outer header + body always equals native size. Raw fallback cannot hide
native failure: native decoding is verified separately. Timing includes all
work performed by a candidate encoder and its returned-stream decoder. Extra
native and fresh-process checks are outside those latency numbers but inside the
worker wall time. The five-second sample gate is measured on this machine; it
is not a claim about every modern laptop. Files up to 1 MiB are correctness and
scaling controls. The official guidelines do not specify a scalar aggregation
of the four lengths; their sum is our declared working optimization objective.
