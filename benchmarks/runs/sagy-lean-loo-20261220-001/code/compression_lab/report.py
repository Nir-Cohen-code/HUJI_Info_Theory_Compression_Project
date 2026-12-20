"""Exact coverage and paired comparisons; never rank incomplete totals."""
import csv
import html
import math
from collections import defaultdict
from pathlib import Path
from statistics import median

from compression_lab.common import digest, identity, read_json, read_trials, repo_path, utc, write_json


def csv_file(path: Path, rows: list[dict], fields: list[str] | None = None) -> None:
    names = fields or list(dict.fromkeys(k for row in rows for k in row))
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=names)
        writer.writeheader()
        writer.writerows(rows)


def verify(out: Path) -> dict:
    manifest = read_json(out / "manifest.json")
    rows = read_trials(out / "trials.jsonl")
    cells = {c["cell_id"]: c for c in manifest["cells"]}
    datasets = {d["id"]: d for d in manifest["datasets"]}
    errors = []
    if manifest.get("fingerprint") != identity({k: v for k, v in manifest.items() if k != "fingerprint"}):
        errors.append("Frozen manifest fingerprint mismatch")
    metadata = read_json(out / "metadata.json")
    if metadata["status"] == "completed" and (len(rows) != len(cells) or any(r["status"] != "ok" for r in rows)):
        errors.append("Completed run does not contain all successful planned cells")
    for name, sha in manifest["sources"].items():
        path = repo_path(out / "code", name)
        if not path.exists() or digest(path.read_bytes()) != sha:
            errors.append("Frozen source mismatch: " + name)
    deterministic = defaultdict(set)
    for row in rows:
        cell = cells.get(row["cell_id"])
        if cell is None or any(row.get(k) != cell.get(k) for k in ("codec_id", "dataset_id", "repeat", "phase")):
            errors.append("Unexpected/mismatched cell: " + row["cell_id"])
            continue
        d = datasets[cell["dataset_id"]]
        if row.get("codec_fingerprint") != manifest["codecs"][cell["codec_id"]]["fingerprint"]:
            errors.append("Codec fingerprint mismatch: " + row["cell_id"])
        if row.get("run_id") != manifest["run_id"] or row.get("environment_id") != manifest["environment_id"]:
            errors.append("Run/environment identity mismatch: " + row["cell_id"])
        if row["input_sha256"] != d["sha256"] or row["input_bytes"] != d["bytes"]:
            errors.append("Input identity mismatch: " + row["cell_id"])
        if any(row.get(k) != d.get(k) for k in ("split", "family", "source_id")):
            errors.append("Cohort identity mismatch: " + row["cell_id"])
        if row["status"] == "ok":
            checks = ("roundtrip", "native_roundtrip", "fresh_native_roundtrip")
            if manifest["kind"] == "native":
                checks += ("fresh_returned_roundtrip",)
            if not all(row.get(k) is True for k in checks):
                errors.append("Missing verification: " + row["cell_id"])
            for key in ("encoded_bytes", "native_bytes", "encode_ms", "decode_ms", "combined_ms", "peak_rss_kib"):
                if type(row.get(key)) not in (int, float) or not math.isfinite(row[key]) or row[key] < 0:
                    errors.append("Invalid metric: " + row["cell_id"] + " " + key)
            deterministic[row["codec_fingerprint"], row["input_sha256"]].add((row["encoded_bytes"], row["encoded_sha256"]))
    if any(len(v) > 1 for v in deterministic.values()):
        errors.append("Repeated encodings differ for identical codec and input")
    return {"status": "passed" if not errors else "failed", "errors": errors,
            "planned": len(cells), "recorded": len(rows), "ok": sum(r["status"] == "ok" for r in rows),
            "scope": "Recorded verification flags, frozen source integrity, identity/accounting and determinism; not a new decode run"}


def table(headers: list[str], rows: list[list]) -> str:
    def esc(x):
        return html.escape(str(x))
    return ("<div class='scroll'><table><tr>" + "".join("<th>"+esc(x)+"</th>" for x in headers)
            + "</tr>" + "".join("<tr>"+"".join("<td>"+esc(x)+"</td>" for x in row)+"</tr>" for row in rows) + "</table></div>")


def report(out: Path) -> dict:
    manifest = read_json(out / "manifest.json")
    metadata = read_json(out / "metadata.json")
    rows = read_trials(out / "trials.jsonl")
    by = {r["cell_id"]: r for r in rows}
    datasets = {d["id"]: d for d in manifest["datasets"]}
    coverage = []
    groups = defaultdict(list)
    for cell in manifest["cells"]:
        row = by.get(cell["cell_id"])
        d = datasets[cell["dataset_id"]]
        coverage.append(dict(cell, status=row["status"] if row else "pending",
                             encoded_bytes=row.get("encoded_bytes") if row else None))
        groups[cell["phase"], d["split"], d["family"], cell["codec_id"]].append((cell, row, d))
    csv_file(out / "coverage.csv", coverage)
    aggregates = []
    for (phase, split, family, name), group in sorted(groups.items()):
        complete = all(r and r["status"] == "ok" for _, r, _ in group)
        first = [(r, d) for c, r, d in group if c["repeat"] == 1 and r and r["status"] == "ok"]
        original = sum(d["bytes"] for _, d in first)
        encoded = sum(r["encoded_bytes"] for r, _ in first)
        timings = [r for _, r, _ in group if r and r["status"] == "ok"]
        limits = manifest["plan"]["limits"]
        small = [r for r in timings if r["input_bytes"] <= limits["timing_gate_input_bytes"]]
        latency = lambda r: r["combined_ms"] if limits["timing_gate_mode"] == "combined" else max(r["encode_ms"], r["decode_ms"])
        failures = sum(latency(r) > limits["timing_gate_ms"] for r in small)
        ratio = encoded / original if original else None
        aggregates.append(dict(phase=phase, split=split, family=family, codec_id=name,
                               complete=complete, expected_cells=len(group), ok_cells=len(timings),
                               files_in_size_total=len(first), original_bytes=original, encoded_bytes=encoded if first else None,
                               compressed_bits_per_original_bit=ratio,
                               saved_bits_per_original_bit=1-ratio if ratio is not None else None,
                               median_combined_ms=median(r["combined_ms"] for r in timings) if timings else None,
                               worst_combined_ms=max((r["combined_ms"] for r in timings), default=None),
                               peak_rss_kib=max((r["peak_rss_kib"] for r in timings), default=None),
                               small_input_timing_failures=failures,
                               stages=len(manifest["codecs"][name]["mechanisms"])))
    csv_file(out / "cohorts.csv", aggregates)
    matched = []
    lookup = {(r["codec_id"], r["dataset_id"], r["phase"], r["repeat"]): r for r in rows if r["status"] == "ok"}
    for pair in manifest["plan"].get("pairs", []):
        for (name, dataset, phase, repeat), candidate in lookup.items():
            if name != pair["candidate"] or repeat != 1:
                continue
            parent = lookup.get((pair["parent"], dataset, phase, repeat))
            if parent is None:
                continue
            saved = parent["encoded_bytes"] - candidate["encoded_bytes"]
            n = candidate["input_bytes"]
            matched.append(dict(parent=pair["parent"], candidate=name, reason=pair["reason"],
                                dataset_id=dataset, phase=phase, input_sha256=candidate["input_sha256"],
                                original_bytes=n, saved_bytes=saved,
                                extra_bits_saved_per_original_bit=saved/n if n else None,
                                extra_combined_ms=candidate["combined_ms"]-parent["combined_ms"]))
    csv_file(out / "paired.csv", matched, ["parent", "candidate", "reason", "dataset_id", "phase", "input_sha256", "original_bytes", "saved_bytes", "extra_bits_saved_per_original_bit", "extra_combined_ms"])
    audit = verify(out)
    summary = {"run_id": manifest["run_id"], "status": metadata["status"], "audit": audit,
               "generated_utc": utc(), "elapsed_seconds": metadata["elapsed_seconds"],
               "interpretation": manifest["plan"]["interpretation"],
               "environment_id": manifest["environment_id"], "cohorts": aggregates}
    write_json(out / "summary.json", summary)
    def number(value):
        return "—" if value is None else f"{value:.5f}" if isinstance(value, float) else str(value)
    doc = ["<!doctype html><html lang='en'><meta charset='utf-8'><title>Shared compression matrix</title>",
           "<style>body{font:16px system-ui;max-width:1250px;margin:40px auto;padding:20px;color:#182333}h2{margin-top:40px}table{border-collapse:collapse;font-size:13px}td,th{padding:9px;border:1px solid #cbd5e1;text-align:left}th{background:#eaf1f8}.scroll{overflow:auto;max-height:650px}code{background:#eee}</style>",
           "<h1>"+html.escape(manifest["run_id"])+"</h1>",
           "<p>Status: <b>"+html.escape(metadata["status"])+"</b>. " + str(audit["ok"]) + "/"+str(audit["planned"])+" successful cells. Audit: "+audit["status"]+".</p>",
           "<p>"+html.escape(manifest["plan"]["purpose"])+"</p><p>"+html.escape(manifest["plan"]["interpretation"])+"</p>",
           "<h2>Experiment flow</h2><p>Register hypothesis and parent → freeze code, inputs and settings → encode and decode → verify native output and fresh decoding → record every cell → compare matched inputs.</p>",
           "<h2>Terms before the matrix</h2><p><b>Compressed bits per original bit</b> = output bytes / input bytes; lower is better. <b>Bits saved</b> = 1 − that ratio; higher is better. All stream bytes count. Empty inputs have no ratio. Stage counts list declared mechanisms and include selection where used; they are not complexity scores.</p>",
           table(["Codec", "Explanation", "Mechanisms", "Complexity"], [[n, s["description"], ", ".join(s["mechanisms"]), s["complexity"]] for n,s in manifest["codecs"].items()]),
           "<h2>Full cohort matrix</h2><p>Incomplete rows are not rankings. Size totals use repeat 1; timing includes all repeats. Original source groups stay in their declared split. Previously used validation is regression evidence.</p>",
           table(["Phase", "Split", "Family", "Codec", "Complete", "OK/planned", "Output bytes", "Bits/original bit ↓", "Bits saved ↑", "Worst ms", "Timing failures"],
                 [[a["phase"],a["split"],a["family"],a["codec_id"],a["complete"],f'{a["ok_cells"]}/{a["expected_cells"]}',a["encoded_bytes"],number(a["compressed_bits_per_original_bit"]),number(a["saved_bits_per_original_bit"]),number(a["worst_combined_ms"]),a["small_input_timing_failures"]] for a in aggregates]),
           "<h2>Feature comparisons</h2><p>Parent is the comparison configuration. Positive saved bytes favor the candidate. Extra bits saved = (parent output − candidate output) / original length. Pair only identical inputs and phases; include a baseline in every new plan.</p>",
           table(["Parent", "Candidate", "Input", "Bytes saved", "Extra bits saved ↑", "Reason"], [[p["parent"],p["candidate"],p["dataset_id"],p["saved_bytes"],number(p["extra_bits_saved_per_original_bit"]),p["reason"]] for p in matched]),
           "<p>Exact evidence: <a href='coverage.csv'>coverage</a> · <a href='cohorts.csv'>cohorts</a> · <a href='paired.csv'>paired effects</a> · <a href='trials.jsonl'>trials</a> · <a href='manifest.json'>frozen manifest</a> · <a href='summary.json'>summary</a>.</p></html>"]
    (out / "report.html").write_text("\n".join(doc))
    return summary


def compare(paths: list[Path], out: Path) -> dict:
    """Compare complete sizes on common identical inputs; keep versions distinct."""
    candidates = defaultdict(dict)
    origins = defaultdict(set)
    for path in paths:
        audit = verify(path)
        if audit["status"] != "passed":
            raise ValueError(f"Run audit failed: {path}: {audit['errors']}")
        manifest = read_json(path / "manifest.json")
        # Phase is part of the key: historical phases are not pooled together.
        for row in read_trials(path / "trials.jsonl"):
            if row["status"] != "ok" or row["repeat"] != 1:
                continue
            key = (row["codec_id"], row["codec_fingerprint"], row["phase"], row["split"], row["family"])
            inp = (row["input_sha256"], row["input_bytes"])
            if inp in candidates[key] and candidates[key][inp] != (row["encoded_bytes"], row["encoded_sha256"]):
                raise ValueError("Conflicting results for identical codec/input fingerprint")
            candidates[key][inp] = (row["encoded_bytes"], row["encoded_sha256"])
            origins[key].add((manifest["run_id"], manifest["environment_id"]))
    cohorts = defaultdict(list)
    for key in candidates:
        cohorts[key[2:]].append(key)
    comparisons = []
    for cohort, keys in sorted(cohorts.items()):
        common = set.intersection(*(set(candidates[k]) for k in keys))
        original = sum(n for _, n in common)
        for key in keys:
            encoded = sum(candidates[key][inp][0] for inp in common)
            comparisons.append(dict(codec_id=key[0], codec_fingerprint=key[1], phase=cohort[0],
                                    split=cohort[1], family=cohort[2], common_files=len(common),
                                    available_files=len(candidates[key]), original_bytes=original,
                                    encoded_bytes=encoded if common else None,
                                    compressed_bits_per_original_bit=encoded/original if original else None,
                                    runs=";".join(sorted(r for r,_ in origins[key])),
                                    environments=";".join(sorted({e for _,e in origins[key]}))))
    out.mkdir(parents=True, exist_ok=True)
    csv_file(out / "comparison.csv", comparisons)
    summary = {"scope": "Matched SHA-256/size intersection within phase, split and family. Versions stay separate. No cross-machine timing aggregation; inspect individual reports for coverage.", "rows": comparisons}
    write_json(out / "comparison.json", summary)
    return summary
