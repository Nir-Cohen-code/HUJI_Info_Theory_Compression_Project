#!/usr/bin/env python3
"""Prepare byte-preserving, course-sized inputs from downloaded benchmark files.

Run from anywhere; paths default to this repository's data/benchmarks directory.
Only the Python standard library is required. Original benchmark files are never
changed. Existing generated files must already contain the expected bytes.
"""

import argparse
import csv
import hashlib
import io
import json
from collections import defaultdict
from pathlib import Path, PurePosixPath


MAX_BYTES = 1 << 20
SAMPLE_BYTES = 65_728
VARIANTS = ("originals", "project", "sample_size")
FIELDS = (
    "path", "corpus", "variant", "bytes", "sha256", "source_path",
    "source_offset", "download_url", "source_page",
)


def reject_symlinks(path):
    for part in (path, *path.parents):
        if part.is_symlink():
            raise ValueError(f"Symlinks are not supported: {part}")


def safe_path(root, relative):
    relative = PurePosixPath(relative)
    if relative.is_absolute() or ".." in relative.parts or not relative.parts:
        raise ValueError(f"Unsafe relative path: {relative}")
    path = root.joinpath(*relative.parts)
    reject_symlinks(path)
    return path


def inventory(root, variant):
    directory = safe_path(root, variant)
    if not directory.exists():
        return []
    if not directory.is_dir():
        raise ValueError(f"Expected a directory: {directory}")
    files = []
    for path in sorted(directory.rglob("*")):
        reject_symlinks(path)
        if path.is_file():
            files.append(path)
        elif not path.is_dir():
            raise ValueError(f"Unsupported filesystem entry: {path}")
    return files


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(MAX_BYTES), b""):
            result.update(block)
    return result.hexdigest()


def write_unchanged(path, content):
    """Create a file, or accept an identical file; never overwrite a conflict."""
    reject_symlinks(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as stream:
            stream.write(content)
    except FileExistsError:
        if not path.is_file() or path.read_bytes() != content:
            raise ValueError(f"Existing file differs; refusing to overwrite: {path}")


def sources(root):
    with safe_path(root, "sources.json").open(encoding="utf-8") as stream:
        entries = json.load(stream)["corpora"]
    result = {}
    for entry in entries:
        name = entry["id"]
        if not name or name in (".", "..") or "/" in name or "\\" in name:
            raise ValueError(f"Invalid corpus ID: {name!r}")
        if name in result:
            raise ValueError(f"Duplicate corpus ID: {name}")
        # Access these now so incomplete provenance fails before any file writes.
        entry["download_url"], entry["source_page"]
        result[name] = entry
    return result


def check_originals(root, catalog):
    """Require the complete, exact file inventory declared by the distributor."""
    expected = {}
    for corpus, entry in catalog.items():
        files = entry["files"]
        if (len(files) != entry["expected_files"]
                or sum(file["bytes"] for file in files) != entry["expected_total_bytes"]):
            raise ValueError(f"Inconsistent catalog counts: {corpus}")
        for file in files:
            name = file["path"]
            if (not name or name in (".", "..") or PurePosixPath(name).name != name
                    or "\\" in name or file["bytes"] < 0):
                raise ValueError(f"Invalid catalog file: {name!r}")
            path = safe_path(root, f"originals/{corpus}/{name}")
            if path in expected:
                raise ValueError(f"Duplicate original in catalog: {path}")
            expected[path] = file["bytes"]
    actual = inventory(root, "originals")
    missing, extra = set(expected) - set(actual), set(actual) - set(expected)
    if missing or extra:
        raise ValueError(f"Original inventory differs from catalog: "
                         f"missing={sorted(map(str, missing))}, extra={sorted(map(str, extra))}")
    if not actual:
        raise ValueError("No originals found; download and extract the corpora first")
    for path in actual:
        if path.stat().st_size != expected[path]:
            raise ValueError(f"Original size differs from catalog: {path}")
    return actual


def check_file_list(root, rows):
    recorded = [row["path"] for row in rows]
    if len(recorded) != len(set(recorded)):
        raise ValueError("Duplicate paths in manifest")
    actual = {
        path.relative_to(root).as_posix()
        for variant in VARIANTS for path in inventory(root, variant)
    }
    missing, extra = set(recorded) - actual, actual - set(recorded)
    if missing or extra:
        raise ValueError(f"File inventory mismatch: missing={sorted(missing)}, "
                         f"unrecorded={sorted(extra)}")


def report(rows):
    for variant in VARIANTS:
        subset = [row for row in rows if row["variant"] == variant]
        size = sum(int(row["bytes"]) for row in subset)
        print(f"{variant}: {len(subset)} files, {size:,} bytes")
    groups = defaultdict(list)
    for row in rows:
        if row["variant"] == "originals":
            groups[row["sha256"]].append(row["path"])
    duplicates = [paths for paths in groups.values() if len(paths) > 1]
    print(f"Duplicate-content groups among originals: {len(duplicates)}")
    for paths in duplicates:
        print("  " + " = ".join(paths))


def build(root):
    catalog = sources(root)
    originals = check_originals(root, catalog)
    rows = []
    for original in originals:
        relative = original.relative_to(root / "originals")
        if len(relative.parts) < 2 or relative.parts[0] not in catalog:
            raise ValueError(f"Original has no corpus entry in sources.json: {original}")
        corpus = relative.parts[0]
        source = original.relative_to(root).as_posix()
        size = original.stat().st_size

        def add_row(path, variant, length, checksum, offset):
            rows.append({
                "path": path, "corpus": corpus, "variant": variant,
                "bytes": length, "sha256": checksum, "source_path": source,
                "source_offset": offset,
                "download_url": catalog[corpus]["download_url"],
                "source_page": catalog[corpus]["source_page"],
            })

        def emit(relative_output, variant, content, offset):
            output = f"{variant}/{relative_output.as_posix()}"
            write_unchanged(safe_path(root, output), content)
            add_row(output, variant, len(content), hashlib.sha256(content).hexdigest(), offset)

        add_row(source, "originals", size, digest(original), 0)
        with original.open("rb") as stream:
            if size <= MAX_BYTES:
                emit(relative, "project", stream.read(), 0)
            else:
                offset = 0
                for number, content in enumerate(iter(lambda: stream.read(MAX_BYTES), b"")):
                    filename = f"{relative.name}.part{number:04d}.bin"
                    emit(relative.with_name(filename), "project", content, offset)
                    offset += len(content)
            if size >= SAMPLE_BYTES:
                for offset in sorted({0, (size - SAMPLE_BYTES) // 2, size - SAMPLE_BYTES}):
                    stream.seek(offset)
                    filename = f"{relative.name}.offset{offset:010d}.bin"
                    emit(relative.with_name(filename), "sample_size", stream.read(SAMPLE_BYTES), offset)

    check_file_list(root, rows)
    rows.sort(key=lambda row: row["path"])
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    write_unchanged(safe_path(root, "manifest.csv"), output.getvalue().encode("utf-8"))
    report(rows)
    print(f"Wrote {root / 'manifest.csv'}")


def verify(root):
    catalog = sources(root)
    check_originals(root, catalog)
    with safe_path(root, "manifest.csv").open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != list(FIELDS):
            raise ValueError("Unexpected manifest columns")
        rows = list(reader)
    if not rows:
        raise ValueError("Empty manifest")
    check_file_list(root, rows)
    originals = {row["path"]: row for row in rows if row["variant"] == "originals"}
    derived = defaultdict(list)
    for row in rows:
        variant, corpus = row["variant"], row["corpus"]
        if variant not in VARIANTS or corpus not in catalog:
            raise ValueError(f"Unknown variant/corpus in manifest: {row['path']}")
        parts = PurePosixPath(row["path"]).parts
        if len(parts) < 3 or parts[:2] != (variant, corpus):
            raise ValueError(f"Path does not match variant/corpus: {row['path']}")
        path = safe_path(root, row["path"])
        size, offset = int(row["bytes"]), int(row["source_offset"])
        if size < 0 or offset < 0 or path.stat().st_size != size:
            raise ValueError(f"Size or offset mismatch: {path}")
        if digest(path) != row["sha256"]:
            raise ValueError(f"SHA-256 mismatch: {path}")
        if variant == "project" and size > MAX_BYTES:
            raise ValueError(f"Project input exceeds 1 MiB: {path}")
        if variant == "sample_size" and size != SAMPLE_BYTES:
            raise ValueError(f"Sample input is not {SAMPLE_BYTES} bytes: {path}")
        for field in ("download_url", "source_page"):
            if row[field] != catalog[corpus][field]:
                raise ValueError(f"Provenance mismatch for {path}: {field}")
        if row["source_path"] not in originals:
            raise ValueError(f"Unrecorded original: {row['source_path']}")
        original_row = originals[row["source_path"]]
        if original_row["corpus"] != corpus:
            raise ValueError(f"Source corpus mismatch: {path}")
        if variant == "originals":
            if row["path"] != row["source_path"] or offset != 0:
                raise ValueError(f"Invalid original reference: {path}")
            continue
        original = safe_path(root, row["source_path"])
        if offset + size > original.stat().st_size:
            raise ValueError(f"Source slice exceeds original: {path}")
        with original.open("rb") as stream:
            stream.seek(offset)
            if stream.read(size) != path.read_bytes():
                raise ValueError(f"Bytes differ from source slice: {path}")
        derived[(row["source_path"], variant)].append((offset, size))
    for source, row in originals.items():
        size = int(row["bytes"])
        expected_blocks = [(offset, min(MAX_BYTES, size - offset))
                           for offset in range(0, size, MAX_BYTES)] or [(0, 0)]
        if sorted(derived[(source, "project")]) != expected_blocks:
            raise ValueError(f"Project blocks do not completely cover original: {source}")
        offsets = sorted({0, (size - SAMPLE_BYTES) // 2, size - SAMPLE_BYTES}) if size >= SAMPLE_BYTES else []
        expected_samples = [(offset, SAMPLE_BYTES) for offset in offsets]
        if sorted(derived[(source, "sample_size")]) != expected_samples:
            raise ValueError(f"Sample offsets do not match beginning/middle/end: {source}")
    report(rows)
    print("Verified catalog inventory, file sizes, SHA-256 hashes, source slices, "
          "complete project coverage, and sample offsets.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path,
                        default=Path(__file__).resolve().parents[1] / "data" / "benchmarks",
                        help="Benchmark directory containing originals/ and sources.json")
    parser.add_argument("--verify", action="store_true", help="Verify an existing manifest without writing")
    args = parser.parse_args()
    root = args.root.expanduser().absolute()
    reject_symlinks(root)
    try:
        (verify if args.verify else build)(root)
    except (OSError, ValueError, KeyError, csv.Error) as error:
        parser.exit(1, f"Error: {error}\n")


if __name__ == "__main__":
    main()
