# LZ, Huffman and current arithmetic-model pipeline experiments

This experiment asks whether the current byte/bit predictors benefit from an
LZ or Huffman stage before them. It preserves the existing competition codec
and submission. All compression code is handwritten; standard-library utilities
handle files, timing and experiment records only.

## Completed results

All **983 trials passed in 45.57 minutes**: 465 screening cells, 462 validation
cells and 56 additional course repetitions. All native and returned streams
round-tripped; every trial also used a fresh decoder on its native stream.
All 28 repeated file/profile groups produced identical outputs. The maximum
individual-candidate encode-plus-decode time below 70,000 bytes was 4.055 seconds.
This does not establish the runtime of attempting an entire candidate menu.
The [final audit](results/audit.json) checks coverage, input/source hashes and
repeated output hashes.

| Menu | Algorithms including selection | Course bytes | Course compressed/original | Reused text/general bytes | Reused text/general compressed/original |
| --- | ---: | ---: | ---: | ---: | ---: |
| Current simple byte/bit models | 4 | 140,620 | 0.5349 | 453,501 | 0.3068 |
| Current + interleaved LZ | 5 | 139,828 | 0.5318 | 451,535 | 0.3055 |
| Current + split-field LZ | 6 | 138,433 | 0.5265 | 448,811 | 0.3036 |
| Replace byte model with split-field LZ | 5 | 140,137 | 0.5330 | 502,770 | 0.3401 |

All these sizes use the same new experimental framing; the prior submission's
140,558-byte course total uses different headers. The two additive LZ menus were
analyzed retrospectively after validation. Their individual candidates had been
frozen beforehand, but the exact menu combinations were not; they are exploratory
size comparisons, not a new blind validation claim. The replacement menu and
current-simple comparison were registered before validation.

Adding interleaved LZ saves **0.003012 bits per original bit on the targets** and
**0.001330 on reused text/general validation**. The latter is only **0.43% of
compressed output**. Split-field LZ raises those gains to 0.008318 and 0.003173,
but uses six algorithms including selection. Replacing the byte model loses
49,269 validation bytes: models that look redundant on the course files are
useful on the wider set.

LZ does substantially improve the bit model by itself: on reused text/general
files, direct bit256x1 totals 642,725 bytes, interleaved LZ 589,485, and split-field
LZ 507,239. Much of that gain overlaps with what the existing byte model already
achieves, explaining the smaller incremental benefit to the menu.

Huffman before the order-5 context model worsens reused text/general size from
463,181 to 689,984 bytes. Recompressing LZ/Huffman with the shortlisted bit model
also worsens its control: 524,789 to 530,823 bytes. All six recompression variants
were screened; only the frozen shortlist received the full validation set.

For an explanation-first five-stage design, **retain the current simple models**
unless the small interleaved-LZ gain is worth another parser and extra encoding
work. Do not add Huffman preprocessing on the strength of these results. This
experiment preserves the submitted encoder; it does not replace it with an
untimed retrospective menu.

Open [the report](results/report.html) for measured results, full matrices,
matched feature effects and comparisons with previous codecs. The primary metric
is **compressed bits per original bit**, lower is better. Stage savings are
`(parent output bytes - variant output bytes) / original bytes`; positive is
better. These are empirical weighted measurements, not expected performance on
an unspecified future distribution.

The 31 registered variants include identity controls, interleaved LZ tokens,
separate LZ fields, native Huffman followed by arithmetic coding, native
LZ/Huffman followed by arithmetic coding, and focused greedy/lazy/search-depth
controls. Models include order-0, order-3 and order-5 byte-context arithmetic,
and the two current bit-context settings. Each output stores its profile ID,
original length, stream/block boundaries, and every inner model/header byte.
Native inner compression is forced; only the outermost stage chooses a raw
fallback. Both native and returned streams must round-trip. A fresh decoder
receives only encoded bytes, including native streams when fallback won.

The LZ representation uses kind, literal, match-length-minus-three and two
little-endian distance bytes. Grouping fields also starts independent models;
that comparison measures the combined layout/model-boundary change, not either
one alone. Parser settings otherwise remain fixed at a 32 KiB history, 32 chain
probes, lazy parsing and matches of length 3–258. Models retain their existing
65,536-byte resets; arithmetic streams split only when an intermediate stream
exceeds 1 MiB. This new experimental wrapper has overhead different from the old
submission; matched comparisons use uniform new framing.

The full screen covers four course targets, eight development text/general
files chosen by source before inspecting new results, and three media controls.
For each preprocessing family, select the smallest course aggregate and the
smallest text/general-development aggregate (ties use registry order). Freeze
those choices, identity controls and their parent comparisons before testing
24 reused text/general and nine media validation inputs. Media validation is
also previously seen in the competition study. It is not a new blind holdout.
Finalist course measurements receive three total runs. Broad matrix cells have
one run. Trying an entire menu costs more than running its winning candidate;
individual timings must not be presented as portfolio timings.

Algorithm-count explanations include LZ parsing, explicit field grouping,
Huffman, byte modeling, bit modeling, arithmetic coding and selection as separate
algorithms. Parameter variations share an implementation but add encoding work.
A collection of individually short pipelines can exceed a five-algorithm limit.

To reproduce in a separate checkout after moving existing results aside:

```sh
python3 -m experiments.lz_context_family.prepare
python3 -m experiments.lz_context_family.selfcheck --large --output experiments/lz_context_family/correctness.json
python3 -m experiments.lz_context_family.run_matrix --budget 3600
python3 -m experiments.lz_context_family.report
```

The runner uses sequential subprocesses and durable JSONL records. Budget or
worker failures remain explicit; an unmeasured cell is never a zero-byte result.
Source snapshots and hashes are stored with results. Correctness preparation is
separate from benchmark wall time. The existing submission is not replaced by
any favorable screening result.
