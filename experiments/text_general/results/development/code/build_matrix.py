#!/usr/bin/env python3
"""Freeze a small, source-disjoint compression test matrix before measurements.

Run from any directory with Python 3.9+. Existing corpus bytes are never changed.
Each benchmark source supplies its middle 65,728-byte slice (or its whole smaller
file); selected sources also supply the first exact 1 MiB block for scale checks.
Source assignments are chosen by content type, without consulting codec results.
"""

import csv
import hashlib
import io
from collections import Counter, defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
BENCH = ROOT / "data" / "benchmarks"
SAMPLE = 65_728
LIMIT = 1 << 20
FIELDS = ("path", "sha256", "bytes", "family", "split", "source_id", "size_class", "rationale")

# source, split, family, also test a 1 MiB prefix, reason for inclusion
SELECTION = (
    ("canterbury/alice29.txt", "dev", "text", False, "English prose with mixed case and punctuation"),
    ("canterbury/lcet10.txt", "dev", "text", False, "Technical English prose"),
    ("large/bible.txt", "dev", "text", True, "Long-form English with repeated phrases"),
    ("large/world192.txt", "dev", "text", False, "Factbook text and numerical records"),
    ("enwik8/enwik8", "dev", "text", True, "Wikipedia XML with markup and mixed case"),
    ("text8/text8", "dev", "text", False, "Normalized Wikipedia; shares source group with enwik8"),
    ("silesia/samba", "dev", "text", True, "Source-code tar archive with headers and mixed ancillary files"),
    ("silesia/nci", "dev", "text", True, "Structured chemical records, numbers, and repeated fields"),
    ("canterbury/cp.html", "dev", "text", False, "Small HTML document; exposes framing overhead"),
    ("canterbury/fields.c", "dev", "text", False, "Small C source file"),
    ("canterbury/grammar.lsp", "dev", "text", False, "Small Lisp source with repeated syntax"),
    ("canterbury/xargs.1", "dev", "text", False, "Short formatted manual page"),
    ("canterbury/kennedy.xls", "dev", "general", False, "Spreadsheet binary control"),
    ("silesia/ooffice", "dev", "general", False, "Executable/DLL binary control"),
    ("silesia/osdb", "dev", "general", False, "Database binary control"),
    ("silesia/sao", "dev", "general", False, "Structured astronomical binary records"),
    ("pizzachili_pitches/pitches.50MB", "dev", "general", False, "MIDI pitch-byte sequence; tests local numeric correlation"),
    ("pizzachili_proteins/proteins.50MB", "dev", "general", False, "Protein sequence with restricted alphabet"),
    ("large/E.coli", "dev", "general", True, "DNA sequence with restricted alphabet"),
    ("canterbury/sum", "dev", "general", False, "Small executable control"),
    ("canterbury/asyoulik.txt", "holdout", "text", False, "Unseen Shakespeare prose/dialogue"),
    ("canterbury/plrabn12.txt", "holdout", "text", False, "Unseen English poetry"),
    ("calgary/bib", "holdout", "text", False, "Unseen bibliographic records"),
    ("calgary/book1", "holdout", "text", False, "Unseen fiction prose"),
    ("calgary/book2", "holdout", "text", False, "Unseen nonfiction and formatting"),
    ("calgary/news", "holdout", "text", False, "Unseen news messages and headers"),
    ("calgary/paper2", "holdout", "text", False, "Unseen technical paper"),
    ("calgary/trans", "holdout", "text", False, "Unseen terminal transcript"),
    ("calgary/progl", "holdout", "text", False, "Unseen Lisp program"),
    ("silesia/dickens", "holdout", "text", True, "Unseen long-form literary prose"),
    ("silesia/webster", "holdout", "text", True, "Unseen dictionary in HTML"),
    ("silesia/xml", "holdout", "text", True, "Unseen structured XML collection"),
    ("pizzachili_world_leaders/world_leaders", "holdout", "text", False, "Unseen repetitive historical documents"),
    ("calgary/progc", "holdout", "text", False, "Unseen small C program"),
    ("calgary/progp", "holdout", "text", False, "Unseen small Pascal program"),
    ("calgary/paper1", "holdout", "text", False, "Unseen small technical paper"),
    ("calgary/obj2", "holdout", "general", False, "Unseen object-code binary"),
    ("calgary/geo", "holdout", "general", False, "Unseen geophysical binary data"),
    ("calgary/pic", "holdout", "general", False, "Fax-image bytes; duplicate Canterbury ptt5 is excluded"),
    ("silesia/mr", "holdout", "general", False, "Unseen medical-image binary control"),
    ("silesia/x-ray", "holdout", "general", True, "Unseen grayscale-image bytes; general codec control"),
    ("silesia/mozilla", "holdout", "general", True, "Unseen mixed executable tar archive"),
    ("silesia/reymont", "holdout", "general", False, "Unseen uncompressed PDF; binary/structured document control"),
    ("calgary/obj1", "holdout", "general", False, "Unseen small object-code binary"),
    ("artificial/a.txt", "dev", "edge", False, "One-byte input exposes header overhead"),
    ("artificial/aaa.txt", "dev", "edge", False, "Constant-byte input checks long-run compression"),
    ("artificial/alphabet.txt", "dev", "edge", False, "Periodic input checks repeated-string compression"),
    ("artificial/random.txt", "dev", "edge", False, "Random 64-symbol alphabet tests entropy coding without long matches"),
)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def pseudorandom_bytes(length):
    """Fixed SHA-256 counter stream: reproducible across Python RNG versions."""
    seed = b"HUJI-text-general-2026-12-14-v1"
    return b"".join(hashlib.sha256(seed + i.to_bytes(8, "big")).digest()
                    for i in range((length + 31) // 32))[:length]


def write_identical(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if not path.is_file() or path.is_symlink() or path.read_bytes() != data:
            raise ValueError(f"Refusing to replace different data: {path}")
    else:
        with path.open("xb") as stream:
            stream.write(data)


def main():
    with (BENCH / "manifest.csv").open(newline="", encoding="utf-8") as stream:
        manifest = list(csv.DictReader(stream))
    by_source = defaultdict(list)
    for row in manifest:
        by_source[row["source_path"]].append(row)
    rows = []

    def add(path, family, split, source_id, size_class, rationale, expected_hash=None):
        data = path.read_bytes()
        checksum = sha256(data)
        if expected_hash is not None and checksum != expected_hash:
            raise ValueError(f"Corpus bytes differ from pinned manifest: {path}")
        if len(data) > LIMIT:
            raise ValueError(f"Input exceeds project limit: {path}")
        rows.append(dict(zip(FIELDS, (path.relative_to(ROOT).as_posix(), checksum,
                         len(data), family, split, source_id, size_class, rationale))))

    for source, split, family, stress, reason in SELECTION:
        entries = by_source["originals/" + source]
        original = next(row for row in entries if row["variant"] == "originals")
        length = int(original["bytes"])
        group = "wikipedia_20060303" if source in ("enwik8/enwik8", "text8/text8") else source
        if length >= SAMPLE:
            offset = (length - SAMPLE) // 2
            selected = next(row for row in entries if row["variant"] == "sample_size"
                            and int(row["source_offset"]) == offset)
            size_class = "sample_65728"
        else:
            selected, size_class = original, "small"
        add(BENCH / selected["path"], family, split, group, size_class, reason, selected["sha256"])
        if stress:
            selected = next(row for row in entries if row["variant"] == "project"
                            and int(row["source_offset"]) == 0 and int(row["bytes"]) == LIMIT)
            add(BENCH / selected["path"], family, split, group, "stress_1mib",
                reason + "; exact maximum-size scaling check", selected["sha256"])

    synthetic = (
        ("empty.bin", b"", "small", "Empty input checks framing and termination"),
        ("all_bytes.bin", bytes(range(256)), "small", "Every byte value checks arbitrary-byte correctness"),
        ("uniform_65728.bin", pseudorandom_bytes(SAMPLE), "sample_65728", "Deterministic uniform-like bytes test incompressible fallback"),
        ("uniform_1mib.bin", pseudorandom_bytes(LIMIT), "stress_1mib", "Maximum-size uniform-like bytes test worst-case expansion and time"),
    )
    for name, data, size_class, reason in synthetic:
        path = HERE / "inputs" / name
        write_identical(path, data)
        group = "synthetic/uniform" if name.startswith("uniform") else "synthetic/" + name
        add(path, "edge", "dev", group, size_class, reason)

    for number in range(1, 5):
        name = f"Samp{number}.bin"
        add(ROOT / "data" / "Sample files for publish" / name, "course", "course",
            "course/" + name, "sample_65728", "Untuned assignment target; exact raw file, including MAT-file header")

    rows.sort(key=lambda row: (row["split"], row["family"], row["size_class"], row["path"]))
    groups, hashes = defaultdict(set), defaultdict(set)
    for row in rows:
        groups[row["source_id"]].add(row["split"])
        hashes[row["sha256"]].add(row["split"])
    if any(len(splits) != 1 for splits in groups.values()) or any(len(splits) != 1 for splits in hashes.values()):
        raise ValueError("Source or identical-content leakage across splits")
    if len({row["path"] for row in rows}) != len(rows):
        raise ValueError("Duplicate selected path")
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    write_identical(HERE / "datasets.csv", output.getvalue().encode("utf-8"))
    print(f"Wrote {len(rows)} fixed inputs ({sum(row['bytes'] for row in rows):,} bytes)")
    for (split, family), count in sorted(Counter((row["split"], row["family"]) for row in rows).items()):
        print(f"  {split:7} {family:7}: {count}")
    print("Size classes:", dict(Counter(row["size_class"] for row in rows)))
    print("Source groups and identical content are disjoint across splits.")


if __name__ == "__main__":
    main()
