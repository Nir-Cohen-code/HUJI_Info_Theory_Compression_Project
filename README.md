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
