#!/usr/bin/env python3
"""Record byte statistics for the fixed input matrix; no compression is performed.

ASCII-printable means byte values 9, 10, 13, or 32 through 126. H0 is the
empirical zero-order byte entropy, which ignores ordering and long matches.
Empty-input fractions and entropy are defined as zero for this diagnostic table.
The MAT parser recognizes only the simple little-endian, uncompressed, single
matrix layout used by the course files; unsupported layouts are left unparsed.
"""

import csv
import hashlib
import io
import math
import struct
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
FIELDS = (
    "path", "sha256", "byte_count", "distinct_bytes", "H0_bits_per_byte",
    "ascii_printable_fraction", "zero_fraction", "prefix_hex", "mat_magic",
    "mat_layout_recognized", "mat_variable", "mat_dimensions", "mat_array_class",
    "mat_storage_type", "mat_payload_offset", "mat_payload_bytes", "notes",
)


def simple_mat_metadata(data):
    """Validate the actual course layout, rather than guessing from magic alone."""
    if len(data) < 192 or data[126:128] != b"IM":
        return {}

    def element(offset, end):
        if offset + 8 > end:
            raise ValueError("Short MAT element tag")
        kind, length = struct.unpack_from("<II", data, offset)
        # Small-data-element tags and compressed/nested matrices are unsupported.
        if kind >> 16:
            raise ValueError("Unsupported small-data-element MAT tag")
        start = offset + 8
        following = start + ((length + 7) // 8) * 8
        if following > end:
            raise ValueError("MAT element exceeds its container")
        return kind, data[start:start + length], start, following

    try:
        kind, body, _, end = element(128, len(data))
        if kind != 14 or end != len(data):  # miMATRIX, exactly one top-level element
            return {}
        offset = 136
        items = []
        for _ in range(4):
            kind, payload, start, offset = element(offset, end)
            items.append((kind, payload, start))
        if offset != end:
            return {}
        flags, dims, name, storage = items
        if flags[0] != 6 or len(flags[1]) != 8:  # miUINT32 array flags
            return {}
        array_flags, _ = struct.unpack("<II", flags[1])
        if array_flags != 6:  # mxDOUBLE_CLASS, no complex/logical/global flags
            return {}
        if dims[0] != 5 or len(dims[1]) != 8:  # two miINT32 dimensions
            return {}
        shape = struct.unpack("<ii", dims[1])
        if shape[0] < 0 or shape[1] < 0:
            return {}
        if name[0] != 1 or storage[0] != 2:  # miINT8 name; miUINT8 stored payload
            return {}
        if shape[0] * shape[1] != len(storage[1]):
            return {}
        return {
            "mat_layout_recognized": "true",
            "mat_variable": name[1].decode("ascii"),
            "mat_dimensions": "x".join(map(str, shape)),
            "mat_array_class": "double",
            "mat_storage_type": "uint8",
            "mat_payload_offset": storage[2],
            "mat_payload_bytes": len(storage[1]),
        }
    except (ValueError, UnicodeDecodeError, struct.error):
        return {}


def main():
    with (HERE / "datasets.csv").open(newline="", encoding="utf-8") as stream:
        matrix = list(csv.DictReader(stream))
    results = []
    for entry in matrix:
        data = (ROOT / entry["path"]).read_bytes()
        checksum = hashlib.sha256(data).hexdigest()
        if checksum != entry["sha256"] or len(data) != int(entry["bytes"]):
            raise ValueError(f"Input does not match fixed matrix: {entry['path']}")
        counts = Counter(data)
        size = len(data)
        entropy = -sum((count / size) * math.log2(count / size)
                       for count in counts.values()) if size else 0.0
        entropy = max(0.0, entropy)  # Avoid displaying negative zero for constants.
        printable = sum(count for byte, count in counts.items()
                        if byte in (9, 10, 13) or 32 <= byte <= 126)
        magic = data.startswith(b"MATLAB 5.0 MAT-file")
        row = dict.fromkeys(FIELDS, "")
        row.update({
            "path": entry["path"], "sha256": checksum, "byte_count": size,
            "distinct_bytes": len(counts), "H0_bits_per_byte": f"{entropy:.9f}",
            "ascii_printable_fraction": f"{printable / size if size else 0.0:.9f}",
            "zero_fraction": f"{counts[0] / size if size else 0.0:.9f}",
            "prefix_hex": data[:16].hex(), "mat_magic": str(magic).lower(),
            "mat_layout_recognized": "false",
        })
        if magic:
            row.update(simple_mat_metadata(data))
            row["notes"] = "MATLAB 5.0 header; all byte statistics include framing."
            if row["mat_layout_recognized"] == "true":
                row["notes"] += " Array class double; physical payload element uint8."
        if entry["source_id"] == "course/Samp1.bin":
            offset = row["mat_payload_offset"]
            if offset != "" and data[int(offset):].startswith(b"published by [[LucasArts]]."):
                row["notes"] += " Payload starts with English and wiki markup: published by [[LucasArts]]."
        if not size:
            row["notes"] = "Empty input: entropy and fractions defined as 0 for this table."
        results.append(row)
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(results)
    destination = HERE / "input_diagnostics.csv"
    destination.write_text(output.getvalue(), encoding="utf-8")
    matched = sum(row["mat_layout_recognized"] == "true" for row in results)
    print(f"Recorded {len(results)} SHA-256-checked inputs; {matched} recognized MAT layouts.")
    print(f"Wrote {destination}")


if __name__ == "__main__":
    main()
