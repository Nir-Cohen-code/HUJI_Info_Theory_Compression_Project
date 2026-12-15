"""Fixed core matrix and source-stratified additional regions for the timed run.

The 66 core rows are an unchanged copy of the preliminary experiment matrix.
Extensions come from the existing byte-pinned benchmark manifest. They retain
their core source's split and group: additional regions of a known source are
not new independent holdout samples. Loaders read/validate CSV metadata only;
the runner must check actual bytes against the recorded SHA-256 before testing.
"""

import csv
import hashlib
import io
from collections import Counter, defaultdict, deque
from pathlib import Path, PurePosixPath


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CORE_SOURCE = ROOT / "experiments" / "text_general" / "datasets.csv"
CORE_SOURCE_SHA256 = "2d7d54399507d4704a4735c84dc7bb40e6cf83adac88efa0afc9cd5195f08abb"
FIELDS = ("path", "sha256", "bytes", "family", "split", "source_id", "size_class", "rationale")
MAX_BYTES = 1 << 20
SAMPLE_BYTES = 65_728
CATEGORIES = (("holdout", "text"), ("holdout", "general"),
              ("dev", "text"), ("dev", "general"))


def _validate(rows):
    paths = set()
    groups = defaultdict(set)
    hashes = defaultdict(set)
    for row in rows:
        if set(row) != set(FIELDS):
            raise ValueError("Dataset row has unexpected fields")
        path = PurePosixPath(row["path"])
        if not path.parts or path.is_absolute() or ".." in path.parts or "\\" in row["path"]:
            raise ValueError(f"Unsafe dataset path: {row['path']!r}")
        if row["path"] in paths:
            raise ValueError(f"Duplicate dataset path: {row['path']}")
        paths.add(row["path"])
        checksum = row["sha256"]
        if len(checksum) != 64 or any(character not in "0123456789abcdef" for character in checksum):
            raise ValueError(f"Invalid SHA-256 for {row['path']}")
        row["bytes"] = int(row["bytes"])
        if not 0 <= row["bytes"] <= MAX_BYTES:
            raise ValueError(f"Input size outside project bounds: {row['path']}")
        if row["family"] not in {"text", "general", "edge", "course"}:
            raise ValueError(f"Unknown family: {row['family']}")
        if row["split"] not in {"dev", "holdout", "course"}:
            raise ValueError(f"Unknown split: {row['split']}")
        if row["size_class"] not in {"small", "sample_65728", "stress_1mib",
                                     "extension_65728", "extension_1mib", "tail"}:
            raise ValueError(f"Unknown size class: {row['size_class']}")
        if not row["source_id"] or not row["rationale"]:
            raise ValueError("Missing source identity or rationale")
        groups[row["source_id"]].add(row["split"])
        hashes[checksum].add(row["split"])
    if any(len(splits) > 1 for splits in groups.values()):
        raise ValueError("A known source group crosses splits")
    if any(len(splits) > 1 for splits in hashes.values()):
        raise ValueError("Identical content crosses splits")
    return rows


def _read(path):
    with path.open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != list(FIELDS):
            raise ValueError(f"Unexpected dataset columns: {path}")
        return _validate(list(reader))


def load_core():
    """Return core metadata rows, with the byte-count field converted to int."""
    return _read(HERE / "core_datasets.csv")


def load_extensions():
    """Return extension metadata in the deterministic run order; read no inputs."""
    return _read(HERE / "extension_datasets.csv")


def _write_identical(path, content):
    if path.exists():
        if path.is_symlink() or not path.is_file() or path.read_bytes() != content:
            raise ValueError(f"Refusing to replace conflicting dataset metadata: {path}")
    else:
        with path.open("xb") as stream:
            stream.write(content)


def _round_robin(candidates, seen_hashes):
    """Alternate split/family categories, rotating original sources within each."""
    grouped = defaultdict(lambda: defaultdict(list))
    for source, offset, row in candidates:
        grouped[(row["split"], row["family"])][source].append((offset, row))
    queues = {}
    for category in CATEGORIES:
        queues[category] = deque(
            (source, deque(row for _, row in sorted(items, key=lambda item: (item[0], item[1]["path"]))))
            for source, items in sorted(grouped[category].items())
        )
    while any(queues.values()):
        for category in CATEGORIES:
            if not queues[category]:
                continue
            source, items = queues[category].popleft()
            while items:
                row = items.popleft()
                if row["sha256"] in seen_hashes:
                    continue
                seen_hashes.add(row["sha256"])
                yield row
                break
            if items:
                queues[category].append((source, items))


def build():
    source_bytes = CORE_SOURCE.read_bytes()
    if hashlib.sha256(source_bytes).hexdigest() != CORE_SOURCE_SHA256:
        raise ValueError("Preliminary core dataset matrix differs from its fixed source hash")
    core = _read(CORE_SOURCE)
    manifest_path = ROOT / "data" / "benchmarks" / "manifest.csv"
    with manifest_path.open(newline="", encoding="utf-8") as stream:
        manifest = list(csv.DictReader(stream))
    by_path = {"data/benchmarks/" + row["path"]: row for row in manifest}
    original_sizes = {row["path"]: int(row["bytes"]) for row in manifest if row["variant"] == "originals"}
    sources = {}
    for row in core:
        if row["family"] not in {"text", "general"} or row["split"] == "course":
            continue
        entry = by_path[row["path"]]
        if entry["sha256"] != row["sha256"] or int(entry["bytes"]) != row["bytes"]:
            raise ValueError(f"Core row disagrees with benchmark manifest: {row['path']}")
        source = entry["source_path"]
        identity = {field: row[field] for field in ("family", "split", "source_id")}
        if source in sources and sources[source] != identity:
            raise ValueError(f"Conflicting core source assignment: {source}")
        sources[source] = identity

    core_paths = {row["path"] for row in core}
    samples, pieces = [], []
    for entry in manifest:
        source = entry["source_path"]
        if source not in sources or entry["variant"] not in {"sample_size", "project"}:
            continue
        path = "data/benchmarks/" + entry["path"]
        size, offset = int(entry["bytes"]), int(entry["source_offset"])
        if path in core_paths or not 0 <= size <= MAX_BYTES:
            continue
        if entry["variant"] == "sample_size":
            if size != SAMPLE_BYTES or offset not in {0, original_sizes[source] - SAMPLE_BYTES}:
                continue
            size_class = "extension_65728"
            destination = samples
            description = "Unused beginning/end sample"
        else:
            size_class = "extension_1mib" if size == MAX_BYTES else "tail"
            destination = pieces
            description = "Unused project piece (full block, shorter original, or final tail)"
        identity = sources[source]
        row = {
            "path": path, "sha256": entry["sha256"], "bytes": size,
            **identity, "size_class": size_class,
            "rationale": (f"{description} of {source} at offset {offset}; additional region of the "
                          f"same {identity['split']} source group, not an independent holdout sample"),
        }
        destination.append((source, offset, row))

    seen = {row["sha256"] for row in core}
    extensions = list(_round_robin(samples, seen)) + list(_round_robin(pieces, seen))
    _validate(extensions)
    _validate([dict(row) for row in core + extensions])
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(extensions)
    _write_identical(HERE / "core_datasets.csv", source_bytes)
    _write_identical(HERE / "extension_datasets.csv", stream.getvalue().encode("utf-8"))
    print(f"Core: {len(core)} inputs, {sum(row['bytes'] for row in core):,} bytes; unchanged SHA-256 {CORE_SOURCE_SHA256}")
    print(f"Extensions: {len(extensions)} inputs, {sum(row['bytes'] for row in extensions):,} bytes")
    print("Extension size classes:", dict(Counter(row["size_class"] for row in extensions)))
    print("Extension split/family counts:", dict(Counter((row["split"], row["family"]) for row in extensions)))
    print(f"Mapped {len(sources)} original sources; {len({row['source_id'] for row in extensions})} logical source groups have extensions.")
    print("Only metadata was read. Actual input hashes must be checked by the timed runner.")


if __name__ == "__main__":
    build()
