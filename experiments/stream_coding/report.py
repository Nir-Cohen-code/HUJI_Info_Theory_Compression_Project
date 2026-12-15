#!/usr/bin/env python3
"""Report recorded separate-stream experiments; never run a compressor.

Raw component model/framing sizes are NOT wire-attributable when the complete
internal header is Huffman coded. Actual native header bytes remain additive
with payload bytes in every configuration. Repetitions never multiply sizes.
"""

import argparse
import csv
import hashlib
import importlib.util
import io
import json
import math
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import median


HERE = Path(__file__).resolve().parent
META = ("case_id", "path", "sha256", "split", "family", "source_id", "size_class", "input_bytes")
COUNTS = ("native_bytes", "encoded_bytes", "native_header_bytes", "native_body_bytes",
          "returned_header_bytes", "returned_body_bytes", "header_raw_bytes", "model_raw_bytes",
          "header_structure_raw_bytes", "literal_count", "match_count", "matched_bytes",
          "max_distance", "hash_probes")
TIMES = ("encode_ms", "decode_ms", "combined_ms", "fresh_decode_ms", "wall_ms")
COMPONENT_FIELDS = ("stream", "coder", "alphabet", "symbols", "used_symbols", "model_raw_bytes",
                    "framing_raw_bytes", "payload_bytes", "exact_data_bits")
FINAL_STATUSES = {"complete", "completed", "completed_with_failures", "complete_with_failures"}


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def truth(value):
    return str(value).lower() in {"true", "1"}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def dump_csv(path, rows, fields=None):
    if fields is None:
        fields = list(rows[0]) if rows else []
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: round(row.get(key), 6) if isinstance(row.get(key), float)
                             else row.get(key) for key in fields})


def read_json(path, default=None):
    return json.loads(path.read_text()) if path.exists() else default


def read_csv_snapshot(path, final, warnings):
    snapshot = path.read_bytes()
    reader = csv.DictReader(io.StringIO(snapshot.decode("utf-8")), strict=True)
    rows = []
    try:
        for number, row in enumerate(reader, 2):
            if None in row or any(value is None for value in row.values()):
                if final:
                    raise ValueError(f"Incomplete CSV record {path.name}:{number}")
                warnings.append(f"Ignored incomplete {path.name} record {number}")
                break
            rows.append(row)
    except csv.Error:
        if final:
            raise
        warnings.append(f"Ignored unfinished {path.name} tail")
    return rows, snapshot


def read_jsonl_snapshot(path, final, warnings):
    snapshot = path.read_bytes()
    lines = snapshot.splitlines()
    rows = []
    for index, line in enumerate(lines):
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            if final or index != len(lines) - 1:
                raise
            warnings.append(f"Ignored unfinished {path.name} tail")
    return rows, snapshot


def recovery_summary(run, metadata):
    """Verify archived journal prefixes and describe checkpointed session time.

    An absent segment-end record is evidence of incomplete session accounting,
    not evidence that a codec trial failed. Never invent its missing duration.
    """
    sources, interruptions, warnings = {}, [], []
    journal_path = run / "trial_records.jsonl"
    journal = journal_path.read_bytes() if journal_path.exists() else b""
    archived_segments = set()
    archive = run / "interruptions"
    for path in sorted(archive.glob("*_exit*.json")) if archive.exists() else []:
        record = read_json(path)
        sources[str(path.relative_to(run))] = sha(path.read_bytes())
        size = record["journal_bytes"]
        if type(size) is not int or not 0 <= size <= len(journal):
            raise ValueError("Archived journal prefix length is not retained: " + path.name)
        prefix = journal[:size]
        if sha(prefix) != record["journal_sha256"]:
            raise ValueError("Archived journal prefix bytes changed: " + path.name)
        if prefix and not prefix.endswith(b"\n"):
            raise ValueError("Archived committed prefix has an incomplete final record: " + path.name)
        records = [json.loads(line) for line in prefix.splitlines()]
        if len(records) != record["complete_journal_records"]:
            raise ValueError("Archived journal record count differs: " + path.name)
        stem = path.name.split("_exit", 1)[0]
        archived_metadata_path = archive / (stem + "_metadata.json")
        archived_progress_path = archive / (stem + "_progress.json")
        archived_metadata = read_json(archived_metadata_path)
        archived_progress = read_json(archived_progress_path)
        if archived_metadata is None or archived_progress is None:
            raise ValueError("Interruption lacks its metadata/progress evidence: " + path.name)
        for evidence in (archived_metadata_path, archived_progress_path):
            sources[str(evidence.relative_to(run))] = sha(evidence.read_bytes())
        if archived_progress != record["last_progress"]:
            raise ValueError("Archived progress disagrees with interruption record: " + path.name)
        if record.get("metadata_status") != archived_metadata.get("status"):
            raise ValueError("Archived metadata status disagrees with interruption record")
        for field in ("code_sha256", "core_dataset_sha256", "selection_sha256"):
            if field in archived_metadata and archived_metadata[field] != metadata.get(field):
                raise ValueError("Recovery changed frozen provenance: " + field)
        status_counts = Counter(item["row"]["status"] for item in records)
        if status_counts.get("ok", 0) != archived_progress["successful_trials"]:
            raise ValueError("Archived success count disagrees with committed prefix")
        if sum(count for status, count in status_counts.items() if status != "ok") != archived_progress["failed_trials"]:
            raise ValueError("Archived failure count disagrees with committed prefix")
        segment = archived_metadata["segments"][-1]
        index = segment["index"]
        archived_segments.add(index)
        current = next((item for item in metadata.get("segments", []) if item["index"] == index), None)
        if current is None or any(current.get(field) != value for field, value in segment.items()):
            raise ValueError("Archived segment history was replaced during recovery")
        later = [item for item in metadata.get("segments", []) if item["index"] > index]
        if later:
            resumed = min(later, key=lambda item: item["index"])
            if abs(resumed["active_elapsed_before_seconds"] - archived_progress["active_elapsed_seconds"]) > 1e-6:
                raise ValueError("Resume did not retain archived active-time checkpoint")
        interruptions.append({"record": str(path.relative_to(run)), "session_id": record.get("session_id"),
                              "segment_index": index, "exit_code": record.get("exit_code"),
                              "recorded_cause": record.get("cause"), "journal_prefix_bytes": size,
                              "journal_prefix_sha256": record["journal_sha256"],
                              "retained_complete_records": len(records), "prefix_verified": True,
                              "recorded_trial_status_counts": dict(status_counts),
                              "last_active_checkpoint_seconds": archived_progress["active_elapsed_seconds"],
                              "unknown_postcheckpoint_work_seconds": None})

    progress_path = run / "progress.json"
    progress = {}
    if progress_path.exists():
        progress_bytes = progress_path.read_bytes()
        progress = json.loads(progress_bytes)
        sources["progress.json"] = sha(progress_bytes)
    candidates = [(metadata.get("active_elapsed_seconds", 0), "metadata.json"),
                  (progress.get("active_elapsed_seconds", 0), "progress.json")]
    active, active_source = max(candidates, key=lambda item: item[0])
    segments, incomplete = metadata.get("segments", []), []
    for position, segment in enumerate(segments):
        if "ended_utc" in segment:
            continue
        interrupted = segment["index"] in archived_segments
        is_current = position == len(segments) - 1 and metadata.get("status") == "running" and not interrupted
        classification = ("archived_interruption_without_segment_end" if interrupted else
                          "current_open_segment" if is_current else "incomplete_segment_without_end_record")
        credited = (segments[position + 1]["active_elapsed_before_seconds"] - segment["active_elapsed_before_seconds"]
                    if position + 1 < len(segments) else max(0, active - segment["active_elapsed_before_seconds"]))
        incomplete.append({"segment_index": segment["index"], "classification": classification,
                           "started_utc": segment["started_utc"], "ended_utc": None,
                           "credited_checkpoint_seconds": credited,
                           "actual_uninterrupted_duration_seconds": None})
        if not is_current:
            warnings.append(f"Segment {segment['index']} has no graceful end record; only retained checkpoint time is credited. Unknown postcheckpoint work is excluded.")
    note = ("Recorded active elapsed is accumulated checkpoint time, excluding recovery/setup gaps and unknown work after an ungraceful termination's last checkpoint. "
            "It is not total calendar time or a complete measurement of all CPU work. Session exits are recorded separately from committed codec trial statuses; "
            "a missing segment-end record does not by itself invalidate completed matrix coverage.")
    return {"recorded_active_elapsed_seconds": active, "active_elapsed_source": active_source,
            "segment_count": len(segments), "gracefully_ended_segment_count": sum("ended_utc" in item for item in segments),
            "archived_interruption_count": len(interruptions), "interruptions": interruptions,
            "incomplete_segments": incomplete, "accounting_note": note,
            "evidence_sha256": sources, "warnings": warnings}


def normalized_case(row):
    return {**{key: row.get(key, "") for key in META},
            "case_id": row.get("case_id") or row["path"],
            "input_bytes": int(row.get("input_bytes") or row.get("bytes"))}


def load(run):
    metadata = read_json(run / "metadata.json", {})
    configs = read_json(run / "configs.json", {})
    selection = read_json(run / "selection.json", {})
    final = metadata.get("status") in FINAL_STATUSES
    warnings = []
    core_path = run / "core_datasets.csv"
    if not core_path.exists():
        core_path = HERE.parent / "homegrown" / "core_datasets.csv"
    core_raw, core_bytes = read_csv_snapshot(core_path, True, warnings)
    core = [normalized_case(row) for row in core_raw]
    core_paths = {row["path"] for row in core}
    if len(core_paths) != len(core):
        raise ValueError("Duplicate core dataset paths")
    trials, trial_bytes = read_csv_snapshot(run / "trials.csv", final, warnings)
    component_rows, component_bytes = read_jsonl_snapshot(run / "components.jsonl", final, warnings)
    journal_bytes = None
    if (run / "trial_records.jsonl").exists():
        journal, journal_bytes = read_jsonl_snapshot(run / "trial_records.jsonl", final, warnings)
        committed = {str(record["row"]["trial_id"]): record for record in journal}
        if len(committed) != len(journal):
            raise ValueError("Duplicate committed journal trial id")
        for row in trials:
            record = committed.get(str(row["trial_id"]))
            if record is None:
                raise ValueError("CSV contains a trial absent from the authoritative journal")
            for field, value in row.items():
                original = record["row"].get(field)
                expected = "" if original is None else str(original)
                if value != expected:
                    raise ValueError(f"CSV differs from the authoritative journal: {row['trial_id']} / {field}")
        for record in component_rows:
            original = committed.get(str(record["trial_id"]))
            if original is None or record["components"] != original["components"]:
                raise ValueError("Component view differs from the authoritative journal")
        if final and (len(trials) != len(journal) or len(component_rows) != len(journal)):
            raise ValueError("Final derived trial views do not cover the complete committed journal")
    by_trial = {}
    for record in component_rows:
        key = str(record["trial_id"])
        if key in by_trial:
            raise ValueError(f"Duplicate component trial id: {key}")
        by_trial[key] = record
    seen_ids = set()
    normalized = []
    for row in trials:
        row.update(normalized_case(row))
        row["trial_id"] = str(row["trial_id"])
        if row["trial_id"] in seen_ids:
            raise ValueError("Duplicate trial id")
        seen_ids.add(row["trial_id"])
        row["trial"] = int(row["trial"])
        row["dataset_group"] = "core" if row["path"] in core_paths else "extension"
        if row["status"] != "ok":
            normalized.append(row)
            continue
        if not truth(row["roundtrip"]) or not truth(row["native_roundtrip"]):
            raise ValueError("An ok trial failed a round trip")
        record = by_trial.get(row["trial_id"])
        if record is None:
            if final:
                raise ValueError(f"Missing component record for successful trial {row['trial_id']}")
            warnings.append(f"Skipped trial {row['trial_id']} awaiting its component record")
            continue
        for field in ("path", "variant", "trial", "phase"):
            if field in record and str(record[field]) != str(row[field]):
                raise ValueError("Component record does not identify the same trial")
        row["components"] = record["components"]
        row["stored"] = truth(row["stored"])
        for field in COUNTS:
            row[field] = int(row[field])
            if row[field] < 0:
                raise ValueError(f"Negative count: {field}")
        row["outer_framing_bytes"] = int(row["outer_framing_bytes"]) if row.get("outer_framing_bytes") not in (None, "") else None
        row["mean_match_length"] = float(row["mean_match_length"])
        for field in TIMES:
            row[field] = float(row[field]) if row.get(field) not in (None, "") else None
            if row[field] is not None and (not math.isfinite(row[field]) or row[field] < 0):
                raise ValueError(f"Invalid timing: {field}")
        if any(row[field] is None for field in TIMES if field != "fresh_decode_ms"):
            raise ValueError("Successful trial lacks required timing")
        if row["native_header_bytes"] + row["native_body_bytes"] != row["native_bytes"]:
            raise ValueError("Native header/body mismatch")
        if row["returned_header_bytes"] + row["returned_body_bytes"] != row["encoded_bytes"]:
            raise ValueError("Returned header/body mismatch")
        if row["encoded_bytes"] > row["input_bytes"] + 1:
            raise ValueError("Raw fallback expansion bound failed")
        if row["stored"] and (row["returned_header_bytes"] != 1 or row["returned_body_bytes"] != row["input_bytes"]):
            raise ValueError("Returned raw accounting mismatch")
        if row["components"]:
            if len({c["stream"] for c in row["components"]}) != len(row["components"]):
                raise ValueError("Repeated component stream name")
            if sum(c["payload_bytes"] for c in row["components"]) != row["native_body_bytes"]:
                raise ValueError("Component payloads disagree with the native body")
            if sum(c["model_raw_bytes"] for c in row["components"]) != row["model_raw_bytes"]:
                raise ValueError("Component models disagree with the raw model total")
            if row["header_structure_raw_bytes"] + row["model_raw_bytes"] != row["header_raw_bytes"]:
                raise ValueError("Raw header accounting mismatch")
        normalized.append(row)
    snapshots = {"trials.csv": sha(trial_bytes), "components.jsonl": sha(component_bytes),
                 "core_datasets.csv": sha(core_bytes)}
    if journal_bytes is not None:
        snapshots["trial_records.jsonl"] = sha(journal_bytes)
    for name in ("metadata.json", "selection.json", "configs.json"):
        if (run / name).exists():
            snapshots[name] = sha((run / name).read_bytes())
    if metadata.get("core_dataset_sha256") and metadata["core_dataset_sha256"] != sha(core_bytes):
        raise ValueError("Core dataset manifest differs from its recorded hash")
    if metadata.get("selection_sha256") and metadata["selection_sha256"] != snapshots.get("selection.json"):
        raise ValueError("Frozen selection hash changed")
    if selection.get("configs_sha256") and selection["configs_sha256"] != snapshots.get("configs.json"):
        raise ValueError("Frozen configuration registry hash changed")
    for relative, expected in metadata.get("code_sha256", {}).items():
        snapshot_path = run / "code" / relative
        if not snapshot_path.exists() or sha(snapshot_path.read_bytes()) != expected:
            raise ValueError(f"Runtime source snapshot differs from recorded hash: {relative}")
    return metadata, configs, selection, core, normalized, snapshots, warnings


def aggregate(trials, configs):
    groups = defaultdict(list)
    for row in trials:
        groups[(row["case_id"], row["variant"])].append(row)
    measured, components, headers, options = [], [], [], []
    deterministic = (*COUNTS, "outer_framing_bytes", "mean_match_length", "stored", "layout",
                     "encoded_sha256", "native_sha256")
    for (_, variant), attempts in groups.items():
        successful = [row for row in attempts if row["status"] == "ok"]
        if not successful:
            continue
        first = successful[0]
        for field in (*META, "dataset_group", *deterministic):
            if len({row[field] for row in successful}) != 1:
                raise ValueError(f"Non-deterministic {field}: {first['path']} / {variant}")
        if len({json.dumps(row["components"], sort_keys=True) for row in successful}) != 1:
            raise ValueError(f"Non-deterministic component costs: {first['path']} / {variant}")
        cfg = configs.get(variant, {}).get("config", {})
        packed_header = bool(cfg.get("header_huffman", False))
        base = {key: first[key] for key in META}
        base.update(dataset_group=first["dataset_group"], variant=variant)
        row = {**base, **{key: first[key] for key in deterministic}}
        row.update(ratio=ratio(first["encoded_bytes"], first["input_bytes"]),
                   native_ratio=ratio(first["native_bytes"], first["input_bytes"]),
                   raw_fallback_saved_bytes=first["native_bytes"] - first["encoded_bytes"],
                   header_huffman=packed_header, repeats_ok=len(successful), repeats_attempted=len(attempts),
                   non_ok_trials=len(attempts) - len(successful),
                   fresh_decoder_checks=sum(r["fresh_decode_ms"] is not None for r in successful),
                   phases="|".join(sorted({r["phase"] for r in attempts})))
        for field in TIMES:
            values = [r[field] for r in successful if r[field] is not None]
            row[field + "_median"] = median(values) if values else None
            row[field + "_max"] = max(values) if values else None
        measured.append(row)
        for item in first["components"]:
            component = {**base, **{key: item.get(key) for key in COMPONENT_FIELDS}}
            exact_bits = item.get("exact_data_bits")
            padding = item["payload_bytes"] * 8 - exact_bits if exact_bits is not None else None
            if padding is not None and not 0 <= padding <= 7:
                raise ValueError("Exact raw/Huffman payload bit accounting failed")
            component.update(
                header_huffman=packed_header,
                model_wire_bytes=None if packed_header else item["model_raw_bytes"],
                framing_wire_bytes=None if packed_header else item["framing_raw_bytes"],
                payload_padding_bits=padding,
                rans_state_bytes_included=4 if item["coder"] == "rans" else None,
                empirical_entropy_bits=item.get("empirical_entropy_bits"),
                normalized_cross_entropy_bits=item.get("normalized_cross_entropy_bits"),
                repeats_ok=len(successful), stored_return=first["stored"],
                additional_details_json=json.dumps({k: v for k, v in item.items()
                                                    if k not in COMPONENT_FIELDS}, sort_keys=True),
                accounting_note=("Raw model/framing are not individually wire-attributable: the whole header is compressed."
                                 if packed_header else "Model/framing bytes appear directly in the native header."),
            )
            components.append(component)
            for attempt in item.get("attempted_coders", []):
                local = attempt["model_raw_bytes"] + attempt["framing_raw_bytes"] + attempt["payload_bytes"]
                if local != attempt["local_complete_bytes"]:
                    raise ValueError("Attempted-coder local cost does not reconcile")
                options.append({**base, "stream": item["stream"], "chosen_coder": item["coder"],
                                "attempted_coder": attempt["coder"], "chosen": attempt["coder"] == item["coder"],
                                "model_raw_bytes": attempt["model_raw_bytes"], "framing_raw_bytes": attempt["framing_raw_bytes"],
                                "payload_bytes": attempt["payload_bytes"], "local_complete_bytes": local,
                                "header_huffman": packed_header,
                                "interpretation": "Actual attempted model+raw-descriptor+payload cost. Includes all local candidates, not a claim of globally optimal compressed-header cost."})
        outer = first["outer_framing_bytes"]
        wire = first["native_header_bytes"] - outer if outer is not None else None
        internal_flags = (first["header_structure_raw_bytes"] -
                          sum(c["framing_raw_bytes"] for c in first["components"])) if first["components"] else None
        if first["components"] and internal_flags != 1:
            raise ValueError("Unexpected internal-header flag accounting")
        if not packed_header and wire is not None and wire != first["header_raw_bytes"]:
            raise ValueError("Unpacked header differs from its raw representation")
        headers.append({**base, "layout": first["layout"], "header_huffman": packed_header,
                        "outer_framing_bytes": outer, "internal_header_raw_bytes": first["header_raw_bytes"],
                        "model_raw_bytes": first["model_raw_bytes"],
                        "structure_raw_bytes": first["header_structure_raw_bytes"],
                        "internal_flags_raw_bytes": internal_flags, "internal_header_wire_bytes": wire,
                        "header_wire_minus_raw_bytes": wire - first["header_raw_bytes"] if wire is not None else None,
                        "native_header_bytes": first["native_header_bytes"], "native_body_bytes": first["native_body_bytes"],
                        "native_bytes": first["native_bytes"], "encoded_bytes": first["encoded_bytes"],
                        "returned_header_bytes": first["returned_header_bytes"],
                        "returned_body_bytes": first["returned_body_bytes"], "stored": first["stored"],
                        "interpretation": ("Legacy header_raw_bytes includes its original tag/length; no separate new-format outer frame."
                                           if outer is None else "Native total = outer frame + internal wire header + component payloads.")})
    key = lambda row: (row["dataset_group"], row["split"], row["family"], row["case_id"], row["variant"])
    return (sorted(measured, key=key), sorted(components, key=lambda r: (*key(r), r["stream"])),
            sorted(headers, key=key), sorted(options, key=lambda r: (*key(r), r["stream"], r["attempted_coder"])))


def size_group(row):
    if row["size_class"] in {"stress_1mib", "extension_1mib"}:
        return "stress_1mib"
    return "partial_chunk" if row["size_class"] == "tail" else "sample_and_small"


def cohort_key(row):
    return row["dataset_group"], row["split"], row["family"], size_group(row)


def expected_cohorts(core, trials):
    expected = defaultdict(set)
    for row in core:
        expected[("core", row["split"], row["family"], size_group(row))].add(row["case_id"])
    for row in trials:
        if row["dataset_group"] == "extension":
            expected[cohort_key(row)].add(row["case_id"])
    return expected


def cohorts(measured, components, expected):
    groups, component_groups = defaultdict(list), defaultdict(list)
    for row in measured:
        groups[(*cohort_key(row), row["variant"])].append(row)
    output = []
    for key, rows in sorted(groups.items()):
        record = dict(zip(("dataset_group", "split", "family", "size_group", "variant"), key))
        record.update(cases=len(rows), sources=len({r["source_id"] for r in rows}),
                      cases_in_cohort=len(expected[key[:4]]), complete_coverage=len(rows) == len(expected[key[:4]]),
                      successful_trials=sum(r["repeats_ok"] for r in rows),
                      minimum_repeats=min(r["repeats_ok"] for r in rows), maximum_repeats=max(r["repeats_ok"] for r in rows),
                      non_ok_trials=sum(r["non_ok_trials"] for r in rows),
                      stored_cases=sum(r["stored"] for r in rows),
                      fresh_decoder_checks=sum(r["fresh_decoder_checks"] for r in rows))
        for field in ("input_bytes", "encoded_bytes", "native_bytes", "native_header_bytes", "native_body_bytes",
                      "returned_header_bytes", "returned_body_bytes", "header_raw_bytes", "model_raw_bytes",
                      "header_structure_raw_bytes", "raw_fallback_saved_bytes"):
            record[field] = sum(r[field] for r in rows)
        record.update(ratio=ratio(record["encoded_bytes"], record["input_bytes"]),
                      native_ratio=ratio(record["native_bytes"], record["input_bytes"]),
                      native_header_share_percent=100 * ratio(record["native_header_bytes"], record["native_bytes"]))
        for field in TIMES:
            mids = [r[field + "_median"] for r in rows if r[field + "_median"] is not None]
            maxima = [r[field + "_max"] for r in rows if r[field + "_max"] is not None]
            record[field + "_median_of_case_medians"] = median(mids) if mids else None
            record[field + "_max_all_trials"] = max(maxima) if maxima else None
        output.append(record)
    for row in components:
        component_groups[(*cohort_key(row), row["variant"], row["stream"], row["coder"])].append(row)
    component_output = []
    nullable = ("model_wire_bytes", "framing_wire_bytes", "exact_data_bits", "payload_padding_bits",
                "rans_state_bytes_included", "empirical_entropy_bits", "normalized_cross_entropy_bits")
    for key, rows in sorted(component_groups.items()):
        record = dict(zip(("dataset_group", "split", "family", "size_group", "variant", "stream", "coder"), key))
        record.update(cases=len(rows), sources=len({r["source_id"] for r in rows}),
                      header_huffman=rows[0]["header_huffman"], stored_return_cases=sum(r["stored_return"] for r in rows))
        for field in ("symbols", "model_raw_bytes", "framing_raw_bytes", "payload_bytes"):
            record[field] = sum(r[field] for r in rows)
        for field in nullable:
            record[field] = sum(r[field] for r in rows) if all(r[field] is not None for r in rows) else None
            record[field + "_observed_cases"] = sum(r[field] is not None for r in rows)
        record["interpretation"] = "Native candidate components; chosen coder can vary by input. Raw model sizes are not wire costs under outer-header compression."
        component_output.append(record)
    return output, component_output


def pairs(configs, selection):
    pairs = {}

    def add(candidate, baseline, relation, change, question):
        if candidate in configs and baseline in configs and candidate != baseline:
            pairs[(candidate, baseline)] = dict(candidate=candidate, baseline=baseline, relation=relation,
                                                 change=change, question=question)

    add("combined_huffman", "legacy_selected", "format_control", "separate_stream_framing",
        "Same parser/Huffman family; compare separate streams and their full framing with the legacy interleaved stream.")
    for layout in ("combined", "split", "sequence"):
        for coder in ("arithmetic", "rans"):
            add(f"{layout}_{coder}", f"{layout}_huffman", "coder_control", coder,
                "Change the main-symbol entropy coder, retaining layout, raw low bits, and RLE model headers.")
        add(f"{layout}_rans", f"{layout}_arithmetic", "coder_control", "rans_vs_arithmetic",
            "Same normalized model family and layout; compare complete coder costs.")
        if layout != "combined":
            for coder in ("huffman", "arithmetic", "rans"):
                add(f"{layout}_{coder}", f"combined_{coder}", "layout_control", layout,
                    "Change token representation, retaining the coder family and raw low bits.")
    for coder in ("arithmetic", "rans"):
        for stream in ("token", "literal", "dist_slot"):
            add(f"combined_only_{stream}_{coder}", "combined_huffman", "component_control", f"{stream}_{coder}",
                "Replace the entropy coder of one component only.")
        add(f"sequence_all_{coder}", f"sequence_{coder}", "component_control", "code_all_low_bits",
            "Also code distance/run remainder bits, retaining layout and the main-symbol coder.")
    for adaptive in ("adaptive0", "adaptive16"):
        add(f"combined_rans_literal_{adaptive}", "combined_rans", "component_control", f"literal_{adaptive}",
            "Replace only static-rANS literal coding with an implicit adaptive literal model.")
    add("combined_rans_literal_adaptive16", "combined_rans_literal_adaptive0", "component_control", "literal_previous_symbol_context",
        "Add previous-symbol context to the adaptive literal model, leaving other streams unchanged.")
    for name, spec in configs.items():
        if isinstance(spec.get("parent"), str):
            add(name, spec["parent"], "registered_control", spec.get("change", ""), spec.get("question", "Recorded configuration comparison"))
    selected = selection.get("selected_variant")
    for change, name in selection.get("direct_knockouts", {}).items():
        add(name, selected, "final_direct_knockout", change, "Direct comparison at the frozen selected settings.")
    for record in pairs.values():
        before = configs[record["baseline"]]["config"]
        after = configs[record["candidate"]]["config"]
        record["config_fields_changed"] = "|".join(sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k)))
        record["whole_legacy_format_comparison"] = bool(before.get("legacy") != after.get("legacy"))
    return list(pairs.values())


def ablations(measured, configs, selection, expected):
    grouped = defaultdict(lambda: defaultdict(dict))
    for row in measured:
        grouped[cohort_key(row)][row["variant"]][row["case_id"]] = row
    records = []
    for key, variants in sorted(grouped.items()):
        for pair in pairs(configs, selection):
            a, b = variants[pair["candidate"]], variants[pair["baseline"]]
            if not a and not b:
                continue
            common = sorted(set(a) & set(b))
            record = dict(zip(("dataset_group", "split", "family", "size_group"), key))
            record.update(pair)
            record.update(cases_compared=len(common), sources_compared=len({a[c]["source_id"] for c in common}),
                          candidate_cases_available=len(a), baseline_cases_available=len(b),
                          cases_in_cohort=len(expected[key]), complete_paired_coverage=len(common) == len(expected[key]),
                          input_bytes=sum(a[c]["input_bytes"] for c in common))
            for field in ("encoded_bytes", "native_bytes", "native_header_bytes", "native_body_bytes", "model_raw_bytes"):
                before, after = sum(b[c][field] for c in common), sum(a[c][field] for c in common)
                record["baseline_" + field], record["candidate_" + field] = before, after
                record["delta_" + field] = after - before
            base = record["baseline_encoded_bytes"]
            record.update(delta_percent=100 * record["delta_encoded_bytes"] / base if base else None,
                          case_wins=sum(a[c]["encoded_bytes"] < b[c]["encoded_bytes"] for c in common),
                          case_losses=sum(a[c]["encoded_bytes"] > b[c]["encoded_bytes"] for c in common),
                          case_ties=sum(a[c]["encoded_bytes"] == b[c]["encoded_bytes"] for c in common),
                          candidate_encode_ms_sum_medians=sum(a[c]["encode_ms_median"] for c in common),
                          baseline_encode_ms_sum_medians=sum(b[c]["encode_ms_median"] for c in common),
                          interpretation="Positive means candidate is larger. Raw-model deltas are not wire-header deltas when header compression is active.")
            records.append(record)
    return records


def final_decisions(ablations, selection):
    records = {}
    for row in ablations:
        if row["relation"] != "final_direct_knockout" or row["dataset_group"] != "core" or row["size_group"] != "sample_and_small":
            continue
        labels = {("dev", "text"): "development_text", ("holdout", "text"): "validation_text",
                  ("holdout", "general"): "validation_general"}
        prefix = labels.get((row["split"], row["family"]))
        if prefix is None:
            continue
        key = row["candidate"], row["baseline"]
        record = records.setdefault(key, {field: row[field] for field in ("change", "candidate", "baseline", "config_fields_changed", "whole_legacy_format_comparison")})
        for field in ("cases_compared", "complete_paired_coverage", "delta_encoded_bytes", "delta_percent",
                      "delta_native_header_bytes", "delta_native_body_bytes"):
            record[prefix + "_" + field] = row[field]
    fields = ["change", "candidate", "baseline", "config_fields_changed", "whole_legacy_format_comparison"]
    for prefix in ("development_text", "validation_text", "validation_general"):
        fields.extend(prefix + "_" + field for field in ("cases_compared", "complete_paired_coverage", "delta_encoded_bytes",
                                                         "delta_percent", "delta_native_header_bytes", "delta_native_body_bytes"))
    fields += ["development_paired_1_percent_observation", "frozen_selection_note"]
    for record in records.values():
        effect = record.get("development_text_delta_percent")
        record["development_paired_1_percent_observation"] = (
            "incomplete_development_pair" if not record.get("development_text_complete_paired_coverage") or effect is None
            else "below_1_percent_absolute_change" if abs(effect) < 1 else "at_least_1_percent_absolute_change")
        record["frozen_selection_note"] = "Measured paired effect, not a replacement for the recorded development selection/pruning decision."
    return list(records.values()), fields


def matrices(measured, core, configs, selected, run):
    variants = ([selected] if selected else []) + (["legacy_selected"] if "legacy_selected" in configs and selected != "legacy_selected" else [])
    variants += [name for name in configs if name not in variants]
    by_case = defaultdict(dict)
    for row in measured:
        if row["dataset_group"] == "core":
            by_case[row["case_id"]][row["variant"]] = row
    result = {}
    for key, filename in (("encoded_bytes", "matrix_bytes.csv"), ("native_bytes", "matrix_native_bytes.csv")):
        rows = [{**case, **{name: row[key] for name, row in by_case[case["case_id"]].items()}} for case in core]
        fields = ["case_id", "input_bytes", *variants, *[f for f in META if f not in {"case_id", "input_bytes"}]]
        dump_csv(run / filename, rows, fields)
        result[filename] = fields, rows
    return result


def pilot_diagnostics(run):
    path = run / "pilot.json"
    if not path.exists():
        path = HERE / "pilot.json"
    fields = ["scope", "path", "variant", "stream", "coder", "alphabet", "symbols", "used_symbols",
              "empirical_entropy_bits", "normalized_cross_entropy_bits", "exact_data_bits", "payload_bytes",
              "model_raw_bytes", "framing_raw_bytes", "interpretation"]
    rows = []
    if path.exists():
        pilot = read_json(path, {})
        for measurement in pilot.get("measurements", []):
            for item in measurement.get("components", []):
                rows.append({"scope": "pre-run development pilot only", "path": measurement["path"],
                             "variant": measurement["variant"],
                             **{field: item.get(field) for field in fields if field in item},
                             "interpretation": "Diagnostic observations from the pilot; never pooled into main measurements or used as missing main entropy estimates."})
    return fields, rows, ({"path": str(path), "sha256": sha(path.read_bytes())} if path.exists() else None)


def charts(cohort_rows, ablation_rows, component_rows, configs, selection, run):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    selected = selection.get("selected_variant")
    rows = [r for r in cohort_rows if r["dataset_group"] == "core" and r["split"] == "holdout"
            and r["family"] == "text" and r["size_group"] == "sample_and_small" and r["complete_coverage"]]
    shortlist = {"legacy_selected", selected}
    shortlist |= {f"{layout}_{coder}" for layout in ("combined", "split", "sequence") for coder in ("huffman", "arithmetic", "rans")}
    shortlist |= {"sequence_all_arithmetic", "sequence_all_rans", "combined_rans_literal_adaptive0", "combined_rans_literal_adaptive16"}
    rows = sorted([r for r in rows if r["variant"] in shortlist], key=lambda r: r["ratio"])
    retained_legacy = bool(configs.get(selected, {}).get("config", {}).get("legacy"))
    direct = [r for r in ablation_rows if r["relation"] == "final_direct_knockout"
              and (retained_legacy or not r["whole_legacy_format_comparison"])
              and r["dataset_group"] == "core" and r["split"] == "holdout" and r["family"] in {"text", "general"}
              and r["size_group"] == "sample_and_small" and r["complete_paired_coverage"] and r["cases_compared"]]
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10, "svg.fonttype": "none",
                         "axes.spines.top": False, "axes.spines.right": False})
    figure, axes = plt.subplots(1, 2, figsize=(16, 8), gridspec_kw={"width_ratios": [1, 1.1]})
    if rows:
        labels = [r["variant"].replace("_", " ") + (" (selected)" if r["variant"] == selected else "") for r in rows]
        axes[0].barh(range(len(rows)), [100 * r["ratio"] for r in rows],
                     color=["#247A49" if r["variant"] == selected else "#276FBF" for r in rows])
        axes[0].set_yticks(range(len(rows)), labels)
        axes[0].invert_yaxis()
        for i, row in enumerate(rows):
            axes[0].text(100 * row["ratio"] + .35, i, f"{100 * row['ratio']:.2f}%", va="center")
        axes[0].set_xlim(0, 120 * max(r["ratio"] for r in rows))
        axes[0].set_xlabel("Complete returned size / original (%)")
    else:
        axes[0].text(.5, .5, "No complete validation-text cohort yet", ha="center", transform=axes[0].transAxes)
    axes[0].set_title("Same fixed LZ parser: layout and entropy coding")
    names = list(dict.fromkeys(r["candidate"] for r in direct))
    if names:
        by = {(r["candidate"], r["family"]): r for r in direct}
        labels = [("separate combined-Huffman framing" if retained_legacy
                   and next(r["whole_legacy_format_comparison"] for r in direct if r["candidate"] == name)
                   else next(r["change"] for r in direct if r["candidate"] == name).replace("_", " "))
                  for name in names]
        effects = []
        for family, offset, color in (("text", -.18, "#276FBF"), ("general", .18, "#E59B36")):
            labeled = False
            for index, name in enumerate(names):
                row = by.get((name, family))
                if row is None:
                    continue
                effect = row["delta_percent"]
                effects.append(effect)
                axes[1].barh(index + offset, effect, height=.34, color=color, label=family.title() if not labeled else None)
                labeled = True
                axes[1].annotate(f"{effect:+.2f}%", (effect, index + offset), xytext=(4 if effect >= 0 else -4, 0),
                                 textcoords="offset points", ha="left" if effect >= 0 else "right", va="center", fontsize=9)
        axes[1].set_yticks(range(len(names)), labels)
        axes[1].invert_yaxis()
        low, high = min([0] + effects), max([0] + effects)
        margin = max(1, .25 * (high - low))
        axes[1].set_xlim(low - margin, high + margin)
        axes[1].axvline(0, color="#777777", lw=.8)
        axes[1].legend(frameon=False)
        axes[1].set_xlabel("Change versus selected complete output (%)")
    else:
        pending = "No complete framing-control pairs yet" if retained_legacy else "No complete final-removal pairs yet"
        axes[1].text(.5, .5, pending, ha="center", transform=axes[1].transAxes)
    axes[1].set_title("Retained legacy: separate-stream framing control" if retained_legacy
                      else "Direct changes at the frozen selected settings")
    for axis in axes:
        axis.grid(axis="x", alpha=.2)
        axis.set_axisbelow(True)
    figure.suptitle("Separate-stream compression: measured sizes and feature checks", fontsize=15)
    decision_note = ("No new stream feature retained under the declared 1% simplicity policy; prior-stage legacy removals still apply."
                     if retained_legacy else "Positive removal changes mean larger output. See CSV coverage, timing repeats and failures.")
    figure.text(.015, .025, "Reused validation data; text/general shown separately. All headers, coder states and padding count.\n"
                + decision_note, fontsize=9)
    figure.tight_layout(rect=(0, .10, 1, .95))
    for extension in ("png", "svg"):
        figure.savefig(run / ("comparison." + extension), dpi=180)
    plt.close(figure)

    selected_cohort = next((r for r in rows if r["variant"] == selected), None)
    parts = [r for r in component_rows if r["dataset_group"] == "core" and r["split"] == "holdout"
             and r["family"] == "text" and r["size_group"] == "sample_and_small" and r["variant"] == selected]
    if selected_cohort and retained_legacy:
        # The legacy stream interleaves its fields; only its recorded complete
        # header/body split is wire-attributable. Do not fabricate field costs.
        labels = ["complete legacy header", "interleaved token/literal/distance body"]
        values = [selected_cohort["native_header_bytes"], selected_cohort["native_body_bytes"]]
        if sum(values) != selected_cohort["native_bytes"]:
            raise ValueError("Legacy header/body chart does not reconcile")
        figure, axis = plt.subplots(figsize=(11, 5))
        axis.barh(range(len(labels)), values, color=["#D78B26", "#276FBF"])
        axis.set_yticks(range(len(labels)), labels)
        axis.invert_yaxis()
        axis.set_xlim(0, max(values) * 1.18)
        for index, value in enumerate(values):
            axis.text(value + max(values) * .015, index, f"{value:,} B", va="center")
        axis.set_xlabel("Measured native wire bytes (additive)")
        axis.set_title("Retained legacy: validation-text native header and body")
        axis.grid(axis="x", alpha=.2)
        axis.set_axisbelow(True)
        figure.text(.015, .025, "No new stream feature retained under the declared 1% simplicity policy.\n"
                    "Legacy fields share one interleaved payload; no separate per-field wire costs are inferred.\n"
                    "Native attempted bytes are shown; returned raw fallback costs remain separate in the recorded tables.", fontsize=9)
        figure.tight_layout(rect=(0, .17, 1, 1))
        for extension in ("png", "svg"):
            figure.savefig(run / ("component_costs." + extension), dpi=180)
        plt.close(figure)
    if selected_cohort and parts:
        def family(name):
            return name.split("_b", 1)[0] if "_b" in name else name
        payload, raw_models, raw_frames = defaultdict(int), defaultdict(int), defaultdict(int)
        for row in parts:
            key = family(row["stream"])
            payload[key] += row["payload_bytes"]
            raw_models[key] += row["model_raw_bytes"]
            raw_frames[key] += row["framing_raw_bytes"]
        if sum(payload.values()) != selected_cohort["native_body_bytes"]:
            raise ValueError("Selected component chart body does not reconcile")
        labels = ["complete wire header", *payload]
        values = [selected_cohort["native_header_bytes"], *payload.values()]
        figure, axes = plt.subplots(1, 2, figsize=(14, 6))
        axes[0].barh(range(len(labels)), values, color=["#D78B26", *["#276FBF"] * len(payload)])
        axes[0].set_yticks(range(len(labels)), labels)
        axes[0].invert_yaxis()
        axes[0].set_xlabel("Native wire bytes (additive)")
        axes[0].set_title("Selected validation-text native components")
        names = list(raw_models)
        axes[1].barh(range(len(names)), [raw_models[n] for n in names], label="Raw models", color="#276FBF")
        axes[1].barh(range(len(names)), [raw_frames[n] for n in names], left=[raw_models[n] for n in names],
                     label="Raw stream descriptors", color="#D78B26")
        axes[1].set_yticks(range(len(names)), names)
        axes[1].invert_yaxis()
        axes[1].set_xlabel("Before any outer-header compression (bytes)")
        axes[1].set_title("Model and stream-framing inventory")
        axes[1].legend(frameon=False)
        figure.text(.015, .025, "Payloads include coder termination/state and padding. Low-bit planes are grouped by family.\n"
                    "Right panel is raw internal-header inventory, not separately attributable wire costs when that header is compressed.", fontsize=9)
        figure.tight_layout(rect=(0, .13, 1, 1))
        for extension in ("png", "svg"):
            figure.savefig(run / ("component_costs." + extension), dpi=180)
        plt.close(figure)


def workbook(run, tables, metadata, summary, selection, matrices_data):
    # Reuse reporting styles only. No runtime codec module is imported.
    helper_path = HERE.parent / "homegrown" / "workbook.py"
    spec = importlib.util.spec_from_file_location("homegrown_workbook_styles", helper_path)
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    book = helper.Workbook()
    book.remove(book.active)
    info = [
        {"field": "Scope", "value": "Same frozen LZ parser; reversible stream layouts, Huffman/arithmetic/rANS, per-component and header controls."},
        {"field": "Status", "value": metadata.get("status")},
        {"field": "Selected variant", "value": selection.get("selected_variant")},
        {"field": "Trial counts", "value": json.dumps(summary["trial_status_counts"], sort_keys=True)},
        {"field": "Interrupted sessions and active time", "value": summary["recovery"]["accounting_note"]},
        {"field": "Recorded session accounting", "value": json.dumps({key: summary["recovery"][key] for key in ("recorded_active_elapsed_seconds", "segment_count", "gracefully_ended_segment_count", "archived_interruption_count", "incomplete_segments")}, sort_keys=True)},
        {"field": "Size accounting", "value": "Byte totals count each input once, not once per timing repeat. Returned output includes raw fallback; native component costs still describe the attempted native stream."},
        {"field": "Compressed header", "value": "Raw per-stream model/framing bytes are not individual wire costs when the whole internal header is Huffman coded. Actual native header plus all component payloads equals native bytes."},
        {"field": "Missing and unmatched cells", "value": "Blanks remain unmeasured, not zero. Paired effects use common successful cases and expose coverage. Every registered configuration, including exploration variants, is planned on all 66 core inputs; the selected family receives three total repeats."},
        {"field": "Ratio / percent units", "value": "Ratio fractions use percentage display (0.31 -> 31%). Delta percentages retain their numeric units (3 -> +3%). Matrix colors compare methods within one input row only."},
        {"field": "Validation reuse", "value": "Source-separated within this experiment, but validation was already seen in prior library/homegrown studies. No untouched external evaluation is claimed."},
        {"field": "Per-stream auto", "value": "If enabled, chosen coder can vary by input. All attempted encoding work is included in measured encode time. The chosen local model+payload cost need not minimize the globally compressed header."},
        {"field": "Entropy diagnostics", "value": "Blank entropy estimates were not measured. Raw/Huffman exact_data_bits excludes byte padding; arithmetic/rANS payload bytes include finalization/state. Do not invent a payload-only exact bit count."},
        {"field": "Source provenance", "value": json.dumps(summary["source_sha256"], sort_keys=True)},
    ]
    helper.table_sheet(book, "Read me", ["field", "value"], info,
                       "Separate-stream compression: recorded evidence", "JSON/CSV results; no compression run by the reporter", freeze_columns=1)
    book["Read me"].column_dimensions["A"].width = 29
    book["Read me"].column_dimensions["B"].width = 120
    for row in book["Read me"].iter_rows(min_row=5):
        row[1].alignment = helper.Alignment(wrap_text=True, vertical="top")
        book["Read me"].row_dimensions[row[0].row].height = 55
    for name, filename, note in (
        ("Selected feature checks", "selected_features.csv", "Direct matched changes; positive means larger output. Check complete coverage and actual frozen selection."),
        ("Cohorts", "cohorts.csv", "Core/extension, split, family and size groups are separate. Size totals count unique cases, not timing repeats."),
        ("Case measurements", "measured.csv", "Per-case complete sizes, actual repeat counts, observed median/max latencies and hashes."),
        ("Components", "components_measured.csv", "Native component costs. Blank model_wire_bytes means no separate attribution under compressed headers."),
        ("Coder attempts", "coder_options.csv", "Actual per-component attempts and local costs; all attempted encoding work counts toward encode time."),
        ("Component cohorts", "component_cohorts.csv", "Component aggregates partitioned by actual chosen coder. A stream can choose different coders on different inputs."),
        ("Pilot entropy diagnostics", "pilot_component_diagnostics.csv", "Pre-run development-only diagnostics. Never pooled with main measurements; source provenance is recorded."),
        ("Header accounting", "header_accounting.csv", "Raw internal-header inventory versus actual wire header. Never add both as if both were transmitted."),
        ("Matched comparisons", "ablations.csv", "Matched successful inputs only; configuration fields changed and whole-format comparisons are explicit."),
        ("Failures", "failures.csv", "Every recorded non-ok attempt; missing result sizes are not zero."),
    ):
        fields, rows = tables[filename]
        helper.table_sheet(book, name, fields, rows, note, filename, freeze_columns=1)
    for title, filename in (("Core returned bytes", "matrix_bytes.csv"), ("Core native bytes", "matrix_native_bytes.csv")):
        fields, rows = matrices_data[filename]
        methods = [field for field in fields if field not in META]
        helper.table_sheet(book, title, fields, rows, "Colors compare complete encodings of one exact input per row.", filename,
                           freeze_columns=1, selected=selection.get("selected_variant"), row_size_fields=methods)
    book.save(run / "test_matrix.xlsx")
    return sha(helper_path.read_bytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, default=HERE / "results" / "main")
    parser.add_argument("--no-plots", action="store_true")
    parser.add_argument("--workbook", action="store_true")
    args = parser.parse_args()
    run = args.run_dir.resolve()
    metadata, configs, selection, core, trials, snapshots, warnings = load(run)
    recovery = recovery_summary(run, metadata)
    warnings.extend(recovery["warnings"])
    snapshots.update(recovery["evidence_sha256"])
    measured, components, headers, options = aggregate(trials, configs)
    if not measured:
        raise ValueError("No successful measurements to report")
    expected = expected_cohorts(core, trials)
    cohort_rows, component_rows = cohorts(measured, components, expected)
    ablation_rows = ablations(measured, configs, selection, expected)
    decisions, decision_fields = final_decisions(ablation_rows, selection)
    failure_fields = [*META, "dataset_group", "phase", "variant", "trial", "trial_id", "status", "error"]
    failures = [{field: row.get(field) for field in failure_fields} for row in trials if row["status"] != "ok"]
    pilot_fields, pilot_rows, pilot_source = pilot_diagnostics(run)
    tables = {
        "measured.csv": (list(measured[0]), measured),
        "components_measured.csv": (list(components[0]) if components else [*META, "variant", *COMPONENT_FIELDS], components),
        "coder_options.csv": (list(options[0]) if options else [*META, "variant", "stream", "chosen_coder", "attempted_coder"], options),
        "pilot_component_diagnostics.csv": (pilot_fields, pilot_rows),
        "header_accounting.csv": (list(headers[0]), headers),
        "cohorts.csv": (list(cohort_rows[0]), cohort_rows),
        "component_cohorts.csv": (list(component_rows[0]) if component_rows else ["dataset_group", "split", "family", "size_group", "variant", "stream", "coder"], component_rows),
        "ablations.csv": (list(ablation_rows[0]) if ablation_rows else ["candidate", "baseline"], ablation_rows),
        "selected_features.csv": (decision_fields, decisions),
        "failures.csv": (failure_fields, failures),
    }
    for filename, (fields, rows) in tables.items():
        dump_csv(run / filename, rows, fields)
    matrix_data = matrices(measured, core, configs, selection.get("selected_variant"), run)
    summary = {
        "generated_utc": datetime.now(timezone.utc).isoformat(), "run_status": metadata.get("status"),
        "trial_status_counts": dict(Counter(row["status"] for row in trials)),
        "successful_case_variant_pairs": len(measured), "fresh_decoder_checks": sum(r["fresh_decoder_checks"] for r in measured),
        "core_input_count": len(core), "selected_variant": selection.get("selected_variant"),
        "source_sha256": snapshots, "reporter_sha256": sha(Path(__file__).read_bytes()), "warnings": warnings,
        "runtime_snapshot_sha256": metadata.get("code_sha256", {}), "pilot_diagnostics_source": pilot_source,
        "active_elapsed_seconds": recovery["recorded_active_elapsed_seconds"], "segments": metadata.get("segments", []),
        "recovery": recovery,
        "validation_note": "Reused validation sources from prior experiments, separated from development within this matrix.",
        "accounting_note": "Raw component models/framing are not additive wire costs under outer-header compression; full native header plus payloads is exact.",
        "profile_note": "No entropy estimates are inferred. Missing empirical/cross-entropy fields mean not measured.",
        "coverage_note": (f"The planned core matrix is all {len(configs)} registered configurations × {len(core)} inputs; "
                          "exploration configurations are included. Complete cohort coverage means every manifest case in that cohort. "
                          "The selected family receives three total repeats; missing cells indicate incomplete recorded coverage."),
    }
    selected = selection.get("selected_variant")
    if selected:
        expected_sample = {r["case_id"] for r in core if r["size_class"] == "sample_65728"}
        observed = [r for r in measured if r["variant"] == selected and r["case_id"] in expected_sample]
        errors = [r for r in trials if r["variant"] == selected and r["case_id"] in expected_sample and r["status"] != "ok"]
        worst = max((r["combined_ms_max"] for r in observed), default=None)
        summary["selected_observed_sample_gate"] = {
            "expected_cases": len(expected_sample), "successful_cases": len(observed),
            "complete_case_coverage": len(observed) == len(expected_sample),
            "minimum_repeats": min((r["repeats_ok"] for r in observed), default=0),
            "worst_combined_ms": worst, "non_ok_attempts": len(errors),
            "passes_observed_gate": bool(worst is not None and worst < 5000 and not errors and len(observed) == len(expected_sample)),
            "interpretation": "Observed machine-level gate, not a guarantee for all inputs/machines; no retuning from these repeats.",
        }
    if not args.no_plots:
        charts(cohort_rows, ablation_rows, component_rows, configs, selection, run)
    if args.workbook:
        summary["workbook_style_helper_sha256"] = workbook(run, tables, metadata, summary, selection, matrix_data)
    (run / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(f"Reported {len(trials)} attempts, {len(measured)} successful case/variant pairs, "
          f"{len(components)} distinct per-case components. Statuses: {summary['trial_status_counts']}")
    for warning in warnings:
        print("Warning:", warning)


if __name__ == "__main__":
    main()
