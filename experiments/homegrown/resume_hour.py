#!/usr/bin/env python3
"""Continue a frozen post-selection experiment in bounded active-time segments.

Existing CSV rows and selection/configuration files are never rewritten. Before
each segment, interruption evidence is copied verbatim into interruptions/segmentNN.
The original calendar deadline remains in metadata but is explicitly superseded:
recovery gaps do not count toward the 3,600 seconds of cumulative active runtime.
This driver cannot recover a run whose complete first-pass core matrix is missing.
"""

import argparse
import csv
import fcntl
import hashlib
import json
import math
import random
import shutil
import signal
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from configs import CONFIGS, Config
from datasets import load_core, load_extensions
from run_hour import BudgetEnd, Experiment, FIELDS, StopRequested, utc


HERE = Path(__file__).resolve().parent
INT_FIELDS = ("trial", "input_bytes", "native_bytes", "encoded_bytes", "native_header_bytes",
              "native_body_bytes", "literal_count", "match_count", "matched_bytes",
              "max_distance", "hash_probes")
FLOAT_FIELDS = ("mean_match_length", "encode_ms", "decode_ms", "combined_ms", "fresh_decode_ms", "wall_ms")
BOOL_FIELDS = ("stored", "roundtrip", "native_roundtrip")
ARCHIVE_NAMES = ("metadata.json", "progress.json", "events.jsonl", "trials.csv", "configs.json", "selection.json")


class SegmentEnd(Exception):
    pass


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def typed(row):
    row = dict(row)
    for field in INT_FIELDS:
        if row[field] != "":
            row[field] = int(row[field])
    for field in FLOAT_FIELDS:
        if row[field] != "":
            row[field] = float(row[field])
            if not math.isfinite(row[field]) or row[field] < 0:
                raise ValueError(f"Invalid numeric trial field: {field}")
    for field in BOOL_FIELDS:
        if row[field] != "":
            if row[field] not in ("True", "False"):
                raise ValueError(f"Invalid Boolean trial field: {field}")
            row[field] = row[field] == "True"
    return row


class ResumedExperiment(Experiment):
    def __init__(self, out, segment_seconds, reason, observed_exit_code):
        # Deliberately do not call Experiment.__init__: it creates a new run.
        self.out = out
        self.metadata = json.loads((out / "metadata.json").read_text())
        progress = json.loads((out / "progress.json").read_text())
        prior_status = self.metadata["status"]
        if prior_status not in ("running", "segment_paused"):
            raise ValueError(f"Cannot resume status {prior_status!r}")
        if prior_status == "running" and (not reason or observed_exit_code is None):
            raise ValueError("An externally interrupted running run requires --interruption-reason and --observed-exit-code")
        for name, checksum in self.metadata["code_sha256"].items():
            if digest(HERE / name) != checksum or digest(out / "code" / name) != checksum:
                raise ValueError(f"Frozen experiment source changed: {name}")
        for name, key in (("core_datasets.csv", "core_dataset_sha256"),
                          ("extension_datasets.csv", "extension_dataset_sha256")):
            if digest(HERE / name) != self.metadata[key] or digest(out / name) != self.metadata[key]:
                raise ValueError(f"Frozen dataset metadata changed: {name}")
        self.core, self.extensions = load_core(), load_extensions()
        self.descriptions = json.loads((out / "configs.json").read_text())
        self.registry = {name: Config(**entry["config"]) for name, entry in self.descriptions.items()}
        self.selection = json.loads((out / "selection.json").read_text())
        if self.selection["code_sha256"] != self.metadata["code_sha256"]:
            raise ValueError("Selection and experiment source hashes disagree")
        if self.registry[self.selection["selected_variant"]].dictionary() != self.selection["config"]:
            raise ValueError("Frozen selected configuration differs from registry")
        if any(self.registry.get(name) != config for name, config in CONFIGS.items()):
            raise ValueError("Original configuration registry changed")
        self.selected_family = list(dict.fromkeys([
            self.selection["selected_variant"], *self.selection["direct_knockouts"].values()]))
        if any(name not in self.registry for name in self.selected_family):
            raise ValueError("A frozen direct knockout is missing")
        self.samples, self.attempts = defaultdict(list), defaultdict(int)
        self.broken = set()
        self.count = self.failures = self.fresh_checks = 0
        self.worker_seconds = self.encode_seconds = self.decode_seconds = 0.0
        with (out / "trials.csv").open(newline="") as stream:
            reader = csv.DictReader(stream)
            if reader.fieldnames != list(FIELDS):
                raise ValueError("Trial CSV schema differs from the frozen runner")
            for raw in reader:
                row = typed(raw)
                key = row["path"], row["variant"]
                self.attempts[key] = max(self.attempts[key], row["trial"])
                self.worker_seconds += row["wall_ms"]
                if row["status"] == "ok":
                    if not row["roundtrip"] or not row["native_roundtrip"]:
                        raise ValueError("Recorded successful trial failed a round-trip check")
                    if self.samples[key] and any(row[field] != self.samples[key][0][field] for field in
                                                 ("encoded_bytes", "native_bytes", "encoded_sha256", "native_sha256")):
                        raise ValueError(f"Recorded repeated streams disagree: {key}")
                    self.samples[key].append(row)
                    self.count += 1
                    self.encode_seconds += row["encode_ms"] / 1000
                    self.decode_seconds += row["decode_ms"] / 1000
                    self.fresh_checks += int(row["fresh_decode_ms"] != "")
                else:
                    self.failures += int(row["status"] != "budget_interrupted")
                    self.broken.add(key)
        self.worker_seconds /= 1000
        first_pass = list(dict.fromkeys([*self.metadata["initial_variants"], *self.selected_family]))
        if not self.coverage(first_pass, 1):
            raise ValueError("Recovery requires a complete successful first-pass core matrix")
        self.core_validation_complete = True
        self.selected_repeats_complete = self.coverage(self.selected_family, 3)
        self.core_repeats_complete = self.coverage(self.metadata["initial_variants"], 3)
        if self.count != progress["successful_trials"] or self.failures != progress["failed_trials"]:
            raise ValueError("CSV counts disagree with the last durable progress record")
        if not math.isclose(self.worker_seconds, progress["worker_wall_seconds"], abs_tol=1e-6):
            raise ValueError("CSV worker time disagrees with the durable progress record")
        active_before = (progress["elapsed_seconds"] if prior_status == "running"
                         else self.metadata["active_elapsed_seconds"])
        target = float(self.metadata["target_seconds"])
        if not 0 <= active_before < target:
            raise ValueError("No active experiment budget remains")

        # Preserve all pre-resume evidence before changing any existing run file.
        interruptions = out / "interruptions"
        interruptions.mkdir(exist_ok=True)
        numbers = [int(p.name[7:]) for p in interruptions.glob("segment*") if p.name[7:].isdigit()]
        number = max(numbers, default=0) + 1
        archive = interruptions / f"segment{number:02d}"
        archive.mkdir()
        archived = {}
        for name in ARCHIVE_NAMES:
            shutil.copyfile(out / name, archive / name)
            archived[name] = {"sha256": digest(archive / name), "bytes": (archive / name).stat().st_size}
            if digest(out / name) != archived[name]["sha256"]:
                raise ValueError("Run changed while archiving; another controller may still be active")
        recovery_hash = digest(Path(__file__).resolve())
        shutil.copyfile(Path(__file__).resolve(), archive / "resume_hour.py")
        shutil.copyfile(Path(__file__).resolve(), out / "code" / f"resume_hour_segment{number:02d}.py")
        seed = 20261214 + number
        segment = {
            "number": number, "prior_status": prior_status, "active_elapsed_before": active_before,
            "requested_segment_seconds": segment_seconds, "scheduling_seed": seed,
            "resume_code_sha256": recovery_hash, "archive": archive.relative_to(out).as_posix(),
            "preserved_trial_prefix_bytes": archived["trials.csv"]["bytes"],
            "preserved_trial_prefix_sha256": archived["trials.csv"]["sha256"],
            "interruption_reason": reason if prior_status == "running" else "Normal between-trial segment boundary",
            "observed_exit_code": observed_exit_code if prior_status == "running" else None,
        }
        if prior_status == "running" and 128 <= observed_exit_code < 192:
            try:
                segment["observed_signal"] = signal.Signals(observed_exit_code - 128).name
            except ValueError:
                pass
        (archive / "archive_manifest.json").write_text(json.dumps({"archived_utc": utc(), "files": archived,
                                                                  "segment": segment}, indent=2) + "\n")
        self.events = (out / "events.jsonl").open("a")
        self.stream = (out / "trials.csv").open("a", newline="")
        self.writer = csv.DictWriter(self.stream, fieldnames=FIELDS)
        self.rng = random.Random(seed)
        self.phase = "recovery_setup"
        self.active_before = active_before
        self.segment = segment
        self.last_print = active_before
        self.segment_started = time.monotonic()
        self.started = self.segment_started - active_before
        self.deadline = self.segment_started + target - active_before
        self.segment_deadline = min(self.deadline, self.segment_started + segment_seconds)
        segment["started_utc"] = utc()
        self.metadata.setdefault("resume_segments", []).append(segment)
        self.metadata.update(
            status="running", original_deadline_utc_superseded=True,
            deadline_note="deadline_utc is the preserved original calendar deadline; cumulative active-time deadlines supersede it after recovery.",
            active_time_accounting="Prior durable elapsed plus each resumed segment's actual runtime; setup/recovery gaps and unrecorded original partial work are not credited.",
            active_elapsed_seconds=active_before,
            current_active_deadline_utc=datetime.fromtimestamp(time.time() + target - active_before, timezone.utc).isoformat(),
            current_segment_requested_seconds=segment_seconds,
            recovery_note="Frozen selection and all existing trial rows preserved; resume scheduling has a recorded new deterministic seed.",
        )
        self.save_metadata()
        self.event("interruption_recorded" if prior_status == "running" else "segment_resumed", **segment)

    def coverage(self, variants, repeats):
        return all(len(self.samples[(case["path"], variant)]) >= repeats
                   for case in self.core for variant in variants)

    def trial(self, case, variant, minimum_repeats):
        # The segment boundary never interrupts an encoder. The original hour
        # deadline still uses Experiment.trial's bounded worker cancellation.
        if time.monotonic() >= self.deadline:
            raise BudgetEnd()
        if time.monotonic() >= self.segment_deadline:
            raise SegmentEnd()
        return super().trial(case, variant, minimum_repeats)

    def run(self):
        status = "failed"
        try:
            if not self.selected_repeats_complete:
                self.phase_start("selected_feature_repeats")
                self.sweep(self.core, self.selected_family, repeats=3)
                self.selected_repeats_complete = self.coverage(self.selected_family, 3)
            if not self.core_repeats_complete:
                self.phase_start("core_repeats")
                self.sweep(self.core, self.metadata["initial_variants"], repeats=3)
                self.core_repeats_complete = self.coverage(self.metadata["initial_variants"], 3)
            self.phase_start("extended_source_regions")
            viable = [(case["path"], variant) for case in self.extensions for variant in self.selected_family
                      if (case["path"], variant) not in self.broken]
            if not viable:
                raise RuntimeError("No executable extension work remains; refusing idle padding")
            repetition = min(len(self.samples[key]) for key in viable) + 1
            while True:
                before = self.worker_seconds
                for case in self.extensions:
                    methods = list(self.selected_family)
                    self.rng.shuffle(methods)
                    for variant in methods:
                        self.trial(case, variant, repetition)
                if self.worker_seconds == before:
                    raise RuntimeError("No actual worker work occurred; refusing idle padding")
                repetition += 1
        except SegmentEnd:
            status = "segment_paused"
        except BudgetEnd:
            status = "completed_budget"
        except StopRequested:
            status = "user_stopped"
            self.event("stop_requested", source="STOP file")
        except BaseException as error:
            self.event("resume_error", error=repr(error))
            raise
        finally:
            self.progress(True)
            elapsed = time.monotonic() - self.started
            self.segment.update(finished_utc=utc(), active_elapsed_after=elapsed,
                                actual_segment_seconds=elapsed - self.active_before, status=status)
            self.metadata.update(
                status=status, finished_utc=utc(), elapsed_seconds=elapsed, active_elapsed_seconds=elapsed,
                worker_wall_seconds=self.worker_seconds, measured_encode_seconds=self.encode_seconds,
                measured_decode_seconds=self.decode_seconds, successful_trials=self.count,
                failed_trials=self.failures, fresh_decoder_checks=self.fresh_checks,
                core_validation_complete=True, selected_repeats_complete=self.selected_repeats_complete,
                core_repeats_complete=self.core_repeats_complete,
            )
            self.event("segment_finished", **self.segment)
            self.save_metadata()
            self.events.close()
            self.stream.close()
            print(json.dumps({"status": status, "active_elapsed_seconds": elapsed,
                              "successful_trials": self.count, "failed_trials": self.failures,
                              "remaining_seconds": max(0, self.metadata["target_seconds"] - elapsed)}, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", default="hour_run")
    parser.add_argument("--segment-seconds", type=float, default=900)
    parser.add_argument("--interruption-reason")
    parser.add_argument("--observed-exit-code", type=int)
    args = parser.parse_args()
    if Path(args.run).name != args.run or args.run in (".", "..") or not 0 < args.segment_seconds <= 900:
        parser.error("Use one run-directory name and a segment duration in (0, 900]")
    out = HERE / "results" / args.run
    # Prevent two recovery controllers from appending concurrently. The first
    # resume additionally requires the controller's explicit interruption report.
    with (out / ".resume.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        ResumedExperiment(out, args.segment_seconds, args.interruption_reason, args.observed_exit_code).run()


if __name__ == "__main__":
    main()
