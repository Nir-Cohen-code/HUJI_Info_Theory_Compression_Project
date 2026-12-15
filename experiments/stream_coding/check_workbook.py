#!/usr/bin/env python3
"""Read-only comparison of the stream workbook against its exported CSV/JSON.

No compression or report generation occurs. Run after report.py --workbook.
The workbook has 10 analytical CSV sheets, 2 CSV matrices, and one Read me.
CSV floats are rounded to six decimals; Excel retains the original precision.
"""

import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
from pathlib import Path
import re

from openpyxl import load_workbook


HERE = Path(__file__).resolve().parent
SHEETS = (
    ("Selected feature checks", "selected_features.csv"),
    ("Cohorts", "cohorts.csv"),
    ("Case measurements", "measured.csv"),
    ("Components", "components_measured.csv"),
    ("Coder attempts", "coder_options.csv"),
    ("Component cohorts", "component_cohorts.csv"),
    ("Pilot entropy diagnostics", "pilot_component_diagnostics.csv"),
    ("Header accounting", "header_accounting.csv"),
    ("Matched comparisons", "ablations.csv"),
    ("Failures", "failures.csv"),
    ("Core returned bytes", "matrix_bytes.csv"),
    ("Core native bytes", "matrix_native_bytes.csv"),
)
TEXT_FIELDS = {"case_id", "path", "sha256", "split", "family", "source_id", "size_class",
               "dataset_group", "size_group", "variant", "candidate", "baseline", "relation",
               "change", "question", "phases", "status", "error", "phase", "interpretation",
               "scope", "field", "value", "stream", "coder", "chosen_coder", "attempted_coder",
               "config_fields_changed", "accounting_note", "frozen_selection_note",
               "development_paired_1_percent_observation"}
RATIO_FIELDS = {"ratio", "native_ratio", "current_dev_ratio", "global_best_ratio"}
READ_ME_FIELDS = (
    "Scope", "Status", "Selected variant", "Trial counts", "Interrupted sessions and active time",
    "Recorded session accounting", "Size accounting", "Compressed header", "Missing and unmatched cells",
    "Ratio / percent units", "Validation reuse", "Per-stream auto", "Entropy diagnostics", "Source provenance",
)
ILLEGAL_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
INTEGER = re.compile(r"[-+]?\d+\Z")
ROUNDING_TOLERANCE = Decimal("0.000000500001")
FINAL_STATUSES = {"complete", "completed", "completed_with_failures", "complete_with_failures"}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def percent_markers(number_format):
    """Count scaling versus literal percent markers in an Excel format."""
    quoted, escaped = False, False
    scaling, literal = 0, 0
    for char in number_format:
        if escaped:
            literal += int(char == "%")
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == '"':
            quoted = not quoted
        elif char == "%":
            if quoted:
                literal += 1
            else:
                scaling += 1
    return scaling, literal


def compare_cell(cell, field, raw, counts):
    """Check one CSV value against the stored Excel value and its units."""
    parent = getattr(cell, "parent", None)
    location = f"{getattr(parent, 'title', 'sheet')}!{getattr(cell, 'coordinate', 'blank')} / {field}"
    if cell.data_type == "f":
        raise AssertionError("Formula in data workbook: " + location)
    if raw == "":
        if cell.value is not None:
            raise AssertionError("CSV blank became a value: " + location)
        counts["blank_cells"] += 1
        return
    value = cell.value
    text_field = field in TEXT_FIELDS or field.endswith(("sha256", "_json", "_utc"))
    if isinstance(value, str):
        expected = ILLEGAL_XML.sub(lambda match: f"\\x{ord(match.group()):02x}", raw)
        if value != expected:
            raise AssertionError("Text differs from CSV: " + location)
        if cell.data_type not in {"s", "inlineStr"}:
            raise AssertionError("Text not stored literally: " + location)
        if not text_field and raw in {"True", "False"}:
            raise AssertionError("Boolean exported as text: " + location)
        if not text_field:
            try:
                numeric_text = Decimal(raw).is_finite()
            except InvalidOperation:
                numeric_text = False
            if numeric_text:
                raise AssertionError("Numeric column exported as text: " + location)
        if value.startswith(("=", "+", "-", "@", "\t", "\r")):
            counts["formula_like_strings_stored_literally"] += 1
        counts["text_cells"] += 1
        return
    if text_field:
        raise AssertionError("Identity/text field lost its text type: " + location)
    if isinstance(value, bool):
        if raw != str(value) or cell.data_type != "b":
            raise AssertionError("Boolean differs from CSV: " + location)
        if percent_markers(cell.number_format)[0]:
            raise AssertionError("Boolean has a scaling percent format: " + location)
        counts["boolean_cells"] += 1
        return
    if not isinstance(value, (int, float)) or cell.data_type != "n":
        raise AssertionError("Nonblank CSV value missing or mistyped: " + location)
    try:
        expected, actual = Decimal(raw), Decimal(str(value))
    except InvalidOperation as error:
        raise AssertionError("Numeric Excel cell has nonnumeric CSV data: " + location) from error
    if not expected.is_finite() or not actual.is_finite():
        raise AssertionError("Nonfinite numeric value: " + location)
    tolerance = Decimal(0) if INTEGER.fullmatch(raw) else ROUNDING_TOLERANCE
    if abs(actual - expected) > tolerance:
        raise AssertionError(f"Numeric value differs beyond CSV rounding: {location}: {actual} vs {expected}")
    scaling, literal = percent_markers(cell.number_format)
    if field in RATIO_FIELDS:
        if cell.number_format != "0.00%":
            raise AssertionError("Ratio fraction is not displayed as a percentage: " + location)
        counts["fraction_percent_formats"] += 1
    elif "percent" in field:
        if scaling or not literal:
            raise AssertionError("Percentage-unit value is being rescaled or lacks its literal suffix: " + location)
        if "delta" in field and (not cell.number_format.startswith("+") or ";-" not in cell.number_format):
            raise AssertionError("Delta percentage lacks positive/negative display signs: " + location)
        counts["literal_percent_formats"] += 1
    elif scaling:
        raise AssertionError("Nonratio numeric column is rescaled as a percentage: " + location)
    counts["numeric_cells"] += 1


def check(run, allow_incomplete=False):
    inputs = {}

    def read(path):
        data = path.read_bytes()
        inputs[path.name] = sha(data)
        return data

    metadata = json.loads(read(run / "metadata.json"))
    summary = json.loads(read(run / "summary.json"))
    if not allow_incomplete and metadata.get("status") not in FINAL_STATUSES:
        raise AssertionError("Run is not complete; use --allow-incomplete only for an explicitly partial export")
    if summary.get("run_status") != metadata.get("status"):
        raise AssertionError("Workbook source summary has a different run status")
    workbook_path = run / "test_matrix.xlsx"
    inputs[workbook_path.name] = sha(workbook_path.read_bytes())
    book = load_workbook(workbook_path, read_only=True, data_only=False, keep_links=False)
    counts, sheet_checks = Counter(), []
    try:
        expected_names = ["Read me", *[name for name, _ in SHEETS]]
        if book.sheetnames != expected_names:
            raise AssertionError("Workbook sheet names/order differ from the 13-sheet export contract")
        for title, filename in SHEETS:
            reader = csv.DictReader(io.StringIO(read(run / filename).decode("utf-8")), strict=True)
            fields = reader.fieldnames
            if not fields or len(fields) != len(set(fields)):
                raise AssertionError("Missing/duplicate CSV headers: " + filename)
            sheet = book[title]
            rows = sheet.iter_rows()
            top = [next(rows) for _ in range(4)]
            if [cell.value for cell in top[3]] != [field.replace("_", " ") for field in fields]:
                raise AssertionError("Workbook header row4 differs from CSV: " + title)
            if f"Source: {filename}." not in str(top[1][0].value):
                raise AssertionError("Workbook source caption differs: " + title)
            for cells in top:
                if any(cell.data_type == "f" for cell in cells):
                    raise AssertionError("Formula in workbook title/header: " + title)
            record_count = 0
            for record_count, raw in enumerate(reader, 1):
                if None in raw or any(value is None for value in raw.values()):
                    raise AssertionError("Incomplete CSV record: " + filename)
                cells = next(rows, None)
                if cells is None or len(cells) != len(fields):
                    raise AssertionError("Workbook data extent differs: " + title)
                for cell, field in zip(cells, fields):
                    compare_cell(cell, field, raw[field], counts)
            if next(rows, None) is not None or sheet.max_row != 4 + record_count:
                raise AssertionError("Workbook row count differs from CSV: " + title)
            if sheet.max_column != len(fields):
                raise AssertionError("Workbook column count differs from CSV: " + title)
            sheet_checks.append({"sheet": title, "source": filename, "data_rows": record_count,
                                 "columns": len(fields), "compared_data_cells": record_count * len(fields),
                                 "headers_match": True, "row_count_match": True})

        sheet = book["Read me"]
        rows = list(sheet.iter_rows())
        if sheet.max_column != 2 or sheet.max_row != 4 + len(READ_ME_FIELDS):
            raise AssertionError("Read me dimensions differ from exporter contract")
        if [cell.value for cell in rows[3]] != ["field", "value"]:
            raise AssertionError("Read me header differs")
        for row in rows:
            for cell in row:
                if cell.data_type == "f":
                    raise AssertionError("Formula in Read me sheet")
        values = {row[0].value: row[1].value for row in rows[4:]}
        if list(values) != list(READ_ME_FIELDS):
            raise AssertionError("Read me fields differ")
        if values["Status"] != metadata["status"] or values["Selected variant"] != summary["selected_variant"]:
            raise AssertionError("Read me status/selection differs from JSON")
        if json.loads(values["Trial counts"]) != summary["trial_status_counts"]:
            raise AssertionError("Read me trial counts differ")
        if json.loads(values["Source provenance"]) != summary["source_sha256"]:
            raise AssertionError("Read me source provenance differs")
        if values["Interrupted sessions and active time"] != summary["recovery"]["accounting_note"]:
            raise AssertionError("Read me recovery disclosure differs")
        session = json.loads(values["Recorded session accounting"])
        if session != {key: summary["recovery"][key] for key in session}:
            raise AssertionError("Read me session accounting differs")
    finally:
        book.close()
    # Detect source replacement during a long read; this does not rewrite files.
    for name, expected in inputs.items():
        if sha((run / name).read_bytes()) != expected:
            raise AssertionError("Workbook/CSV/JSON source changed during validation: " + name)
    return {"status": "passed", "checked_utc": datetime.now(timezone.utc).isoformat(),
            "run_status": metadata["status"], "csv_backed_sheets": len(SHEETS), "total_sheets": len(SHEETS) + 1,
            "header_row": 4, "first_data_row": 5, "checks": dict(counts), "sheets": sheet_checks,
            "all_data_cells_equal_within_csv_rounding": True, "formula_cells": 0,
            "csv_float_absolute_tolerance": str(ROUNDING_TOLERANCE),
            "source_sha256": inputs, "checker_sha256": sha(Path(__file__).read_bytes()),
            "scope": "Underlying Excel values, source rows/headers, literal text/formula safety, and numeric display units. CSV/JSON remain authoritative. This does not run codecs or claim to visually inspect every Excel viewer."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, default=HERE / "results/main")
    parser.add_argument("--allow-incomplete", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = check(args.run_dir.resolve(), allow_incomplete=args.allow_incomplete)
    data = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.write_text(data)
    print(data, end="")


if __name__ == "__main__":
    main()
