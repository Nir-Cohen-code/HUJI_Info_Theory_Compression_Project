# Working on this compression project

- Use `master` as the shared integration base. Keep contributor work on separate
  branches; do not merge another collaborator's unreviewed algorithm as a new
  winner. Read `CONTRIBUTING.md` and `benchmarks/README.md` before adding tests.
- The default best-size implementation is `compression_lab.codec.encode`.
  Baseline choices and limitations are in `benchmarks/baselines.json`. A new
  result does not automatically replace a baseline.
- Compression/decompression must be handwritten; no compression libraries or
  external compressor backends. Ordinary standard-library utilities are fine.
- Add codecs/plans as separate manifests and use a unique contributor-prefixed
  run ID. Prefer the shared runner to another ad hoc benchmark script.
- Preserve recorded historical experiment modules and result files. Their
  hashes identify measured code. Extend through adapters or a new module;
  a changed algorithm gets a new run, not rewritten evidence.
- Decoder input is encoded bytes only. Count every header/model/dictionary byte,
  verify native output before fallback, and independently decode streams.
- Keep related sources in one split. Label reused validation honestly. Compare
  matched files and explain each retained stage with a removal/control test.
- Run `python3 -m unittest discover -s tests -v` for framework changes, then the
  relevant integration plan. Do not rerun the full historical matrix for a
  framework-only change without a specific measurement reason.
- Before publishing, verify run audits and staged dataset/source bytes. Report
  missing cells, failures, runtime limits and the exact branch/commit pushed.
