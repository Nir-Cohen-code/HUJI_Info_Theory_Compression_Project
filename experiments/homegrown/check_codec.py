#!/usr/bin/env python3
"""Recorded integration checks and a small development-only timing pilot.

Native streams are checked with raw fallback disabled, so a broken compression
path cannot be hidden by storing the input. The pilot estimates matrix cost; it
does not select an algorithm and does not inspect course or held-out inputs.
"""

import csv
import hashlib
import json
import platform
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from codec import MAX_BYTES, decode, encode_with_stats
from configs import BASE, CONFIGS
from entropy import BitWriter, encode_uvarint


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SOURCE_NAMES = ("codec.py", "configs.py", "entropy.py", "lz77.py", "check_codec.py")
FRESH_CODE = """import sys
sys.path.insert(0, sys.argv[1])
from codec import decode
sys.stdout.buffer.write(decode(sys.stdin.buffer.read()))
"""


def sha(data):
    return hashlib.sha256(data).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


def source_hashes():
    return {name: sha((HERE / name).read_bytes()) for name in SOURCE_NAMES}


def counter_bytes(length):
    seed = b"HUJI-homegrown-codec-check-2026-12-14-v1"
    return b"".join(hashlib.sha256(seed + n.to_bytes(8, "big")).digest()
                    for n in range((length + 31) // 32))[:length]


def development_inputs():
    with (ROOT / "experiments/text_general/datasets.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    wanted = (("alice", "canterbury/alice29.txt", "sample_65728"),
              ("technical", "canterbury/lcet10.txt", "sample_65728"),
              ("bible_1mib", "large/bible.txt", "stress_1mib"))
    result = {}
    for name, source, size_class in wanted:
        row = next(row for row in rows if row["source_id"] == source
                   and row["size_class"] == size_class and row["split"] == "dev"
                   and row["family"] == "text")
        data = (ROOT / row["path"]).read_bytes()
        if len(data) != int(row["bytes"]) or sha(data) != row["sha256"]:
            raise ValueError(f"Development input differs from pinned matrix: {row['path']}")
        result[name] = (data, row)
    return result


def rejected(function, *args, **kwargs):
    try:
        function(*args, **kwargs)
    except (ValueError, TypeError):
        return True
    raise AssertionError(f"Malformed input was accepted by {function.__name__}")


def fresh_check(encoded, original, cwd):
    result = subprocess.run([sys.executable, "-I", "-c", FRESH_CODE, str(HERE)],
                            input=encoded, capture_output=True, cwd=cwd,
                            check=True, timeout=30)
    if result.stdout != original:
        raise AssertionError("Fresh decoder output differs from original")


def main():
    development = development_inputs()
    pattern = b"abcabc0123\x00\xff"
    cases = [
        ("empty", b""), ("one_byte", b"\x00"), ("all_256_bytes", bytes(range(256))),
        ("random_31", counter_bytes(31)), ("random_256", counter_bytes(256)),
        ("random_4096", counter_bytes(4096)),
        ("periodic_65728", (pattern * ((65728 + len(pattern) - 1) // len(pattern)))[:65728]),
        ("development_text_65728", development["alice"][0]),
        ("repetitive_1mib", b"abcd" * (MAX_BYTES // 4)),
    ]
    hashes = source_hashes()
    report = {
        "status": "running", "started_utc": now(), "python": platform.python_version(),
        "source_sha256": hashes, "configs": {name: config.dictionary() for name, config in CONFIGS.items()},
        "scope": "Finite integration checks, not an exhaustive proof over all byte strings.",
        "cases": [], "malformed_checks": [], "fresh_process_checks": 0,
        "native_roundtrips": 0, "fallback_roundtrips": 0,
    }
    output = HERE / "correctness.json"
    start = time.perf_counter()
    try:
        with tempfile.TemporaryDirectory(prefix="huji-homegrown-decode-") as cwd:
            for name, config in CONFIGS.items():
                representatives = {}
                for case_name, data in cases:
                    native, native_stats = encode_with_stats(data, config, raw_fallback=False)
                    if decode(native) != data:
                        raise AssertionError(f"Native round-trip failure: {name}/{case_name}")
                    if encode_with_stats(data, config, raw_fallback=False)[0] != native:
                        raise AssertionError(f"Nondeterministic native encoding: {name}/{case_name}")
                    if native_stats["header_bytes"] + native_stats["body_bytes"] != len(native):
                        raise AssertionError(f"Native byte accounting failure: {name}/{case_name}")
                    if native_stats["native_bytes"] != len(native):
                        raise AssertionError(f"Native size statistic mismatch: {name}/{case_name}")
                    if native_stats["literal_count"] + native_stats["matched_bytes"] != len(data):
                        raise AssertionError(f"Token accounting failure: {name}/{case_name}")
                    fallback, stats = encode_with_stats(data, config, raw_fallback=True)
                    if decode(fallback) != data or len(fallback) > len(data) + 1:
                        raise AssertionError(f"Fallback round-trip/bound failure: {name}/{case_name}")
                    if stats["header_bytes"] + stats["body_bytes"] != stats["native_bytes"]:
                        raise AssertionError(f"Fallback native accounting failure: {name}/{case_name}")
                    if stats["output_bytes"] != len(fallback):
                        raise AssertionError(f"Returned-size statistic mismatch: {name}/{case_name}")
                    report["cases"].append({
                        "config": name, "case": case_name, "input_bytes": len(data), "input_sha256": sha(data),
                        "native_bytes": len(native), "native_sha256": sha(native),
                        "fallback_bytes": len(fallback), "fallback_sha256": sha(fallback),
                        "native_stats": native_stats, "fallback_stored": stats["stored"],
                        "native_roundtrip": True, "fallback_roundtrip": True,
                        "deterministic": True, "accounting": True, "expansion_bound": True,
                    })
                    report["native_roundtrips"] += 1
                    report["fallback_roundtrips"] += 1
                    if case_name in ("empty", "development_text_65728"):
                        representatives[case_name] = (native, data)
                for case_name, (encoded, data) in representatives.items():
                    fresh_check(encoded, data, cwd)
                    report["fresh_process_checks"] += 1
                if not config.store:
                    encoded = representatives["development_text_65728"][0]
                    for suffix, bad in (("truncated_payload", encoded[:-1]), ("trailing_byte", encoded + b"\x00")):
                        rejected(decode, bad)
                        report["malformed_checks"].append({"case": name + "/" + suffix, "rejected": True})
                print(f"Verified {name}: 9 native/fallback cases and 2 fresh decoders", flush=True)

        invalid = [
            ("missing_tag", decode, b""), ("unknown_flag", decode, b"\x21"),
            ("invalid_dependencies", decode, b"\x09\x00"),
            ("truncated_size", decode, b"\x07\x80"),
            ("noncanonical_size", decode, b"\x07\x80\x00"),
            ("oversized_decoded_length", decode, b"\x07" + encode_uvarint(MAX_BYTES + 1)),
            ("oversized_input", encode_with_stats, b"x" * (MAX_BYTES + 1)),
            ("wrong_input_type", encode_with_stats, bytearray(b"abc")),
        ]
        writer = BitWriter()
        writer.write(1, 1)
        writer.write(0, 8)
        writer.write(0, 5)
        invalid.append(("match_without_history", decode, b"\x03" + encode_uvarint(3) + writer.finish()))
        for name, function, data in invalid:
            rejected(function, data)
            report["malformed_checks"].append({"case": name, "rejected": True})
        if source_hashes() != hashes:
            raise AssertionError("Codec sources changed during correctness checking")
        report["status"] = "passed"
    except BaseException as error:
        report.update(status="failed", error=repr(error))
        raise
    finally:
        report.update(finished_utc=now(), elapsed_seconds=time.perf_counter() - start)
        output.write_text(json.dumps(report, indent=2) + "\n")
    print(f"Integration passed: {report['native_roundtrips']} native, {report['fallback_roundtrips']} fallback, "
          f"{report['fresh_process_checks']} fresh decoders, {len(report['malformed_checks'])} rejection checks.", flush=True)

    pilot = {"status": "running", "started_utc": now(), "source_sha256": hashes,
             "purpose": "Development-only cost estimate; not a configuration selection experiment.",
             "repeats": 1, "measurements": []}
    try:
        for input_name, (data, row) in development.items():
            for name, config in CONFIGS.items():
                t0 = time.perf_counter_ns()
                encoded, stats = encode_with_stats(data, config, raw_fallback=True)
                t1 = time.perf_counter_ns()
                decoded = decode(encoded)
                t2 = time.perf_counter_ns()
                if decoded != data:
                    raise AssertionError(f"Pilot round-trip failure: {input_name}/{name}")
                pilot["measurements"].append({
                    "input_name": input_name, "path": row["path"], "split": "dev",
                    "input_bytes": len(data), "input_sha256": sha(data), "config": name,
                    "encoded_bytes": len(encoded), "encoded_sha256": sha(encoded),
                    "encode_ms": (t1 - t0) / 1e6, "decode_ms": (t2 - t1) / 1e6,
                    "combined_ms": (t2 - t0) / 1e6, "roundtrip": True,
                })
            subset = [r for r in pilot["measurements"] if r["input_name"] == input_name]
            print(f"Pilot {input_name}: {len(subset)} configs, "
                  f"{sum(r['combined_ms'] for r in subset) / 1000:.3f}s total codec work, "
                  f"{max(r['combined_ms'] for r in subset) / 1000:.3f}s worst config", flush=True)
        if source_hashes() != hashes:
            raise AssertionError("Codec sources changed during timing pilot")
        pilot["status"] = "passed"
    except BaseException as error:
        pilot.update(status="failed", error=repr(error))
        raise
    finally:
        pilot["finished_utc"] = now()
        (HERE / "pilot.json").write_text(json.dumps(pilot, indent=2) + "\n")


if __name__ == "__main__":
    main()
