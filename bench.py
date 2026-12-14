"""Run every scheme on every sample, check lossless roundtrip, print a leaderboard, plot.

    python bench.py               # all schemes x all files in data/samples/
    python bench.py ac lz         # only schemes whose name contains 'ac' or 'lz'
    python bench.py --fresh       # ignore cached results and re-measure everything

Results are cached by (scheme file + lib/ + variant params + sample bytes), so only
schemes you changed are re-run. Output: results/comparison.png, results/results.csv.
"""
import argparse
import csv
import hashlib
import importlib
import json
import pkgutil
import random
import sys
import time
import traceback
from collections import namedtuple
from functools import partial
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SAMPLES = ROOT / "data" / "samples"
RESULTS = ROOT / "results"
CACHE = RESULTS / "cache.json"
LIMIT_S, LIMIT_BYTES = 5.0, 66_000  # course rule: a 66 KB file must encode and decode in < 5 s each
EDGE_CASES = [b"", b"\x00", b"a" * 1000, bytes(range(256)) * 4, random.Random(0).randbytes(4096)]

Scheme = namedtuple("Scheme", "name encode decode reference key")


def sha(*parts: bytes) -> str:
    h = hashlib.sha1()
    for p in parts:
        h.update(p)
    return h.hexdigest()[:16]


def discover(filters):
    """Every schemes/<name>.py (not starting with '_') and each of its VARIANTS."""
    lib_hash = sha(*(p.read_bytes() for p in sorted((ROOT / "lib").glob("*.py")))).encode()
    for m in sorted(pkgutil.iter_modules([str(ROOT / "schemes")]), key=lambda m: m.name):
        if m.name.startswith("_"):
            continue
        try:
            mod = importlib.import_module(f"schemes.{m.name}")
        except Exception:
            print(f"!! cannot import schemes/{m.name}.py\n{traceback.format_exc()}")
            continue
        src = (ROOT / "schemes" / f"{m.name}.py").read_bytes()
        for vname, kw in getattr(mod, "VARIANTS", {"": {}}).items():
            name = f"{m.name}:{vname}" if vname else m.name
            if filters and not any(f in name for f in filters):
                continue
            key = sha(src, lib_hash, repr(sorted(kw.items())).encode())
            yield Scheme(name, partial(mod.encode, **kw), partial(mod.decode, **kw),
                         getattr(mod, "REFERENCE", False), key)


def measure(s, data):
    try:
        t0 = time.perf_counter()
        y = s.encode(data)
        t1 = time.perf_counter()
        z = s.decode(bytes(y))
        t2 = time.perf_counter()
    except Exception as e:
        return dict(size=None, enc=None, dec=None, ok=False, err=f"{type(e).__name__}: {e}")
    ok = z == data
    return dict(size=len(y), enc=t1 - t0, dec=t2 - t1, ok=ok, err=None if ok else "roundtrip mismatch")


def too_slow(r, n):
    return r["ok"] and max(r["enc"], r["dec"]) > LIMIT_S * max(1.0, n / LIMIT_BYTES)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("filters", nargs="*", help="only run schemes whose name contains one of these")
    ap.add_argument("--fresh", action="store_true", help="ignore the cache")
    args = ap.parse_args()

    samples = {p.name: p.read_bytes() for p in sorted(SAMPLES.iterdir())
               if p.is_file() and not p.name.startswith(".")}
    RESULTS.mkdir(exist_ok=True)
    cache = json.loads(CACHE.read_text()) if CACHE.exists() and not args.fresh else {}

    rows = []  # (scheme, {sample: result}, edge_ok)
    for s in discover(args.filters):
        t0, res = time.perf_counter(), {}
        for name, data in samples.items():
            k = f"{s.key}:{sha(data)}"
            if k not in cache:
                cache[k] = measure(s, data)
            res[name] = cache[k]
        k = f"{s.key}:edge"
        if k not in cache:
            cache[k] = all(measure(s, e)["ok"] for e in EDGE_CASES)
        rows.append((s, res, cache[k]))
        print(f"  {s.name:<24} {time.perf_counter() - t0:6.2f}s", flush=True)
        CACHE.write_text(json.dumps(cache))

    report(rows, samples)
    with open(RESULTS / "results.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["scheme", "sample", "original_bytes", "compressed_bytes", "enc_s", "dec_s", "ok"])
        for s, res, _ in rows:
            for name, r in res.items():
                w.writerow([s.name, name, len(samples[name]), r["size"], r["enc"], r["dec"], r["ok"]])
    try:
        from plot import plot
    except ImportError:
        print("\n(matplotlib not installed: skipping plot; run with .venv/bin/python)")
        return
    out = RESULTS / "comparison.png"
    plot(rows, {k: len(v) for k, v in samples.items()}, out)
    print(f"\nplot: {out.relative_to(ROOT)}")


def report(rows, samples):
    """Leaderboard sorted by total compressed bytes (the competition metric)."""
    names = list(samples)
    orig = sum(len(d) for d in samples.values())
    w = [max(8, len(n)) for n in names]

    def total(row):
        res = row[1].values()
        return sum(r["size"] for r in res) if all(r["ok"] for r in res) else None

    rows = sorted(rows, key=lambda r: (total(r) is None, total(r) or 0))
    print("\n" + f"{'scheme':<24}" + "".join(f"{n:>{x}} " for n, x in zip(names, w))
          + f"{'total':>9} {'ratio':>6} {'enc s':>6} {'dec s':>6}  notes")
    for s, res, edge_ok in rows:
        cells = "".join(f"{(r['size'] if r['ok'] else 'FAIL'):>{x}} " for r, x in zip(res.values(), w))
        t = total((s, res))
        ok = [r for r in res.values() if r["ok"]]
        enc = max((r["enc"] for r in ok), default=0)
        dec = max((r["dec"] for r in ok), default=0)
        notes = ["ref"] if s.reference else []
        notes += [] if edge_ok else ["EDGE-CASE FAIL"]
        notes += ["TOO SLOW"] if any(too_slow(r, len(samples[n])) for n, r in res.items()) else []
        notes += sorted({r["err"] for r in res.values() if r["err"]})
        print(f"{s.name:<24}{cells}{(t if t else '-'):>9} {(f'{orig / t:.3f}' if t else '-'):>6} "
              f"{enc:6.2f} {dec:6.2f}  {', '.join(notes)}")


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    main()
