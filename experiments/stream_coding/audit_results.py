#!/usr/bin/env python3
"""Read-only audit of recorded stream experiments; never import/run a codec.

Default mode audits a live, possibly incomplete snapshot. --final additionally
requires completed coverage/repeats. Output goes to stdout unless --output is
explicitly supplied. Frozen runtime and original trial records are not edited.
"""

import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

if __package__:
    from . import report
else:
    import report


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def complexity(config):
    """Independent, reporting-only transcription of the declared preference."""
    if config.get("legacy"):
        return 1, 0, 3
    layout = config["layout"]
    names = {"combined": ["token", "literal", "dist_slot", "dist_low"],
             "split": ["kind", "length", "literal", "dist_slot", "dist_low"],
             "sequence": ["run_slot", "run_low", "literal", "length", "dist_slot", "dist_low"]}[layout]
    streams = []
    for name in names:
        if name in {"run_low", "dist_low"} and config["low_bits"] == "position":
            streams.extend((f"{name}_b{bit:02d}", True)
                           for bit in range(20 if name == "run_low" else 19))
        else:
            streams.append((name, name in {"run_low", "dist_low"}))
    overrides = dict(config["overrides"])
    methods = [overrides.get(name, config["low_coder"] if bits else config["coder"])
               for name, bits in streams]
    engines = set(methods) - {"raw", "auto"}
    if "auto" in methods:
        engines |= set(config["auto_methods"]) - {"raw"}
    if config["header_huffman"]:
        engines.add("huffman")
    adaptive_models = int(bool(engines & {"adaptive0", "adaptive16"})) + int("adaptive16" in engines)
    if adaptive_models:
        engines -= {"adaptive0", "adaptive16"}
        engines.add("arithmetic")
    mechanisms = (1 + int(layout != "combined") + int(config["low_bits"] == "position")
                  + int(config["model_style"] != "rle") + int(config["header_huffman"])
                  + int("auto" in methods) + adaptive_models)
    return len(engines), mechanisms, sum(method != "raw" for method in methods)


def audit(run, final=False):
    metadata, configs, selection, core, trials, snapshots, warnings = report.load(run)
    measured, components, headers, options = report.aggregate(trials, configs)
    expected = report.expected_cohorts(core, trials)
    paired = report.ablations(measured, configs, selection, expected)
    core_by_path = {row["path"]: row for row in core}
    measured_by_key = {(row["path"], row["variant"]): row for row in measured}
    successful = [row for row in trials if row["status"] == "ok"]
    first = {}
    for row in successful:
        first.setdefault((row["path"], row["variant"]), row)
    checks = Counter()

    def require(condition, message, category):
        checks[category] += 1
        if not condition:
            raise AssertionError(message)

    recovery = report.recovery_summary(run, metadata)
    warnings.extend(recovery["warnings"])
    snapshots.update(recovery["evidence_sha256"])
    for interruption in recovery["interruptions"]:
        require(interruption["prefix_verified"], "Archived journal prefix not retained", "interruption_prefixes")

    # report.load already checks source snapshots and journal/view agreement.
    for relative, expected_hash in metadata["code_sha256"].items():
        require(digest(ROOT / relative) == expected_hash,
                "Live source changed: " + relative, "live_source_hashes")
    for name in ("correctness.json", "arithmetic_checks.json", "adaptive_checks.json", "rans_tests.json"):
        evidence = json.loads((run / name).read_text())
        for basename, expected_hash in evidence.get("source_sha256", {}).items():
            relative = "experiments/stream_coding/" + basename
            if relative in metadata["code_sha256"]:
                require(metadata["code_sha256"][relative] == expected_hash,
                        "Preflight/source mismatch: " + name + "/" + basename, "preflight_source_hashes")

    events, event_bytes = report.read_jsonl_snapshot(run / "events.jsonl", final, warnings)
    snapshots["events.jsonl"] = hashlib.sha256(event_bytes).hexdigest()
    freeze_indexes = [index for index, event in enumerate(events) if event["event"] == "selection_frozen"]
    for index, event in enumerate(events):
        if event["event"] == "phase_started" and event.get("phase") in {"core_validation", "selected_family_repeats"}:
            require(bool(freeze_indexes) and min(freeze_indexes) < index,
                    "Validation/repeat phase preceded selection freeze", "selection_chronology")

    parse_fields = ("literal_count", "match_count", "matched_bytes", "mean_match_length", "max_distance", "hash_probes")
    parses = {}
    for row in successful:
        require(row["variant"] in configs and row["path"] in core_by_path,
                "Trial outside the declared core/config registry", "trial_identity")
        case = core_by_path[row["path"]]
        require(all(row[key] == case[key] for key in ("sha256", "input_bytes", "split", "family", "source_id", "size_class")),
                "Trial/manifest disagreement", "trial_identity")
        if row["phase"].startswith("development"):
            require(row["split"] == "dev", "Nondevelopment input used in development phase", "split_discipline")
        if row["split"] != "dev":
            require(bool(selection), "Validation/course measured before recorded selection", "split_discipline")
        require(row["encoded_bytes"] == min(row["native_bytes"], row["input_bytes"] + 1),
                "Raw selection does not choose complete minimum", "complete_size_accounting")
        require(row["stored"] == (row["native_bytes"] >= row["input_bytes"] + 1),
                "Raw tie rule disagrees", "complete_size_accounting")
        parse = tuple(row[field] for field in parse_fields)
        require(parse == parses.setdefault(row["path"], parse),
                "Parser statistics vary across configurations", "fixed_parse")
        for component in row["components"]:
            attempts = component["attempted_coders"]
            ordering = ("raw", "huffman", "arithmetic", "rans", "adaptive0", "adaptive16")
            winner = min(attempts, key=lambda item: (item["local_complete_bytes"], ordering.index(item["coder"])))
            require(component["coder"] == winner["coder"],
                    "Local complete-cost selector did not choose its declared minimum", "local_coder_selection")
    for row in measured:
        require(row["fresh_decoder_checks"] >= 1,
                "Successful input/variant pair lacks fresh-process evidence", "fresh_decoding")

    # Compare each currently observed legacy input with original-hour bytes.
    old_path = HERE.parent / "homegrown/results/hour_run/trials.csv"
    old_rows = list(csv.DictReader(old_path.open()))
    old = {}
    for row in old_rows:
        if row["status"] == "ok" and row["variant"] == "lz_huff_lazy":
            old.setdefault(row["path"], row)
    legacy_paths = []
    for (path, variant), row in first.items():
        if variant != "legacy_selected":
            continue
        require(path in old, "Legacy input missing from original hour", "legacy_identity")
        for field in ("sha256", "input_bytes", "native_bytes", "encoded_bytes", "native_sha256", "encoded_sha256"):
            require(str(row[field]) == str(old[path][field]),
                    "Legacy differs from original hour: " + path + "/" + field, "legacy_identity")
        legacy_paths.append(path)

    # Reproduce recorded scores using first successful development observations.
    development = [case for case in core if case["split"] == "dev"]
    primary = [case for case in development if case["family"] == "text" and case["size_class"] != "stress_1mib"]
    dev_failures = {(row["path"], row["variant"]) for row in trials
                    if row["status"] != "ok" and row["phase"].startswith("development")}

    def score(name):
        if any((case["path"], name) not in first or (case["path"], name) in dev_failures for case in development):
            return None
        worst = max(first[(case["path"], name)]["combined_ms"] for case in development
                    if case["size_class"] == "sample_65728")
        if worst >= 5000:
            return None
        encoded = sum(first[(case["path"], name)]["encoded_bytes"] for case in primary)
        original = sum(case["input_bytes"] for case in primary)
        return {"ratio": encoded / original, "encoded_bytes": encoded, "input_bytes": original,
                "primary_cases": len(primary), "worst_sample_combined_ms": worst,
                "primary_encode_ms_sum": sum(first[(case["path"], name)]["encode_ms"] for case in primary)}

    selection_audits = []
    stage_path = run / "stage1_selection.json"
    decisions = []
    if stage_path.exists():
        stage = json.loads(stage_path.read_text())
        decisions.append(("initial_anchor", stage["selected_variant"], stage["scores"], metadata["initial_variants"]))
    if selection:
        for index, record in enumerate(selection["pruning"]):
            decisions.append(("pruning_" + str(index), record["chosen"], record["scores"], list(record["scores"])))
        decisions.append(("frozen_final", selection["selected_variant"], selection["development_scores"], list(configs)))
    for label, chosen, recorded, names in decisions:
        reconstructed = {name: value for name in names if (value := score(name)) is not None}
        require(set(reconstructed) == set(recorded), "Eligible score set differs: " + label, "selection_replay")
        for name, values in recorded.items():
            for field, value in values.items():
                require(abs(reconstructed[name][field] - value) < 1e-8,
                        "Recorded score differs: " + label + "/" + name + "/" + field, "selection_replay")
        best = min(value["ratio"] for value in reconstructed.values())
        eligible = [name for name, value in reconstructed.items() if value["ratio"] <= best * 1.01]
        expected_winner = min(eligible, key=lambda name: (complexity(configs[name]["config"]),
                                                        reconstructed[name]["primary_encode_ms_sum"], name))
        require(chosen == expected_winner, "Recorded preference differs: " + label, "selection_replay")
        selection_audits.append({"decision": label, "chosen": chosen, "best_ratio": best,
                                 "chosen_ratio": reconstructed[chosen]["ratio"], "within_band": eligible})

    # Paired report totals must use exactly the common successful input set.
    for pair in paired:
        candidate = {row["case_id"]: row for row in measured if row["variant"] == pair["candidate"]
                     and report.cohort_key(row) == tuple(pair[key] for key in ("dataset_group", "split", "family", "size_group"))}
        baseline = {row["case_id"]: row for row in measured if row["variant"] == pair["baseline"]
                    and report.cohort_key(row) == tuple(pair[key] for key in ("dataset_group", "split", "family", "size_group"))}
        common = set(candidate) & set(baseline)
        require(pair["cases_compared"] == len(common), "Pair coverage differs", "paired_comparisons")
        require(pair["delta_encoded_bytes"] == sum(candidate[key]["encoded_bytes"] - baseline[key]["encoded_bytes"] for key in common),
                "Pair size total differs", "paired_comparisons")

    missing_core = [(case["path"], variant) for case in core for variant in configs
                    if (case["path"], variant) not in measured_by_key]
    missing_repeats = [(case["path"], variant) for case in core for variant in selection.get("selected_family", [])
                       if measured_by_key.get((case["path"], variant), {}).get("repeats_ok", 0) < 3]
    selected_samples = [row for row in measured if row["variant"] == selection.get("selected_variant")
                        and row["size_class"] == "sample_65728"]
    sample_expected = sum(case["size_class"] == "sample_65728" for case in core)
    worst_sample = max((row["combined_ms_max"] for row in selected_samples), default=None)
    selected_errors = [row for row in trials if row["variant"] == selection.get("selected_variant")
                       and row["size_class"] == "sample_65728" and row["status"] != "ok"]
    sample_gate = {"expected_inputs": sample_expected, "observed_inputs": len(selected_samples),
                   "minimum_repeats": min((row["repeats_ok"] for row in selected_samples), default=0),
                   "worst_combined_ms": worst_sample, "non_ok_attempts": len(selected_errors),
                   "passes_with_complete_coverage": len(selected_samples) == sample_expected
                   and worst_sample is not None and worst_sample < 5000 and not selected_errors}
    if final:
        require(metadata.get("status") in report.FINAL_STATUSES, "Run is not finalized", "final_completion")
        require(bool(selection), "No frozen selection", "final_completion")
        require(not missing_core, "Final core coverage incomplete", "final_completion")
        require(not missing_repeats, "Final selected-family repetitions incomplete", "final_completion")
        require(len(legacy_paths) == len(core), "Final legacy identity coverage incomplete", "final_completion")
    return {"status": "passed_final" if final else "passed_available_snapshot",
            "audited_utc": datetime.now(timezone.utc).isoformat(), "run_status_observed": metadata.get("status"),
            "checks": dict(checks), "trial_status_counts": dict(Counter(row["status"] for row in trials)),
            "registered_variants": len(configs), "successful_pairs": len(measured),
            "legacy_original_hour_identical_inputs": len(legacy_paths),
            "core_inputs": len(core), "missing_core_pairs": len(missing_core),
            "selected_family_pairs_below_three_repeats": len(missing_repeats),
            "selected_observed_sample_gate": sample_gate,
            "recovery": recovery,
            "selection_replay": selection_audits, "snapshots": snapshots,
            "original_hour_trials_sha256": digest(old_path), "auditor_sha256": digest(Path(__file__)),
            "reporter_sha256": digest(Path(report.__file__)), "warnings": warnings,
            "interpretation": "No codecs executed. Native/header/body and journal checks use report.py; additional checks replay source identity, byte selection, parser statistics, local minima, original-hour identity, selection policy and paired totals. A live pass does not establish final coverage."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, default=HERE / "results/main")
    parser.add_argument("--final", action="store_true", help="assert completed full coverage and selected-family repeats")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = audit(args.run_dir.resolve(), final=args.final)
    data = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.write_text(data)
    print(data, end="")


if __name__ == "__main__":
    main()
