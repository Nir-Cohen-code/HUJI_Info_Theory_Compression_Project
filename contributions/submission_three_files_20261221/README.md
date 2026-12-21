# Three-file submission

The current submission folder and root `project.zip` contain exactly:

- `encode.py`: self-contained `encode(data: bytes) -> bytes`.
- `decode.py`: self-contained `decode(encoded: bytes) -> bytes`.
- `lengths.txt`: `16290,21690,60266,34974` followed by a newline.

The project instructions specify `encode.py`; the requested `encode.y` was interpreted as a typo. Neither module imports another project file. Runtime imports are only `array` and `__future__`. The archive stores entries without library compression.

Rebuild and verify with `python3 contributions/submission_three_files_20261221/build.py`. Each encoder process has only encode.py; each decoder process has only decode.py and receives encoded bytes via stdin. The four course streams must match the preserved lean-c reference bytes. Six additional fixtures cover empty, one-byte, all-byte-values, odd random, Unicode and exactly 1 MiB inputs. Verification uses the exact module bytes subsequently checked against the archive members.

This is the same optimized lean-c implementation as the prior five-file package, with the wrappers removed. No model, parameter, primer, arithmetic coder or stream-format changes. Course output is 133,220 bytes total. The existing [three-repeat runtime matrix](../submission_cpython_speed/results.md) reports approximately 1.75× encoding and 1.85× decoding speedup over the original standalone implementation on normal CPython. Packaging checks here are correctness evidence, not a new repeated performance comparison.

`verification.json` records results, timings and hashes; `build.log` records execution. The previous five-file packaging evidence remains unchanged in `../submission_package_20261221/` as historical evidence; use this directory's builder for the current submission.
