# Lossless compression project

```
python3 -m venv .venv && .venv/bin/pip install matplotlib   # once; only the plot needs it
.venv/bin/pip install pyright flake8 flake8-docstrings pep8-naming ruff   # checkers
.venv/bin/python bench.py            # all schemes x all samples -> table + results/comparison.png
.venv/bin/python bench.py ac         # only schemes whose name contains "ac"
.venv/bin/python bench.py --fresh    # ignore the cache
```

- `data/samples/` holds the test files. Drop any file in and the next run picks it up.
- `lib/` holds shared building blocks: `bitio` (bits <-> bytes, length header), `arith` (arithmetic coder + adaptive counts and bit models), `orderk` (order-k byte model), `image` (LOCO-style grayscale image model), `binarith` (binary coder + integer squash/stretch for bitwise models), `textprep` (reversible token + capital transform) and `prior` (shipped priming text and the constant `.mat` header).
- `schemes/universal.py` is the submission candidate. It tries every method and keeps the shortest, with a 1-byte method header.
- `schemes/` has one file per compressor. Bench picks up every file automatically (files starting with `_` are skipped).
  `ppm` (PPMd-style) and `cm` (bitwise context mixing) implement the recommendations of the text survey (§13); their variants switch its features on one at a time.

Code style: PEP 8/257, full type hints, max 79 chars. Must pass with zero findings:

```
.venv/bin/pyright && .venv/bin/flake8 && .venv/bin/ruff check .
```

## Adding a scheme

```python
# schemes/my_idea.py
from lib.bitio import put_varint, get_varint

VARIANTS  = {"a": dict(k=1), "b": dict(k=2)}   # optional: each variant is its own point on the plot
REFERENCE = False                              # optional: True = comparison only, never shipped

def encode(data: bytes, k=1) -> bytes: ...
def decode(blob: bytes, k=1) -> bytes: ...
```

Each scheme must ship as-is as the submission, so it has to follow these rules:
- **Standard library only.** No numpy etc. The code should run on Python 3.8+.
- **Shared code goes in `lib/`** and is imported as `from lib.x import ...`. Never import from another scheme: the cache only watches a scheme's own file plus `lib/`.
- **`decode` sees only the bytes.** Put every length, table and parameter in the output. Keep no module-level state between calls, because grading decodes in a fresh process.
- **Must work for any input of 0 to 2^20 bytes**, and encode/decode of a 66 KB file must take < 5 s each.
  Bench checks the roundtrip on every sample plus edge cases, and marks `TOO SLOW`.
