#!/usr/bin/env python3
"""Package the completed handoff with its evidence; never run a compressor."""

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DEST = HERE / "compression_team_handoff.zip"


def main():
    status = json.loads((ROOT / "experiments/stream_coding/results/main/metadata.json").read_text())["status"]
    if status not in {"completed", "completed_with_failures"}:
        raise SystemExit("Package only after the stream matrix has stopped with a final status.")
    inventory = json.loads((HERE / "handoff_inventory.json").read_text())
    if inventory["pages"] != 27:
        raise SystemExit("Generate the requested 27-slide handoff before packaging.")
    checks = json.loads((HERE / "handoff_checks.json").read_text())
    pdf_hash = hashlib.sha256((HERE / "compression_test_matrix_handoff.pdf").read_bytes()).hexdigest()
    if checks.get("status") != "passed" or checks.get("pdf_pages") != 27 or checks.get("pdf_sha256") != pdf_hash:
        raise SystemExit("Verify the current 27-slide PDF before packaging.")
    candidates = []
    for directory in ("experiments/text_general", "experiments/homegrown", "experiments/stream_coding", "experiments/handoff"):
        for path in (ROOT / directory).rglob("*"):
            if not path.is_file() or path.is_symlink():
                continue
            if "__pycache__" in path.parts or path.suffix in {".pyc", ".zip", ".lock", ".tmp"}:
                continue
            if any(part.startswith("archive_") for part in path.relative_to(ROOT).parts):
                continue
            if path.name.startswith(".") or path.name in {"package_checks.json", "compression_test_matrix_detailed.pdf", "compression_test_matrix_three_slide.pdf"}:
                continue
            candidates.append(path)
    candidates.extend(ROOT / path for path in (
        "compression_project_guidelines.pdf",
        "data/benchmarks/README.md", "data/benchmarks/manifest.csv", "data/benchmarks/sources.json",
        "scripts/fetch_benchmarks.py", "scripts/prepare_benchmarks.py",
    ))
    payloads = {str(path.relative_to(ROOT)): path.read_bytes() for path in sorted(set(candidates))}
    readme = """COMPRESSION EXPERIMENTS — TEAM HANDOFF

Start with the 27-slide PDF in experiments/handoff/. The editable SVG pages,
PNG previews, exact configuration inventory, and generator are beside it.
tested_inputs.csv lists every tested corpus/course input with source provenance
and observed coverage. Per-trial results remain in the linked CSVs/workbooks.

The evidence keeps the repository directory structure:
  experiments/text_general/  — library-codec controls and selectors
  experiments/homegrown/     — completed 60-active-minute handwritten study
  experiments/stream_coding/ — separate streams, arithmetic/rANS, models/headers

Each study README explains its results and links to its raw trials, matrices,
protocol, source snapshots, verification records, and implementation details.
The CSV/JSON records are authoritative; Excel and figures are derived views.
Handwritten candidate entry point: experiments/homegrown/candidate.py.

All reported sizes include headers, models, padding, and raw-fallback tags.
The homegrown hour was accumulated across resumed sessions, not a continuous
wall-clock hour. The stream follow-up is a finite matrix. These studies reuse
validation inputs; they do not constitute a new untouched external holdout.

Benchmark payloads are omitted from this portable evidence bundle. Their source
URLs, hashes, sampling, and preparation are recorded in data/benchmarks/ and
scripts/. The course-provided Samp1–4.bin files must come from the course data.
Read data/benchmarks/README.md before downloading or reproducing experiments.

PACKAGE_MANIFEST.json records SHA-256 and byte length for every bundled file
except itself. The archive includes the code used to generate this package.
"""
    payloads["START_HERE.txt"] = readme.encode("utf-8")
    manifest = {
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "stream_run_status": status,
        "files": {name: {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                  for name, data in sorted(payloads.items())},
    }
    payloads["PACKAGE_MANIFEST.json"] = (json.dumps(manifest, indent=2) + "\n").encode()
    temporary = DEST.with_suffix(".zip.tmp")
    with ZipFile(temporary, "w", compression=ZIP_DEFLATED, compresslevel=6) as archive:
        for name, data in sorted(payloads.items()):
            archive.writestr(name, data)
    with ZipFile(temporary) as archive:
        assert archive.testzip() is None
        assert set(archive.namelist()) == set(payloads)
        for name, data in payloads.items():
            assert archive.read(name) == data, name
    temporary.replace(DEST)
    checks = {
        "archive": str(DEST.relative_to(ROOT)), "files": len(payloads),
        "archive_bytes": DEST.stat().st_size, "uncompressed_bytes": sum(map(len, payloads.values())),
        "sha256": hashlib.sha256(DEST.read_bytes()).hexdigest(),
        "every_member_roundtrip_and_checksum_verified": True,
    }
    (HERE / "package_checks.json").write_text(json.dumps(checks, indent=2) + "\n")
    print(json.dumps(checks, indent=2))


if __name__ == "__main__":
    main()
