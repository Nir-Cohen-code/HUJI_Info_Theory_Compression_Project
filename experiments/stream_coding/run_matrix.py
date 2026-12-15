#!/usr/bin/env python3
"""Finite, resumable development/ablation/validation matrix for stream coding.

Each measurement runs in a fresh isolated process. Checkpoints are between
workers; --max-seconds limits a session, not the experiment or a running trial.
The fsynced trial_records.jsonl journal is authoritative. CSV and component
views can be rebuilt from it after an interrupted write without losing trials.
"""
import argparse
from collections import defaultdict
import csv
from datetime import datetime, timezone
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import random
import signal
import statistics
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
from stream_codec import from_dict
from variants import INITIAL, QUESTIONS, direct_variants, explore_variants, select_variant
from legacy import OLD
from datasets import load_core

SEED = 20261214
FIELDS = (
    "trial_id", "case_id", "path", "sha256", "phase", "variant", "trial",
    "split", "family", "source_id", "size_class", "input_bytes", "native_bytes",
    "encoded_bytes", "native_header_bytes", "native_body_bytes", "returned_header_bytes",
    "returned_body_bytes", "header_raw_bytes", "model_raw_bytes", "header_structure_raw_bytes",
    "outer_framing_bytes", "stored", "layout", "literal_count", "match_count", "matched_bytes",
    "mean_match_length", "max_distance", "hash_probes", "encode_ms", "decode_ms",
    "combined_ms", "fresh_decode_ms", "roundtrip", "native_roundtrip", "encoded_sha256",
    "native_sha256", "wall_ms", "status", "error",
)
NEW_RUNTIME = ("arithmetic.py", "rans.py", "probability.py", "layouts.py", "legacy.py",
               "model_headers.py", "stream_codec.py", "variants.py", "worker.py", "run_matrix.py", "protocol.json")
OLD_RUNTIME = ("codec.py", "configs.py", "entropy.py", "lz77.py", "datasets.py")


def utc():
    return datetime.now(timezone.utc).isoformat()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def sha(path):
    return digest(path.read_bytes())


def atomic_json(path, value):
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w") as stream:
        json.dump(value, stream, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def config_key(config):
    return json.dumps(config.dictionary(), sort_keys=True, separators=(",", ":"))


def process_identity(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]
    except (FileNotFoundError, ProcessLookupError):
        return None


class SegmentEnd(Exception):
    pass


class Experiment:
    def __init__(self, directory, max_seconds, resume=False):
        self.out = directory
        self.max_seconds = max_seconds
        self.core = load_core()
        if len(self.core) != 66 or sum(c["split"] == "dev" for c in self.core) != 33:
            raise ValueError("Expected the unchanged 66-case matrix with 33 development inputs")
        self.cases = {case["path"]: case for case in self.core}
        self.samples = defaultdict(list)
        self.attempts = defaultdict(int)
        self.broken = set()
        self.records = []
        self.phase = "setup"
        self.stop_requested = False
        self.last_print = 0.0
        self.selected = None
        self.code_paths = [HERE / name for name in NEW_RUNTIME] + [OLD / name for name in OLD_RUNTIME]
        if (HERE / "adaptive.py").exists():
            self.code_paths.append(HERE / "adaptive.py")
        if resume:
            if not directory.is_dir():
                raise ValueError("Cannot resume a missing run")
            self.acquire_lock()
            self.metadata = json.loads((directory / "metadata.json").read_text())
            if self.metadata["status"] in ("completed", "completed_with_failures"):
                raise ValueError("This finite matrix is already complete")
            pid = self.metadata.get("active_pid")
            if pid and process_identity(pid) == self.metadata.get("active_process_identity"):
                raise ValueError("The recorded matrix process is still running")
            self.descriptions = json.loads((directory / "configs.json").read_text())
            self.registry = {name: from_dict(value["config"]) for name, value in self.descriptions.items()}
            self.verify_sources()
            self.load_journal()
            self.rebuild_views()
            prior = json.loads((directory / "progress.json").read_text()) if (directory / "progress.json").exists() else {}
            self.elapsed_before = max(self.metadata.get("active_elapsed_seconds", 0.0), prior.get("active_elapsed_seconds", 0.0))
        else:
            directory.mkdir(parents=True, exist_ok=False)
            self.acquire_lock()
            self.registry = dict(INITIAL)
            self.descriptions = {name: {"config": config.dictionary(), "question": QUESTIONS.get(name, "Initial comparison")}
                                 for name, config in self.registry.items()}
            self.elapsed_before = 0.0
            self.metadata = {
                "status": "setup", "created_utc": utc(), "python": sys.version,
                "platform": platform.platform(), "command": sys.argv, "order_seed": SEED,
                "core_inputs": len(self.core), "development_inputs": 33,
                "initial_variants": list(INITIAL), "worker_timeout_seconds": 120,
                "code_sha256": {str(path.relative_to(ROOT)): sha(path) for path in self.code_paths},
                "core_dataset_sha256": sha(OLD / "core_datasets.csv"),
                "single_worker": True, "fixed_experiment_duration": False,
                "timing": "Fresh worker; timed full native encode plus raw selection, then returned-stream decode. Input I/O, native fallback verification, and fresh decoding excluded from those two timings.",
                "fresh_decoding": "First successful case/variant pair: encoded stdin only, Python -I, empty cwd.",
                "byte_accounting": "Every header and payload byte counts. Component model/framing bytes are raw internal-header sizes; compressed header wire cost is only reported at frame level.",
                "selection_scope": "Development text, small/sample inputs; size gate excludes stress/general/edge/course. All 33 development cases must pass; every sample combined time must be below 5000 ms.",
                "selection_policy": "variants.select_variant: recorded runtime policy; preserve prior 1% simplicity band. Additions explored only at the initial anchor; direct removals recomputed until stable, at most six rounds.",
                "validation_scope": "The 66 original inputs are reused from earlier experiments; validation is frozen before this experiment's holdout/course measurements, not a previously unseen dataset.",
                "resume_semantics": "Completed journal records are retained; successful repeats skipped; failed pairs not retried automatically. Uncommitted interrupted work is not a measurement. Active elapsed excludes between-session gaps and may omit time after the last checkpoint on an unhandled termination.",
                "segments": [],
            }
            for path in self.code_paths:
                target = directory / "code" / path.relative_to(ROOT)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(path.read_bytes())
            (directory / "core_datasets.csv").write_bytes((OLD / "core_datasets.csv").read_bytes())
            for filename in ("rans_tests.json", "arithmetic_checks.json", "adaptive_checks.json", "correctness.json", "pilot.json"):
                path = HERE / filename
                if path.exists():
                    (directory / filename).write_bytes(path.read_bytes())
            atomic_json(directory / "configs.json", self.descriptions)
            self.rebuild_views()
            self.verify_sources()
        selection_path = directory / "selection.json"
        if selection_path.exists():
            self.selected = json.loads(selection_path.read_text())
            self.verify_selection()
        elif any(record["row"]["split"] != "dev" for record in self.records):
            raise ValueError("Validation measurements exist without frozen selection")
        events_path = directory / "events.jsonl"
        if events_path.exists():
            raw_events = events_path.read_bytes()
            complete = raw_events.rfind(b"\n") + 1
            if complete != len(raw_events):
                archive = directory / "interruptions"
                archive.mkdir(exist_ok=True)
                (archive / f"uncommitted_events_tail_{time.time_ns()}.bin").write_bytes(raw_events[complete:])
                events_path.write_bytes(raw_events[:complete])
        self.events = events_path.open("a")
        self.journal = (directory / "trial_records.jsonl").open("a")
        self.stream = (directory / "trials.csv").open("a", newline="")
        self.writer = csv.DictWriter(self.stream, fieldnames=FIELDS)
        self.components = (directory / "components.jsonl").open("a")
        self.started = time.monotonic()
        self.segment = {"index": len(self.metadata["segments"]) + 1, "started_utc": utc(),
                        "active_elapsed_before_seconds": self.elapsed_before,
                        "max_seconds": max_seconds, "resumed": resume, "command": sys.argv}
        self.metadata["segments"].append(self.segment)
        self.metadata.update(status="running", active_pid=os.getpid(),
                             active_process_identity=process_identity(os.getpid()))
        atomic_json(directory / "metadata.json", self.metadata)
        self.event("segment_started", **self.segment)
        if self.selected:
            recorded_events = [json.loads(line) for line in (directory / "events.jsonl").read_text().splitlines()]
            if not any(event["event"] == "selection_frozen" for event in recorded_events):
                self.event("selection_frozen", selected_variant=self.selected["selected_variant"],
                           recovered_from_selection_file=True, selected_at_utc=self.selected["selected_at_utc"])
        self.progress(True)

    def acquire_lock(self):
        self.lock = (self.out / ".run.lock").open("a")
        try:
            fcntl.flock(self.lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.lock.close()
            raise ValueError("Another process holds this run's exclusive lock") from None

    def verify_sources(self):
        for relative, expected in self.metadata["code_sha256"].items():
            if sha(ROOT / relative) != expected:
                raise ValueError(f"Runtime source changed: {relative}")
            if sha(self.out / "code" / relative) != expected:
                raise ValueError(f"Runtime snapshot changed: {relative}")
        expected = self.metadata["core_dataset_sha256"]
        if sha(OLD / "core_datasets.csv") != expected or sha(self.out / "core_datasets.csv") != expected:
            raise ValueError("Core dataset registry changed")
        for case in self.core:
            path = ROOT / case["path"]
            if path.stat().st_size != int(case["bytes"]) or sha(path) != case["sha256"]:
                raise ValueError(f"Dataset input changed: {case['path']}")

    def verify_selection(self):
        expected = self.metadata.get("selection_sha256")
        if expected and sha(self.out / "selection.json") != expected:
            raise ValueError("Frozen selection file changed")
        if sha(self.out / "configs.json") != self.selected["configs_sha256"]:
            raise ValueError("Frozen configuration registry changed")
        name = self.selected["selected_variant"]
        if self.selected["config"] != self.registry[name].dictionary():
            # JSON changes tuples to lists, so compare serialized forms.
            if config_key(from_dict(self.selected["config"])) != config_key(self.registry[name]):
                raise ValueError("Frozen selection/config registry disagree")
        if self.selected["code_sha256"] != self.metadata["code_sha256"]:
            raise ValueError("Frozen selection/runtime hashes disagree")

    def load_journal(self):
        path = self.out / "trial_records.jsonl"
        if not path.exists():
            return
        raw = path.read_bytes()
        complete = raw.rfind(b"\n") + 1
        if complete != len(raw):
            archive = self.out / "interruptions"
            archive.mkdir(exist_ok=True)
            (archive / f"uncommitted_journal_tail_{time.time_ns()}.bin").write_bytes(raw[complete:])
            path.write_bytes(raw[:complete])
        seen = set()
        for line in raw[:complete].splitlines():
            record = json.loads(line)
            row = record["row"]
            case = self.cases[row["path"]]
            if row["trial_id"] in seen or row["sha256"] != case["sha256"] or row["variant"] not in self.registry:
                raise ValueError("Invalid or duplicate journal identity")
            seen.add(row["trial_id"])
            self.accept(record)

    def accept(self, record):
        row = record["row"]
        key = row["path"], row["variant"]
        self.attempts[key] = max(self.attempts[key], row["trial"])
        if row["status"] == "ok":
            if self.samples[key] and any(row[field] != self.samples[key][0][field]
                                         for field in ("encoded_sha256", "native_sha256", "encoded_bytes", "native_bytes")):
                raise ValueError("Nondeterministic hashes/sizes in repeated journal trials")
            self.samples[key].append(row)
        elif row["status"] in ("error", "timeout"):
            self.broken.add(key)
        self.records.append(record)

    @staticmethod
    def component_record(record):
        row = record["row"]
        return {**{name: row[name] for name in ("trial_id", "path", "variant", "trial", "phase", "status")},
                "components": record["components"]}

    def rebuild_views(self):
        csv_buffer = io.StringIO(newline="")
        writer = csv.DictWriter(csv_buffer, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(record["row"] for record in self.records)
        (self.out / "trials.csv").write_text(csv_buffer.getvalue(), newline="")
        (self.out / "components.jsonl").write_text("".join(json.dumps(self.component_record(record)) + "\n" for record in self.records))

    def event(self, kind, **values):
        self.events.write(json.dumps({"utc": utc(), "event": kind, **values}) + "\n")
        self.events.flush()
        os.fsync(self.events.fileno())

    def progress(self, force=False):
        segment_elapsed = time.monotonic() - self.started
        rows = [record["row"] for record in self.records]
        successful = [row for row in rows if row["status"] == "ok"]
        value = {"phase": self.phase, "active_elapsed_seconds": self.elapsed_before + segment_elapsed,
                 "segment_elapsed_seconds": segment_elapsed, "successful_trials": len(successful),
                 "failed_trials": len(self.broken), "unique_successful_pairs": sum(bool(rows) for rows in self.samples.values()),
                 "fresh_decoder_checks": sum(row["fresh_decode_ms"] != "" for row in successful),
                 "worker_wall_seconds": sum(row["wall_ms"] for row in rows) / 1000,
                 "measured_encode_seconds": sum(row["encode_ms"] for row in successful) / 1000,
                 "measured_decode_seconds": sum(row["decode_ms"] for row in successful) / 1000,
                 "selected_variant": self.selected["selected_variant"] if self.selected else None}
        atomic_json(self.out / "progress.json", value)
        if force or segment_elapsed - self.last_print >= 30:
            print(json.dumps(value), flush=True)
            self.last_print = segment_elapsed
        return value

    def boundary(self):
        if self.stop_requested or (self.out / "STOP").exists() or time.monotonic() - self.started >= self.max_seconds:
            raise SegmentEnd()

    def start_phase(self, phase):
        self.boundary()
        self.verify_sources()
        self.phase = phase
        self.event("phase_started", phase=phase, source_hashes_verified=True)
        self.progress(True)

    def end_phase(self):
        self.verify_sources()
        self.event("phase_completed", phase=self.phase, source_hashes_verified=True)

    def register(self, config, proposed, parent, change):
        key = config_key(config)
        for name, existing in self.registry.items():
            if config_key(existing) == key:
                return name
        name, suffix = proposed, 2
        while name in self.registry:
            name = f"{proposed}_{suffix}"
            suffix += 1
        self.registry[name] = config
        self.descriptions[name] = {"config": config.dictionary(), "question": change,
                                   "parent": parent, "change": change}
        atomic_json(self.out / "configs.json", self.descriptions)
        self.event("variant_registered", variant=name, parent=parent, change=change, config=config.dictionary())
        return name

    def register_family(self, parent, proposed, prefix):
        return {change: self.register(config, f"{prefix}_{change}", parent, change)
                for change, config in proposed.items()}

    def trial(self, case, variant, minimum):
        key = case["path"], variant
        if key in self.broken or len(self.samples[key]) >= minimum:
            return
        self.boundary()
        self.attempts[key] += 1
        attempt = self.attempts[key]
        identity = digest(case["path"].encode())[:16]
        row = {"trial_id": f"{variant}:{identity}:{attempt}", "case_id": case["path"],
               "path": case["path"], "sha256": case["sha256"], "phase": self.phase,
               "variant": variant, "trial": attempt, "input_bytes": int(case["bytes"]),
               **{field: case[field] for field in ("split", "family", "source_id", "size_class")}}
        request = {"path": case["path"], "sha256": case["sha256"],
                   "config": self.registry[variant].dictionary(), "fresh": not self.samples[key]}
        start = time.monotonic()
        process = subprocess.Popen([sys.executable, "-I", str(HERE / "worker.py")],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   start_new_session=True)
        components = []
        try:
            stdout, stderr = process.communicate(json.dumps(request).encode(), timeout=120)
            if process.returncode:
                raise RuntimeError(stderr.decode(errors="replace")[-6000:])
            result = json.loads(stdout)
            components = result.pop("components")
            if result["status"] != "ok" or not result["roundtrip"] or not result["native_roundtrip"]:
                raise AssertionError("Worker did not verify complete reconstruction")
            if self.samples[key] and any(result[field] != self.samples[key][0][field]
                                         for field in ("encoded_sha256", "native_sha256", "encoded_bytes", "native_bytes")):
                raise AssertionError("Repeated encoding changed bytes")
            row.update(result)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
            row.update(status="timeout", error="120-second isolated worker timeout")
        except Exception as error:
            row.update(status="error", error=repr(error))
        except BaseException:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.communicate()
            raise
        row["wall_ms"] = (time.monotonic() - start) * 1000
        record = {"row": row, "components": components}
        self.journal.write(json.dumps(record, separators=(",", ":")) + "\n")
        self.journal.flush()
        os.fsync(self.journal.fileno())
        self.accept(record)
        self.writer.writerow(row)
        self.stream.flush()
        self.components.write(json.dumps(self.component_record(record)) + "\n")
        self.components.flush()
        if row["status"] != "ok":
            self.event("trial_failed", path=case["path"], variant=variant, status=row["status"], error=row["error"])
        self.progress()

    def sweep(self, cases, variants, repeats=1):
        # Recreate phase order on resume. Completed cells are simply skipped.
        seed = SEED ^ int(digest(self.phase.encode())[:16], 16)
        rng = random.Random(seed)
        order = list(cases)
        rng.shuffle(order)
        for repeat in range(1, repeats + 1):
            for case in order:
                methods = list(dict.fromkeys(variants))
                rng.shuffle(methods)
                for variant in methods:
                    self.trial(case, variant, repeat)

    def score(self, variant):
        development = [case for case in self.core if case["split"] == "dev"]
        if any(not self.samples[(case["path"], variant)] or (case["path"], variant) in self.broken for case in development):
            return None
        primary = [case for case in development if case["family"] == "text" and case["size_class"] != "stress_1mib"]
        sample_rows = [self.samples[(case["path"], variant)][0] for case in development if case["size_class"] == "sample_65728"]
        worst = max(row["combined_ms"] for row in sample_rows)
        if worst >= 5000:
            return None
        encoded = sum(self.samples[(case["path"], variant)][0]["encoded_bytes"] for case in primary)
        original = sum(int(case["bytes"]) for case in primary)
        return {"ratio": encoded / original, "encoded_bytes": encoded, "input_bytes": original,
                "primary_cases": len(primary), "worst_sample_combined_ms": worst,
                "primary_encode_ms_sum": sum(self.samples[(case["path"], variant)][0]["encode_ms"] for case in primary)}

    def choose(self, names=None):
        names = list(self.registry if names is None else names)
        scores = {name: score for name in names if (score := self.score(name)) is not None}
        if not scores:
            raise RuntimeError("No candidate passed all development correctness/time gates")
        selected = select_variant({name: self.registry[name] for name in names}, scores)
        if selected not in scores:
            raise ValueError("Selection policy returned an ineligible candidate")
        return selected, scores

    def freeze(self, state, exploration, comparisons, scores):
        current = state["current"]
        self.selected = {"selected_variant": current, "config": self.registry[current].dictionary(),
                         "dev_score": scores[current], "development_scores": scores,
                         "direct_knockouts": comparisons,
                         "selected_family": list(dict.fromkeys([current, *comparisons.values()])),
                         "stage1_anchor": state["anchor"], "exploration": exploration, "pruning": state["rounds"],
                         "selected_at_utc": utc(), "based_only_on_split": "dev",
                         "selection_policy": self.metadata["selection_policy"],
                         "configs_sha256": sha(self.out / "configs.json"),
                         "code_sha256": self.metadata["code_sha256"]}
        atomic_json(self.out / "selection.json", self.selected)
        self.metadata["selection_sha256"] = sha(self.out / "selection.json")
        atomic_json(self.out / "metadata.json", self.metadata)
        self.event("selection_frozen", selected_variant=current, config=self.selected["config"],
                   dev_score=self.selected["dev_score"], selected_family=self.selected["selected_family"])
        self.progress(True)

    def develop(self):
        development = [case for case in self.core if case["split"] == "dev"]
        stage1_path = self.out / "stage1_selection.json"
        if not stage1_path.exists():
            self.start_phase("development_initial")
            self.sweep(development, list(INITIAL))
            self.end_phase()
            anchor, scores = self.choose(INITIAL)
            atomic_json(stage1_path, {"selected_variant": anchor, "config": self.registry[anchor].dictionary(),
                                      "scores": scores, "selected_at_utc": utc(), "based_only_on_split": "dev"})
            self.event("stage1_anchor_selected", variant=anchor)
        else:
            anchor = json.loads(stage1_path.read_text())["selected_variant"]
        exploration_base = "combined_rans" if self.registry[anchor].legacy else anchor
        exploration = self.register_family(exploration_base, explore_variants(self.registry[exploration_base]), "explore")
        initial_direct = self.register_family(anchor, direct_variants(self.registry[anchor]), "direct")
        self.start_phase("development_exploration")
        self.sweep(development, list(dict.fromkeys([*exploration.values(), *initial_direct.values()])))
        self.end_phase()
        state_path = self.out / "development_state.json"
        if state_path.exists():
            state = json.loads(state_path.read_text())
        else:
            current, _ = self.choose()
            state = {"anchor": anchor, "current": current, "rounds": []}
            atomic_json(state_path, state)
        if state["rounds"] and state["rounds"][-1]["decision"] == "stable":
            # A crash may occur after committing the stable development state
            # but before writing the frozen selection. Do not retune on resume.
            last = state["rounds"][-1]
            self.freeze(state, exploration, last["comparisons"], last["scores"])
            return
        for index in range(len(state["rounds"]), 6):
            current = state["current"]
            comparisons = self.register_family(current, direct_variants(self.registry[current]), f"direct{index}")
            self.start_phase(f"development_direct_{index}")
            self.sweep(development, list(dict.fromkeys(comparisons.values())))
            self.end_phase()
            chosen, scores = self.choose()
            decision = {"round": index, "current": current, "comparisons": comparisons,
                        "chosen": chosen, "scores": scores,
                        "decision": "stable" if chosen == current else "update development winner; test its direct removals"}
            state["rounds"].append(decision)
            state["current"] = chosen
            atomic_json(state_path, state)
            if chosen != current:
                continue
            self.freeze(state, exploration, comparisons, scores)
            return
        raise RuntimeError("Direct-removal selection did not stabilize within six rounds")

    def run(self):
        status = "failed"
        previous_handlers = {}
        def stop(signum, _frame):
            self.stop_requested = True
            self.event("signal_received", signal=signum, action="finish current worker, then pause")
        for signum in (signal.SIGTERM, signal.SIGINT):
            previous_handlers[signum] = signal.signal(signum, stop)
        try:
            if self.selected is None:
                self.develop()
            self.verify_selection()
            self.start_phase("core_validation")
            self.sweep(self.core, list(self.registry))
            self.end_phase()
            self.metadata["core_validation_complete"] = all(
                self.samples[(case["path"], name)] for case in self.core for name in self.registry)
            self.start_phase("selected_family_repeats")
            self.sweep(self.core, self.selected["selected_family"], repeats=3)
            self.end_phase()
            self.metadata["selected_repeats_complete"] = all(
                len(self.samples[(case["path"], name)]) >= 3
                for case in self.core for name in self.selected["selected_family"])
            status = "completed_with_failures" if self.broken else "completed"
            self.event("matrix_completed", status=status)
        except SegmentEnd:
            status = "segment_paused"
            self.event("segment_paused", reason="signal/STOP" if self.stop_requested or (self.out / "STOP").exists() else "session duration")
        except BaseException as error:
            self.event("run_error", error=repr(error))
            raise
        finally:
            value = self.progress(True)
            self.segment.update(ended_utc=utc(), status=status,
                                active_seconds=value["segment_elapsed_seconds"],
                                active_elapsed_after_seconds=value["active_elapsed_seconds"])
            self.metadata.update(value, status=status, active_pid=None, active_process_identity=None,
                                 last_checkpoint_utc=utc(), registry_variants=len(self.registry))
            atomic_json(self.out / "metadata.json", self.metadata)
            self.event("segment_ended", **self.segment)
            for stream in (self.events, self.journal, self.stream, self.components):
                stream.close()
            self.lock.close()
            for signum, handler in previous_handlers.items():
                signal.signal(signum, handler)
            print(json.dumps({"status": status, **value}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", default="main", help="new results directory name")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--max-seconds", type=float, default=900,
                        help="pause between workers after this session duration; no fixed matrix budget")
    args = parser.parse_args()
    if args.max_seconds <= 0 or Path(args.run).name != args.run or args.run in (".", ".."):
        parser.error("Invalid run name or session duration")
    Experiment(HERE / "results" / args.run, args.max_seconds, resume=args.resume).run()


if __name__ == "__main__":
    main()
