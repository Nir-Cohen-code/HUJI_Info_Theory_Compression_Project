#!/usr/bin/env python3
"""Check the preserved original standalone lean-c implementation.

For the current submission, use contributions/submission_three_files_20261221/build.py.

The file is hand-written and self-contained. This script copies it alone
into an empty temporary folder and, in isolated processes, checks that:

* it imports only the allowed standard-library modules;
* every case round-trips, with compression and decompression in separate
  processes that share nothing but the compressed file;
* the course files encode to exactly the same bytes as
  schemes/cm_lean_c.py, the measured codec sagy.cm-lean-c.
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
SUBMISSION = ROOT / "contributions" / "submission_cpython_speed" / "original.py"
ALLOWED = {"__future__", "array", "sys"}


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


def main() -> int:
    """Verify the submission file in isolated processes."""
    src = SUBMISSION.read_text()
    check_imports(src)
    sys.path.insert(0, str(ROOT))
    from schemes import cm_lean_c  # the measured module

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "cm_lean_c.py").write_text(src)
        run = [sys.executable, "-I", "cm_lean_c.py"]
        total = 0
        for name, data in cases():
            (work / "in").write_bytes(data)
            t0 = time.monotonic()
            subprocess.run(run + ["compress", "in", "enc"], cwd=work,
                           check=True)
            t1 = time.monotonic()
            subprocess.run(run + ["decompress", "enc", "dec"], cwd=work,
                           check=True)
            t2 = time.monotonic()
            blob = (work / "enc").read_bytes()
            assert (work / "dec").read_bytes() == data, f"{name}: round trip"
            if name.startswith("Samp"):
                assert blob == cm_lean_c.encode(data), f"{name}: differs"
                total += len(blob)
            print(f"{name:10s} {len(data):6d} -> {len(blob):6d} B  "
                  f"compress {t1 - t0:.2f} s  decompress {t2 - t1:.2f} s")
    print(f"course total {total} B; {SUBMISSION.relative_to(ROOT)} "
          f"matches schemes/cm_lean_c.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
