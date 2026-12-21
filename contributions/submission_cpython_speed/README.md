# Standalone lean-c runtime optimization for CPython

Scope: the four course files with normal Python (CPython 3.12), not PyPy.
Baseline: `submission/cm_lean_c.py` at remote master commit
`bfac410229ef08b8c35f854f88fbbb4f0d10664e`.

The optimized standalone candidate is `cm_lean_c_fast.py`, also installed at
`/tmp/cm-master-submission-review/submission/cm_lean_c_fast.py` on the local
branch `experiments/submission-cpython-speed`. The original master submission
and all historical result records are preserved.

## What changed

1. Combine prediction, coding and learning into a single loop instead of
   dispatching through multiple Python objects for every bit.
2. Keep model arrays, arithmetic interval endpoints and cursor values in local
   variables. Arithmetic operations and renormalization are unchanged.
3. Spell out the fixed five/six context accesses and six/seven mixer inputs.
   This removes temporary lists, generator reductions and inner zip loops.
4. Update mixer weights in place; use direct probability-bound checks.

The model, context orders, match algorithm, counter limit, primer, learning
rates and wire format are unchanged. Hash-table reads still all precede writes,
so collisions retain the original behavior. No compression libraries, external
backends, JIT or runtime-generated code are used. Imports remain only `sys`,
`array`, and `__future__`.

`build_fast.py` generates static source offline from the pinned `original.py`
and `reference_modular.py`. The latter is the already byte-equivalent lean-c
model loop from the same master commit. It is not imported by the submission.
The delivered file is entirely self-contained.

## Tests

Five small fixtures passed byte-for-byte reference comparison and both decoder
directions before timing (empty, one byte, all byte values, seeded random bytes,
and repeated text).

`benchmark.py` performs 24 round trips: two implementations × four course
files × three repetitions. Each encode and decode is a fresh `python3 -I`
process in a separate directory containing only the copied standalone code
and its input. Every result must equal the original complete stream and recover
the input exactly. Original/optimized order alternates by repetition.

Timings include interpreter startup, model allocation, priming and file I/O.
Memory is peak process RSS via GNU time. OS disk caches are not cleared. The
five-second gate is evaluated per operation. No claim is made about other
machines or untested files.

The standalone CLI exposes `main()` file I/O that the shared codec-import
policy deliberately rejects. This isolated CLI harness tests the actual
submission unchanged without weakening that policy or timing a different
adapter implementation.

```sh
python3 cm_lean_c_fast.py compress input.bin output.cm
python3 cm_lean_c_fast.py decompress output.cm restored.bin
```
