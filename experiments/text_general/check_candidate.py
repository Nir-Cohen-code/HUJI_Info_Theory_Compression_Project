#!/usr/bin/env python3
"""Check the final candidate against boundary inputs and recorded measurements.

Run only after timing experiments finish: these checks perform compression.
The resulting JSON records input/output hashes and checks, not performance claims.
Every fresh decoder receives only encoded stdin and the candidate's code path.
"""

import csv
import hashlib
import json
import platform
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import brotli

import candidate


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
LENGTHS = (0, 1, 2, 3, 7, 8, 15, 16, 255, 256, 257, 4095, 4096, 4097,
           65535, 65536, 65728, 1048575, 1048576)
ENCODERS = {"text": candidate.encode, "general": candidate.encode_general}
ALLOWED_TAGS = {"text": {0, 10}, "general": {0, 10, 5}}
FRESH_CODE = """import importlib.util, sys
spec = importlib.util.spec_from_file_location('standalone_candidate', sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
sys.stdout.buffer.write(module.decode(sys.stdin.buffer.read()))
"""


def sha(data):
    return hashlib.sha256(data).hexdigest()


def counter_stream(length):
    seed = b"HUJI-candidate-properties-2026-12-14-v1"
    return b"".join(hashlib.sha256(seed + i.to_bytes(8, "big")).digest()
                    for i in range((length + 31) // 32))[:length]


def property_inputs():
    random_bytes = counter_stream(candidate.MAX_BYTES)
    for length in LENGTHS:
        yield f"constant/{length}", b"A" * length
        period = b"abcabc0123\x00\xff"
        yield f"periodic/{length}", (period * ((length + len(period) - 1) // len(period)))[:length]
        yield f"all_byte_pattern/{length}", (bytes(range(256)) * ((length + 255) // 256))[:length]
        yield f"sha_counter/{length}", random_bytes[:length]


def check_one(data, name, decoder_cwd):
    encoded = ENCODERS[name](data)
    if encoded != ENCODERS[name](data):
        raise AssertionError(f"Non-deterministic encoding: {name}")
    if len(encoded) > len(data) + 1 or encoded[0] not in ALLOWED_TAGS[name]:
        raise AssertionError(f"Expansion bound or tag failure: {name}")
    if candidate.decode(encoded) != data:
        raise AssertionError(f"Round-trip failure: {name}")
    fresh = subprocess.run(
        [sys.executable, "-I", "-c", FRESH_CODE, str(HERE / "candidate.py")],
        input=encoded, capture_output=True, cwd=decoder_cwd, check=True, timeout=30,
    )
    if fresh.stdout != data:
        raise AssertionError(f"Fresh-process round-trip failure: {name}")
    return {
        "encoded_bytes": len(encoded), "tag": encoded[0], "encoded_sha256": sha(encoded),
        "deterministic": True, "expansion_bound": True,
        "roundtrip": True, "fresh_process_roundtrip": True,
    }


def load_measurements(run, evidence):
    folder = HERE / "results" / run
    metadata_path = folder / "metadata.json"
    metadata = json.loads(metadata_path.read_text())
    if metadata["status"] != "complete":
        raise ValueError(f"Wait until benchmark run is complete: {run}")
    path = folder / "measurements.csv"
    for p in (metadata_path, path):
        evidence[p.relative_to(HERE).as_posix()] = sha(p.read_bytes())
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def main():
    output = HERE / "results" / "candidate_checks.json"
    evidence = {}
    baseline = load_measurements("development", evidence) + load_measurements("validation", evidence)
    baseline = {(row["path"], row["method"]): row for row in baseline}
    recommended = {row["path"]: row for row in load_measurements("recommended", evidence)}
    matrix_path = HERE / "datasets.csv"
    evidence["datasets.csv"] = sha(matrix_path.read_bytes())
    with matrix_path.open(newline="") as stream:
        matrix = list(csv.DictReader(stream))
    report = {
        "status": "running", "started_utc": datetime.now(timezone.utc).isoformat(),
        "python": platform.python_version(), "brotli": brotli.__version__,
        "code_sha256": {p.name: sha(p.read_bytes()) for p in
                        (HERE / "candidate.py", Path(__file__).resolve())},
        "evidence_sha256": evidence,
        "configuration": {
            "max_input_bytes": candidate.MAX_BYTES, "tag_bytes": 1,
            "text_members_in_tie_order": ["store", "brotli11"],
            "general_members_in_tie_order": ["store", "brotli11", "lzma2"],
            "tags": {"store": 0, "brotli11": 10, "lzma2": 5},
            "brotli": {"quality": 11, "lgwin": 20, "mode": "GENERIC"},
            "lzma2": {"format": "RAW", "preset": 6, "dict_size": candidate.MAX_BYTES},
            "property_lengths": list(LENGTHS),
            "property_patterns": ["constant", "periodic", "all_byte_pattern", "sha_counter"],
            "fresh_process": "isolated Python; empty cwd; candidate code path and encoded stdin only",
            "scope": "These finite checks do not prove correctness for every possible input.",
        },
        "property_cases": [], "matrix_cases": [], "api_checks": [],
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix="huji-candidate-check-") as decoder_cwd:
            for case_id, data in property_inputs():
                case = {"case_id": case_id, "input_bytes": len(data), "input_sha256": sha(data)}
                for name in ENCODERS:
                    case[name] = check_one(data, name, decoder_cwd)
                report["property_cases"].append(case)
            print(f"Passed {len(report['property_cases'])} boundary/property inputs on both encoders.", flush=True)
            for row in matrix:
                data = (ROOT / row["path"]).read_bytes()
                if len(data) != int(row["bytes"]) or sha(data) != row["sha256"]:
                    raise ValueError(f"Input differs from recorded matrix: {row['path']}")
                case = {"path": row["path"], "input_bytes": len(data), "input_sha256": row["sha256"]}
                for name in ENCODERS:
                    case[name] = check_one(data, name, decoder_cwd)
                expected_text = min((baseline[(row["path"], method)] for method in ("store", "brotli11")),
                                    key=lambda result: int(result["encoded_bytes"]))
                expected_general = recommended[row["path"]]
                for name, expected in (("text", expected_text), ("general", expected_general)):
                    actual = case[name]
                    if (actual["encoded_bytes"] != int(expected["encoded_bytes"])
                            or actual["encoded_sha256"] != expected["encoded_sha256"]):
                        raise AssertionError(f"Recorded byte/hash mismatch: {name} {row['path']}")
                    actual["matches_recorded_size_and_hash"] = True
                report["matrix_cases"].append(case)
            print(f"Passed {len(report['matrix_cases'])} matrix inputs and recorded byte/hash comparisons.", flush=True)
        invalid = (
            ("text_rejects_oversize", candidate.encode, b"x" * (candidate.MAX_BYTES + 1)),
            ("general_rejects_oversize", candidate.encode_general, b"x" * (candidate.MAX_BYTES + 1)),
            ("decoder_rejects_missing_tag", candidate.decode, b""),
            ("decoder_rejects_unknown_tag", candidate.decode, b"\xff"),
        )
        for name, function, data in invalid:
            try:
                function(data)
            except ValueError:
                report["api_checks"].append({"check": name, "passed": True})
            else:
                raise AssertionError(f"Expected ValueError: {name}")
        report.update(status="passed", property_input_count=len(report["property_cases"]),
                      matrix_input_count=len(report["matrix_cases"]),
                      fresh_process_checks=2 * (len(report["property_cases"]) + len(report["matrix_cases"])))
    except BaseException as error:
        report.update(status="failed", error=repr(error))
        raise
    finally:
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
        output.write_text(json.dumps(report, indent=2) + "\n")
    print(f"Wrote {output}")


if __name__ == "__main__":
    main()
