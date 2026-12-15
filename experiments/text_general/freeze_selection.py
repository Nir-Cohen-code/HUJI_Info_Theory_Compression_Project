#!/usr/bin/env python3
"""Freeze a small codec portfolio using development results and the fixed protocol."""
import argparse
import csv
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--development-run", default="development")
    parser.add_argument("--output", default="selection.json")
    args = parser.parse_args()
    out = HERE / args.output
    if out.exists():
        raise ValueError(f"Selection is already frozen: {out}")
    run = HERE / "results" / args.development_run
    metadata = json.loads((run / "metadata.json").read_text())
    if metadata["status"] != "complete" or metadata["splits"] != ["dev"]:
        raise ValueError("Selection requires a completed, development-only run")
    with (run / "measurements.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    if len(rows) != metadata["completed_cases"] or any(r["roundtrip"] != "True" or r["split"] != "dev" for r in rows):
        raise ValueError("Incomplete or invalid development measurements")
    by_case = {}
    for row in rows:
        if row["method"] in by_case.setdefault(row["path"], {}):
            raise ValueError("Duplicate measurement")
        by_case[row["path"]][row["method"]] = row
    protocol = json.loads((HERE / "protocol.json").read_text())
    candidates = protocol["selection"]["candidates"]
    if any(set(case) != set(metadata["methods"]) for case in by_case.values()):
        raise ValueError("Methods missing from a development input")

    def evaluate(members):
        totals = {family: [0, 0, 0] for family in ("text", "general")}
        encoder_cost = 0.0
        worst_sample = 0.0
        wins = {member: 0 for member in members}
        for case in by_case.values():
            chosen = min(members, key=lambda m: int(case[m]["encoded_bytes"]))
            row = case[chosen]
            if row["size_class"] == "sample_65728":
                # Conservative estimate for serial selection; directly measure later.
                total_time = sum(float(case[m]["encode_ms_max"]) for m in members) + float(row["decode_ms_max"])
                worst_sample = max(worst_sample, total_time)
            if row["family"] not in totals or row["size_class"] == "stress_1mib":
                continue
            family = row["family"]
            totals[family][0] += int(row["input_bytes"])
            totals[family][1] += int(row["encoded_bytes"])
            totals[family][2] += 1
            encoder_cost += sum(float(case[m]["encode_ms_median"]) for m in members)
            wins[chosen] += 1
        ratios = {family: encoded / original for family, (original, encoded, count) in totals.items()}
        return {
            "members": members, "score": (ratios["text"] + ratios["general"]) / 2,
            "text_ratio": ratios["text"], "general_ratio": ratios["general"],
            "text_encoded_bytes": totals["text"][1], "general_encoded_bytes": totals["general"][1],
            "primary_case_count": sum(value[2] for value in totals.values()),
            "estimated_primary_encode_ms": encoder_cost,
            "estimated_worst_sample_combined_ms": worst_sample,
            "time_gate_pass": worst_sample < 5000, "primary_selected_counts": wins,
        }

    singles = {name: evaluate(["store", name]) for name in candidates}
    eligible = {name: value for name, value in singles.items() if value["time_gate_pass"]}
    if not eligible:
        raise ValueError("No compressor passed the development time gate")
    best_score = min(value["score"] for value in eligible.values())
    near_best = [name for name, value in eligible.items() if value["score"] <= 1.01 * best_score]
    baseline = min(near_best, key=lambda name: (eligible[name]["estimated_primary_encode_ms"], name))
    base_result = singles[baseline]
    pairs = {}
    for other in candidates:
        if other == baseline:
            continue
        result = evaluate(["store", baseline, other])
        result["relative_score_gain_percent"] = 100 * (base_result["score"] - result["score"]) / base_result["score"]
        result["complexity_gate_pass"] = result["relative_score_gain_percent"] >= 1.0
        pairs[other] = result
    accepted = {name: value for name, value in pairs.items() if value["time_gate_pass"] and value["complexity_gate_pass"]}
    if accepted:
        extra = min(accepted, key=lambda name: (accepted[name]["score"], accepted[name]["estimated_primary_encode_ms"], name))
        final = accepted[extra]
    else:
        extra, final = None, base_result
    selection = {
        "frozen_utc": datetime.now(timezone.utc).isoformat(), "protocol_version": protocol["version"],
        "based_only_on_split": "dev", "baseline_method": baseline,
        "added_method": extra, "members": final["members"],
        "best_single_score": best_score, "single_within_one_percent": near_best,
        "baseline": base_result, "selected": final, "single_candidates": singles,
        "extra_branch_candidates": pairs,
        "decision": "Retained one extra branch after >=1% development score gain." if extra else "No extra branch earned >=1% development score gain within the time limit.",
        "evidence_sha256": {
            str(path.relative_to(HERE)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in [run / "measurements.csv", run / "metadata.json", HERE / "datasets.csv",
                         HERE / "methods.py", HERE / "protocol.json", Path(__file__)]
        },
        "timing_note": "Selection uses conservative summed component timings; recommended-run timings measure the actual complete encoder.",
        "validation": "Frozen before holdout/course measurements. No subsequent tuning is authorized by this protocol.",
    }
    with out.open("x") as stream:
        stream.write(json.dumps(selection, indent=2) + "\n")
    print(json.dumps({"baseline": baseline, "members": final["members"], "development_score": final["score"],
                      "gain_percent": final.get("relative_score_gain_percent", 0), "decision": selection["decision"]}, indent=2))


if __name__ == "__main__":
    main()
