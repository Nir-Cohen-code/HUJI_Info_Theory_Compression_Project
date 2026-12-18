# Context-mixing component isolation

This study measures mechanisms, internal steps and declared interactions. It
uses no importance cutoff, does not discard zero or negative effects, and does
not promote or simplify the baseline automatically.

The reference is the collaborator's `schemes/cm.py` at commit `a5fe2ba`.
Its runtime source and earlier measurements remain unchanged. The new
`codec.py` has independent switches and a constant 12-byte configuration
header. With all switches off, the remainder is byte-for-byte identical to the
original `cm-all` stream. The original `cm-orders` and all eight combinations
of the original text-context/transform/priming settings are checked as well.

## Registered work

- **62 switches**, each tested against the same full-model control.
- **81 distinct instrumented configurations**, including interaction cells and
  the simplified `orders` configuration.
- Three untouched controls: `sagy.cm-all`, `sagy.cm-orders`, and our
  `baseline.best-size`.
- **20 fixed inputs**: four course targets; two each of wiki, sensor, GeoTIFF,
  grayscale-image, speech and video inputs; two source-code and two literature
  inputs. These are reused, not fresh validation.
- **1,680 main cells**: all 84 configurations on every input. No size/runtime
  screening removes candidates from this matrix.
- **120 additional timing cells**: ten major configurations on four course
  files, three repetitions each.

The input selection is deterministic and recorded in
`benchmarks/datasets/cm-isolation.csv`. It uses sorted IDs within each original
source category, not observed performance. The per-run 12-hour execution ceiling
is a stopping guard, not an expected duration or a license to label an unfinished
run complete. A budget stop can be resumed explicitly with a larger cumulative
budget.

## What is isolated

`inventory.json` records every switch, its question and its comparison category.
`options.py` fixes the wire-format bit assigned to each switch.

| Component | Internal comparisons |
| --- | --- |
| Text transformation | Tokens vs capitals; markup, word and suffix tokens; token order; occurrence threshold; text detector |
| Priming | Text/XML vs MAT-header primer; transformed vs original primer; counter, weight, calibration and match-confidence learning; retained history |
| Context prediction | Each order 0–6; whole byte-context group; word, word-pair and punctuation experts; case folding; current-byte prefix; table sharing/banks; adaptive rates and caps |
| Match prediction | Entire predictor; length-conditioned vs global confidence; confidence learning; continuation vs repeated search; recent vs first match; prefix guard and wrong-bit cancellation |
| Mixer | Learning vs fixed weights; normalized equal log-odds vs arithmetic probability mean; global vs context-specific weights; prefix and match-active context; gradient magnitude |
| Calibration | Entire adaptive probability map (APM); learning; previous-byte context; interpolation; blending; initialization; single-bucket vs weighted two-bucket updates |
| Coding | Model-driven arithmetic vs direct bit storage; approximate vs exact interval multiplication; one-byte vs four-byte termination; probability resolution; bit order |

The original token selection is held fixed when removing selected categories or
capitalization, so remaining token codes are not reallocated as a side effect.
Selection work remains in those timings. Removing the whole transform bypasses
selection. Disabled mechanisms can retain common initialization/allocation in
this instrumented engine; measured timing and memory are prototype effects,
not claims for an optimized stripped implementation.

Table partitioning keeps the same allocated 2^23 entries, divided into 16 banks.
Only active model banks are used; this changes both sharing and available capacity
per expert. It is a specified architectural alternative, not a perfect isolated
estimate of collision cost.

## Interactions

The full 2^62 combination space is not tested. Four declared factorial groups
cover particularly coupled decisions:

1. Tokens × capitals × text contexts × priming: all 16 combinations.
2. Match predictor × weight learning × calibration: all eight combinations.
3. Match-prefix guard × wrong-bit cancellation: all four combinations.
4. Calibration interpolation × calibration learning: all four combinations.

A one-at-a-time effect is conditional on the rest of the full model. It is not
an independent additive contribution. The report explicitly shows the change in
one component's effect when another component is removed. Every background
setting in each factorial is retained.

## Required steps and accounting

A valid decoder still needs lengths, flags, token mappings, probability bounds,
synchronized state updates and arithmetic renormalization/termination. Deleting
those without a replacement would test a broken codec, not compression value.
Their byte costs, replacement algorithms and independent primitive correctness
checks are recorded. The arithmetic-versus-direct-bit control still runs the
same predictors; it isolates coding, not a faster no-model implementation.

Every measured stream includes its header and payload; there is no raw fallback
in these isolation configurations. The constant 12-byte experiment envelope
cancels in paired isolation differences. Untouched controls retain their own
framing and reveal the instrumentation overhead. Fixed primer and token literals
are shared code assets, not charged again per file. Their usage and transmitted
code-table overhead are reported separately, rather than pretending prior
knowledge has no implementation cost.

## Reproduce and read results

```sh
python3 -m contributions.cm_isolation.prepare
python3 -m contributions.cm_isolation.selfcheck
python3 -m compression_lab validate benchmarks/plans/cm-isolation.json
python3 -m compression_lab run benchmarks/plans/cm-isolation.json --run-id cm-isolation-20261218-001
python3 -m compression_lab run benchmarks/plans/cm-isolation-timing.json --run-id cm-isolation-timing-20261218-001
python3 -m contributions.cm_isolation.report
```

Use new run IDs for changed code or new repetitions. Existing run IDs are
immutable; `--resume` requires matching code, plan, inputs and environment.

The focused report is `results/report.html`. It contains every comparison,
including exact zeros and regressions, with links to:

- `effects.csv`: conditional effects for all inputs and each source category.
- `per_file.csv`: each file's exact lengths, bytes saved, bits saved per original
  bit, timing, memory, header and payload costs, transform and primer usage.
- `interactions.csv`: all factorial difference-of-differences by source category.
- `timing_repeats.csv`: the three paired timing repetitions.
- `configurations.csv`: absolute compressed sizes and explicit coverage.

Positive **bytes saved by full** means retaining the component produces a
smaller file. Extra bits saved per original bit is `(changed bytes − full bytes)
/ original bytes`; higher is better for the retained component. Negative values
favor the changed configuration. These are observed effects on the chosen files,
not distribution-free expected savings. Runtime differences from single main
cells are noisy; repeated timings are reported separately. Nothing is declared
negligible or removed by this analysis.
