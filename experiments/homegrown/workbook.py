#!/usr/bin/env python3
"""Export completed, summarized compression evidence to a readable Excel matrix.

No compression is performed. Run summarize.py after the experiment completes,
then this script. --include-raw adds every recorded attempt, including failures.
Source CSV/JSON files remain authoritative and are never modified.
"""

import argparse
import csv
import hashlib
import json
import math
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.formatting.rule import CellIsRule, ColorScaleRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter


HERE = Path(__file__).resolve().parent
META_FIELDS = ("case_id", "path", "sha256", "split", "family", "source_id", "size_class", "input_bytes")
TEXT_FIELDS = {
    *META_FIELDS[:-1], "dataset_group", "size_group", "variant", "candidate", "baseline",
    "relation", "change", "question", "candidate_state", "frozen_selected_variant", "phases",
    "non_ok_statuses", "status", "error", "phase", "interpretation",
    "paired_1_percent_size_observation", "parent", "kind", "archive", "source_file",
    "interruption_reason", "observed_signal", "scope", "field", "value", "recorded_by",
}
RATIO_FIELDS = {"ratio", "native_ratio", "current_dev_ratio", "global_best_ratio"}
INTEGER = re.compile(r"[-+]?\d+\Z")
NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?\Z")
ILLEGAL_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
BLUE = "193B60"
GREEN = "22663D"
PALE_GREEN = "E7F2E9"
GREY = "F2F4F7"
REQUIRED_CSVS = (
    "decision_matrix.csv", "matrix_bytes.csv", "matrix_native_bytes.csv",
    "cohorts.csv", "measured.csv", "failures.csv", "ablations.csv",
)


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def typed(field, value):
    """Preserve identity strings; infer types only for actual numeric columns."""
    if value == "" or value is None:
        return None
    if not isinstance(value, str):
        return value
    if field in TEXT_FIELDS or field.endswith(("sha256", "_json", "_utc")):
        return value
    if value in {"True", "False"}:
        return value == "True"
    if INTEGER.fullmatch(value):
        return int(value)
    if NUMBER.fullmatch(value):
        result = float(value)
        if not math.isfinite(result):
            raise ValueError(f"Non-finite numeric value in {field}")
        return result
    return value


def load_csv(path):
    with path.open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream, strict=True)
        if not reader.fieldnames:
            raise ValueError(f"Missing CSV header: {path}")
        fields = list(reader.fieldnames)
        rows = []
        for line, raw in enumerate(reader, 2):
            if None in raw or any(value is None for value in raw.values()):
                raise ValueError(f"Incomplete CSV record: {path}:{line}")
            rows.append({field: typed(field, raw[field]) for field in fields})
    return fields, rows


def set_value(cell, value):
    if isinstance(value, str):
        value = ILLEGAL_XML.sub(lambda match: f"\\x{ord(match.group()):02x}", value)
        if len(value) > 32767:
            raise ValueError("Excel string limit exceeded; use the original CSV for this record")
        cell.value = value
        # Corpus identifiers and error text are data, never Excel formulas.
        cell.data_type = "s"
    else:
        cell.value = value


def number_format(field, value):
    if isinstance(value, bool):
        return "General"
    if field in RATIO_FIELDS:
        return "0.00%"  # A fraction: 0.31611 displays as 31.61%.
    if "percent" in field:
        # The CSV already stores percentage units: 2.809802 means 2.809802%.
        return '+0.00"%";-0.00"%";0.00"%"' if "delta" in field else '0.00"%"'
    if "_ms" in field or "seconds" in field or field.startswith("active_elapsed_") or field == "mean_match_length":
        return "#,##0.000"
    if isinstance(value, int):
        return "+#,##0;-#,##0;0" if "delta" in field else "#,##0"
    if isinstance(value, float):
        return "#,##0.000000"
    return "General"


def column_width(field):
    if field in {"path", "case_id", "archive", "source_file"}:
        return 48
    if field.endswith("sha256"):
        return 21
    if field in {"question", "interpretation", "interruption_reason"}:
        return 60
    if field in {"variant", "candidate", "baseline", "parent", "change"}:
        return 31
    if field in {"phases", "candidate_state", "paired_1_percent_size_observation"}:
        return 35
    if field.endswith("_utc"):
        return 31
    if field == "source_id":
        return 30
    return max(14, min(23, len(field) * 0.65))


def table_sheet(book, title, fields, rows, note, source, freeze_columns=0,
                selected=None, row_size_fields=()):
    sheet = book.create_sheet(title)
    last = get_column_letter(len(fields))
    sheet.merge_cells(f"A1:{last}1")
    set_value(sheet["A1"], note)
    sheet["A1"].font = Font(name="Calibri", size=11, bold=True, color=BLUE)
    sheet["A1"].alignment = Alignment(wrap_text=True, vertical="center")
    sheet.row_dimensions[1].height = 34
    sheet.merge_cells(f"A2:{last}2")
    set_value(sheet["A2"], "Source: " + source + ". Blank cells are unmeasured/missing; no values are extrapolated.")
    sheet["A2"].font = Font(name="Calibri", size=10, italic=True, color="52606D")
    sheet["A2"].alignment = Alignment(wrap_text=True)
    sheet.row_dimensions[2].height = 29
    header_row = 4
    for column, field in enumerate(fields, 1):
        cell = sheet.cell(header_row, column)
        set_value(cell, field.replace("_", " "))
        cell.font = Font(name="Calibri", bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=GREEN if field == selected else BLUE)
        cell.alignment = Alignment(wrap_text=True, vertical="center")
        detail = "CSV field: " + field
        if field in RATIO_FIELDS:
            detail += ". Numeric fraction displayed as a percentage (0.31 becomes 31%)."
        elif "percent" in field:
            detail += ". Numeric percentage units with a literal % suffix (3 means 3%)."
        if field == selected:
            detail += ". Frozen selected encoder; green border identifies this column."
        cell.comment = Comment(detail, "Homegrown experiment")
        sheet.column_dimensions[get_column_letter(column)].width = column_width(field)
    sheet.row_dimensions[header_row].height = 58
    selected_column = fields.index(selected) + 1 if selected in fields else None
    selected_border = Border(left=Side(style="medium", color=GREEN),
                             right=Side(style="medium", color=GREEN))
    for index, row in enumerate(rows, header_row + 1):
        for column, field in enumerate(fields, 1):
            cell = sheet.cell(index, column)
            value = row.get(field)
            set_value(cell, value)
            cell.font = Font(name="Calibri", size=10)
            cell.number_format = number_format(field, value)
            cell.alignment = Alignment(vertical="top", wrap_text=field in {
                "question", "interpretation", "interruption_reason", "error"})
            if index % 2:
                cell.fill = PatternFill("solid", fgColor="F7F9FB")
            if column == selected_column:
                cell.fill = PatternFill("solid", fgColor=PALE_GREEN)
                cell.border = selected_border
                cell.font = Font(name="Calibri", size=10, bold=True, color=GREEN)
        # Each scale compares encodings of ONE exact input. Never color all
        # byte counts together: that would make small inputs look better.
        numeric = [row.get(field) for field in row_size_fields
                   if isinstance(row.get(field), (int, float)) and not isinstance(row.get(field), bool)]
        if len(numeric) >= 2 and min(numeric) < max(numeric):
            left = get_column_letter(fields.index(row_size_fields[0]) + 1)
            right = get_column_letter(fields.index(row_size_fields[-1]) + 1)
            sheet.conditional_formatting.add(
                f"{left}{index}:{right}{index}",
                ColorScaleRule(start_type="min", start_color="C8E6C9",
                               mid_type="percentile", mid_value=50, mid_color="FFF4CC",
                               end_type="max", end_color="F5CCCC"))
    end = max(header_row, header_row + len(rows))
    sheet.auto_filter.ref = f"A{header_row}:{last}{end}"
    sheet.freeze_panes = f"{get_column_letter(freeze_columns + 1)}{header_row + 1}"
    sheet.sheet_view.showGridLines = False
    sheet.print_title_rows = "1:4"
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A3
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    return sheet


def read_me(book, metadata, summary, selection, raw_included):
    sheet = book.create_sheet("Read me", 0)
    sheet.column_dimensions["A"].width = 31
    sheet.column_dimensions["B"].width = 116
    sheet.sheet_view.showGridLines = False
    sheet.freeze_panes = "B4"
    sheet.merge_cells("A1:B1")
    set_value(sheet["A1"], "Homegrown compression — recorded test matrix")
    sheet["A1"].font = Font(name="Calibri", size=19, bold=True, color=BLUE)
    sheet.row_dimensions[1].height = 31
    active = metadata.get("active_elapsed_seconds", metadata.get("elapsed_seconds"))
    calendar = None
    if metadata.get("started_utc") and metadata.get("finished_utc"):
        calendar = (datetime.fromisoformat(metadata["finished_utc"]) -
                    datetime.fromisoformat(metadata["started_utc"])).total_seconds()
    uncredited = calendar - active if calendar is not None and active is not None else None
    counts = summary.get("trial_status_counts", {})
    gate = summary.get("selected_observed_sample_gate", {})
    config = selection["config"]
    settings = (f"LZ={config.get('lz')}; Huffman={config.get('entropy')}; lazy={config.get('lazy')}; "
                f"boundary context={config.get('context')}; compact tables={config.get('compact')}; "
                f"window={config.get('window'):,} bytes; chain limit={config.get('chain_limit')}; "
                f"match lengths={config.get('min_match')}–{config.get('max_match')}.")
    interrupted = bool(metadata.get("resume_segments"))
    items = [
        ("Run status", metadata["status"]),
        ("Scope", "Handwritten byte codec; fixed 66-input core plus separately reported regions of known sources. No compression was rerun to create this workbook."),
        ("Frozen selection", selection["selected_variant"]),
        ("Selected settings", settings),
        ("Selection rule", "Development non-stress text only; simplest eligible profile within 1% of the best observed size, followed by direct removals. The 1% threshold is a complexity policy, not statistical significance."),
        ("Selection frozen UTC", selection.get("selected_at_utc")),
        ("Started UTC", metadata.get("started_utc")),
        ("Finished UTC", metadata.get("finished_utc")),
        ("Target active seconds", metadata.get("target_seconds")),
        ("Recorded active seconds", active),
        ("Calendar span seconds", calendar),
        ("Uncredited seconds", uncredited),
        ("Interruption disclosure", ("The original session ended unexpectedly with SIGTERM. Recorded continuations preserved earlier trials and frozen settings. Active time excludes recovery/setup gaps and any unrecorded interrupted work; this was not one uninterrupted hour. See Runtime sessions."
                                     if interrupted else "No recovery segments are recorded in metadata.json.")),
        ("Successful trials", counts.get("ok", 0)),
        ("Codec errors / timeouts", f"{counts.get('error', 0)} errors; {counts.get('timeout', 0)} timeouts. See Failures."),
        ("Deadline interruptions", counts.get("budget_interrupted", 0)),
        ("Successful case/variant pairs", summary.get("successful_case_variant_count")),
        ("Fresh decoder checks", metadata.get("fresh_decoder_checks")),
        ("Extension successful cases", summary.get("extension_successful_cases")),
        ("Observed sample timing gate", json.dumps(gate, sort_keys=True)),
        ("Start here", "Feature removals compares each direct knockout with the frozen selected codec. Positive changes mean removal made compression worse. Core bytes gives every complete returned size; smaller is better."),
        ("Matrix colors", "Colors compare methods within one input row only: green is smaller, red is larger. A green border identifies the frozen selected column. There is no color ranking across different input sizes."),
        ("Ratio versus percent", "Ratio fields store fractions and use Excel percentage formatting: 0.31611 displays as 31.61%. Delta-percent fields already store percentage units: 2.81 displays as +2.81%, without multiplying by 100."),
        ("Missing cells", "Blanks remain missing/unmeasured, never zero or estimated. Coverage and actual repetition counts are retained. Comparisons use common successful cases."),
        ("Repeated measurements", "A core case contributes bytes once per configuration. Timing repetitions do not multiply byte totals. Case timings reports observed median/max latency and repetition counts; failures remain separate."),
        ("Native versus returned", "Native bytes include the attempted model/header/body. Returned bytes include raw fallback. Native header/body fields still describe the native candidate when raw wins; the returned raw stream has one tag byte."),
        ("Timing scope", "Encoding includes producing the native candidate and selecting raw fallback. Input I/O is excluded. Extra native checks and fresh-decoder startup are outside returned-stream decode latency but inside active wall time."),
        ("Validation limitation", "Validation sources are separated from development within this study, but the validation cohort was already used in the preliminary library-codec study. It is not pristine unseen external validation."),
        ("Extension limitation", "Additional slices/chunks from known sources are not independent new source documents. Core and extensions are never pooled; 1 MiB blocks and partial chunks are separate size groups."),
        ("Interaction limitation", "Deeper search, larger windows, and minimum match 4 were varied around the greedy baseline, not fully crossed with selected lazy parsing. This matrix does not establish global optimality."),
        ("Raw trials", "Included as a separate sheet." if raw_included else "Not embedded. The complete trials.csv remains authoritative; rerun exporter with --include-raw to include it."),
        ("Source precision", "Derived CSV floating-point values retain the summarizer's precision (six decimal places). Raw trials, if included, retain their recorded precision. No new measurements or missing values are inferred."),
    ]
    for column, label in enumerate(("Field", "Recorded value / interpretation"), 1):
        cell = sheet.cell(3, column)
        set_value(cell, label)
        cell.font = Font(name="Calibri", bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=BLUE)
    for index, (label, value) in enumerate(items, 4):
        set_value(sheet.cell(index, 1), label)
        set_value(sheet.cell(index, 2), value)
        sheet.cell(index, 1).font = Font(name="Calibri", bold=True, color=BLUE)
        sheet.cell(index, 1).fill = PatternFill("solid", fgColor=GREY)
        sheet.cell(index, 2).font = Font(name="Calibri", size=11)
        for cell in sheet[index]:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            sheet.cell(index, 2).number_format = "#,##0.000" if "seconds" in label.lower() else "#,##0"
        sheet.row_dimensions[index].height = min(95, 17 * max(1, math.ceil(len(str(value)) / 108)))
    sheet.auto_filter.ref = f"A3:B{len(items) + 3}"


def runtime_rows(metadata):
    segments = metadata.get("resume_segments", [])
    first_duration = (segments[0]["active_elapsed_before"] if segments
                      else metadata.get("active_elapsed_seconds", metadata.get("elapsed_seconds")))
    rows = [{
        "segment": 0, "kind": "original session", "started_utc": metadata.get("started_utc"),
        "finished_utc": None if segments else metadata.get("finished_utc"),
        "active_elapsed_before": 0, "active_elapsed_after": first_duration,
        "actual_segment_seconds": first_duration, "requested_segment_seconds": metadata.get("target_seconds"),
        "status": "interrupted; last durable time credited" if segments else metadata["status"],
        "interruption_reason": segments[0].get("interruption_reason") if segments else None,
        "observed_exit_code": segments[0].get("observed_exit_code") if segments else None,
        "observed_signal": segments[0].get("observed_signal") if segments else None,
        "scheduling_seed": None, "archive": segments[0].get("archive") if segments else None,
    }]
    for segment in segments:
        rows.append({
            "segment": segment["number"], "kind": "recorded continuation",
            **{key: segment.get(key) for key in (
                "started_utc", "finished_utc", "active_elapsed_before", "active_elapsed_after",
                "actual_segment_seconds", "requested_segment_seconds", "status", "interruption_reason",
                "observed_exit_code", "observed_signal", "scheduling_seed", "archive")},
        })
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, default=HERE / "results" / "hour_run")
    parser.add_argument("--include-raw", action="store_true", help="Include every original trial row in a separate sheet")
    args = parser.parse_args()
    run = args.run_dir.resolve()
    metadata = load_json(run / "metadata.json")
    if metadata.get("status") not in {"completed", "completed_budget"}:
        raise ValueError("Export only after the experiment completes; current metadata are not final")
    summary = load_json(run / "summary_metadata.json")
    selection = load_json(run / "selection.json")
    configs = load_json(run / "configs.json")
    if summary.get("trials_snapshot_sha256") != sha256(run / "trials.csv"):
        raise ValueError("Summary is stale relative to trials.csv; run summarize.py again")
    if summary.get("run_status_observed") != metadata["status"]:
        raise ValueError("Summary does not reflect final metadata; run summarize.py again")
    csvs = {name: load_csv(run / name) for name in REQUIRED_CSVS}
    selected = selection["selected_variant"]
    book = Workbook()
    book.remove(book.active)
    book.properties.title = "Homegrown compression: recorded test matrix"
    book.properties.subject = "Complete sizes, direct feature removals, measured timing, and coverage"
    book.properties.creator = "Homegrown compression experiment"
    read_me(book, metadata, summary, selection, args.include_raw)

    _, decisions = csvs["decision_matrix.csv"]
    removals = [row for row in decisions if row["relation"] == "final_direct_knockout"
                and row["baseline"] == selected]
    expected = set(selection.get("direct_knockouts", {}).values())
    if {row["candidate"] for row in removals} != expected:
        raise ValueError("Final direct-removal rows disagree with frozen selection.json")
    fields = ["change"]
    for suffix in ("_delta_percent", "_delta_bytes"):
        fields += [prefix + suffix for prefix in ("development_text", "validation_text", "validation_general")]
    for prefix in ("development_text", "validation_text", "validation_general"):
        fields += [prefix + suffix for suffix in ("_cases", "_complete")]
    fields += ["candidate", "baseline", "candidate_state", "paired_1_percent_size_observation", "interpretation"]
    sheet = table_sheet(book, "Feature removals", fields, removals,
                        "Direct removals at frozen selected settings. Positive deltas mean worse compression; selection used development text only.",
                        "decision_matrix.csv filtered to final_direct_knockout", freeze_columns=1)
    if removals:
        for column, field in enumerate(fields, 1):
            if field.endswith("_delta_percent"):
                cells = f"{get_column_letter(column)}5:{get_column_letter(column)}{4 + len(removals)}"
                sheet.conditional_formatting.add(cells, CellIsRule(operator="greaterThan", formula=["0"],
                                                  fill=PatternFill("solid", fgColor="F5CCCC")))
                sheet.conditional_formatting.add(cells, CellIsRule(operator="lessThan", formula=["0"],
                                                  fill=PatternFill("solid", fgColor="C8E6C9")))

    for title, filename, description in (
        ("Core bytes", "matrix_bytes.csv", "Complete returned sizes after raw fallback; every header/model/padding byte counts."),
        ("Native bytes", "matrix_native_bytes.csv", "Attempted native stream sizes before raw fallback; these can expand inputs."),
    ):
        fields, rows = csvs[filename]
        variants = [field for field in fields if field not in META_FIELDS]
        variants = [selected] + [field for field in variants if field != selected]
        fields = ["case_id", "input_bytes", *variants,
                  *[field for field in META_FIELDS if field not in {"case_id", "input_bytes"}]]
        table_sheet(book, title, fields, rows, description + " Row colors compare the same exact input only.",
                    filename, freeze_columns=1, selected=selected, row_size_fields=variants)

    fields, rows = csvs["cohorts.csv"]
    table_sheet(book, "Cohorts", fields, rows,
                "Filter group, split, family, and size before comparing. Core and extension regions remain separate; repeated trials do not multiply sizes.",
                "cohorts.csv", freeze_columns=5)
    _, measured = csvs["measured.csv"]
    time_fields = ["path", "variant", "dataset_group", "split", "family", "size_class", "source_id",
                   "input_bytes", "encoded_bytes", "native_bytes", "native_header_bytes", "native_body_bytes",
                   "stored", "ratio", "repeats_ok", "repeats_attempted", "non_ok_trials", "fresh_decoder_checks"]
    for time in ("encode_ms", "decode_ms", "combined_ms", "fresh_decode_ms", "wall_ms"):
        time_fields += [time + "_median", time + "_max"]
    time_fields += ["encoded_sha256", "native_sha256", "non_ok_statuses"]
    table_sheet(book, "Case timings", time_fields, measured,
                "Observed medians/maxima in milliseconds, with actual repeat counts. Encode includes the native attempt and raw selection.",
                "measured.csv (selected columns)", freeze_columns=2)
    fields, rows = csvs["ablations.csv"]
    table_sheet(book, "All paired comparisons", fields, rows,
                "Candidate minus baseline on common successful cases only. Check paired coverage before interpreting a comparison.",
                "ablations.csv", freeze_columns=2)
    fields, rows = csvs["failures.csv"]
    table_sheet(book, "Failures", fields, rows,
                "All recorded non-ok attempts. budget_interrupted is an unfinished deadline trial, not a codec failure.",
                "failures.csv", freeze_columns=2)
    variants = []
    config_fields = list(selection["config"])
    for name, spec in configs.items():
        variants.append({"variant": name, "frozen_selected": name == selected,
                         **spec["config"], "parent": spec.get("parent"), "change": spec.get("change"),
                         "question": spec.get("question")})
    table_sheet(book, "Configurations", ["variant", "frozen_selected", *config_fields, "parent", "change", "question"],
                variants, "Exact encoder settings. Decoder interpretation comes from transmitted stream flags/model tables, not these search parameters.",
                "configs.json", freeze_columns=1)
    sessions = runtime_rows(metadata)
    table_sheet(book, "Runtime sessions", list(sessions[0]), sessions,
                "Actual active durations, not nominal 900-second segments. Missing original termination time is left blank; only durable elapsed work is credited.",
                "metadata.json / resume_segments", freeze_columns=2)

    sources = ["metadata.json", "summary_metadata.json", "selection.json", "configs.json", "trials.csv",
               "core_datasets.csv", "extension_datasets.csv", *REQUIRED_CSVS]
    provenance = [{"source_file": name, "bytes": (run / name).stat().st_size, "sha256": sha256(run / name),
                   "recorded_by": "workbook export"} for name in sources]
    provenance += [{"source_file": "code/" + name, "bytes": None, "sha256": checksum,
                    "recorded_by": "frozen metadata.json code_sha256"}
                   for name, checksum in metadata["code_sha256"].items()]
    provenance.append({"source_file": "workbook.py", "bytes": Path(__file__).stat().st_size,
                       "sha256": sha256(Path(__file__)), "recorded_by": "report exporter source"})
    table_sheet(book, "Source hashes", ["source_file", "bytes", "sha256", "recorded_by"], provenance,
                "Source fingerprints make this workbook traceable. Original CSV/JSON files are authoritative; the exporter performs no compression.",
                "SHA-256 computed at export; frozen runtime hashes copied from metadata", freeze_columns=1)
    if args.include_raw:
        fields, rows = load_csv(run / "trials.csv")
        if dict(Counter(row["status"] for row in rows)) != summary["trial_status_counts"]:
            raise ValueError("Raw trial counts disagree with the summary")
        table_sheet(book, "Raw trials", fields, rows,
                    "Every recorded attempt, including failure and interruption rows. Repeated rows must not be pooled into compression byte totals.",
                    "trials.csv", freeze_columns=1)
    if sha256(run / "trials.csv") != summary["trials_snapshot_sha256"]:
        raise ValueError("Trials changed during export; refusing to write an inconsistent workbook")
    output = run / "test_matrix.xlsx"
    temporary = run / ".test_matrix.tmp.xlsx"
    book.active = 0
    try:
        book.save(temporary)
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
    print(f"Wrote {len(book.sheetnames)} sheets to {output}")


if __name__ == "__main__":
    main()
