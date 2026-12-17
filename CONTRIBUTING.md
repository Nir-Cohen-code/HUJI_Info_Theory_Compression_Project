# Adding algorithms and experiments

Start from the shared `master`. Keep algorithm code, registrations, plans and
run directories under your own names so contributions merge without editing
the same result files.

```sh
git switch master
git pull --ff-only
git switch -c collab/yourname-idea
python3 -m compression_lab scaffold yourname
```

The scaffold creates:

- `contributions/yourname/codec.py`: working handwritten RLE example.
- `benchmarks/codecs/yourname.json`: two independently registered variants.
- `benchmarks/plans/yourname.json`: a matched feature-on/feature-off test.

Replace the RLE example with your hypothesis. Explain each mechanism, why it
could improve compression, and which parent comparison isolates its value.
Change algorithms before sweeping parameters. A stage count is not an excuse
to hide a complicated algorithm.

## Codec contract

```python
from compression_lab.api import Encoded

def encode(data: bytes, feature: bool = True) -> Encoded:
    native = ...       # Complete native stream, even if larger than the input.
    returned = ...     # Native or a complete raw fallback with its own tag.
    return Encoded(returned, native, {"optional_diagnostic": 123})

def decode(blob: bytes) -> bytes:
    ...                # Reconstruct using only these bytes and fixed code.
```

Encoder parameters come from the manifest. **No parameters are passed to the
decoder.** Encode any variable state, format choice, dictionary, length or
parameter that the decoder needs. A module-level cache or a source filename
cannot supply reconstruction data. Every byte of both complete streams counts.

If an existing compressor returns `bytes` and has no fallback, register
`"native_policy": "no_fallback"`; its returned bytes are also its native stream.
If it has a fallback, expose the pre-fallback stream with `Encoded` and use
`"native_policy": "explicit"`. A complete selector can expose its chosen
native stream; record that scope accurately and test its component codecs
separately. Do not claim verification of rejected internal candidates that the
adapter does not expose.

Use standard-library utilities and handwritten algorithms. Compression
libraries, external compressors and dynamically loaded backends are not
allowed. The framework checks local import dependencies before executing a
plan. The static policy check is review assistance, **not a sandbox for
untrusted code**. Declare any required read-only assets in `assets`; they are
copied and hashed with the runtime. Fixed dictionaries/priors must be explained
and accounted for under the agreed experiment rules.

## Test and record

1. Add your codec variants in your registration file. IDs must be unique.
2. Add hash-recorded datasets in your own CSV, or reuse an existing manifest.
   Assign the same `source_id` to related crops, frames or excerpts and keep
   them in one split. The loader rejects source/hash leakage across splits.
3. Make a separate plan with your hypothesis, interpretation, fixed settings,
   baselines and explicit paired comparisons. Keep development and validation
   decisions separate. The runner does not automatically tune or promote a
   codec based on validation results.
4. Validate, run, and inspect coverage and failure rows:

   ```sh
   python3 -m unittest discover -s tests -v
   python3 -m compression_lab validate benchmarks/plans/yourname.json
   python3 -m compression_lab run benchmarks/plans/yourname.json --run-id yourname-idea-001
   python3 -m compression_lab verify yourname-idea-001
   ```

5. Commit your source, plan, dataset provenance and complete run directory.
   Do not change committed evidence or manually replace failed measurements.
   For a fix, use a new codec version/run ID and compare the new results.

The scaffold uses synthetic fixtures to check integration. Before making a
compression claim, add real inputs of the relevant types, empty/tiny/random
cases, and maximum-size cases appropriate to the algorithm. Test with and
without each retained feature. Include a current baseline on the identical
inputs. Do not run a different benchmark concurrently on the same machine;
the lock only coordinates this framework within one checkout.

## Bring results together

```sh
python3 -m compression_lab compare yourname-idea-001 teammate-idea-001 --out benchmarks/comparisons/idea-001
```

This uses the intersection of input SHA-256/length within each phase, split and
file family. It keeps codec fingerprints separate, reports common-file counts,
and does not average timings across machines. A zero-file intersection has no
compression ratio. Inspect individual coverage reports: an intersection is not
proof that all planned inputs passed.

Push the contribution branch and merge it into `master` after reviewing the
codec, validation, comparisons and limitations. There is no need to concatenate
JSONL files or modify a central results table. Run IDs should begin with your
name and end with a date/sequence. If a teammate used the same run ID, rename
their run by rerunning/exporting it with a unique ID, not by silently merging
different journals.

## Existing `collab/sagy` work

The collaborator branch remains independent; its code has not been silently
promoted as a new winner. Its `schemes/<name>.py` interface already fits this
framework when the decoder reads its parameters from the stream:

```json
{
  "id": "sagy.huffman",
  "encode": "schemes.huffman:encode",
  "decode": "schemes.huffman:decode",
  "parameters": {},
  "native_policy": "no_fallback",
  "mechanisms": ["canonical_huffman"],
  "description": "Static canonical Huffman with transmitted lengths",
  "complexity": "Low to medium",
  "max_input_bytes": 1048576
}
```

After bringing `master` into that branch and retaining its `schemes/` and `lib/`
files, copy `benchmarks/examples/sagy-huffman.json` into
`benchmarks/codecs/sagy.json`. Add its ID and a baseline to a new plan. The
framework follows and snapshots `lib/` dependencies automatically. Resolve any
README conflict by retaining the shared framework instructions and the
collaborator's algorithm documentation. Other scheme variants become separate
manifest entries with their encoder parameters and removal comparisons.

The older `bench.py` binds the same parameters to encoder and decoder. The new
runner deliberately does not: variants relying on untransmitted parameters
will fail and need a self-contained stream. `schemes/ref_stdlib.py` is a library
reference and must not be registered as an eligible handwritten candidate.
Old comparison CSVs do not prove native/fresh decoding; retain them as labeled
historical evidence or remeasure through the shared runner.

The actual Huffman implementation from collaborator commit `0822aa2` passed
all ten interface checks (four course files and six synthetic fixtures). Its
frozen code and results are in
[`sagy-interface-20261217`](benchmarks/runs/sagy-interface-20261217/report.html).
This verifies interoperability, not all collaborator algorithms. Reproduce it
without merging the branch using a fresh run ID:

```sh
python3 scripts/check_collaborator_interface.py --ref origin/collab/sagy --run-id yourname-sagy-interface-002
```
