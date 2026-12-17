# Shared matrix framework

The framework separates algorithms, plans, datasets and run evidence. The
earlier experiment modules remain unchanged, preserving the code hashes and
wire formats behind their measurements.

## Available commands

```sh
python3 -m compression_lab --help
python3 -m compression_lab list
python3 -m compression_lab scaffold teammate
python3 -m compression_lab validate benchmarks/plans/teammate.json
python3 -m compression_lab run benchmarks/plans/teammate.json --run-id teammate-001
python3 -m compression_lab run benchmarks/plans/teammate.json --run-id teammate-001 --resume
python3 -m compression_lab report teammate-001
python3 -m compression_lab verify teammate-001
```

If a budget stopped the run, increase the **total cumulative** budget explicitly:

```sh
python3 -m compression_lab run benchmarks/plans/teammate.json --run-id teammate-001 --resume --budget-seconds 1800
```

Resume requires the same resolved plan, code, inputs and environment. It skips
durable completed cells and does not turn a timeout/error into a success.
A budget-interrupted cell has no completed measurement and is retried on
resume; the interruption is recorded in metadata. A partially written journal
tail is rejected, not silently discarded. Preserve the file before explicit
recovery. Timeouts kill the entire worker process group, including decoders.

## Declarative codec registration

Each `benchmarks/codecs/*.json` has `schema_version: 1` and a `codecs` list.
Each entry has `id`, `encode` and `decode` references (`module:function`),
encoder `parameters`, `native_policy`, `mechanisms`, `description`,
`complexity`, and `max_input_bytes`. Optional `assets` lists repository-relative
read-only files to snapshot. Do not store assets outside the declared closure.
Codec IDs permit letters, digits, dots, hyphens and underscores. The scaffold
name must also be a Python identifier because it names a package.

The framework discovers manifests without importing their code. A run resolves
only its selected codecs, rejects forbidden/non-standard imports, follows local
imports and package initializers, and snapshots the resulting sources plus the
framework. Standalone `if __name__ == "__main__"` branches are not run by workers.
Workers import only the frozen snapshot, not mutable live codec source.

All **115 historical algorithm configurations** are registered as `matrix.*`.
The three stable `baseline.*` IDs make comparisons easy without choosing a
particular experiment's internal spelling. The two `example.*` profiles are
onboarding controls, not proposed winners.

## Dataset CSV

Required columns:

```text
path,bytes,sha256,family,split,source_id
```

Optional `id` defaults to `path`. Paths are repository-relative. Extra columns
such as URL, source hash, acquisition date, preparation, offset, license link,
synthetic flag and phase are retained. Record provenance, not just a filename.
Compute `sha256` over the exact prepared input bytes. Every input is checked
before freezing and again in its worker. Inputs are not copied into each run;
retain their hash-matching dataset files in the repository.

All rows in the referenced manifests are validated before plan filtering. This
helps catch leakage elsewhere in the same declared dataset manifest. It cannot
detect an undeclared relationship or guarantee independence from all earlier
studies. Related inputs need consistent source IDs across contributors.

## Plan JSON

A plan fixes the hypothesis before measurements. Example:

```json
{
  "schema_version": 1,
  "id": "my-comparison",
  "purpose": "Does my transform improve the same arithmetic coder?",
  "interpretation": "Development experiment; no fresh-validation claim",
  "datasets": ["experiments/algorithm_matrix/datasets.csv"],
  "where": {"split": ["dev"], "family": ["text", "general"]},
  "codecs": ["baseline.best-size", "my.transform-off", "my.transform-on"],
  "repeats": 1,
  "pairs": [{"parent": "my.transform-off", "candidate": "my.transform-on",
             "reason": "Add only the reversible transform"}],
  "limits": {"cell_timeout_seconds": 180, "budget_seconds": 3600,
             "timing_gate_ms": 5000, "timing_gate_input_bytes": 70000,
             "timing_gate_mode": "combined"}
}
```

Filters support `id`, `family`, `split`, `phase` and `source_id`; values are
lists combined with AND across fields. Repeats are full new measurements, not
cache hits. `combined` tests encode+decode; `each` tests the slower of the two.
The older matrix used the conservative combined limit. State the choice when
comparing with a collaborator who uses separate encode/decode limits.

Included plans:

- `example-ablation.json`: 12 synthetic onboarding cells.
- `baseline-regression.json`: 12 cells, three baselines × four course targets.
- `algorithm-screen.json`: the full 70 × 28 screen, 1,960 cells.
- `finalist-regression.json`: 14 frozen finalists × 48 previously tested files,
  672 cells, explicitly labeled reused validation.

The general runner executes the declared matrix, not an implicit tuner.
Select on development, write/freeze a separate validation plan, and then run it.
Do not change a winner after looking at validation and still call that dataset
untouched. Format-specific codecs should use explicit preconditions/filtered
plans or a lossless generic fallback, not silently skip unsuitable files.

## Result schema and verification

Each run lives at `benchmarks/runs/<unique-run-id>/`:

| File | Meaning |
| --- | --- |
| `manifest.json` | Schema, exact plan/cells, codec definitions/fingerprints, input identities, source hashes, environment |
| `code/` | Actual frozen runtime and declared assets used by isolated workers |
| `metadata.json` | Atomic progress, status, wall time, cumulative budget changes |
| `trials.jsonl` | Append-only per-cell measurements, hashes, verification and errors |
| `coverage.csv` | Every planned cell, including pending, timeout and error states |
| `cohorts.csv` | Complete/partial totals by phase, split, family and codec |
| `paired.csv` | Same-file parent/candidate effects with the reason for the comparison |
| `summary.json`, `report.html` | Audit, coverage, definitions, matrix and feature effects |

Rows identify `run_id`, `cell_id`, `codec_id`, `codec_fingerprint`, `dataset_id`,
`input_sha256`, `input_bytes`, `phase`, `repeat`, source/split/family and the
environment ID. Successful rows include full returned/native lengths and
SHA-256, encode/decode/combined milliseconds, peak RSS in KiB, and independent
verification flags. Failure rows omit sizes; they are never interpreted as
perfect zero-byte compression. Encoder diagnostic details cannot replace the
framework's top-level identity and measurement fields.

Timing includes the complete encoder and returned-stream decoder. Imports,
input reading, native checking and independent verification are outside codec
latency, but within experiment wall time. Memory includes interpreter/imports
through returned decoding. A selector's encoder must time every attempted
candidate. One framework run per checkout obtains the timing lock; separate
checkouts and unrelated processes still need coordination.

The report uses repeat 1 for size totals and all successful repeats for timing.
Empty inputs have no per-bit ratio. Incomplete cohorts are explicitly marked
and cannot support a complete-corpus ranking. `verify` audits frozen sources,
cell/input/codec identities, recorded verification flags and repeated-output
consistency; it does not claim to rerun decoding.

## Historical integration and cross-run comparisons

The existing `legacy-algorithm-matrix-20261217` run imports all 3,220 cells with
their original measurements and source snapshot. The import records the source
journal's hash. It does not fabricate a fresh-returned-process flag: the old
worker verified returned decoding in-process and native decoding independently.
All original data/report files remain in `experiments/algorithm_matrix/`.

```sh
python3 -m compression_lab compare run-a run-b --out benchmarks/comparisons/a-vs-b
```

The comparison uses common input hashes/lengths within each phase/split/family,
keeps algorithm versions distinct and excludes no measurement by pretending it
succeeded. It reports available/common counts and never pools timing across
machines. Imported historical phases stay distinct from new generic matrix
phases; to establish a direct current comparison, rerun a baseline in the same
new plan. Repeated imports of the same completed historical run are refused.
