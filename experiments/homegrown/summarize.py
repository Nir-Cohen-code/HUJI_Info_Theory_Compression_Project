#!/usr/bin/env python3
"""Summarize recorded homegrown trials without rerunning compression.

The fixed core and optional extensions are always separate. A compression ratio
counts each input once per variant, regardless of timing repetition count.
Paired changes use only common successful cases and expose their coverage.
"""
import argparse
import csv
import hashlib
import io
import json
import math
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import median


HERE = Path(__file__).resolve().parent
META = ("case_id", "path", "sha256", "split", "family", "source_id", "size_class", "input_bytes")
TIMES = ("encode_ms", "decode_ms", "combined_ms", "fresh_decode_ms", "wall_ms")
COUNTS = ("native_bytes", "encoded_bytes", "native_header_bytes", "native_body_bytes",
          "literal_count", "match_count", "matched_bytes", "max_distance", "hash_probes")
CORE_ORDER = (
    "store", "huff_only", "huff_boundary", "lz_fixed", "lz_fixed_lazy", "lz_huff",
    "lz_huff_lazy", "lz_huff_boundary", "lz_huff_boundary_lazy", "lz_huff_dense",
    "lz_huff_chain8", "lz_huff_chain128", "lz_huff_window8k", "lz_huff_window128k",
    "lz_huff_window1m", "lz_huff_min4",
)
# candidate, baseline, explanation: changes can be additions or removals.
STATIC_PAIRS = (
    ("huff_only", "store", "Byte-frequency coding without substring matching"),
    ("huff_boundary", "huff_only", "Add boundary context without LZ"),
    ("lz_fixed", "store", "Add fixed-code LZ matching"),
    ("lz_fixed_lazy", "lz_fixed", "Add lazy parsing under fixed codes"),
    ("lz_huff", "lz_fixed", "Add entropy coding to the same greedy parser"),
    ("lz_huff", "huff_only", "Add the LZ package to global literal Huffman"),
    ("lz_huff_lazy", "lz_huff", "Add lazy parsing under Huffman codes"),
    ("lz_huff_boundary", "lz_huff", "Add boundary context under greedy parsing"),
    ("lz_huff_boundary_lazy", "lz_huff_lazy", "Add boundary context under lazy parsing"),
    ("lz_huff_boundary_lazy", "lz_huff_boundary", "Add lazy parsing with boundary context"),
    ("lz_huff", "lz_huff_dense", "Compact rather than dense model headers"),
    ("lz_huff_chain8", "lz_huff", "Reduce chain search from 32 to 8"),
    ("lz_huff_chain128", "lz_huff", "Increase chain search from 32 to 128"),
    ("lz_huff_window8k", "lz_huff", "Reduce history from 32 to 8 KiB"),
    ("lz_huff_window128k", "lz_huff", "Increase history from 32 to 128 KiB"),
    ("lz_huff_window1m", "lz_huff", "Increase history from 32 KiB to 1 MiB"),
    ("lz_huff_min4", "lz_huff", "Increase minimum match length from 3 to 4"),
)
LABELS = {
    "huff_only": "Literal Huffman", "huff_boundary": "Literal Huffman + context",
    "lz_fixed": "LZ + fixed codes", "lz_fixed_lazy": "Fixed LZ + lazy",
    "lz_huff": "LZ + Huffman", "lz_huff_lazy": "LZ + Huffman + lazy",
    "lz_huff_boundary": "LZ + Huffman + context",
    "lz_huff_boundary_lazy": "LZ + Huffman + context + lazy", "store": "Store",
}


def order(name):
    return (CORE_ORDER.index(name) if name in CORE_ORDER else len(CORE_ORDER), name)


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def truth(value):
    return str(value).lower() in {"true", "1", "yes"}


def write_csv(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: round(value, 6) if isinstance(value, float) else value
                             for key, value in row.items()})


def normalized_case(row):
    result = {key: row.get(key, "") for key in META}
    result["case_id"] = result["case_id"] or result["path"]
    result["input_bytes"] = int(row.get("input_bytes") or row.get("bytes"))
    return result


def load_core(run):
    path = run / "core_datasets.csv"
    if not path.exists():
        path = HERE / "core_datasets.csv"
    with path.open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        explicit_ids = "case_id" in reader.fieldnames
        cases = [normalized_case(row) for row in reader]
    if len({row["case_id"] for row in cases}) != len(cases):
        raise ValueError("Duplicate case IDs in core dataset matrix")
    return cases, explicit_ids, path


def load_trials(run, core, explicit_ids, metadata):
    path = run / "trials.csv"
    snapshot = path.read_bytes()
    ongoing = metadata.get("status") in {"running", "starting", "initializing", "preparing"}
    warnings = []
    reader = csv.DictReader(io.StringIO(snapshot.decode("utf-8")), strict=True)
    required = set(META) | set(TIMES) | set(COUNTS) | {
        "variant", "phase", "trial", "stored", "status", "roundtrip", "native_roundtrip",
        "encoded_sha256", "native_sha256", "mean_match_length", "error",
    }
    if not reader.fieldnames or not required.issubset(reader.fieldnames):
        raise ValueError("trials.csv has missing columns")
    core_ids = {row["case_id"] for row in core}
    core_paths = {row["path"] for row in core}
    rows = []
    try:
        for line, raw in enumerate(reader, 2):
            if None in raw or any(value is None for value in raw.values()):
                if ongoing:
                    warnings.append(f"Ignored partial CSV record near line {line}")
                    break
                raise ValueError(f"Incomplete CSV record near line {line}")
            row = dict(raw)
            row.update(normalized_case(raw))
            row["dataset_group"] = "core" if (
                row["case_id"] in core_ids if explicit_ids else row["path"] in core_paths
            ) else "extension"
            row["trial"] = int(row["trial"])
            if row["status"] not in {"ok", "timeout", "error", "budget_interrupted"}:
                raise ValueError(f"Unknown trial status at line {line}: {row['status']!r}")
            if row["status"] == "ok":
                if not truth(row["roundtrip"]) or not truth(row["native_roundtrip"]):
                    raise ValueError(f"An ok trial has a failed round trip at line {line}")
                for key in COUNTS:
                    row[key] = int(row[key])
                    if row[key] < 0:
                        raise ValueError(f"Negative {key} at line {line}")
                row["mean_match_length"] = float(row["mean_match_length"])
                for key in TIMES:
                    if key == "fresh_decode_ms" and row[key] == "":
                        row[key] = None
                        continue
                    row[key] = float(row[key])
                    if not math.isfinite(row[key]) or row[key] < 0:
                        raise ValueError(f"Invalid {key} at line {line}")
                row["stored"] = truth(row["stored"])
                if row["native_bytes"] != row["native_header_bytes"] + row["native_body_bytes"]:
                    raise ValueError(f"Native header/body accounting mismatch at line {line}")
                if row["encoded_bytes"] > row["input_bytes"] + 1:
                    raise ValueError(f"Raw-fallback expansion bound failed at line {line}")
            rows.append(row)
    except csv.Error as error:
        if not ongoing:
            raise
        warnings.append(f"Ignored unfinished CSV tail: {error}")
    return rows, snapshot, warnings


def aggregate_cases(trials):
    groups, case_meta = defaultdict(list), {}
    for row in trials:
        info = tuple(row[key] for key in META) + (row["dataset_group"],)
        if row["case_id"] in case_meta and case_meta[row["case_id"]] != info:
            raise ValueError(f"Dataset metadata changed: {row['case_id']}")
        case_meta[row["case_id"]] = info
        groups[(row["case_id"], row["variant"])].append(row)
    measured = []
    for (_, variant), attempts in groups.items():
        successful = [row for row in attempts if row["status"] == "ok"]
        if not successful:
            continue
        first = successful[0]
        deterministic = (*COUNTS, "mean_match_length", "stored", "encoded_sha256", "native_sha256")
        for key in deterministic:
            if len({row[key] for row in successful}) != 1:
                raise ValueError(f"Non-deterministic {key}: {first['case_id']} / {variant}")
        record = {key: first[key] for key in META}
        record.update(dataset_group=first["dataset_group"], variant=variant,
                      phases="|".join(sorted({row["phase"] for row in attempts})),
                      repeats_ok=len(successful), repeats_attempted=len(attempts),
                      non_ok_trials=len(attempts) - len(successful),
                      fresh_decoder_checks=sum(row["fresh_decode_ms"] is not None for row in successful),
                      non_ok_statuses="|".join(sorted({row["status"] for row in attempts if row["status"] != "ok"})))
        record.update({key: first[key] for key in deterministic})
        record.update(ratio=ratio(first["encoded_bytes"], first["input_bytes"]),
                      native_ratio=ratio(first["native_bytes"], first["input_bytes"]),
                      raw_fallback_saved_bytes=first["native_bytes"] - first["encoded_bytes"])
        for key in TIMES:
            values = [row[key] for row in successful if row[key] is not None]
            record[key + "_median"] = median(values) if values else None
            record[key + "_max"] = max(values) if values else None
        measured.append(record)
    return sorted(measured, key=lambda row: (row["dataset_group"], row["split"], row["family"],
                                             row["size_class"], row["case_id"], order(row["variant"])))


def size_group(row):
    if row["size_class"] in {"stress_1mib", "extension_1mib"}:
        return "stress_1mib"
    if row["size_class"] == "tail":
        return "partial_chunk"
    return "sample_and_small"


def cohort_key(row):
    return row["dataset_group"], row["split"], row["family"], size_group(row)


def cohort_records(measured, core, trials):
    groups = defaultdict(list)
    expected = defaultdict(set)
    for row in core:
        expected[("core", row["split"], row["family"], size_group(row))].add(row["case_id"])
    for row in trials:
        if row["dataset_group"] == "extension":
            expected[cohort_key(row)].add(row["case_id"])
    for row in measured:
        groups[(*cohort_key(row), row["variant"])].append(row)
    output = []
    for (group, split, family, size, variant), rows in sorted(groups.items()):
        original = sum(row["input_bytes"] for row in rows)
        encoded = sum(row["encoded_bytes"] for row in rows)
        native = sum(row["native_bytes"] for row in rows)
        target_count = len(expected[(group, split, family, size)])
        record = {
            "dataset_group": group, "split": split, "family": family, "size_group": size,
            "variant": variant, "cases": len(rows), "sources": len({row["source_id"] for row in rows}),
            "cases_in_recorded_cohort": target_count, "complete_recorded_coverage": len(rows) == target_count,
            "successful_trials": sum(row["repeats_ok"] for row in rows),
            "fresh_decoder_checks": sum(row["fresh_decoder_checks"] for row in rows),
            "minimum_repeats_per_case": min(row["repeats_ok"] for row in rows),
            "non_ok_trials": sum(row["non_ok_trials"] for row in rows),
            "input_bytes": original, "encoded_bytes": encoded, "ratio": ratio(encoded, original),
            "saving_percent": 100 * (1 - encoded / original) if original else None,
            "native_bytes": native, "native_ratio": ratio(native, original),
            "native_header_bytes": sum(row["native_header_bytes"] for row in rows),
            "native_body_bytes": sum(row["native_body_bytes"] for row in rows),
            "native_header_share_percent": 100 * sum(row["native_header_bytes"] for row in rows) / native if native else None,
            "stored_cases": sum(row["stored"] for row in rows),
            "raw_fallback_saved_bytes": native - encoded,
        }
        for key in TIMES:
            medians = [row[key + "_median"] for row in rows if row[key + "_median"] is not None]
            maxima = [row[key + "_max"] for row in rows if row[key + "_max"] is not None]
            record[key + "_median_of_case_medians"] = median(medians) if medians else None
            record[key + "_max_all_trials"] = max(maxima) if maxima else None
        output.append(record)
    return output


def matrices(measured, core, configs, run):
    variants = sorted(set(configs) | {row["variant"] for row in measured}, key=order)
    by_case = defaultdict(dict)
    for row in measured:
        if row["dataset_group"] == "core":
            by_case[row["case_id"]][row["variant"]] = row
    for field, filename in (("encoded_bytes", "matrix_bytes.csv"), ("native_bytes", "matrix_native_bytes.csv")):
        records = []
        for case in core:
            record = dict(case)
            record.update({name: row[field] for name, row in by_case[case["case_id"]].items()})
            records.append(record)
        write_csv(run / filename, list(META) + variants, records)


def pairs(configs, selection):
    result = {(a, b): {"candidate": a, "baseline": b, "question": question, "relation": "core_control"}
              for a, b, question in STATIC_PAIRS}
    for name, spec in configs.items():
        parent = spec.get("parent")
        if parent and isinstance(parent, str):
            result[(name, parent)] = {
                "candidate": name, "baseline": parent,
                "question": spec.get("question") or spec.get("change") or "Direct configuration change",
                "relation": "direct_knockout", "change": spec.get("change", ""),
            }
    selected = selection.get("selected_variant")
    if selected:
        for change, name in selection.get("direct_knockouts", {}).items():
            result[(name, selected)] = {
                "candidate": name, "baseline": selected, "question": "Direct removal at frozen selected settings",
                "relation": "final_direct_knockout", "change": change,
            }
    return list(result.values())


def ablation_records(measured, configs, core, selection, trials):
    groups = defaultdict(lambda: defaultdict(dict))
    expected = defaultdict(set)
    attempted = defaultdict(lambda: defaultdict(set))
    for row in core:
        expected[("core", row["split"], row["family"], size_group(row))].add(row["case_id"])
    for row in measured:
        groups[cohort_key(row)][row["variant"]][row["case_id"]] = row
    for row in trials:
        attempted[cohort_key(row)][row["variant"]].add(row["case_id"])
    records = []
    for group, variants in sorted(groups.items()):
        for pair in pairs(configs, selection):
            candidate = variants[pair["candidate"]]
            baseline = variants[pair["baseline"]]
            if not candidate and not baseline:
                continue
            common = sorted(set(candidate) & set(baseline))
            before = sum(baseline[case]["encoded_bytes"] for case in common)
            after = sum(candidate[case]["encoded_bytes"] for case in common)
            native_before = sum(baseline[case]["native_bytes"] for case in common)
            native_after = sum(candidate[case]["native_bytes"] for case in common)
            changes = [candidate[case]["encoded_bytes"] - baseline[case]["encoded_bytes"] for case in common]
            target = len(expected[group]) if group[0] == "core" else len(
                attempted[group][pair["candidate"]] | attempted[group][pair["baseline"]])
            record = dict(zip(("dataset_group", "split", "family", "size_group"), group))
            record.update(candidate=pair["candidate"], baseline=pair["baseline"],
                          relation=pair["relation"], change=pair.get("change", ""), question=pair["question"],
                          cases_compared=len(common), sources_compared=len({baseline[case]["source_id"] for case in common}),
                          candidate_cases_available=len(candidate), baseline_cases_available=len(baseline),
                          cases_in_comparison_cohort=target, complete_paired_coverage=len(common) == target,
                          input_bytes=sum(baseline[case]["input_bytes"] for case in common),
                          baseline_encoded_bytes=before, candidate_encoded_bytes=after,
                          delta_bytes_candidate_minus_baseline=after - before,
                          delta_percent_vs_baseline=100 * (after - before) / before if before else None,
                          baseline_native_bytes=native_before, candidate_native_bytes=native_after,
                          delta_native_bytes=native_after - native_before,
                          delta_native_header_bytes=sum(candidate[c]["native_header_bytes"] - baseline[c]["native_header_bytes"] for c in common),
                          delta_native_body_bytes=sum(candidate[c]["native_body_bytes"] - baseline[c]["native_body_bytes"] for c in common),
                          case_wins=sum(change < 0 for change in changes), case_losses=sum(change > 0 for change in changes),
                          case_ties=sum(change == 0 for change in changes),
                          non_ok_trials_in_paired_cases=sum(candidate[c]["non_ok_trials"] + baseline[c]["non_ok_trials"] for c in common),
                          candidate_encode_ms_sum_case_medians=sum(candidate[c]["encode_ms_median"] for c in common),
                          baseline_encode_ms_sum_case_medians=sum(baseline[c]["encode_ms_median"] for c in common))
            records.append(record)
    return records


def decisions(ablations, configs, selection, run):
    selected = selection.get("selected_variant")
    selected_config = selection.get("config")
    pruning = selection.get("pruning", [])
    if not isinstance(pruning, list):
        pruning = [pruning]
    accepted_removals = {step.get("chosen") for step in pruning if isinstance(step, dict) and step.get("chosen")}
    indexes = {(r["candidate"], r["baseline"], r["split"], r["family"]): r for r in ablations
               if r["dataset_group"] == "core" and r["size_group"] == "sample_and_small"}
    records = []
    for pair in pairs(configs, selection):
        candidate, baseline = pair["candidate"], pair["baseline"]
        record = {"candidate": candidate, "baseline": baseline, "relation": pair["relation"],
                  "change": pair.get("change", ""), "question": pair["question"],
                  "frozen_selected_variant": selected, "candidate_state": "tested_control"}
        if candidate == selected:
            record["candidate_state"] = "frozen_selected"
        elif selected_config is not None and configs.get(candidate, {}).get("config") == selected_config:
            record["candidate_state"] = "selected_equivalent_configuration"
        elif candidate in accepted_removals:
            record["candidate_state"] = "accepted_intermediate_pruning_step"
        elif baseline == selected and pair["relation"] in {"direct_knockout", "final_direct_knockout"}:
            record["candidate_state"] = "final_knockout_not_adopted"
        for split, family, prefix in (("dev", "text", "development_text"),
                                      ("holdout", "text", "validation_text"),
                                      ("holdout", "general", "validation_general")):
            row = indexes.get((candidate, baseline, split, family))
            record[prefix + "_cases"] = row["cases_compared"] if row else 0
            record[prefix + "_complete"] = row["complete_paired_coverage"] if row else False
            record[prefix + "_delta_bytes"] = row["delta_bytes_candidate_minus_baseline"] if row else None
            record[prefix + "_delta_percent"] = row["delta_percent_vs_baseline"] if row else None
        delta = record["development_text_delta_percent"]
        if delta is None or not record["development_text_complete"]:
            policy = "insufficient_complete_development_pair"
        elif abs(delta) < 1:
            policy = "paired_size_change_below_1_percent"
        else:
            policy = "paired_size_change_at_least_1_percent"
        record.update(paired_1_percent_size_observation=policy,
                      interpretation="Positive delta means candidate is larger. This observation is not a substitute for the frozen iterative pruning decision.")
        records.append(record)
    write_csv(run / "decision_matrix.csv", list(records[0]), records)
    steps = []
    for index, record in enumerate(pruning):
        data = record if isinstance(record, dict) else {}
        steps.append({"step_index": index, "current": data.get("current"), "chosen": data.get("chosen"),
                      "decision": data.get("decision"), "global_best_ratio": data.get("global_best_ratio"),
                      "current_dev_ratio": (data.get("score") or {}).get("ratio"),
                      "comparisons_json": json.dumps(data.get("comparisons", {}), sort_keys=True),
                      "record_json": json.dumps(record, sort_keys=True)})
    write_csv(run / "selection_pruning.csv", ("step_index", "current", "chosen", "decision", "global_best_ratio",
                                               "current_dev_ratio", "comparisons_json", "record_json"), steps)


def charts(measured, ablations, core, configs, selection, run):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    target = {row["case_id"] for row in core if row["split"] == "holdout"
              and row["family"] == "text" and size_group(row) == "sample_and_small"}
    by_variant = defaultdict(dict)
    for row in measured:
        if row["dataset_group"] == "core" and row["case_id"] in target:
            by_variant[row["variant"]][row["case_id"]] = row
    selected = selection.get("selected_variant")
    shortlist = ["huff_only", "huff_boundary", "lz_fixed", "lz_huff", "lz_huff_lazy",
                 "lz_huff_boundary", "lz_huff_boundary_lazy"]
    if selected and selected not in shortlist:
        shortlist.append(selected)
    available = [name for name in shortlist if target and set(by_variant[name]) == target]
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10,
                         "axes.spines.top": False, "axes.spines.right": False, "svg.fonttype": "none"})
    figure, axes = plt.subplots(1, 2, figsize=(15, 7), gridspec_kw={"width_ratios": [1, 1.15]})
    if available:
        values = {name: sum(r["encoded_bytes"] for r in by_variant[name].values()) /
                        sum(r["input_bytes"] for r in by_variant[name].values()) for name in available}
        available.sort(key=lambda name: values[name])
        labels = [(LABELS.get(name, name) + (" (selected)" if name == selected else "")) for name in available]
        axes[0].barh(range(len(available)), [values[name] for name in available],
                     color=["#247A49" if name == selected else "#276FBF" for name in available])
        axes[0].set_yticks(range(len(available)), labels)
        axes[0].invert_yaxis()
        for index, name in enumerate(available):
            axes[0].text(values[name] + 0.008, index, f"{100 * values[name]:.2f}%", va="center")
        axes[0].set_xlim(0, 1.2 * max(values.values()))
        axes[0].set_xlabel("Complete encoded bytes / input bytes")
        axes[0].grid(axis="x", alpha=0.2)
        axes[0].set_axisbelow(True)
    else:
        axes[0].text(0.5, 0.5, "No complete reused-validation\ntext cohort is available yet.", ha="center", va="center",
                     transform=axes[0].transAxes)
        axes[0].set_axis_off()
    axes[0].set_title(f"Fixed-core validation text ({len(target)} inputs)")

    direct = [row for row in ablations if row["dataset_group"] == "core" and row["split"] == "holdout"
              and row["size_group"] == "sample_and_small" and row["family"] in {"text", "general"}
              and row["baseline"] == selected and row["relation"] in {"direct_knockout", "final_direct_knockout"}
              and row["complete_paired_coverage"] and row["cases_compared"]]
    changes = sorted({row["candidate"] for row in direct})
    by_change = {(row["candidate"], row["family"]): row for row in direct}
    if changes:
        change_labels = {row["candidate"]: row["change"] for row in direct}
        labels = [(change_labels.get(name) or name).replace("_", " ") for name in changes]
        all_values = []
        for family, offset, color in (("text", -0.18, "#276FBF"), ("general", 0.18, "#E59B36")):
            for index, name in enumerate(changes):
                record = by_change.get((name, family))
                if record is None:
                    continue
                value = record["delta_percent_vs_baseline"]
                all_values.append(value)
                axes[1].barh(index + offset, value, height=0.34, color=color,
                             label=family.capitalize() if index == 0 else None)
                axes[1].annotate(f"{value:+.2f}%", (value, index + offset),
                                 xytext=(4 if value >= 0 else -4, 0), textcoords="offset points",
                                 va="center", ha="left" if value >= 0 else "right", fontsize=9)
        axes[1].set_yticks(range(len(changes)), labels)
        axes[1].invert_yaxis()
        low, high = min([0] + all_values), max([0] + all_values)
        margin = max(1, (high - low) * 0.22)
        axes[1].set_xlim(low - margin, high + margin)
        axes[1].axvline(0, color="#777777", linewidth=0.8)
        axes[1].grid(axis="x", alpha=0.2)
        axes[1].set_axisbelow(True)
        axes[1].set_xlabel("Size change after removal / reduction (%)")
        axes[1].legend(frameon=False)
    else:
        axes[1].text(0.5, 0.5, "No complete paired final-selection\nknockout cohort is available yet.",
                     ha="center", va="center", transform=axes[1].transAxes)
        axes[1].set_axis_off()
    axes[1].set_title("Remove features from the frozen selection")
    figure.suptitle("Homegrown compression: complete sizes and direct feature removals", fontsize=15)
    figure.text(0.015, 0.025,
                "Core and extension inputs are separate. Header/model bytes count. Positive removal changes mean larger files.\n"
                "Only complete paired core cohorts appear; raw fallback can mask native expansion. See CSV tables for headers, failures, and repeats.",
                fontsize=9, color="#444444")
    figure.tight_layout(rect=(0, 0.11, 1, 0.94))
    figure.savefig(run / "comparison.png", dpi=180)
    figure.savefig(run / "comparison.svg")
    plt.close(figure)
    notes = {
        "primary_chart_cohort": "core / holdout / text / sample_and_small",
        "validation_note": "Validation data were previously used in the preliminary library-codec study.",
        "bar_variants": available, "core_validation_text_cases": len(target),
        "selected_variant": selected, "direct_knockout_variants": changes,
        "comparison": "Positive (knockout-selected)/selected values mean removal worsened compression.",
        "sizes": "Complete returned stream sizes, one observation per case/variant; timings are not inferred from sizes.",
        "headers": "Native header/body statistics remain native-candidate statistics when raw fallback wins.",
    }
    (run / "chart_notes.json").write_text(json.dumps(notes, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, default=HERE / "results" / "hour_run")
    parser.add_argument("--no-plots", action="store_true")
    args = parser.parse_args()
    run = args.run_dir.resolve()
    metadata = json.loads((run / "metadata.json").read_text())
    configs = json.loads((run / "configs.json").read_text())
    selection_path = run / "selection.json"
    selection = json.loads(selection_path.read_text()) if selection_path.exists() else {}
    core, explicit_ids, core_path = load_core(run)
    trials, snapshot, warnings = load_trials(run, core, explicit_ids, metadata)
    measured = aggregate_cases(trials)
    if not measured:
        raise ValueError("No successful measured trials are available yet")
    write_csv(run / "measured.csv", list(measured[0]), measured)
    matrices(measured, core, configs, run)
    cohorts = cohort_records(measured, core, trials)
    write_csv(run / "cohorts.csv", list(cohorts[0]), cohorts)
    ablations = ablation_records(measured, configs, core, selection, trials)
    if ablations:
        write_csv(run / "ablations.csv", list(ablations[0]), ablations)
    decisions(ablations, configs, selection, run)
    failures = [{key: row.get(key, "") for key in (*META, "dataset_group", "phase", "variant", "trial", "status", "error")}
                for row in trials if row["status"] != "ok"]
    write_csv(run / "failures.csv", (*META, "dataset_group", "phase", "variant", "trial", "status", "error"), failures)
    if not args.no_plots:
        charts(measured, ablations, core, configs, selection, run)
    summary = {
        "generated_utc": datetime.now(timezone.utc).isoformat(), "run_status_observed": metadata.get("status"),
        "target_seconds": metadata.get("target_seconds"), "started_utc": metadata.get("started_utc"),
        "finished_utc": metadata.get("finished_utc"), "trial_status_counts": dict(Counter(row["status"] for row in trials)),
        "active_elapsed_seconds": metadata.get("active_elapsed_seconds", metadata.get("elapsed_seconds")),
        "worker_wall_seconds": metadata.get("worker_wall_seconds"),
        "resumed_segment_count": len(metadata.get("resume_segments", [])),
        "active_time_accounting": metadata.get("active_time_accounting", "One continuous monotonic experiment interval."),
        "successful_case_variant_count": len(measured), "core_case_count": len(core),
        "extension_successful_cases": len({r["case_id"] for r in measured if r["dataset_group"] == "extension"}),
        "extension_attempted_cases": len({r["case_id"] for r in trials if r["dataset_group"] == "extension"}),
        "warnings": warnings, "trials_snapshot_sha256": hashlib.sha256(snapshot).hexdigest(),
        "core_matrix_sha256": hashlib.sha256(core_path.read_bytes()).hexdigest(),
        "summarizer_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "coverage_note": "Core expected cases come from core_datasets.csv; extension coverage refers only to recorded cases, not all possible corpus inputs.",
        "timing_note": "Per-case medians/maxima precede cohort aggregation; repetitions never multiply input/encoded byte totals.",
        "decision_note": "decision_matrix.csv reports observed paired effects; selection.json and selection_pruning.csv preserve the actual frozen decisions.",
    }
    selected = selection.get("selected_variant")
    if selected:
        expected_samples = {r["case_id"] for r in core if r["size_class"] == "sample_65728"}
        sample_rows = [r for r in measured if r["dataset_group"] == "core"
                       and r["variant"] == selected and r["case_id"] in expected_samples]
        sample_errors = [r for r in trials if r["dataset_group"] == "core" and r["variant"] == selected
                         and r["case_id"] in expected_samples and r["status"] in {"error", "timeout"}]
        worst = max((r["combined_ms_max"] for r in sample_rows), default=None)
        summary["selected_observed_sample_gate"] = {
            "variant": selected, "expected_core_sample_cases": len(expected_samples),
            "successful_core_sample_cases": len(sample_rows),
            "complete_case_coverage": len(sample_rows) == len(expected_samples),
            "minimum_successful_repeats": min((r["repeats_ok"] for r in sample_rows), default=0),
            "worst_observed_combined_ms": worst, "nonbudget_error_or_timeout_trials": len(sample_errors),
            "passes_observed_gate": bool(worst is not None and worst < 5000 and not sample_errors
                                         and len(sample_rows) == len(expected_samples)),
            "interpretation": "Observed repeated core trials only; no retuning and no guarantee for every input or machine.",
        }
    (run / "summary_metadata.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(f"Summarized {len(trials)} recorded trials into {len(measured)} successful case/variant rows.")
    print(f"Status counts: {summary['trial_status_counts']}; outputs: {run}")
    for warning in warnings:
        print("Warning:", warning)


if __name__ == "__main__":
    main()
