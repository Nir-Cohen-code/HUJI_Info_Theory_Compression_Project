"""Run every scheme on every sample, check the roundtrip, report, plot.

Usage::

    python bench.py           # all schemes x all files in the course samples
    python bench.py ac lz     # only schemes whose name contains ac or lz
    python bench.py --fresh   # ignore cached results, re-measure all
    python bench.py --data data/extra/wiki   # another sample folder

Results are cached by (scheme file + lib/ + variant params + sample
bytes), so only schemes you changed are re-run.
Output: a leaderboard, results/comparison.png, results/results.csv
(results/<folder name>/ for a --data folder other than the default).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib
import json
import math
import pkgutil
import random
import time
import traceback
from collections import Counter
from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple, TypedDict

ROOT = Path(__file__).resolve().parent
SAMPLES = ROOT / "data" / "Sample files for publish"
RESULTS = ROOT / "results"
CACHE = RESULTS / "cache.json"
# Course rule: a 66 KB file must encode and decode in < 5 s each.
LIMIT_S, LIMIT_BYTES = 5.0, 66_000
EDGE_CASES = [
    b"",
    b"\x00",
    b"a" * 1000,
    bytes(range(256)) * 4,
    random.Random(0).randbytes(4096),
]


class Scheme(NamedTuple):
    """One scheme variant, ready to run."""

    name: str
    encode: Callable[[bytes], bytes]
    decode: Callable[[bytes], bytes]
    reference: bool
    key: str  # changes whenever the scheme's code or parameters change


class Result(TypedDict):
    """Measurement of one scheme on one sample (size 0 unless ok)."""

    size: int
    enc: float
    dec: float
    ok: bool
    err: str


class Row(NamedTuple):
    """All measurements of one scheme."""

    scheme: Scheme
    results: dict[str, Result]  # by sample name
    edge_ok: bool

    def total(self) -> int | None:
        """Return the summed compressed size, None if any sample failed."""
        res = self.results.values()
        if all(r["ok"] for r in res):
            return sum(r["size"] for r in res)
        return None


def sha(*parts: bytes) -> str:
    """Short hex digest of the concatenated parts."""
    h = hashlib.sha1()
    for p in parts:
        h.update(p)
    return h.hexdigest()[:16]


def discover(filters: list[str]) -> Iterator[Scheme]:
    """Yield every schemes/<name>.py (not '_'-prefixed) and its VARIANTS."""
    lib_files = sorted((ROOT / "lib").glob("*.py"))
    lib_hash = sha(*(p.read_bytes() for p in lib_files)).encode()
    modules = pkgutil.iter_modules([str(ROOT / "schemes")])
    for m in sorted(modules, key=lambda m: m.name):
        if m.name.startswith("_"):
            continue
        try:
            mod = importlib.import_module(f"schemes.{m.name}")
        except Exception:  # noqa: BLE001
            # a broken scheme must not stop the others
            print(f"!! cannot import schemes/{m.name}.py")
            print(traceback.format_exc())
            continue
        src = (ROOT / "schemes" / f"{m.name}.py").read_bytes()
        variants: dict[str, dict[str, Any]] = getattr(
            mod, "VARIANTS", {"": {}}
        )
        for vname, kw in variants.items():
            name = f"{m.name}:{vname}" if vname else m.name
            if filters and not any(f in name for f in filters):
                continue
            params = repr(sorted(kw.items())).encode()
            yield Scheme(
                name=name,
                encode=partial(mod.encode, **kw),
                decode=mod.decode,  # decoders read parameters from the stream
                reference=bool(getattr(mod, "REFERENCE", False)),
                key=sha(src, lib_hash, params),
            )


def measure(s: Scheme, data: bytes) -> Result:
    """Encode, decode and time data; ok only if decoding gives it back."""
    try:
        t0 = time.perf_counter()
        y = s.encode(data)
        t1 = time.perf_counter()
        z = s.decode(bytes(y))
        t2 = time.perf_counter()
    except Exception as e:  # noqa: BLE001
        # any scheme bug is reported as a failure, never a crash
        err = f"{type(e).__name__}: {e}"
        return Result(size=0, enc=0.0, dec=0.0, ok=False, err=err)
    if z != data:
        return Result(size=0, enc=0.0, dec=0.0, ok=False,
                      err="roundtrip mismatch")
    return Result(size=len(y), enc=t1 - t0, dec=t2 - t1, ok=True, err="")


def too_slow(r: Result, n: int) -> bool:
    """Whether r breaks the time limit, scaled up for files over 66 KB."""
    limit = LIMIT_S * max(1.0, n / LIMIT_BYTES)
    return r["ok"] and max(r["enc"], r["dec"]) > limit


def run(filters: list[str], fresh: bool,
        samples: dict[str, bytes]) -> list[Row]:
    """Measure every scheme on every sample, using the cache."""
    cache: dict[str, Any] = {}
    if CACHE.exists() and not fresh:
        cache = json.loads(CACHE.read_text())
    runs: dict[str, Result] = cache.setdefault("runs", {})
    edges: dict[str, bool] = cache.setdefault("edge", {})
    sample_keys = {name: sha(data) for name, data in samples.items()}

    rows: list[Row] = []
    for s in discover(filters):
        t0 = time.perf_counter()
        results: dict[str, Result] = {}
        for name, data in samples.items():
            k = f"{s.key}:{sample_keys[name]}"
            if k not in runs:
                runs[k] = measure(s, data)
            results[name] = runs[k]
        if s.key not in edges:
            edges[s.key] = all(measure(s, e)["ok"] for e in EDGE_CASES)
        rows.append(Row(s, results, edges[s.key]))
        print(f"  {s.name:<24} {time.perf_counter() - t0:6.2f}s",
              flush=True)
        CACHE.write_text(json.dumps(cache))
    return rows


def entropy(data: bytes, k: int) -> float:
    """Empirical H(X_t | previous k bytes) in bits per byte."""
    joint = Counter(data[i - k:i + 1] for i in range(k, len(data)))
    ctx: Counter[bytes] = Counter()
    for s, c in joint.items():
        ctx[s[:k]] += c
    n = sum(joint.values())
    if not n:
        return 0.0
    return -sum(
        c * math.log2(c / ctx[s[:k]]) for s, c in joint.items()
    ) / n


def report_entropy(samples: dict[str, bytes]) -> None:
    """Print each sample's empirical entropies of order 0, 1, 2.

    n*H0/8 is what an ideal order-0 coder would need, in bytes. Higher
    orders look better than they are on small files (fewer samples per
    context), so treat H1, H2 as optimistic.
    """
    print(f"\n{'sample':<24}{'bytes':>9} {'H0':>6} {'H1':>6} {'H2':>6}"
          f" {'n*H0/8':>9}   (bits/byte)")
    for name, data in samples.items():
        h0, h1, h2 = (entropy(data, k) for k in range(3))
        print(f"{name:<24}{len(data):>9} {h0:6.3f} {h1:6.3f} {h2:6.3f}"
              f" {len(data) * h0 / 8:>9.0f}")


def notes(row: Row, samples: dict[str, bytes]) -> str:
    """Build the flags for the leaderboard's last column."""
    out = ["ref"] if row.scheme.reference else []
    if not row.edge_ok:
        out.append("EDGE-CASE FAIL")
    if any(too_slow(r, len(samples[n])) for n, r in row.results.items()):
        out.append("TOO SLOW")
    out += sorted({r["err"] for r in row.results.values() if r["err"]})
    return ", ".join(out)


def cell(r: Result) -> str:
    """Leaderboard cell: compressed size, or FAIL."""
    return str(r["size"]) if r["ok"] else "FAIL"


def report(rows: list[Row], samples: dict[str, bytes]) -> None:
    """Print a leaderboard sorted by total compressed bytes."""
    orig = sum(len(d) for d in samples.values())
    widths = {n: max(8, len(n)) for n in samples}
    rows = sorted(rows, key=lambda r: (r.total() is None, r.total() or 0))

    header = "".join(f"{n:>{w}} " for n, w in widths.items())
    print(f"\n{'scheme':<24}{header}"
          f"{'total':>9} {'ratio':>6} {'enc s':>6} {'dec s':>6}  notes")
    for row in rows:
        cells = "".join(
            f"{cell(row.results[n]):>{w}} " for n, w in widths.items()
        )
        total = row.total()
        ratio = f"{orig / total:.3f}" if total else "-"
        ok = [r for r in row.results.values() if r["ok"]]
        enc = max((r["enc"] for r in ok), default=0.0)
        dec = max((r["dec"] for r in ok), default=0.0)
        print(f"{row.scheme.name:<24}{cells}{total or '-':>9} {ratio:>6} "
              f"{enc:6.2f} {dec:6.2f}  {notes(row, samples)}")


def write_csv(rows: list[Row], samples: dict[str, bytes],
              out: Path) -> None:
    """Write every measurement to out/results.csv."""
    with open(out / "results.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["scheme", "sample", "original_bytes",
                    "compressed_bytes", "enc_s", "dec_s", "ok"])
        for row in rows:
            for name, r in row.results.items():
                w.writerow([row.scheme.name, name, len(samples[name]),
                            r["size"], r["enc"], r["dec"], r["ok"]])


def main() -> None:
    """Parse arguments, run the benchmark and write all outputs."""
    ap = argparse.ArgumentParser()
    ap.add_argument("filters", nargs="*",
                    help="only run schemes whose name contains one of these")
    ap.add_argument("--fresh", action="store_true", help="ignore the cache")
    ap.add_argument("--data", type=Path, default=SAMPLES,
                    help="sample folder (default: data/samples)")
    args = ap.parse_args()
    filters: list[str] = args.filters
    fresh: bool = args.fresh
    data: Path = args.data.resolve()

    samples = {
        p.name: p.read_bytes() for p in sorted(data.iterdir())
        if p.is_file() and not p.name.startswith(".")
    }
    out_dir = RESULTS if data == SAMPLES else RESULTS / data.name
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = run(filters, fresh, samples)
    report_entropy(samples)
    report(rows, samples)
    write_csv(rows, samples, out_dir)
    try:
        from plot import plot  # optional: only the plot needs matplotlib
    except ImportError:
        print("\n(matplotlib not installed: skipping plot; "
              "run with .venv/bin/python)")
        return
    out = out_dir / "comparison.png"
    plot(rows, {k: len(v) for k, v in samples.items()}, out, LIMIT_S)
    print(f"\nplot: {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
