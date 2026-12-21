# Submission packaging verification

The requested `encoder.py` and `decoder.py` are self-contained. The project PDF actually specifies `encode.py` and `decode.py`, so the ZIP also includes those two thin import wrappers. Additional files are explicitly permitted by the PDF.

The ZIP contains exactly five top-level files: `encoder.py`, `decoder.py`, `encode.py`, `decode.py`, and `lengths.txt`.

Required APIs are callable as `encode(data=...)` and `decode(encoded=...)`, return `bytes`, and work in independent Python processes. Decoder checks run with both encoder modules removed from its directory.

Measured lengths:

```text
16290,21690,60266,34974
```

All four course streams remain byte-identical to the tested optimized lean-c submission. Empty, one-byte, all-byte-values, odd/random, Unicode and exactly 1 MiB fixtures round-trip correctly. These checks verify samples and boundaries, not an exhaustive enumeration of all possible inputs.

Runtime code imports only `array` and `__future__`; wrappers import their local implementation modules. ZIP uses stored entries, not compression. Packaging tools are not part of the submitted runtime.

The existing three-repeat CPython timing evidence is retained in `../submission_cpython_speed/results.md`. Packaging checks are separate and include startup/import/file-pipe overhead.

Full hashes, API checks and times: `verification.json`. Source requirements were read from `compression_project_guidelines.pdf`, also transcribed in `guidelines.txt`.
