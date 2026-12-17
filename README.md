# Lossless compression project

`master` is the shared integration branch. It contains the downloaded datasets,
text/general experiments, handwritten competition codecs, and the completed
algorithm matrix. Earlier branches remain as historical checkpoints.

The default **best-size baseline** is the existing full competition selector.
The latest matrix did not beat its compression: it produced **140,558 bytes**
across the four course files and **804,546 bytes** across 40 fresh text/general
files (0.32339 compressed bits per original bit). These are measured corpus
results, not a universal optimality claim. The simpler menu is nearly as small;
the five-stage BWT pipeline is faster. The full/simple selectors did not
consistently pass our conservative combined five-second screen.

```python
from compression_lab.codec import encode, decode

compressed = encode(data)                       # best_size, default
assert decode(compressed) == data
compressed = encode(data, profile="simple")
compressed = encode(data, profile="five_stage")
```

All three retain the original measured wire formats. No compression library is
used. The existing submission is
[project.zip](experiments/competition/submission/project.zip); its recorded
course lengths are `19717,21435,62905,36501`.

## Continue testing

Use Python **3.10+ on Linux/macOS**; the recorded environment uses Python 3.12.
The shared framework needs only the standard library. Its process lock, memory
measurements and timeout handling use Unix facilities.

```sh
python3 -m unittest discover -s tests -v
python3 -m compression_lab list
python3 -m compression_lab validate benchmarks/plans/baseline-regression.json
python3 -m compression_lab run benchmarks/plans/baseline-regression.json --run-id yourname-baselines-001
```

Each run writes `manifest.json`, an append-only `trials.jsonl`, frozen runtime
source, exact coverage, paired effects, and a readable `report.html` beneath
`benchmarks/runs/<run-id>/`. Existing run IDs cannot be overwritten. Timed
workers run sequentially and verify both returned and native streams, including
decoding in independent processes.

## Collaborate

```sh
python3 -m compression_lab scaffold yourname
python3 -m compression_lab run benchmarks/plans/yourname.json --run-id yourname-smoke-001
```

This creates a working example codec, a separate registration file, and an
ablation plan. Replace the example with your algorithm; no shared runner or
central list needs editing. Include a current baseline and justified feature
removals in substantive experiments. See [CONTRIBUTING.md](CONTRIBUTING.md) for
the complete workflow and the existing `collab/sagy` interface bridge.

## Sagy's schemes (`schemes/`, `lib/`)

Ported from `collab/sagy` and registered as 17 `sagy.*` codecs in
[benchmarks/codecs/sagy.json](benchmarks/codecs/sagy.json): `huffman`, `lz77`,
order-0/1/2 arithmetic (`ac`), a PPMd-style feature ladder (`ppm`), bitwise
context mixing (`cm`) and the earlier image-aware `universal` wrapper. Every
stream carries its own settings; decoders take bytes only.

- `lib/`: `bitio` (bits, varints), `arith` (arithmetic coder, adaptive
  counts), `orderk` (order-k byte model), `image` (LOCO-style MED/GAP
  predictors), `binarith` (binary coder, integer squash/stretch), `textprep`
  (reversible word/capital transform) and `prior` (priming text and the fixed
  `.mat` header; never copy benchmark content into it).
- `data/extra/` holds 50 public inputs in the course `.mat` wrapper, listed with
  hashes in [sagy-extra.csv](benchmarks/datasets/sagy-extra.csv): `wiki`,
  `sensor16`, `geotiff` and `gray` match Samp1–4; `corpora` are Canterbury,
  Calgary and Silesia prefixes. Sources: [SOURCES.md](data/extra/SOURCES.md).
- `bench.py` is the earlier quick leaderboard (needs matplotlib for its plot).
  `bench.py --data data/extra/wiki` runs another folder, with output in
  `results/wiki/`. Use the shared runner for recorded evidence.

| Run | Bytes, best `sagy.*` vs `baseline.best-size` |
| --- | --- |
| [sagy-course-20261217-001](benchmarks/runs/sagy-course-20261217-001/report.html): 20 codecs × 4 course files | `cm-all` 133,259 vs 140,558 (−5.2%); baseline smaller on Samp2 |
| [sagy-extra-20261217-001](benchmarks/runs/sagy-extra-20261217-001/report.html): 7 codecs × 50 extra inputs | `cm-all` 1,028,900 vs 1,134,383 (−9.3%); smallest on 41 of 50 files |
| [sagy-vs-finalists-20261217-001](benchmarks/runs/sagy-vs-finalists-20261217-001/report.html): Elad's 14 finalists + 5 `sagy.*` × all 126 inputs above and in the algorithm matrix | `cm-all` 2,410,834 vs `matrix.current_full` 2,620,190 (−8.0%); smaller on 113 of 126 files |
| [holdout-20261217-001](benchmarks/runs/holdout-20261217-001/report.html): same 19 codecs × 46 [held-out inputs](data/holdout/README.md) from fresh sources | `cm-all` 1,227,200 vs 1,361,203 (−9.8%); smaller on 42 of 46 files; −9.7% on the 26 course-type inputs |

**Held-out result.** On sources neither team had seen, with codecs and plan
frozen beforehand, `cm-all` is smallest on 31 of 46 files and on every wiki,
geotiff and text file. `universal` wins 5 of 6 gray (Samp4-type) images,
`current_full` 3 of 4 videos, and `cm-orders` all 4 audio files. The
earlier runs below are development or reused-validation evidence.

The first three runs are development or reused-validation results.
`cm-all` wins every text file and most general files; `matrix.current_full`'s
media specialists stay smaller on audio, video and some images, and
`universal` on several images. Choosing the smaller of `cm-all` and
`current_full` per file would save a further 1.7%, but trying both took up to
5.2 s. `cm-all` took up to 4.2 s combined encode+decode on a 64 KiB input
(Python 3.12, Apple silicon), close to the five-second gate.

## Evidence and navigation

| Location | Contents |
| --- | --- |
| [Shared framework guide](benchmarks/README.md) | Codec, dataset, plan and result contracts; resume and comparison commands |
| [Baseline choices](benchmarks/baselines.json) | Best size, simpler and five-stage alternatives with evidence |
| [Imported historical matrix](benchmarks/runs/legacy-algorithm-matrix-20261217/report.html) | All 3,220 earlier cells in the shared result schema; not a new benchmark |
| [Original detailed handoff](experiments/algorithm_matrix/results/handoff.html) | Algorithm definitions, original selection, full matrices and feature effects |
| [Baseline integration check](benchmarks/runs/framework-baselines-20261217/report.html) | Fresh-process measurements through the new framework |
| [Collaborator interface check](benchmarks/runs/sagy-interface-20261217/report.html) | Actual collaborator Huffman code, ten verified inputs, original branch preserved |
| [Dataset provenance](data/benchmarks/README.md) | Earlier downloaded benchmark corpora and preparation |
| [Competition study](experiments/competition/README.md) | Original handwritten selector, media tests and submission |

Lower **compressed bits/original bit** is better. Higher **bits saved/original
bit** is better. Full headers, model tables, dictionaries and padding count.
Previously used validation files must be labeled as reused validation in future
experiments; new claims need source-disjoint validation.
