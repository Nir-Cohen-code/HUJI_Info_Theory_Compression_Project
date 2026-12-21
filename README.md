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

## Optimized standalone submission

The package on this branch is [project.zip](project.zip).
It contains exactly `encode.py`, `decode.py`, and `lengths.txt`. Both Python
modules are self-contained; the submission directory also contains only these three files. Course lengths are
**16290,21690,60266,34974** (133,220 bytes total).

This is a byte-identical CPython optimization of the lean-c submission: no
model or format changes. All 24 measured optimized operations stayed below
five seconds (worst 4.091 s), with normal Python and process startup included.
See the [runtime matrix](contributions/submission_cpython_speed/results.md) and
[packaging checks](contributions/submission_three_files_20261221/README.md).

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

### Pruning `cm` (`schemes/cm_lean.py`)

`cm_lean` is `cm` with every component switchable; the configuration
travels in the stream (4 bytes more than `cm`). With all components on, its
coded body is byte-identical to `cm-all`. `schemes/cm.py` is unchanged.

- [sagy-lean-loo-20261220-001](benchmarks/runs/sagy-lean-loo-20261220-001/report.html)
  removes one component at a time on the 78 selection files (target, dev,
  validation_reused). It stopped at its 3 h budget with 1,905 of 1,950 cells:
  `wiki2026-700k` is missing for all 25 codecs and `wiki2026-200k` for 20
  variants, so comparisons use the 76 shared files. At no cost or a gain: the token
  table (−0.42%, never worse on any file), order 5 and order 6 (−0.08% each),
  capitals (0.00%), the bigram and punctuation contexts (+0.04% each), and
  counter limit 15 instead of 30 (−0.22%). Kept: the 2^23 table (+0.5% at
  2^22), orders 1–3 (+2.8/+1.7/+0.4%), order 0 (+1.5%), match model (+1.5%),
  512 mixer weight sets (+2.0% for one), APM (+0.5%), word context (+3.5% on
  text) and both primer parts (+0.2% each).
- [sagy-lean-combo-20261220-001](benchmarks/runs/sagy-lean-combo-20261220-001/report.html)
  measures four combinations against `cm-all` (860/860 cells). The rule was fixed
  in the plan: on the selection splits, choose the candidate with the fewest
  components within +0.1% of `cm-all`. Reported times are combined encode and
  decode, relative to `cm-all`:

| Candidate | Removed from `cm-all` | Selection (78) | Course (4) | validation_fresh (48) | Held-out (46, second use) | Time |
| --- | --- | --- | --- | --- | --- | --- |
| `lean-a` | orders 5–6, token table | −0.39% | −0.12% | −0.98% | −0.59% | ×0.88 |
| `lean-b` | `lean-a` + capitals, bigram, punctuation | −0.24% | −0.03% | −0.71% | −0.39% | ×0.78 |
| **`lean-c`** (adopted) | `lean-b`, counter limit 15 | −0.46% | −0.01% | −0.79% | −0.53% | ×0.79 |
| `lean-d` (rule's pick) | `lean-c` + order 4 | +0.05% | +0.10% | −0.02% | −0.23% | ×0.69 |

The plan's rule picks `lean-d`, the fewest components within 0.1%. After
seeing all sets, we adopted **`lean-c`** instead. It is smallest on the
selection files. `lean-a` is 0.06–0.19% smaller on the confirmation sets (0.03%
over all 172 files), but `lean-c` takes ×0.79 of the time against ×0.88 and
needs no text transform. Because the choice used the confirmation sets, its
numbers there count as reused validation.

**`sagy.cm-lean-c`** ([schemes/cm_lean_c.py](schemes/cm_lean_c.py),
[manifest](benchmarks/codecs/sagy-cm-lean-c.json)) is the pruned coder as a
standalone module. It keeps orders 0–4, the word context (text), match model,
512 gated mixer weight sets, APM, 2^23 table and primer, with counter limit 15.
It drops orders 5–6, bigram and punctuation contexts, and the text transform.
Its coded body is byte-identical to `sagy.lean-c` on all 172 files. The stream
is 6 bytes shorter: no configuration bytes and no transform table. Over the 172
files it is 0.59% smaller than `cm-all`, smaller on 134, and takes ×0.78 of the
time. The slowest file takes 3.6 s against 5.3 s. It loses on very repetitive files
(silesia xml +9.6%, nci +5%), where orders 5–6 carry information. On the course
files ([sagy-cm-lean-c-course-20261220-001](benchmarks/runs/sagy-cm-lean-c-course-20261220-001/report.html)),
it takes 133,220 bytes against 133,259, and 2.3–2.9 s against 3.0–3.3 s per
file. The write-up is [docs/cm_pruning.pdf](docs/cm_pruning.pdf), a supplement
to [docs/context_mixing.pdf](docs/context_mixing.pdf). It does not replace
`cm-all` or the shared baseline before review.

**Collaborator alternatives.** Each file in [preserved variants](contributions/sagy_standalone_20261221/) is one
hand-written, self-contained compressor using only the standard library:
`python3 FILE compress|decompress IN OUT`, or `encode`/`decode` from Python.
The four files share the same code and differ only in their configuration
block (`ORDERS`, `USE_APM`). They are organized as configuration, parameters,
logistic tables, primer, model tables, one coding loop and file format. The
loop inlines every per-bit step (context models, match model, mixer, APM,
arithmetic coder), with a comment marking each, because Python function calls
dominated the time. The flat loop is about 25% faster than the earlier class
version, with identical output.

| File | Variant | Course bytes | s per direction, course files (M5, Py 3.12) | Evidence |
| --- | --- | --- | --- | --- |
| [cm_lean_c.py](contributions/sagy_standalone_20261221/cm_lean_c.py) | lean-c: orders 0–4, APM | 133,220 | 1.14–1.36 | runner (`sagy.cm-lean-c`, `sagy.lean-c`) |
| [cm_lean_d.py](contributions/sagy_standalone_20261221/cm_lean_d.py) | lean-d: orders 0–3, APM | 133,373 | 0.97–1.25 | runner (`sagy.lean-d`) |
| [cm_lean_d_noapm.py](contributions/sagy_standalone_20261221/cm_lean_d_noapm.py) | lean-d without APM | 133,612 | 0.85–1.16 | screen: +0.51% vs lean-d on 78 selection files |
| [cm_lean_d_o12_noapm.py](contributions/sagy_standalone_20261221/cm_lean_d_o12_noapm.py) | orders 0–2, no APM | 134,374 | 0.72–0.94 | screen: +2.17% vs lean-d (text +4.0%) |

`python3 scripts/check_submission.py VARIANT` copies a file alone into an empty
folder and runs each case's compression and decompression in separate processes.
On the course files it checks that the coded body is the measured
`schemes/cm_lean.py` configuration's. The screened variants have no runner
record yet.

Times depend strongly on the machine. With the class version, the slowest
of 172 benchmark files took 1.99 s per direction for `cm_lean_c.py`, about
1.1× its course-file time. On a CS lab server (Intel Xeon E5-2650 v3,
Python 3.13.5), a pure-Python `timeit` loop ran 3.6× slower than on this
Apple M5. On the same M5, Python 3.9.6 took 1.65× as long as 3.12. Check
the time on the grading machine.

The official three-file package remains the optimized lean-c implementation described above.
Its original measured source is preserved unchanged in
[original.py](contributions/submission_cpython_speed/original.py).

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
