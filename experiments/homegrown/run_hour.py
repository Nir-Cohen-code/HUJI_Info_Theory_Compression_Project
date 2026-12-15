#!/usr/bin/env python3
"""Run real, sequential compression work for a bounded one-hour experiment.

Priority: development -> direct feature pruning -> freeze -> validation ->
selected-feature repeats -> all-core repeats -> stratified additional regions.
No waiting or idle padding is used to fill the hour. Each trial is isolated and
the final worker is stopped at the deadline if necessary, with an explicit record.
"""
import argparse
import csv
import hashlib
import json
import os
import platform
import random
import signal
import statistics
import subprocess
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from configs import CONFIGS, QUESTIONS, config_key, knockouts, simplicity
from datasets import load_core, load_extensions

HERE = Path(__file__).resolve().parent
FIELDS = (
    "case_id", "path", "sha256", "phase", "variant", "trial", "split", "family", "source_id",
    "size_class", "input_bytes", "native_bytes", "encoded_bytes", "native_header_bytes",
    "native_body_bytes", "stored", "literal_count", "match_count", "matched_bytes",
    "mean_match_length", "max_distance", "hash_probes", "encode_ms", "decode_ms",
    "combined_ms", "fresh_decode_ms", "roundtrip", "native_roundtrip", "encoded_sha256",
    "native_sha256", "wall_ms", "status", "error",
)


def utc():
    return datetime.now(timezone.utc).isoformat()


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class BudgetEnd(Exception):
    pass


class StopRequested(Exception):
    pass


class Experiment:
    def __init__(self, directory, duration):
        self.out = directory
        directory.mkdir(parents=True, exist_ok=False)
        self.core, self.extensions = load_core(), load_extensions()
        self.registry = dict(CONFIGS)
        self.descriptions = {name: {"config": cfg.dictionary(), "question": QUESTIONS[name]}
                             for name, cfg in self.registry.items()}
        self.samples = defaultdict(list)
        self.attempts = defaultdict(int)
        self.broken = set()
        self.events = (directory / "events.jsonl").open("w")
        self.stream = (directory / "trials.csv").open("w", newline="")
        self.writer = csv.DictWriter(self.stream, fieldnames=FIELDS)
        self.writer.writeheader()
        self.phase = "setup"
        self.count = self.failures = self.fresh_checks = 0
        self.worker_seconds = self.encode_seconds = self.decode_seconds = 0.0
        self.selection = None
        self.core_validation_complete = False
        self.selected_repeats_complete = False
        self.core_repeats_complete = False
        self.last_print = 0
        self.rng = random.Random(20261214)
        code_paths = [HERE / name for name in ("codec.py", "configs.py", "entropy.py", "lz77.py",
                                               "datasets.py", "worker.py", "run_hour.py", "check_codec.py", "protocol.json")]
        (directory / "code").mkdir()
        for path in code_paths:
            (directory / "code" / path.name).write_bytes(path.read_bytes())
        for name in ("core_datasets.csv", "extension_datasets.csv", "correctness.json", "pilot.json"):
            path = HERE / name
            if path.exists():
                (directory / name).write_bytes(path.read_bytes())
        cpu = next((line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                    if line.startswith("model name")), platform.processor())
        self.metadata = {
            "status": "running", "target_seconds": duration, "python": sys.version,
            "platform": platform.platform(), "cpu_model": cpu, "command": sys.argv,
            "code_sha256": {path.name: sha(path) for path in code_paths},
            "core_dataset_sha256": sha(HERE / "core_datasets.csv"),
            "extension_dataset_sha256": sha(HERE / "extension_datasets.csv"),
            "core_inputs": len(self.core), "extension_inputs_available": len(self.extensions),
            "initial_variants": list(CONFIGS), "single_worker": True,
            "timing": "One actual encode+raw-selection and decode per trial; input I/O excluded; new worker per trial.",
            "fresh_decoding": "Encoded stdin only, empty working directory, once per successful case/variant pair.",
            "native_check": "Native streams are also decoded when raw fallback wins, outside the measured returned-stream decode time.",
            "extension_interpretation": "Additional byte regions of known sources; not independent new source files.",
            "validation_interpretation": "Source-separated within this experiment; core validation reused from the preliminary library study.",
        }
        self.persist_configs()
        # The hour starts after setup/snapshots, immediately before actual work.
        self.started = time.monotonic()
        self.deadline = self.started + duration
        self.metadata["started_utc"] = utc()
        self.metadata["deadline_utc"] = datetime.fromtimestamp(time.time() + duration, timezone.utc).isoformat()
        self.save_metadata()

    def save_metadata(self):
        (self.out / "metadata.json").write_text(json.dumps(self.metadata, indent=2) + "\n")

    def persist_configs(self):
        (self.out / "configs.json").write_text(json.dumps(self.descriptions, indent=2) + "\n")

    def event(self, kind, **values):
        self.events.write(json.dumps({"utc": utc(), "event": kind, **values}) + "\n")
        self.events.flush()

    def progress(self, force=False):
        elapsed = time.monotonic() - self.started
        status = {"phase": self.phase, "elapsed_seconds": elapsed,
                  "remaining_seconds": max(0, self.deadline - time.monotonic()),
                  "successful_trials": self.count, "failed_trials": self.failures,
                  "unique_successful_pairs": sum(bool(v) for v in self.samples.values()),
                  "fresh_decoder_checks": self.fresh_checks,
                  "worker_wall_seconds": self.worker_seconds,
                  "selected_variant": self.selection["selected_variant"] if self.selection else None}
        (self.out / "progress.json").write_text(json.dumps(status, indent=2) + "\n")
        if force or elapsed - self.last_print >= 30:
            print(json.dumps(status), flush=True)
            self.last_print = elapsed

    def phase_start(self, phase):
        self.phase = phase
        self.event("phase_started", phase=phase)
        self.progress(True)

    def register(self, config, proposed, parent, change):
        key = config_key(config)
        for name, existing in self.registry.items():
            if config_key(existing) == key:
                return name
        name = proposed
        suffix = 2
        while name in self.registry:
            name = proposed + f"_{suffix}"
            suffix += 1
        self.registry[name] = config
        self.descriptions[name] = {"config": config.dictionary(), "parent": parent,
                                   "change": change, "question": "Direct removal at selected encoder settings."}
        self.persist_configs()
        return name

    def trial(self, case, variant, minimum_repeats):
        if (self.out / "STOP").exists():
            raise StopRequested()
        key = case["path"], variant
        if key in self.broken or len(self.samples[key]) >= minimum_repeats:
            return
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise BudgetEnd()
        self.attempts[key] += 1
        row = {"case_id": case["path"], "path": case["path"], "sha256": case["sha256"],
               "phase": self.phase, "variant": variant, "trial": self.attempts[key],
               "split": case["split"], "family": case["family"], "source_id": case["source_id"],
               "size_class": case["size_class"], "input_bytes": int(case["bytes"])}
        request = {"path": case["path"], "sha256": case["sha256"],
                   "config": self.registry[variant].dictionary(), "fresh": not self.samples[key]}
        timeout = min(45.0, remaining)
        start = time.monotonic()
        process = subprocess.Popen([sys.executable, "-I", str(HERE / "worker.py")],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   start_new_session=True)
        budget_interrupted = False
        try:
            stdout, stderr = process.communicate(json.dumps(request).encode(), timeout=timeout)
            if process.returncode:
                raise RuntimeError(stderr.decode(errors="replace")[-6000:])
            result = json.loads(stdout)
            if self.samples[key] and (result["encoded_sha256"] != self.samples[key][0]["encoded_sha256"]
                                      or result["native_sha256"] != self.samples[key][0]["native_sha256"]):
                raise AssertionError("Repeated encoding changed size/bytes")
            row.update(result)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.communicate()
            budget_interrupted = remaining <= 45.0
            row.update(status="budget_interrupted" if budget_interrupted else "timeout",
                       error="Hour deadline interrupted this uncompleted trial" if budget_interrupted else "45-second worker limit")
        except Exception as error:
            row.update(status="error", error=repr(error))
        except BaseException:
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.communicate()
            raise
        elapsed = time.monotonic() - start
        self.worker_seconds += elapsed
        row["wall_ms"] = elapsed * 1000
        self.writer.writerow(row)
        self.stream.flush()
        if row["status"] == "ok":
            self.samples[key].append(row)
            self.count += 1
            self.encode_seconds += row["encode_ms"] / 1000
            self.decode_seconds += row["decode_ms"] / 1000
            self.fresh_checks += int(row["fresh_decode_ms"] != "")
        else:
            self.failures += int(not budget_interrupted)
            self.event("trial_failed", path=case["path"], variant=variant,
                       status=row["status"], error=row["error"])
            self.broken.add(key)
        self.progress()
        if budget_interrupted or time.monotonic() >= self.deadline:
            raise BudgetEnd()

    def sweep(self, cases, variants, repeats=1):
        order = list(cases)
        self.rng.shuffle(order)
        for repetition in range(1, repeats + 1):
            for case in order:
                methods = list(variants)
                self.rng.shuffle(methods)
                for variant in methods:
                    self.trial(case, variant, repetition)

    def score(self, variant):
        development = [c for c in self.core if c["split"] == "dev"]
        if any(not self.samples[(c["path"], variant)] or (c["path"], variant) in self.broken for c in development):
            return None
        primary = [c for c in development if c["family"] == "text" and c["size_class"] != "stress_1mib"]
        encoded = sum(self.samples[(c["path"], variant)][0]["encoded_bytes"] for c in primary)
        original = sum(int(c["bytes"]) for c in primary)
        sample_rows = [r for c in development if c["size_class"] == "sample_65728"
                       for r in self.samples[(c["path"], variant)]]
        worst = max(r["combined_ms"] for r in sample_rows)
        if worst >= 5000:
            return None
        return {"ratio": encoded / original, "encoded_bytes": encoded, "input_bytes": original,
                "primary_cases": len(primary), "worst_sample_combined_ms": worst,
                "primary_encode_ms_sum": sum(statistics.median(r["encode_ms"] for r in self.samples[(c["path"], variant)])
                                             for c in primary)}

    def choose_and_prune(self):
        scores = {name: self.score(name) for name in self.registry if name != "store"}
        scores = {name: value for name, value in scores.items() if value is not None}
        if not scores:
            raise RuntimeError("No compressed method passed development correctness/time gates")
        anchor = min(value["ratio"] for value in scores.values())
        near = [name for name, score in scores.items() if score["ratio"] <= anchor * 1.01]
        current = min(near, key=lambda n: (simplicity(self.registry[n]), scores[n]["primary_encode_ms_sum"], n))
        pruning = []
        development = [c for c in self.core if c["split"] == "dev"]
        self.phase_start("development_feature_pruning")
        final_comparisons = {}
        for step in range(8):
            comparisons = {change: self.register(cfg, f"prune{step}_{change}", current, change)
                           for change, cfg in knockouts(self.registry[current]).items()}
            self.sweep(development, list(dict.fromkeys(comparisons.values())))
            available = {name: self.score(name) for name in [current, *comparisons.values()]}
            available = {name: score for name, score in available.items() if score is not None}
            anchor = min(anchor, *(score["ratio"] for score in available.values()))
            eligible = [name for name, score in available.items()
                        if score["ratio"] <= 1.01 * anchor and simplicity(self.registry[name]) < simplicity(self.registry[current])]
            step_record = {"current": current, "score": self.score(current), "global_best_ratio": anchor,
                           "comparisons": {change: {"variant": name, "score": self.score(name)}
                                           for change, name in comparisons.items()}}
            if not eligible:
                step_record["decision"] = "No simpler direct knockout stays within 1% of the best observed development text score."
                pruning.append(step_record)
                final_comparisons = comparisons
                break
            chosen = min(eligible, key=lambda n: (simplicity(self.registry[n]), available[n]["primary_encode_ms_sum"], n))
            step_record.update(decision="Remove a mechanism/search cost and recompute direct knockouts.", chosen=chosen)
            pruning.append(step_record)
            current = chosen
        else:
            raise RuntimeError("Pruning did not converge within its bounded mechanism count")
        self.selection = {
            "selected_variant": current, "config": self.registry[current].dictionary(),
            "dev_score": self.score(current), "global_best_development_ratio": anchor,
            "pruning": pruning, "direct_knockouts": final_comparisons,
            "selected_at_utc": utc(), "based_only_on_split": "dev",
            "primary": "Text, sample-sized and small; general/edge/course/stress excluded from the size objective.",
            "simplicity_rule": "Fewest mechanisms, then lower search/window, within 1% of best observed development text ratio.",
            "scope": "Freeze before this homegrown validation. Validation set was previously used for library comparisons.",
            "code_sha256": self.metadata["code_sha256"],
        }
        (self.out / "selection.json").write_text(json.dumps(self.selection, indent=2) + "\n")
        self.event("selection_frozen", selected_variant=current, config=self.selection["config"], dev_score=self.selection["dev_score"])
        self.progress(True)
        return list(dict.fromkeys([current, *final_comparisons.values()]))

    def run(self):
        final_status = "completed"
        try:
            self.phase_start("development_main")
            self.sweep([c for c in self.core if c["split"] == "dev"], list(CONFIGS))
            selected_family = self.choose_and_prune()
            validation_variants = list(dict.fromkeys([*CONFIGS, *selected_family]))
            self.phase_start("validation_main")
            self.sweep([c for c in self.core if c["split"] != "dev"], validation_variants)
            self.core_validation_complete = True
            self.phase_start("selected_feature_repeats")
            self.sweep(self.core, selected_family, repeats=3)
            self.selected_repeats_complete = True
            self.phase_start("core_repeats")
            self.sweep(self.core, list(CONFIGS), repeats=3)
            self.core_repeats_complete = True
            self.phase_start("extended_source_regions")
            # Extension loader supplies balanced source order; do not reshuffle it.
            for case in self.extensions:
                methods = list(selected_family)
                self.rng.shuffle(methods)
                for variant in methods:
                    self.trial(case, variant, 1)
            # If exceptionally fast, improve timing precision on those actual regions.
            repetition = 2
            while time.monotonic() < self.deadline:
                before = self.worker_seconds
                for case in self.extensions:
                    for variant in selected_family:
                        self.trial(case, variant, repetition)
                if self.worker_seconds == before:
                    raise RuntimeError("No executable test work remains; refusing idle padding")
                repetition += 1
        except BudgetEnd:
            final_status = "completed_budget" if self.core_validation_complete else "budget_exhausted_incomplete_core"
        except StopRequested:
            final_status = "user_stopped"
            self.event("stop_requested", source="STOP file")
        except BaseException as error:
            final_status = "failed"
            self.event("run_error", error=repr(error))
            raise
        finally:
            self.progress(True)
            self.metadata.update(status=final_status, finished_utc=utc(),
                                 elapsed_seconds=time.monotonic() - self.started,
                                 worker_wall_seconds=self.worker_seconds,
                                 measured_encode_seconds=self.encode_seconds,
                                 measured_decode_seconds=self.decode_seconds,
                                 successful_trials=self.count, failed_trials=self.failures,
                                 fresh_decoder_checks=self.fresh_checks,
                                 core_validation_complete=self.core_validation_complete,
                                 selected_repeats_complete=self.selected_repeats_complete,
                                 core_repeats_complete=self.core_repeats_complete)
            self.save_metadata()
            self.events.close()
            self.stream.close()
            print(json.dumps(self.metadata, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=3600)
    parser.add_argument("--run", default="hour_run")
    args = parser.parse_args()
    if args.seconds <= 0 or Path(args.run).name != args.run or args.run in (".", ".."):
        parser.error("Invalid duration/run name")
    Experiment(HERE / "results" / args.run, args.seconds).run()


if __name__ == "__main__":
    main()
