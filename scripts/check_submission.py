#!/usr/bin/env python3
"""Check a preserved collaborator standalone variant.

The official package is checked by contributions/submission_three_files_20261221/build.py.

    python3 scripts/check_submission.py [VARIANT]

VARIANT is one of VARIANTS below (default cm_lean_c). The file is copied
alone into an empty temporary folder and, in isolated processes, checked:

* it imports only the allowed standard-library modules;
* every case round-trips, with compression and decompression in separate
  processes that share nothing but the compressed file;
* on the course files its arithmetic-coded body is exactly that of the
  measured configuration of schemes/cm_lean.py (for cm_lean_c, also of
  schemes/cm_lean_c.py, sagy.cm-lean-c).
"""
from __future__ import annotations

import ast
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ALLOWED = {"__future__", "array", "operator", "sys"}
LEAN = {"text": ["word"], "tokens": False, "caps": False, "limit": 15}
VARIANTS = {  # file name -> schemes.cm_lean parameters (sagy-lean-*.json)
    "cm_lean_c": {**LEAN, "orders": [1, 2, 3, 4]},
    "cm_lean_d": {**LEAN, "orders": [1, 2, 3]},
    "cm_lean_d_noapm": {**LEAN, "orders": [1, 2, 3], "apm": False},
    "cm_lean_d_o12_noapm": {**LEAN, "orders": [1, 2], "apm": False},
}


def check_imports(src: str) -> None:
    """Fail on any import outside ALLOWED."""
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Import):
            mods = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            mods = [node.module or ""]
        else:
            continue
        bad = {m.split(".")[0] for m in mods} - ALLOWED
        assert not bad, f"import outside the allowed set: {bad}"


def cases() -> list[tuple[str, bytes]]:
    """Course files plus edge cases."""
    samples = ROOT / "data" / "Sample files for publish"
    rng = random.Random(20261221)
    out = [(f"Samp{i}", (samples / f"Samp{i}.bin").read_bytes())
           for i in range(1, 5)]
    out += [("empty", b""), ("one", b"\x00"), ("all_bytes", bytes(range(256))),
            ("text_short", b"Hello, World! " * 10),
            ("random_4k", rng.randbytes(4096)),
            ("zeros_64k", bytes(65536))]
    return out


def reference_body(name: str, data: bytes) -> bytes:
    """Arithmetic-coded body of the measured configuration for data."""
    sys.path.insert(0, str(ROOT))
    from lib.bitio import get_varint
    from schemes import cm_lean
    blob = cm_lean.encode(data, **VARIANTS[name])
    _, pos = get_varint(blob)
    body = blob[pos + 7:]  # 5 configuration bytes + empty transform table
    if name == "cm_lean_c":
        from schemes import cm_lean_c
        ref = cm_lean_c.encode(data)
        assert ref[get_varint(ref)[1] + 1:] == body
    return body


def main() -> int:
    """Verify the submission file in isolated processes."""
    name = sys.argv[1] if len(sys.argv) > 1 else "cm_lean_c"
    assert name in VARIANTS, f"unknown variant {name}; one of {list(VARIANTS)}"
    submission = ROOT / "contributions" / "sagy_standalone_20261221" / f"{name}.py"
    src = submission.read_text()
    check_imports(src)
    sys.path.insert(0, str(ROOT))
    from lib.bitio import get_varint

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / f"{name}.py").write_text(src)
        run = [sys.executable, "-I", f"{name}.py"]
        total = 0
        for case, data in cases():
            (work / "in").write_bytes(data)
            t0 = time.monotonic()
            subprocess.run(run + ["compress", "in", "enc"], cwd=work,
                           check=True)
            t1 = time.monotonic()
            subprocess.run(run + ["decompress", "enc", "dec"], cwd=work,
                           check=True)
            t2 = time.monotonic()
            blob = (work / "enc").read_bytes()
            assert (work / "dec").read_bytes() == data, f"{case}: round trip"
            if case.startswith("Samp"):
                _, pos = get_varint(blob)
                assert blob[pos + 1:] == reference_body(name, data), \
                    f"{name}: differs from the measured codec"
                total += len(blob)
            print(f"{case:10s} {len(data):6d} -> {len(blob):6d} B  "
                  f"compress {t1 - t0:.2f} s  decompress {t2 - t1:.2f} s")
    print(f"course total {total} B; {submission.relative_to(ROOT)} "
          f"matches the measured codec")
    return 0


if __name__ == "__main__":
    sys.exit(main())
