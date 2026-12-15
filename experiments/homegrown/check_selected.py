#!/usr/bin/env python3
"""Check the frozen wrapper after the hour's timed experiment is complete.

This reuses the recorded codec integration proof, checks every selected core
stream against its recorded hash, and adds 30 small/boundary/property cases.
All fresh decoders invoke candidate.py --decode with encoded stdin only.
It intentionally refuses to run while the hour experiment is still active.
"""

import csv
import hashlib
import json
import platform
import subprocess
import sys
import tempfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import candidate


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RUN = HERE / "results" / "hour_run"
SOURCE_NAMES = ("candidate.py", "check_selected.py", "codec.py", "configs.py", "entropy.py", "lz77.py")
RUNTIME_NAMES = ("codec.py", "configs.py", "entropy.py", "lz77.py")
LENGTHS = (0, 1, 2, 255, 256, 257, 4095, 4096, 4097, 65535, 65536, 1048575, 1048576)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


def source_hashes():
    return {name: sha((HERE / name).read_bytes()) for name in SOURCE_NAMES}


def counter_bytes(length):
    seed = b"HUJI-selected-homegrown-check-2026-12-14-v1"
    return b"".join(hashlib.sha256(seed + i.to_bytes(8, "big")).digest()
                    for i in range((length + 31) // 32))[:length]


def boundary_cases():
    random_bytes = counter_bytes(1 << 20)
    pattern = b"abcabc0123\x00\xff"
    for index, length in enumerate(LENGTHS):
        if index % 2:
            data = (pattern * ((length + len(pattern) - 1) // len(pattern)))[:length]
            yield f"periodic/{length}", data
        else:
            yield f"constant/{length}", b"A" * length
        yield f"sha_counter/{length}", random_bytes[:length]
    yield "all_256_byte_values", bytes(range(256))
    yield "run_at_258_bytes", b"Z" * 258
    yield "overlap_match_258", b"A" * 259
    words = b"alpha beta\ngamma\tdelta\r\n"
    yield "word_boundaries_65728", (words * ((65728 + len(words) - 1) // len(words)))[:65728]


def fresh_decode(encoded, data, cwd):
    result = subprocess.run(
        [sys.executable, "-I", str(HERE / "candidate.py"), "--decode"],
        input=encoded, capture_output=True, cwd=cwd, check=True, timeout=30,
    )
    if result.stdout != data:
        raise AssertionError("Fresh candidate decoder differs from original")


def check_one(data, cwd, deterministic=False):
    encoded = candidate.encode(data)
    if candidate.decode(encoded) != data:
        raise AssertionError("Selected wrapper failed round trip")
    if len(encoded) > len(data) + 1:
        raise AssertionError("Selected wrapper violated the one-byte expansion bound")
    if deterministic and candidate.encode(data) != encoded:
        raise AssertionError("Selected wrapper is not deterministic")
    fresh_decode(encoded, data, cwd)
    return encoded, {
        "input_bytes": len(data), "input_sha256": sha(data),
        "encoded_bytes": len(encoded), "encoded_sha256": sha(encoded),
        "stored": encoded[0] == 0, "roundtrip": True,
        "fresh_process_roundtrip": True, "expansion_bound": True,
        "determinism_checked": deterministic,
    }


def main():
    metadata_path = RUN / "metadata.json"
    metadata = json.loads(metadata_path.read_text())
    if metadata["status"] not in ("completed", "completed_budget") or not metadata["core_validation_complete"]:
        raise ValueError("Run only after the hour experiment has completed its core validation")
    selection_path = RUN / "selection.json"
    selection = json.loads(selection_path.read_text())
    if candidate.SELECTED_CONFIG.dictionary() != selection["config"]:
        raise AssertionError("Wrapper configuration differs from frozen selection")
    hashes = source_hashes()
    for name in RUNTIME_NAMES:
        if hashes[name] != selection["code_sha256"][name]:
            raise AssertionError(f"Runtime source differs from frozen experiment: {name}")

    correctness_path = RUN / "correctness.json"
    correctness = json.loads(correctness_path.read_text())
    if correctness["status"] != "passed":
        raise AssertionError("The reused integration check did not pass")
    for name in RUNTIME_NAMES:
        if correctness["source_sha256"][name] != hashes[name]:
            raise AssertionError(f"Integration proof covered different runtime code: {name}")

    matrix_path = RUN / "core_datasets.csv"
    if sha(matrix_path.read_bytes()) != metadata["core_dataset_sha256"]:
        raise AssertionError("Frozen core dataset matrix changed")
    with matrix_path.open(newline="") as stream:
        cases = list(csv.DictReader(stream))
    if len(cases) != 66:
        raise AssertionError("Expected the recorded 66-input core matrix")
    by_path = defaultdict(list)
    trials_path = RUN / "trials.csv"
    with trials_path.open(newline="") as stream:
        for row in csv.DictReader(stream):
            if row["status"] == "ok" and row["variant"] == selection["selected_variant"]:
                by_path[row["path"]].append(row)
    expected = {}
    for case in cases:
        rows = by_path[case["path"]]
        if not rows:
            raise AssertionError(f"No selected measurement for core input: {case['path']}")
        signatures = {(int(row["encoded_bytes"]), row["encoded_sha256"]) for row in rows}
        if len(signatures) != 1 or any(row["roundtrip"] != "True" or row["native_roundtrip"] != "True" for row in rows):
            raise AssertionError(f"Selected measurements disagree or failed: {case['path']}")
        expected[case["path"]] = (next(iter(signatures)), len(rows))

    report = {
        "status": "running", "started_utc": now(), "python": platform.python_version(),
        "selected_variant": selection["selected_variant"], "selected_config": selection["config"],
        "source_sha256": hashes,
        "evidence_sha256": {path.relative_to(HERE).as_posix(): sha(path.read_bytes())
                            for path in (metadata_path, selection_path, correctness_path, matrix_path, trials_path)},
        "integration_reused": {"native_roundtrips": correctness["native_roundtrips"],
                               "fallback_roundtrips": correctness["fallback_roundtrips"],
                               "fresh_process_checks": correctness["fresh_process_checks"]},
        "scope": "Selected-wrapper checks and finite boundaries; not exhaustive correctness for all possible inputs.",
        "fresh_decoder": "New isolated candidate.py --decode process, encoded stdin only, empty working directory.",
        "boundary_lengths": list(LENGTHS), "core_cases": [], "boundary_cases": [],
        "fresh_process_checks": 0,
    }
    output = RUN / "selected_checks.json"
    try:
        with tempfile.TemporaryDirectory(prefix="huji-selected-check-") as cwd:
            for number, case in enumerate(cases, 1):
                data = (ROOT / case["path"]).read_bytes()
                if len(data) != int(case["bytes"]) or sha(data) != case["sha256"]:
                    raise AssertionError(f"Core input changed: {case['path']}")
                _, measured = check_one(data, cwd)
                signature, trial_count = expected[case["path"]]
                if (measured["encoded_bytes"], measured["encoded_sha256"]) != signature:
                    raise AssertionError(f"Wrapper bytes differ from recorded selected stream: {case['path']}")
                measured.update(path=case["path"], recorded_trials=trial_count, matches_recorded_size_and_hash=True)
                report["core_cases"].append(measured)
                report["fresh_process_checks"] += 1
                if number % 11 == 0:
                    print(f"Selected wrapper verified on {number}/{len(cases)} core inputs", flush=True)
            for name, data in boundary_cases():
                encoded, measured = check_one(data, cwd, deterministic=True)
                measured["case"] = name
                report["boundary_cases"].append(measured)
                report["fresh_process_checks"] += 1
            if len(report["boundary_cases"]) != 30:
                raise AssertionError("Unexpected boundary-case count")
            # Verify the default encoding CLI, as well as the decoding CLI used above.
            data = b"CLI check: " + bytes(range(256)) * 4
            process = subprocess.run([sys.executable, "-I", str(HERE / "candidate.py")],
                                     input=data, capture_output=True, cwd=cwd, check=True, timeout=30)
            if process.stdout != candidate.encode(data):
                raise AssertionError("Default CLI differs from the encode() API")
            fresh_decode(process.stdout, data, cwd)
            report["fresh_process_checks"] += 1
            report["encoding_cli_check"] = {"passed": True, "input_sha256": sha(data),
                                            "encoded_sha256": sha(process.stdout)}
        if source_hashes() != hashes:
            raise AssertionError("Candidate/runtime sources changed during selected checks")
        report.update(status="passed", core_case_count=len(report["core_cases"]),
                      boundary_case_count=len(report["boundary_cases"]))
    except BaseException as error:
        report.update(status="failed", error=repr(error))
        raise
    finally:
        report["finished_utc"] = now()
        output.write_text(json.dumps(report, indent=2) + "\n")
    print(f"Selected wrapper passed: {report['core_case_count']} recorded core cases, "
          f"{report['boundary_case_count']} boundary cases, {report['fresh_process_checks']} fresh decoders.")


if __name__ == "__main__":
    main()
