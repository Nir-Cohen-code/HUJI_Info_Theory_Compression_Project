"""Build interpretable tables and static charts from completed measured runs.

No compression is performed here. Ratios use sums of actual encoded bytes,
including the method tag. Timing summaries use measured values, never timings
inferred from a minimum-size portfolio.
"""

import argparse
import csv
import json
import math
from collections import defaultdict
from pathlib import Path
from statistics import median


ROOT = Path(__file__).resolve().parent
METHOD_ORDER = [
    "store", "deflate6", "deflate9", "bzip2_9", "lzma2_fast", "lzma2",
    "lzma2_dict8m", "xz_lzma2", "brotli5", "brotli9", "brotli11",
    "delta1_lzma2", "delta4_lzma2", "text_only", "recommended",
]
CORE_METHODS = ["deflate6", "bzip2_9", "lzma2_fast", "lzma2",
                "brotli5", "brotli9", "text_only", "recommended"]
LABELS = {
    "store": "Store", "deflate6": "DEFLATE 6", "deflate9": "DEFLATE 9",
    "bzip2_9": "bzip2", "lzma2_fast": "LZMA2 fast", "lzma2": "LZMA2",
    "lzma2_dict8m": "LZMA2 8 MiB", "xz_lzma2": "XZ + LZMA2",
    "brotli5": "Brotli 5", "brotli9": "Brotli 9", "brotli11": "Brotli 11",
    "delta1_lzma2": "Delta 1 + LZMA2", "delta4_lzma2": "Delta 4 + LZMA2",
    "text_only": "Text: Brotli + raw", "recommended": "General selector",
}
META = ["dataset_id", "path", "sha256", "input_bytes", "family", "split",
        "source_id", "size_class"]
TIMES = ["encode_ms_median", "encode_ms_max", "decode_ms_median", "decode_ms_max",
         "combined_ms_max", "fresh_decode_ms"]
PAIRS = [
    ("deflate9", "deflate6"), ("lzma2", "lzma2_fast"),
    ("lzma2_dict8m", "lzma2"), ("xz_lzma2", "lzma2"),
    ("brotli9", "brotli5"), ("brotli11", "brotli9"),
    ("delta1_lzma2", "lzma2"), ("delta4_lzma2", "lzma2"),
    ("text_only", "brotli11"), ("recommended", "text_only"),
]


def order(method):
    return (METHOD_ORDER.index(method) if method in METHOD_ORDER else len(METHOD_ORDER), method)


def size_group(row):
    return "stress_1mib" if row["size_class"] == "stress_1mib" else "sample_and_small"


def cohort(row):
    return row["split"], row["family"], size_group(row)


def quotient(numerator, denominator):
    return numerator / denominator if denominator else None


def load_rows(results):
    rows, seen, metadata = [], set(), {}
    candidates = sorted(results.glob("*/measurements.csv"))
    if not candidates:
        raise ValueError(f"No measurements.csv files in run directories below {results}")
    files = []
    for file in candidates:
        run_metadata = file.parent / "metadata.json"
        if not run_metadata.exists():
            print(f"Skipping {file.parent.name}: no completion metadata")
            continue
        status = json.loads(run_metadata.read_text(encoding="utf-8")).get("status")
        if status != "complete":
            print(f"Skipping {file.parent.name}: status={status!r}")
            continue
        files.append(file)
        with file.open(newline="", encoding="utf-8") as stream:
            reader = csv.DictReader(stream)
            required = set(META + TIMES + ["method", "chosen_method", "encoded_bytes", "roundtrip"])
            if not reader.fieldnames or not required.issubset(reader.fieldnames):
                raise ValueError(f"Missing required measurement columns: {file}")
            for line, row in enumerate(reader, 2):
                row["input_bytes"] = int(row["input_bytes"])
                row["encoded_bytes"] = int(row["encoded_bytes"])
                for field in TIMES:
                    row[field] = float(row[field])
                    if not math.isfinite(row[field]) or row[field] < 0:
                        raise ValueError(f"Invalid {field}: {file}:{line}")
                if row["input_bytes"] < 0 or row["encoded_bytes"] < 1:
                    raise ValueError(f"Invalid byte counts: {file}:{line}")
                if row["roundtrip"].lower() not in ("true", "1", "pass", "ok"):
                    raise ValueError(f"Failed round trip: {file}:{line}")
                key = row["path"], row["method"]
                if key in seen:
                    raise ValueError(f"Duplicate path/method measurement: {key}; found in {file}")
                seen.add(key)
                info = tuple(row[name] for name in META)
                if row["path"] in metadata and metadata[row["path"]] != info:
                    raise ValueError(f"Dataset metadata changed between methods: {row['path']}")
                metadata[row["path"]] = info
                rows.append(row)
    if not rows:
        raise ValueError("No measured rows found")
    return rows, files


def write_csv(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: round(value, 6) if isinstance(value, float) else value
                             for key, value in row.items()})


def matrix(rows, output):
    methods = sorted({row["method"] for row in rows}, key=order)
    by_path = {}
    for row in rows:
        record = by_path.setdefault(row["path"], {field: row[field] for field in META})
        record[row["method"]] = row["encoded_bytes"]
    records = sorted(by_path.values(), key=lambda row: (row["split"], row["family"],
                                                        row["size_class"], row["path"]))
    write_csv(output / "matrix_bytes.csv", META + methods, records)


def aggregate(rows):
    input_bytes = sum(row["input_bytes"] for row in rows)
    encoded_bytes = sum(row["encoded_bytes"] for row in rows)
    ratio = quotient(encoded_bytes, input_bytes)
    return {
        "cases": len(rows), "sources": len({row["source_id"] for row in rows}),
        "input_bytes": input_bytes, "encoded_bytes": encoded_bytes,
        "ratio": ratio, "saving_pct": None if ratio is None else 100 * (1 - ratio),
        "encode_ms_median_of_case_medians": median(row["encode_ms_median"] for row in rows),
        "encode_ms_max_all_trials": max(row["encode_ms_max"] for row in rows),
        "decode_ms_median_of_case_medians": median(row["decode_ms_median"] for row in rows),
        "decode_ms_max_all_trials": max(row["decode_ms_max"] for row in rows),
        "combined_ms_max_all_trials": max(row["combined_ms_max"] for row in rows),
        "fresh_decode_ms_median": median(row["fresh_decode_ms"] for row in rows),
        "fresh_decode_ms_max": max(row["fresh_decode_ms"] for row in rows),
    }


def cohort_table(rows, output):
    groups = defaultdict(list)
    for row in rows:
        groups[(*cohort(row), row["method"])].append(row)
    records = []
    for (split, family, group, method), subset in sorted(groups.items()):
        records.append({"split": split, "family": family, "size_group": group,
                        "method": method, **aggregate(subset)})
    write_csv(output / "cohorts.csv", list(records[0]), records)


def ablation_table(rows, output, selection):
    pairs = list(PAIRS)
    if selection.exists():
        plan = json.loads(selection.read_text(encoding="utf-8"))
        if plan.get("baseline_method"):
            pairs.append(("recommended", plan["baseline_method"]))
    groups = defaultdict(lambda: defaultdict(dict))
    for row in rows:
        groups[cohort(row)][row["method"]][row["path"]] = row
    records = []
    for (split, family, group), methods in sorted(groups.items()):
        for candidate, baseline in pairs:
            candidate_rows, baseline_rows = methods[candidate], methods[baseline]
            common = sorted(candidate_rows.keys() & baseline_rows.keys())
            if not common:
                continue
            before = sum(baseline_rows[path]["encoded_bytes"] for path in common)
            after = sum(candidate_rows[path]["encoded_bytes"] for path in common)
            changes = [candidate_rows[path]["encoded_bytes"] - baseline_rows[path]["encoded_bytes"]
                       for path in common]
            records.append({
                "split": split, "family": family, "size_group": group,
                "candidate": candidate, "baseline": baseline, "cases_compared": len(common),
                "candidate_cases_available": len(candidate_rows),
                "baseline_cases_available": len(baseline_rows),
                "input_bytes": sum(baseline_rows[path]["input_bytes"] for path in common),
                "baseline_encoded_bytes": before, "candidate_encoded_bytes": after,
                "delta_bytes_candidate_minus_baseline": after - before,
                "delta_pct_vs_baseline": 100 * (after - before) / before,
                "case_wins": sum(change < 0 for change in changes),
                "case_losses": sum(change > 0 for change in changes),
                "case_ties": sum(change == 0 for change in changes),
            })
    fields = ["split", "family", "size_group", "candidate", "baseline", "cases_compared",
              "candidate_cases_available", "baseline_cases_available", "input_bytes",
              "baseline_encoded_bytes", "candidate_encoded_bytes", "delta_bytes_candidate_minus_baseline",
              "delta_pct_vs_baseline", "case_wins", "case_losses", "case_ties"]
    write_csv(output / "ablations.csv", fields, records)


def charts(rows, output):
    # Delayed import allows tabular summaries without a plotting dependency.
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    selected = [row for row in rows if row["split"] == "holdout"
                and row["family"] in ("text", "general")
                and size_group(row) == "sample_and_small"]
    if not selected:
        print("No held-out text/general non-stress cases; charts were not generated.")
        return
    by_method = defaultdict(dict)
    for row in selected:
        by_method[row["method"]][row["path"]] = row
    all_paths = {row["path"] for row in selected}
    methods = [method for method in CORE_METHODS if method in by_method
               and set(by_method[method]) == all_paths]
    if not methods:
        raise ValueError("No core methods cover the complete held-out chart cohort")
    exclusions = sorted(set(by_method) - set(methods), key=order)
    notes = {
        "filter": "split=holdout, family in {text,general}, size_group=sample_and_small",
        "methods_included": methods, "methods_excluded": exclusions,
        "exclusion_reason": "Parameter/filter ablations and the store-only control are omitted for readability. Bare Brotli 11 is represented by the actually measured text_only method (Brotli 11 plus raw fallback), avoiding a near-duplicate curve. Methods without complete cohort coverage are also omitted. All methods remain in the CSV tables.",
        "selector_definitions": {
            "text_only": "Actual measured selection between store and Brotli 11.",
            "recommended": "Actual measured general selection between store, Brotli 11, and LZMA2; the historical method ID is retained in the CSV files.",
        },
        "cases": len(all_paths),
        "ratio": "Sum of complete encoded stream sizes divided by sum of input bytes; lower is better.",
        "timing": "Median of per-case measured encode medians; no inferred portfolio timing.",
        "bar_cohorts": "Text and general are reported separately.",
        "scatter_cohort": "Text and general pooled over the same held-out non-stress cases for every displayed method.",
    }
    (output / "chart_notes.json").write_text(json.dumps(notes, indent=2) + "\n", encoding="utf-8")

    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10,
                         "axes.spines.top": False, "axes.spines.right": False,
                         "svg.fonttype": "none"})
    figure, axes = plt.subplots(1, 2, figsize=(15, 6.5), gridspec_kw={"width_ratios": [1.15, 1]})
    colors = {"text": "#276FBF", "general": "#E59B36"}
    families = [family for family in ("text", "general")
                if any(row["family"] == family for row in selected)]
    width = 0.36 if len(families) == 2 else 0.6
    max_displayed_ratio = 0
    for position, family in enumerate(families):
        offset = (position - (len(families) - 1) / 2) * width
        values = [aggregate([row for row in by_method[method].values()
                             if row["family"] == family])["ratio"] for method in methods]
        max_displayed_ratio = max(max_displayed_ratio, max(values))
        axes[0].bar([number + offset for number in range(len(methods))], values,
                    width=width, label=family.capitalize(), color=colors[family])
    axes[0].set_xticks(range(len(methods)), [LABELS.get(method, method) for method in methods],
                      rotation=45, ha="right")
    axes[0].set_ylabel("Encoded bytes / input bytes")
    axes[0].set_title("Compression by input family")
    axes[0].set_ylim(0, 1.15 * max_displayed_ratio)
    axes[0].grid(axis="y", alpha=0.18)
    axes[0].set_axisbelow(True)
    axes[0].legend(frameon=False)

    for number, method in enumerate(methods):
        summary = aggregate(list(by_method[method].values()))
        x, y = summary["encode_ms_median_of_case_medians"], summary["ratio"]
        color = "#C0392B" if method == "recommended" else "#276FBF"
        marker = "*" if method == "recommended" else "o"
        axes[1].scatter(x, y, color=color, marker=marker,
                        s=140 if method == "recommended" else 45, zorder=3)
        axes[1].annotate(LABELS.get(method, method), (x, y),
                         xytext=(5, 7 if number % 2 == 0 else -12),
                         textcoords="offset points", fontsize=8.5)
    axes[1].set_xscale("log")
    axes[1].margins(x=0.25, y=0.12)
    axes[1].set_xlabel("Median encode time (ms; log scale)")
    axes[1].set_ylabel("Encoded bytes / input bytes")
    axes[1].set_title("Measured size–time tradeoff (pooled cases)")
    axes[1].grid(alpha=0.18)
    figure.suptitle(f"Held-out textual/general compression — {len(all_paths)} non-stress inputs", fontsize=15)
    figure.text(0.02, 0.025,
                "Lower ratios are better; uncompressed size corresponds to ratio 1.0. Sizes include the method tag.\n"
                "Times are medians of measured case medians. Store, bare Brotli 11, and ablations remain in the CSV tables; see chart_notes.json.",
                fontsize=9, color="#444444")
    figure.tight_layout(rect=(0, 0.10, 1, 0.94))
    for suffix in ("png", "svg"):
        figure.savefig(output / f"holdout_comparison.{suffix}", dpi=180, bbox_inches="tight")
    plt.close(figure)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results-dir", type=Path, default=ROOT / "results")
    parser.add_argument("--selection", type=Path, default=ROOT / "selection.json")
    parser.add_argument("--no-plots", action="store_true")
    args = parser.parse_args()
    rows, files = load_rows(args.results_dir)
    matrix(rows, args.results_dir)
    cohort_table(rows, args.results_dir)
    ablation_table(rows, args.results_dir, args.selection)
    if not args.no_plots:
        charts(rows, args.results_dir)
    print(f"Summarized {len(rows)} measured rows from {len(files)} runs into {args.results_dir}")


if __name__ == "__main__":
    main()
