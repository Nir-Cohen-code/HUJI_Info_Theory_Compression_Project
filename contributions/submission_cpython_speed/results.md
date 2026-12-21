# CPython standalone runtime results

State: **completed**, 24/24 round trips recorded. Normal CPython, four course files, three repetitions per implementation.

Every operation launches a fresh isolated process. Times include startup, imports, model allocation, priming and file I/O. All complete compressed bytes must match the original master submission; no compression-size tradeoff.

| File | Bytes | Original encode median s | Fast encode median s | Original decode median s | Fast decode median s | Fast worst operation s |
|---|---:|---:|---:|---:|---:|---:|
| Samp1.bin | 16,290 | 6.728 | 3.863 | 6.426 | 3.841 | 4.091 |
| Samp2.bin | 21,690 | 5.781 | 3.062 | 5.821 | 2.902 | 3.147 |
| Samp3.bin | 60,266 | 5.739 | 3.187 | 6.159 | 3.135 | 3.716 |
| Samp4.bin | 34,974 | 5.427 | 3.443 | 5.446 | 3.014 | 3.469 |

Across the four files, summed medians give **1.75× faster encoding** and **1.85× faster decoding**. Total compressed output stays **133,220 bytes**, byte-for-byte identical.

Optimized operations below five seconds: **24/24**. Maximum optimized operation: **4.091s**. This is a measured host-specific result, not a universal real-time guarantee.

Optimized peak process RSS: **47.6–51.1 MiB**. All raw repeats, including timing outliers, are retained in `trials.jsonl` and `matrix.csv`.

## What changed

- Fuse per-bit prediction, arithmetic coding and updates into one local-variable loop.
- Unroll only the fixed context/mixer input counts, removing temporary containers and nested iteration.
- Keep arithmetic interval state local and update mixer weights in place.

No predictor, context, model parameter, primer, arithmetic-coding rule or header was changed. No compression libraries, alternative interpreter, compiled backend, or runtime-generated code.

## Verification

24 successful round trips; 0 failures. Each successful optimized stream exactly matches the original master stream, and a separate decoder process reconstructs the input. Five initial synthetic cases also passed reference equality and cross-decoding before measurement.

Baseline commit: `bfac410229ef08b8c35f854f88fbbb4f0d10664e`. Source hashes and interpreter details are in `manifest.json`.

Candidate: [cm_lean_c_fast.py](cm_lean_c_fast.py). Local branch: `experiments/submission-cpython-speed` in `/tmp/cm-master-submission-review`. The original master submission is unchanged; nothing was pushed.

```sh
python3 cm_lean_c_fast.py compress input.bin output.cm
python3 cm_lean_c_fast.py decompress output.cm restored.bin
```
