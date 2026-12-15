#!/usr/bin/env python3
"""Index every recorded main-matrix and pilot input, without running codecs."""

import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SOURCES = {}


def read(path, kind="csv"):
    raw = (ROOT / path).read_bytes()
    SOURCES[path] = hashlib.sha256(raw).hexdigest()
    if kind == "json":
        return json.loads(raw)
    return list(csv.DictReader(raw.decode().splitlines()))


def main():
    core = {r["path"]: r for r in read("experiments/text_general/datasets.csv")}
    manifest = {"data/benchmarks/" + r["path"]: r for r in read("data/benchmarks/manifest.csv")}
    observations = []
    for run in ("development", "validation", "recommended", "text_only"):
        source = f"experiments/text_general/results/{run}/trials.csv"
        for r in read(source):
            observations.append({"study": "library", "kind": "main", "path": r["dataset_id"],
                                 "variant": r["method"], "status": "ok" if r["roundtrip"] == "True" else "failed",
                                 "source": source, "phase": run, **core[r["dataset_id"]]})
    for study, source in (
        ("homegrown", "experiments/homegrown/results/hour_run/trials.csv"),
        ("streams", "experiments/stream_coding/results/main/trials.csv"),
    ):
        for r in read(source):
            observations.append({**r, "study": study, "kind": "main", "source": source,
                                 "bytes": r["input_bytes"]})
    for study, source in (
        ("homegrown", "experiments/homegrown/pilot.json"),
        ("streams", "experiments/stream_coding/pilot.json"),
    ):
        for r in read(source, "json")["measurements"]:
            # A recorded pilot row is not silently upgraded to a main-trial
            # correctness assertion when its schema has no roundtrip field.
            observations.append({**core[r["path"]], "study": study, "kind": "pilot",
                                 "variant": r.get("variant", r.get("config")), "phase": "pilot",
                                 "status": "recorded", "source": source,
                                 "bytes": r["input_bytes"], "sha256": r["input_sha256"]})
    old_selection = read("experiments/homegrown/results/hour_run/selection.json", "json")
    extension_family = {old_selection["selected_variant"], *old_selection["direct_knockouts"].values()}
    groups = defaultdict(list)
    identities = {}
    for r in observations:
        groups[r["study"], r["kind"], r["path"]].append(r)
        identity = (int(r["bytes"]), r["sha256"])
        if r["path"] in identities:
            assert identities[r["path"]] == identity, r["path"]
        identities[r["path"]] = identity
    rows = []
    for (study, kind, path), members in sorted(groups.items()):
        first = members[0]
        accepted = [r for r in members if r["status"] in {"ok", "recorded"}]
        variants = Counter(r["variant"] for r in accepted)
        expected_variants = None
        if kind == "main":
            expected_variants = {"library": 15, "streams": 29, "homegrown": 19}[study]
            if study == "homegrown" and path not in core:
                expected_variants = len(extension_family)
        complete = len(variants) == expected_variants if expected_variants is not None else None
        if kind == "main" and path in core:
            assert complete, (study, path)
        origin = manifest.get(path, {})
        rows.append({
            "study": study, "record_kind": kind, "path": path,
            "input_bytes": int(first["bytes"]), "sha256": first["sha256"],
            "split": first["split"], "family": first["family"],
            "source_id": first["source_id"], "size_class": first["size_class"],
            "in_core_matrix": path in core,
            "original_source_path": origin.get("source_path", ""),
            "source_offset": origin.get("source_offset", ""),
            "download_url": origin.get("download_url", ""),
            "expected_variant_count": expected_variants,
            "observed_variant_count": len(variants), "complete_variant_coverage": complete,
            "recorded_rows": len(members),
            "successful_main_trials": sum(r["status"] == "ok" for r in members),
            "recorded_pilot_measurements": len(accepted) if kind == "pilot" else 0,
            "minimum_observed_repeats": min(variants.values(), default=0),
            "maximum_observed_repeats": max(variants.values(), default=0),
            "variants_and_counts_json": json.dumps(dict(sorted(variants.items())), sort_keys=True),
            "status_counts_json": json.dumps(dict(Counter(r["status"] for r in members)), sort_keys=True),
            "phases_json": json.dumps(sorted({r["phase"] for r in members})),
            "evidence_paths_json": json.dumps(sorted({r["source"] for r in members})),
        })
    target = HERE / "tested_inputs.csv"
    with target.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    studies = {}
    for study in ("library", "homegrown", "streams"):
        main_rows = [r for r in observations if r["study"] == study and r["kind"] == "main"]
        pilots = [r for r in observations if r["study"] == study and r["kind"] == "pilot"]
        studies[study] = {
            "main_recorded_status_counts": dict(Counter(r["status"] for r in main_rows)),
            "main_unique_paths": len({r["path"] for r in main_rows}),
            "main_unique_path_variant_pairs": len({(r["path"], r["variant"]) for r in main_rows if r["status"] == "ok"}),
            "pilot_measurements": len(pilots), "pilot_unique_paths": len({r["path"] for r in pilots}),
        }
    summary = {
        "status": "passed", "input_index_rows": len(rows), "unique_paths_all_studies": len(identities),
        "core_paths": len(core), "studies": studies,
        "main_successful_trials": sum(r["status"] == "ok" for r in observations if r["kind"] == "main"),
        "source_sha256": SOURCES, "index_sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
        "generator_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "scope": "Main-matrix and pilot corpus inputs. Synthetic implementation-verification fixtures remain in their separate check records. No codecs executed.",
        "interpretation": [
            "Rows are study/input combinations; the same input is intentionally repeated across studies.",
            "The final homegrown extension region has partial coverage and a budget-interrupted attempt.",
            "The stream process interruption had no committed unfinished trial row; see its archived recovery evidence.",
            "Download fields are blank for course-provided or generated inputs absent from the public corpus manifest.",
        ],
    }
    (HERE / "input_coverage.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps({k: summary[k] for k in ("status", "input_index_rows", "unique_paths_all_studies", "main_successful_trials", "studies")}, indent=2))


if __name__ == "__main__":
    main()
