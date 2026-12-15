#!/usr/bin/env python3
"""Run sequential, repeated, fully tagged lossless compression measurements.

Examples (from the repository root):
  python3 experiments/text_general/run_matrix.py --splits dev --run development
  python3 experiments/text_general/run_matrix.py --splits holdout,course --run validation
  python3 experiments/text_general/run_matrix.py --portfolio selection.json --run recommended

Input I/O is excluded from codec timings. Process startup is separately recorded
for the fresh-process decoding check. Every timed round trip compares all bytes.
"""
import argparse
import csv
import hashlib
import json
import os
import platform
import random
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from methods import METHOD_SPECS, choose_method, decode, encode, encode_portfolio, versions

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FIELDS = (
    "dataset_id", "path", "sha256", "input_bytes", "family", "split", "source_id",
    "size_class", "method", "chosen_method", "encoded_bytes", "ratio", "bits_per_byte",
    "encode_ms_median", "encode_ms_max", "decode_ms_median", "decode_ms_max",
    "combined_ms_max", "fresh_decode_ms", "roundtrip", "repeats", "encoded_sha256",
)
TRIAL_FIELDS = ("dataset_id", "method", "trial", "encoded_bytes", "encode_ms", "decode_ms", "roundtrip")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def tool_version(command):
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=5)
        return (result.stdout + result.stderr).strip().splitlines()[:2]
    except (OSError, subprocess.TimeoutExpired):
        return ["unavailable"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--splits", default="dev,holdout,course")
    parser.add_argument("--run", required=True, help="New result-directory name; existing runs are preserved")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--methods", default=",".join(METHOD_SPECS))
    parser.add_argument("--portfolio", help="Selection JSON path relative to this script's directory")
    parser.add_argument("--portfolio-name", default="recommended", help="Distinct measured name for a portfolio ablation")
    parser.add_argument("--implementation", choices=("reference", "candidate_text", "candidate_general"), default="reference")
    args = parser.parse_args()
    if args.repeats < 3:
        parser.error("At least three repeats are required by the protocol")
    if Path(args.run).name != args.run or args.run in (".", ".."):
        parser.error("--run must be one directory name")
    splits = set(args.splits.split(","))
    if not splits <= {"dev", "holdout", "course"} or not splits:
        parser.error("Unknown split")
    matrix_bytes = (HERE / "datasets.csv").read_bytes()
    with (HERE / "datasets.csv").open(newline="") as stream:
        datasets = [row for row in csv.DictReader(stream) if row["split"] in splits]
    members = None
    selected_bytes = None
    if args.portfolio:
        selected_bytes = (HERE / args.portfolio).read_bytes()
        selection = json.loads(selected_bytes)
        members = selection["members"]
        names = [args.portfolio_name]
        if not members or any(name not in METHOD_SPECS for name in members):
            parser.error("Invalid selected portfolio")
    else:
        if args.implementation != "reference":
            parser.error("Candidate implementations require an explicit --portfolio selection")
        names = args.methods.split(",")
        if len(set(names)) != len(names) or any(name not in METHOD_SPECS for name in names):
            parser.error("Unknown or duplicate method")

    candidate_encoder = None
    active_decode = decode
    if args.implementation != "reference":
        import candidate
        expected = ["store", "brotli11"] + (["lzma2"] if args.implementation == "candidate_general" else [])
        if members != expected:
            parser.error("Candidate implementation does not match the selected members")
        candidate_encoder = candidate.encode if args.implementation == "candidate_text" else candidate.encode_general
        active_decode = candidate.decode

    # Check all selected data before spending time on compression.
    for row in datasets:
        data = (ROOT / row["path"]).read_bytes()
        if len(data) != int(row["bytes"]) or sha(data) != row["sha256"]:
            raise ValueError(f"Input differs from recorded matrix: {row['path']}")
    out = HERE / "results" / args.run
    out.mkdir(parents=True, exist_ok=False)
    (out / "datasets.csv").write_bytes(matrix_bytes)
    (out / "method_specs.json").write_text(json.dumps(METHOD_SPECS, indent=2) + "\n")
    if selected_bytes is not None:
        (out / "selection.json").write_bytes(selected_bytes)
    code_paths = [
        HERE / "methods.py", HERE / "run_matrix.py", HERE / "decode_stream.py",
        HERE / "build_matrix.py", HERE / "protocol.json",
    ]
    if candidate_encoder:
        code_paths.append(HERE / "candidate.py")
    script_hashes = {path.name: sha(path.read_bytes()) for path in code_paths}
    (out / "code").mkdir()
    for path in code_paths:
        (out / "code" / path.name).write_bytes(path.read_bytes())
    try:
        cpu_model = next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                         if line.startswith("model name"))
    except (OSError, StopIteration):
        cpu_model = platform.processor()
    metadata = {
        "status": "running", "started_utc": timestamp(), "command": sys.argv,
        "platform": platform.platform(), "cpu_model": cpu_model,
        "logical_cpus": os.cpu_count(), "affinity": sorted(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else None,
        "versions": versions(), "xz_cli": tool_version(["xz", "--version"]),
        "bzip2_cli": tool_version(["bzip2", "--help"]),
        "dataset_sha256": sha(matrix_bytes), "code_sha256": script_hashes,
        "methods": names, "portfolio_members": members, "splits": sorted(splits),
        "implementation": args.implementation,
        "repeats": args.repeats, "dataset_count": len(datasets),
        "timing": "perf_counter_ns; sequential methods; no warm-up; median/max of 3+ trials; input I/O excluded",
        "fresh_decode": "new isolated Python process per case/method, empty working directory, encoded stdin only",
        "order": "fixed seed 20261214 shuffle of datasets, then methods per dataset; no parallel benchmark workers",
    }
    meta_path = out / "metadata.json"
    meta_path.write_text(json.dumps(metadata, indent=2) + "\n")
    rng = random.Random(20261214)
    rng.shuffle(datasets)
    start = time.perf_counter()
    count = 0
    try:
        with (out / "measurements.csv").open("w", newline="") as summary_stream, \
             (out / "trials.csv").open("w", newline="") as trial_stream, \
             tempfile.TemporaryDirectory(prefix="huji-fresh-decode-") as decoder_cwd:
            writer = csv.DictWriter(summary_stream, fieldnames=FIELDS)
            trial_writer = csv.DictWriter(trial_stream, fieldnames=TRIAL_FIELDS)
            writer.writeheader()
            trial_writer.writeheader()
            for number, row in enumerate(datasets, 1):
                data = (ROOT / row["path"]).read_bytes()
                dataset_id = row["path"]
                order = list(names)
                rng.shuffle(order)
                for method in order:
                    enc_times, dec_times = [], []
                    encoded = None
                    for repeat in range(args.repeats):
                        t0 = time.perf_counter_ns()
                        if candidate_encoder:
                            current = candidate_encoder(data)
                        else:
                            current = encode_portfolio(data, members) if members else encode(method, data)
                        t1 = time.perf_counter_ns()
                        restored = active_decode(current)
                        t2 = time.perf_counter_ns()
                        if restored != data:
                            raise AssertionError(f"Round-trip failure: {method} {dataset_id}")
                        if encoded is not None and current != encoded:
                            raise AssertionError(f"Non-deterministic encoding: {method} {dataset_id}")
                        encoded = current
                        enc_ms, dec_ms = (t1 - t0) / 1e6, (t2 - t1) / 1e6
                        enc_times.append(enc_ms)
                        dec_times.append(dec_ms)
                        trial_writer.writerow(dict(zip(TRIAL_FIELDS, (
                            dataset_id, method, repeat + 1, len(encoded), enc_ms, dec_ms, True,
                        ))))
                    fresh_start = time.perf_counter_ns()
                    fresh_command = [sys.executable, "-I", str(HERE / "decode_stream.py")]
                    if candidate_encoder:
                        fresh_command.append("--candidate")
                    fresh = subprocess.run(
                        fresh_command,
                        input=encoded, capture_output=True, cwd=decoder_cwd, timeout=30, check=True,
                    )
                    fresh_ms = (time.perf_counter_ns() - fresh_start) / 1e6
                    if fresh.stdout != data:
                        raise AssertionError(f"Fresh-process failure: {method} {dataset_id}")
                    size = len(data)
                    result = {
                        "dataset_id": dataset_id, "path": row["path"], "sha256": row["sha256"],
                        "input_bytes": size, "family": row["family"], "split": row["split"],
                        "source_id": row["source_id"], "size_class": row["size_class"],
                        "method": method, "chosen_method": choose_method(encoded),
                        "encoded_bytes": len(encoded), "ratio": len(encoded) / size if size else "",
                        "bits_per_byte": 8 * len(encoded) / size if size else "",
                        "encode_ms_median": statistics.median(enc_times), "encode_ms_max": max(enc_times),
                        "decode_ms_median": statistics.median(dec_times), "decode_ms_max": max(dec_times),
                        "combined_ms_max": max(e + d for e, d in zip(enc_times, dec_times)),
                        "fresh_decode_ms": fresh_ms, "roundtrip": True, "repeats": args.repeats,
                        "encoded_sha256": sha(encoded),
                    }
                    writer.writerow(result)
                    count += 1
                summary_stream.flush()
                trial_stream.flush()
                print(f"{args.run}: {number}/{len(datasets)} inputs, {count} method cases; "
                      f"{row['source_id']} ({row['size_class']})", flush=True)
    except BaseException as error:
        metadata.update(status="failed", finished_utc=timestamp(), completed_cases=count, error=repr(error))
        meta_path.write_text(json.dumps(metadata, indent=2) + "\n")
        raise
    metadata.update(status="complete", finished_utc=timestamp(), completed_cases=count,
                    elapsed_seconds=time.perf_counter() - start)
    meta_path.write_text(json.dumps(metadata, indent=2) + "\n")
    print(f"Completed {count} cases, {count * args.repeats} timed round trips, {count} fresh-process checks.")


if __name__ == "__main__":
    main()
