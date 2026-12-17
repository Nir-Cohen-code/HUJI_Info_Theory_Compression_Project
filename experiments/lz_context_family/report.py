"""Build a read-only evidence report from the recorded LZ/context family matrix.

No compression runs here. Missing cells are explicit, and aggregate ratios are
byte-weighted (equivalently bit-weighted), never averages of file percentages.
"""
import csv
import html
import json
from collections import defaultdict
from pathlib import Path


BASE = Path(__file__).resolve().parent
ROOT = BASE.parents[1]
RESULTS = BASE / "results"


def read_json(path, default=None):
    return json.loads(path.read_text()) if path.exists() else default


def read_csv(path):
    if not path.exists():
        return []
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def read_lines(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def write_csv(name, rows, fields=None):
    if fields is None:
        fields = list(dict.fromkeys(key for row in rows for key in row))
    with (RESULTS / name).open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: json.dumps(v, sort_keys=True) if isinstance(v, (dict, list)) else v
                             for k, v in row.items()})


def truth(value):
    return value is True or str(value).lower() == "true"


def good(row):
    return row.get("status") in ("ok", "passed", "success") and "encoded_bytes" in row


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def names(values):
    if isinstance(values, dict):
        return list(values)
    return [v if isinstance(v, str) else v.get("variant", v.get("name", v.get("id")))
            for v in values or []]


def mechanisms(config):
    spec = config.get("spec", config)
    pre, coder = spec.get("preprocess", "none"), spec.get("coder", "raw")
    result = set()
    if pre.startswith("lz"):
        result.add("LZ parsing")
    if pre == "lz_split":
        result.add("field splitting")
    if pre in ("huff", "lzhuff") or coder == "huff":
        result.add("Huffman coding")
    if coder.startswith("ppm"):
        result.update(("byte-context model", "arithmetic coding"))
    if coder.startswith("bit"):
        result.update(("binary-context model", "arithmetic coding"))
    return result


def esc(value):
    return html.escape(str(value))


def fmt(value, digits=4):
    if value is None:
        return "undefined"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:,.{digits}f}"
    if isinstance(value, int):
        return f"{value:,}"
    return esc(value)


def table(rows, columns):
    head = "".join(f"<th>{esc(label)}</th>" for key, label in columns)
    body = "".join("<tr>" + "".join(f"<td>{fmt(row.get(key))}</td>" for key, label in columns)
                   + "</tr>" for row in rows)
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def main():
    RESULTS.mkdir(exist_ok=True)
    configs = read_json(RESULTS / "configs.json")
    if configs is None:
        from .variants import VARIANTS
        configs = VARIANTS
    if isinstance(configs, list):
        configs = {x.get("id", x.get("name")): x for x in configs}
    datasets = read_csv(BASE / "datasets.csv") or read_csv(RESULTS / "datasets.csv")
    by_path = {r["path"]: r for r in datasets}
    trials = read_lines(RESULTS / "trials.jsonl")
    selection = read_json(RESULTS / "selection.json", {})
    metadata = read_json(RESULTS / "metadata.json", {})
    selected_names = set(names(selection.get("chosen", [])) + names(selection.get("controls", [])))
    portfolio_plan = read_json(BASE / "portfolio_plan.json", {})
    constrained_menus = []
    for plan in portfolio_plan.get("plans", []):
        members = [name for name in plan["allowed"] if name in selected_names and name in configs]
        if not members or (plan.get("requires_selected_lz") and not any(name.startswith("lz_") for name in members)):
            continue
        actual_stages = len(set().union(*(mechanisms(configs[name]) for name in members))) + 1
        assert actual_stages <= plan["algorithms_plus_selection"], plan["name"]
        constrained_menus.append(dict(name=plan["name"], members=members,
                                      stage_limit=plan["algorithms_plus_selection"],
                                      description=plan["description"]))
    # A repeated trial is never a second copy of the input in a size aggregate.
    cells = {}
    for trial in trials:
        if trial.get("phase") == "repeat" or int(trial.get("repeat", 1)) != 1:
            continue
        key = (trial["variant"], trial["path"])
        if key not in cells or not good(cells[key]):
            cells[key] = trial
    for (variant, path), trial in cells.items():
        if path not in by_path:
            by_path[path] = {k: trial.get(k, "") for k in
                            ("path", "split", "family", "source_id", "synthetic", "phase")}
            by_path[path]["bytes"] = trial.get("input_bytes", 0)
    datasets = list(by_path.values())

    matrix, coverage = [], defaultdict(int)
    for data in datasets:
        phase = data.get("phase") or ("screen" if data.get("split") in ("target", "dev") else "validation")
        row = {k: data.get(k, "") for k in ("path", "split", "family", "source_id", "synthetic")}
        row.update(input_bytes=int(data.get("input_bytes") or data.get("bytes") or 0), phase=phase)
        for variant in configs:
            trial = cells.get((variant, data["path"]))
            if trial and good(trial):
                row[variant] = int(trial["encoded_bytes"])
                coverage["measured"] += 1
            elif trial:
                row[variant] = trial.get("status", "failed")
                coverage["failed_or_timed_out"] += 1
            elif phase == "validation" and selected_names and variant not in selected_names:
                row[variant] = "not_selected_for_validation"
                coverage["not_selected_for_validation"] += 1
            else:
                row[variant] = "not_completed"
                coverage["not_completed"] += 1
        matrix.append(row)
    write_csv("trials.csv", trials)
    write_csv("matrix_bytes.csv", matrix)

    cohorts = []
    grouped = defaultdict(list)
    for (variant, path), trial in cells.items():
        if good(trial):
            data = by_path[path]
            grouped[(variant, trial.get("phase", ""), data.get("split", ""),
                     data.get("family", ""), str(data.get("synthetic", "False")))].append(trial)
    for (variant, phase, split, family, synthetic), rows in sorted(grouped.items()):
        total = sum(int(r["input_bytes"]) for r in rows)
        encoded = sum(int(r["encoded_bytes"]) for r in rows)
        native = sum(int(r.get("native_bytes", r["encoded_bytes"])) for r in rows)
        cohorts.append(dict(variant=variant, phase=phase, split=split, family=family,
                            synthetic=synthetic, files=len(rows),
                            source_groups=len({by_path[r["path"]].get("source_id", r["path"]) for r in rows}),
                            original_bytes=total, encoded_bytes=encoded, native_bytes=native,
                            compressed_bits_per_original_bit=ratio(encoded, total),
                            saved_bits_per_original_bit=ratio(total-encoded, total),
                            max_combined_ms=max(float(r.get("combined_ms", 0)) for r in rows),
                            raw_fallback_files=sum(int(r.get("native_bytes", r["encoded_bytes"])) > int(r["encoded_bytes"]) for r in rows)))
    write_csv("cohorts.csv", cohorts)

    # Gate checks include every actual timing repetition. These are individual
    # candidate times, never an inferred combined-menu latency.
    timing_checks, gate_failures = [], []
    for variant in configs:
        measured = [r for r in trials if r.get("variant") == variant and good(r)]
        bounded = [r for r in measured if int(r["input_bytes"]) <= 70000]
        large = [r for r in measured if int(r["input_bytes"]) > 70000]
        failed = [r for r in bounded if float(r["combined_ms"]) > 5000]
        gate_failures.extend(dict(variant=variant, path=r["path"], phase=r.get("phase"),
                                  repeat=r.get("repeat", 1), input_bytes=r["input_bytes"],
                                  combined_ms=r["combined_ms"]) for r in failed)
        if measured:
            timing_checks.append(dict(variant=variant, recorded_timings=len(measured),
                                      cases_up_to_70000=len({r["path"] for r in bounded}),
                                      timings_up_to_70000=len(bounded),
                                      max_combined_ms_up_to_70000=max((float(r["combined_ms"]) for r in bounded), default=None),
                                      timings_over_5000ms_up_to_70000=len(failed),
                                      cases_over_70000=len({r["path"] for r in large}),
                                      max_combined_ms_over_70000=max((float(r["combined_ms"]) for r in large), default=None),
                                      scope="Candidate encode + returned-stream decode; excludes native/fresh verification and does not time a portfolio"))
    write_csv("timing_checks.csv", timing_checks,
              fields=["variant", "recorded_timings", "cases_up_to_70000", "timings_up_to_70000", "max_combined_ms_up_to_70000",
                      "timings_over_5000ms_up_to_70000", "cases_over_70000", "max_combined_ms_over_70000", "scope"])
    repetition_groups = defaultdict(list)
    for trial in trials:
        if good(trial):
            repetition_groups[(trial["variant"], trial["path"])].append(trial)
    repetition_checks = []
    for (variant, path), rows in sorted(repetition_groups.items()):
        if len(rows) < 2:
            continue
        fields = ("input_sha256", "encoded_sha256", "native_sha256")
        complete = all(all(r.get(field) for field in fields) for r in rows)
        consistent = complete and all(len({r[field] for r in rows}) == 1 for field in fields)
        sizes_consistent = all(len({int(r[field]) for r in rows}) == 1 for field in ("input_bytes", "encoded_bytes", "native_bytes"))
        repetition_checks.append(dict(variant=variant, path=path, measurements=len(rows),
                                      declared_repeats=sorted({int(r.get("repeat", 1)) for r in rows}),
                                      hash_fields_complete=complete,
                                      input_and_output_hashes_consistent=consistent,
                                      sizes_consistent=sizes_consistent,
                                      status="passed" if consistent and sizes_consistent else "failed_or_missing_hashes",
                                      max_combined_ms=max(float(r["combined_ms"]) for r in rows)))
    write_csv("repetition_checks.csv", repetition_checks,
              fields=["variant", "path", "measurements", "declared_repeats", "hash_fields_complete", "input_and_output_hashes_consistent", "sizes_consistent", "status", "max_combined_ms"])

    # Additional analysis contrasts do not change the registered test matrix.
    # Keep the original parents and label combined mechanism changes explicitly.
    contrasts = [(variant, config["parent"], config.get("question", ""), "registered_parent")
                 for variant, config in configs.items() if config.get("parent")]
    for coder in ("ppm5", "bit16x2", "bit256x1"):
        contrasts.append(("huff_then_"+coder, "direct_"+coder,
                          "Add native Huffman preprocessing before the same context/arithmetic model",
                          "huffman_preprocessing"))
        for layout in ("inter", "split"):
            contrasts.append(("lzhuff_then_"+coder, "lz_"+layout+"_"+coder,
                              "Joint representation + native Huffman change before the same model; not a pure Huffman ablation",
                              "representation_and_huffman"))
    for layout in ("inter", "split"):
        for coder in ("ppm0", "ppm3", "ppm5", "bit16x2", "bit256x1"):
            contrasts.append(("lz_"+layout+"_"+coder, "lz_"+layout+"_huff",
                              "Replace Huffman with context/arithmetic on identical LZ representation; coder and probability model both change",
                              "entropy_package"))
    pairs = []
    for variant, parent, question, contrast in contrasts:
        if variant not in configs or parent not in configs:
            continue
        groups = defaultdict(list)
        for data in datasets:
            a, b = cells.get((parent, data["path"])), cells.get((variant, data["path"]))
            if a and b and good(a) and good(b):
                key = (data.get("split", ""), data.get("family", ""), str(data.get("synthetic", "False")))
                groups[key].append((a, b))
        for (split, family, synthetic), rows in sorted(groups.items()):
            original = sum(int(a["input_bytes"]) for a, b in rows)
            before = sum(int(a["encoded_bytes"]) for a, b in rows)
            after = sum(int(b["encoded_bytes"]) for a, b in rows)
            pairs.append(dict(variant=variant, parent=parent, question=question, contrast=contrast,
                              split=split, family=family, synthetic=synthetic, paired_files=len(rows),
                              original_bytes=original, parent_bytes=before, candidate_bytes=after,
                              bytes_saved=before-after,
                              added_saved_bits_per_original_bit=ratio(before-after, original),
                              relative_compressed_size_reduction=ratio(before-after, before),
                              encode_ms_change=sum(float(b.get("encode_ms", 0))-float(a.get("encode_ms", 0)) for a, b in rows)))
    write_csv("paired_effects.csv", pairs)

    # Historical values are sizes only. They do not supply current machine timings.
    old_data = {r["path"]: r for r in read_csv(ROOT / "experiments/competition/datasets.csv")}
    old_selector = {r["path"]: r for r in read_lines(ROOT / "experiments/competition/results/selector_trials.jsonl")
                    if not r.get("remove") and int(r.get("repeat", 1)) == 1}
    library = {r["path"]: r for r in read_csv(ROOT / "experiments/text_general/results/matrix_bytes.csv")}
    historical = {}
    for data in datasets:
        path = data["path"]
        expected_sha = data.get("sha256")
        values = {}
        old = old_selector.get(path)
        if old and expected_sha and old_data.get(path, {}).get("sha256") == expected_sha:
            values["previous_full_selector"] = int(old["bytes"])
            attempts = {x["name"]: int(x["bytes"]) for x in old["attempts"]}
            values["previous_three_algorithm_menu"] = min([int(old["input_bytes"])+1] +
                [n for name, n in attempts.items() if name in ("context5", "binary16x2", "binary256x1")])
            if "lz" in attempts:
                values["previous_LZ_Huffman"] = attempts["lz"]
        lib = library.get(path)
        if lib and expected_sha and lib.get("sha256") == expected_sha:
            for method in ("recommended", "brotli11", "lzma2", "bzip2_9", "deflate9"):
                if lib.get(method, "").isdigit():
                    values["library_" + method] = int(lib[method])
        historical[path] = values

    # Direct comparison rows use exactly the same successful inputs in each pair.
    comparisons = []
    for cohort in sorted({d.get("split", "") for d in datasets}):
        paths = [d["path"] for d in datasets if d.get("split", "") == cohort]
        for variant in configs:
            for reference in sorted({k for path in paths for k in historical[path]}):
                matched = [(cells[(variant, path)], historical[path][reference]) for path in paths
                           if (variant, path) in cells and good(cells[(variant, path)]) and reference in historical[path]]
                if not matched:
                    continue
                original = sum(int(t["input_bytes"]) for t, old in matched)
                out = sum(int(t["encoded_bytes"]) for t, old in matched)
                old = sum(old for t, old in matched)
                comparisons.append(dict(split=cohort, variant=variant, reference=reference,
                                        matched_files=len(matched), original_bytes=original,
                                        encoded_bytes=out, reference_bytes=old,
                                        compressed_bits_per_original_bit=ratio(out, original),
                                        reference_bits_per_original_bit=ratio(old, original),
                                        added_saved_bits_per_original_bit=ratio(old-out, original)))
    write_csv("historical_comparisons.csv", comparisons)

    rankings = []
    portfolios = []
    chosen = [x for x in names(selection.get("chosen", [])) if x in configs]
    for split in sorted({d.get("split", "") for d in datasets}):
        paths = [d["path"] for d in datasets if d.get("split", "") == split]
        if not paths:
            continue
        original = sum(int(by_path[path].get("input_bytes") or by_path[path].get("bytes") or 0) for path in paths)
        complete = [v for v in configs if all((v, path) in cells and good(cells[(v, path)]) for path in paths)]
        for variant in complete:
            encoded = sum(int(cells[(variant, path)]["encoded_bytes"]) for path in paths)
            rankings.append(dict(split=split, variant=variant, files=len(paths), original_bytes=original,
                                 encoded_bytes=encoded, compressed_bits_per_original_bit=ratio(encoded, original),
                                 algorithms_plus_selection=len(mechanisms(configs[variant]))+1,
                                 interpretation="Retrospective size ranking; validation ranking does not select a deployment profile"))
        menu_definitions = [(item["name"], item["members"], "predeclared_constrained_menu") for item in constrained_menus]
        menu_definitions += [("frozen_chosen_menu", chosen, "screen_selected_menu"),
                             ("measured_oracle", complete, "retrospective_oracle")]
        for label, candidates, evidence_kind in menu_definitions:
            if not candidates or not all(v in complete for v in candidates):
                continue
            encoded = sum(min(int(cells[(v, path)]["encoded_bytes"]) for v in candidates) for path in paths)
            portfolios.append(dict(split=split, menu=label, variants=candidates, files=len(paths),
                                   evidence_kind=evidence_kind,
                                   original_bytes=original, encoded_bytes=encoded,
                                   compressed_bits_per_original_bit=ratio(encoded, original),
                                   saved_bits_per_original_bit=ratio(original-encoded, original),
                                   algorithms_plus_selection=len(set().union(*(mechanisms(configs[v]) for v in candidates)))+1,
                                   interpretation="Derived minimum of measured self-describing outputs; selector runtime not measured. Oracle is retrospective."))
    rankings.sort(key=lambda r: (r["split"], r["encoded_bytes"]))
    write_csv("single_profile_rankings.csv", rankings)
    write_csv("portfolio_sizes.csv", portfolios)
    portfolio_effects = []
    for split in sorted({r["split"] for r in portfolios}):
        simple = next((r for r in portfolios if r["split"] == split and r["menu"] == "current_simple"), None)
        if not simple:
            continue
        for row in portfolios:
            if row["split"] != split or row["menu"] not in ("bit_lz_five_stage", "byte_lz_five_stage"):
                continue
            assert row["files"] == simple["files"] and row["original_bytes"] == simple["original_bytes"]
            saved = simple["encoded_bytes"] - row["encoded_bytes"]
            portfolio_effects.append(dict(split=split, menu=row["menu"], reference="current_simple",
                                          files=row["files"], original_bytes=row["original_bytes"],
                                          reference_bytes=simple["encoded_bytes"], encoded_bytes=row["encoded_bytes"],
                                          bytes_saved=saved,
                                          added_saved_bits_per_original_bit=ratio(saved, row["original_bytes"]),
                                          algorithms_plus_selection=row["algorithms_plus_selection"],
                                          interpretation="Predeclared alternative portfolios; this changes available predictors as well as LZ preprocessing, not a pure LZ ablation."))
    write_csv("portfolio_effects.csv", portfolio_effects, fields=["split", "menu", "reference", "files", "original_bytes", "reference_bytes", "encoded_bytes", "bytes_saved", "added_saved_bits_per_original_bit", "algorithms_plus_selection", "interpretation"])

    # These exact menus were requested after text/general validation completed.
    # Their constituent profiles were frozen earlier, but that does not make the
    # later portfolio choice predeclared. Keep them out of portfolio_plan.json.
    exploratory_definitions = {
        "current_plus_inter": ["direct_ppm5", "direct_bit16x2", "direct_bit256x1", "lz_inter_bit16x2", "lz_inter_bit256x1"],
        "current_plus_split": ["direct_ppm5", "direct_bit16x2", "direct_bit256x1", "lz_split_bit256x1"],
    }
    exploratory = []
    for split in sorted({d.get("split", "") for d in datasets}):
        paths = [d["path"] for d in datasets if d.get("split", "") == split]
        simple = next((r for r in portfolios if r["split"] == split and r["menu"] == "current_simple"), None)
        if not paths or not simple:
            continue
        for menu, candidates in exploratory_definitions.items():
            if not all(v in selected_names and all((v, path) in cells and good(cells[(v, path)]) for path in paths) for v in candidates):
                continue
            out = sum(min(int(cells[(v, path)]["encoded_bytes"]) for v in candidates) for path in paths)
            saved = simple["encoded_bytes"] - out
            exploratory.append(dict(split=split, menu=menu, variants=candidates, files=len(paths),
                                    original_bytes=simple["original_bytes"], encoded_bytes=out,
                                    reference="current_simple", reference_bytes=simple["encoded_bytes"],
                                    bytes_saved=saved, compressed_bits_per_original_bit=ratio(out, simple["original_bytes"]),
                                    added_saved_bits_per_original_bit=ratio(saved, simple["original_bytes"]),
                                    relative_compressed_size_reduction=ratio(saved, simple["encoded_bytes"]),
                                    algorithms_plus_selection=len(set().union(*(mechanisms(configs[v]) for v in candidates)))+1,
                                    evidence_kind="retrospective_menu_after_validation",
                                    interpretation="Constituent profiles were frozen before validation; this exact menu was analyzed after validation. Size counterfactual only, no combined runtime measurement."))
    write_csv("exploratory_portfolios.csv", exploratory,
              fields=["split", "menu", "variants", "files", "original_bytes", "encoded_bytes", "reference", "reference_bytes", "bytes_saved",
                      "compressed_bits_per_original_bit", "added_saved_bits_per_original_bit", "relative_compressed_size_reduction",
                      "algorithms_plus_selection", "evidence_kind", "interpretation"])

    errors = [r for r in trials if not good(r)]
    checks = {key: sum(truth(r.get(key)) for r in trials if good(r)) for key in
              ("roundtrip", "native_roundtrip", "fresh_process_roundtrip")}
    summary = dict(status="recorded_results", recorded_trials=len(trials),
                   successful_trials=sum(good(r) for r in trials), error_trials=len(errors),
                   unique_measured_cells=coverage["measured"], coverage=dict(coverage),
                   datasets=len(datasets), variants=len(configs), checks=checks,
                   execution_status=metadata.get("status", "unknown"),
                   elapsed_seconds=metadata.get("elapsed_seconds"),
                   source_hashes_unchanged=metadata.get("source_hashes_unchanged"),
                   candidate_timing_checks=timing_checks,
                   candidate_gate_failures_up_to_70000=gate_failures,
                   repetition_checks=repetition_checks,
                   repeated_groups_checked=len(repetition_checks),
                   repeated_groups_failed=sum(r["status"] != "passed" for r in repetition_checks),
                   selection=selection, single_profile_rankings=rankings,
                   portfolios=portfolios,
                   portfolio_plan=portfolio_plan, resolved_constrained_menus=constrained_menus,
                   constrained_portfolio_effects=portfolio_effects,
                   exploratory_portfolios=exploratory,
                   methodology="Weighted compressed bits/original bit = sum(encoded bytes)/sum(input bytes). All framing counts.",
                   limitations=["Course files are optimization targets, not blind validation.",
                                "Corpus validation was reused in earlier experiments; it is explicitly validation_reused.",
                                "Historical comparisons require identical input hashes and compare size only.",
                                "Portfolio minima derive sizes from measured candidates; runtime is not inferred.",
                                "Per-file minima chosen after seeing validation outcomes are an oracle, not a deployable selected result.",
                                "Incomplete cells are explicit and never treated as zero bytes."])
    (RESULTS / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")

    sections = ['<h1>LZ, Huffman and context arithmetic: measured pipeline family</h1>',
                '<p>Each experiment asks whether a stage earns its additional complexity. '
                '<strong>Compressed bits per original bit is lower-is-better.</strong> '
                'Savings are 1 minus that ratio. Aggregates weight every original bit equally.</p>',
                f'<p class="callout">{len(trials):,} recorded trials; {coverage["measured"]:,} measured input/profile cells. '
                f'{len(errors):,} failed or timed-out trials. {len(datasets)} inputs; {len(configs)} registered profiles.</p>',
                '<h2>Ideas tested</h2><div class="flow">Original bytes → optional LZ parsing → optional field layout '
                '→ optional Huffman coding → optional context model + arithmetic coding → complete framed output</div>',
                '<p>The registered profiles instantiate different branches of this diagram; they do not all apply every stage. '
                'A plain-input control isolates preprocessing. A native inner Huffman stream tests two successive coders. '
                'Raw fallback is measured separately from native pipeline size.</p>',
                '<h2>Terms and interpretation</h2><ul>'
                '<li><strong>LZ:</strong> replace repeated substrings with length/backward-distance references.</li>'
                '<li><strong>Huffman:</strong> assign short prefix codes to common symbols; transmit its codebook.</li>'
                '<li><strong>Byte context:</strong> predict the next byte from previous bytes, backing off when necessary.</li>'
                '<li><strong>Binary context:</strong> predict bits using previous-byte groups and current-byte prefix bits.</li>'
                '<li><strong>Arithmetic coding:</strong> encode using the predictor’s probabilities.</li>'
                '<li><strong>Native bytes:</strong> the pipeline output before the outer raw fallback.</li>'
                '<li><strong>Matched stage gain:</strong> (parent bytes − candidate bytes)/original bytes. Positive is better.</li>'
                '</ul><p>Stage counts depend on the whole chosen menu. LZ parsing, field splitting, Huffman, each predictor type, '
                'arithmetic coding and final selection are distinct mechanisms. Parameter variants share an algorithm but add work. '
                'Few named stages do not necessarily mean a simple implementation.</p>',
                '<h2>Frozen selection</h2><p>Selection is recorded before the validation phase. '
                'Previously used validation files remain reused validation; they are not fresh holdout data.</p>'
                f'<details><summary>Exact selection record</summary><pre>{esc(json.dumps(selection, indent=2))}</pre></details>',
                '<h2>Predeclared portfolios within the stage budget</h2><p>These membership rules were registered before validation. '
                'Each list is intersected with the screen-selected profiles and controls; validation output sizes do not choose its members. '
                'The current_simple control uses the current predictor types with this experiment’s framing and without the previous entropy gate. '
                'The two LZ alternatives each use only one predictor type, keeping LZ, field splitting, prediction, arithmetic coding and selection '
                'within five distinct algorithms/stages. Two settings of one predictor count once but require additional encoding work.</p>',
                '<p>Every size is derived from already verified complete streams. No combined selector runtime has been measured. '
                'A menu is omitted until every member has been measured on the complete split; LZ menus without a selected LZ profile are omitted.</p>',
                table([r for r in portfolios if r["evidence_kind"] == "predeclared_constrained_menu"],
                      [("split", "Split"), ("menu", "Predeclared menu"), ("files", "Files"),
                       ("algorithms_plus_selection", "Algorithms + selection"), ("encoded_bytes", "Bytes"),
                       ("compressed_bits_per_original_bit", "Bits/original bit ↓")]),
                table(portfolio_effects, [("split", "Split"), ("menu", "Alternative menu"), ("files", "Matched files"),
                                          ("bytes_saved", "Bytes saved vs current_simple ↑"),
                                          ("added_saved_bits_per_original_bit", "Additional saved bits/original bit ↑")]),
                '<p>These menu comparisons change the available predictor types as well as LZ preprocessing. '
                'Use the matched pipeline comparisons below for individual-stage effects.</p>',
                f'<details><summary>Pre-validation registration and resolved members</summary><pre>{esc(json.dumps({"plan": portfolio_plan, "resolved": constrained_menus}, indent=2))}</pre></details>',
                '<h2>Retrospective additions to the current simple menu</h2><p class="callout">'
                '<strong>These exact portfolio combinations were analyzed after text/general validation.</strong> '
                'Their individual profiles were selected before validation, but these combinations were not in the predeclared portfolio plan. '
                'They are exploratory size counterfactuals, with no combined selector runtime measurement.</p>',
                '<p>Unlike the predeclared five-stage alternatives, these additions retain both the byte-context and binary-context predictors. '
                'Adding interleaved LZ candidates needs five distinct algorithms including selection. '
                'Adding the split-field LZ candidate needs six because field splitting is an additional mechanism. '
                'A worse result from replacing a predictor does not establish that adding LZ is useless.</p>',
                table(exploratory, [("split", "Split"), ("menu", "Exploratory menu"), ("files", "Files"),
                                    ("algorithms_plus_selection", "Algorithms + selection"), ("encoded_bytes", "Bytes"),
                                    ("compressed_bits_per_original_bit", "Bits/original bit ↓"),
                                    ("bytes_saved", "Bytes saved vs current_simple ↑"),
                                    ("added_saved_bits_per_original_bit", "Additional saved bits/original bit ↑")]),
                '<h2>Complete single-profile comparisons</h2><p>Each row below covers all inputs in its split. '
                'Rows missing any input are excluded here and remain visible in the full matrix. '
                'Validation ranking is descriptive, not a new selection decision.</p>',
                table(rankings, [("split", "Split"), ("variant", "Profile"), ("files", "Files"),
                                 ("algorithms_plus_selection", "Algorithms + selection"),
                                 ("encoded_bytes", "Complete bytes"), ("compressed_bits_per_original_bit", "Bits/original bit ↓")]),
                '<h2>Frozen menu and retrospective oracle</h2><p>These sizes are minima of complete measured streams. '
                'The frozen menu uses preselected candidates. The oracle uses every profile measured on the complete split; '
                'it is an upper bound on the observed benefit, not a selected algorithm. Neither row supplies selector timing.</p>',
                table(portfolios, [("split", "Split"), ("menu", "Menu"), ("files", "Files"), ("encoded_bytes", "Bytes"),
                                   ("algorithms_plus_selection", "Algorithms + selection"),
                                   ("compressed_bits_per_original_bit", "Bits/original bit ↓")]),
                '<h2>Timing and native expansion</h2><p>These are candidate encode-plus-decode measurements. '
                'Fresh-decoder checks are extra verification outside those latency numbers. '
                'Timing a candidate does not measure the cost of a menu that tries several candidates. '
                'The maximum shown is descriptive; most input/profile cells have one timing repetition.</p>',
                '<h3>Five-second checks on inputs up to 70,000 bytes</h3><p>The conservative sample-size check includes all recorded '
                'timing repetitions. Larger inputs are reported separately and do not receive the sample-size five-second label. '
                'No failures on tested inputs is not a guarantee for every input or machine.</p>',
                table(timing_checks, [("variant", "Profile"), ("cases_up_to_70000", "Inputs ≤70,000 B"),
                                       ("timings_up_to_70000", "Recorded timings"),
                                       ("max_combined_ms_up_to_70000", "Worst candidate time ≤70,000 B, ms"),
                                       ("timings_over_5000ms_up_to_70000", "Timings over 5,000 ms"),
                                       ("cases_over_70000", "Larger inputs"),
                                       ("max_combined_ms_over_70000", "Worst larger-input time, ms")]),
                '<h3>Repeated-output consistency</h3><p>Only input/profile pairs measured more than once appear here. '
                'Input SHA-256, returned-output SHA-256, native-output SHA-256 and all three lengths must agree across repetitions. '
                'An empty table means repetitions have not yet been recorded.</p>',
                table(repetition_checks, [("variant", "Profile"), ("path", "Input"), ("measurements", "Measurements"),
                                           ("input_and_output_hashes_consistent", "All hashes agree"),
                                           ("sizes_consistent", "All lengths agree"), ("status", "Check"),
                                           ("max_combined_ms", "Maximum candidate time, ms")]),
                '<h3>First-measurement cohorts and native expansion</h3>',
                table(cohorts, [("variant", "Profile"), ("split", "Split"), ("family", "Family"),
                                ("synthetic", "Synthetic"), ("files", "Files"), ("native_bytes", "Native bytes"),
                                ("encoded_bytes", "Returned bytes"), ("raw_fallback_files", "Raw fallback files"),
                                ("max_combined_ms", "Maximum encode + decode, ms")]),
                '<h2>Matched feature effects</h2><p>Only files measured for both parent and candidate contribute. '
                'Synthetic controls and real files remain separate. Effects are conditional and should not be added across rows. '
                'Registered parent comparisons are retained. Additional matched analyses isolate Huffman preprocessing before a fixed model; '
                'the LZ/Huffman representation comparisons explicitly change more than one mechanism. '
                'Entropy-package comparisons change both the probability model and coding method.</p>',
                table(pairs, [("variant", "Candidate"), ("parent", "Parent"), ("contrast", "Comparison type"), ("question", "Question"),
                              ("split", "Split"), ("family", "Family"), ("synthetic", "Synthetic"),
                              ("paired_files", "Pairs"), ("bytes_saved", "Bytes saved ↑"),
                              ("added_saved_bits_per_original_bit", "Added saved bits/original bit ↑")]),
                '<h2>Same-input historical comparisons</h2><p>Input hashes must match. Library and earlier selector sizes '
                'are historical measurements, not compression backends in this experiment. New framing/blocking may differ; '
                'use registered parent comparisons to isolate a stage.</p>',
                table(comparisons, [("split", "Split"), ("variant", "Profile"), ("reference", "Historical reference"),
                                    ("matched_files", "Matched files"), ("compressed_bits_per_original_bit", "New bits/original bit ↓"),
                                    ("reference_bits_per_original_bit", "Reference bits/original bit ↓"),
                                    ("added_saved_bits_per_original_bit", "Additional savings ↑")]),
                '<h2>Full matrices</h2><p>Cells are complete returned bytes. Missing experiments say not_completed; '
                'profiles deliberately omitted after screening say not_selected_for_validation. Neither means zero or failure.</p>']
    config_names = list(configs)
    for start in range(0, len(config_names), 7):
        group = config_names[start:start+7]
        sections.append(f'<h3>Terms and parameters for matrix {start//7+1}</h3>')
        terms = [dict(profile=k, parent=configs[k].get("parent", ""), question=configs[k].get("question", ""),
                      parameters=json.dumps(configs[k].get("spec", {a:b for a,b in configs[k].items() if a not in ("parent","question")}), sort_keys=True)) for k in group]
        sections.append(table(terms, [("profile", "Profile"), ("parent", "Parent"), ("question", "Purpose"), ("parameters", "Parameters")]))
        sections.append(table(matrix, [("path", "Input"), ("split", "Split"), ("input_bytes", "Original bytes")] + [(k,k) for k in group]))
    sections += ['<h2>Evidence and limits</h2>', '<ul>' + ''.join(f'<li>{esc(x)}</li>' for x in summary['limitations']) + '</ul>',
                 '<p><a href="trials.csv">Every recorded trial</a> · <a href="matrix_bytes.csv">Full size matrix</a> · '
                 '<a href="paired_effects.csv">Matched feature effects</a> · <a href="historical_comparisons.csv">Historical comparisons</a> · '
                 '<a href="cohorts.csv">Detailed cohorts</a> · <a href="summary.json">Machine-readable summary</a> · '
                 '<a href="configs.json">Frozen configurations</a> · <a href="portfolio_sizes.csv">Portfolio sizes</a> · '
                 '<a href="portfolio_effects.csv">Constrained portfolio comparisons</a> · '
                 '<a href="exploratory_portfolios.csv">Retrospective portfolio additions</a> · '
                 '<a href="timing_checks.csv">Candidate timing checks</a> · '
                 '<a href="repetition_checks.csv">Repeated-output checks</a></p>']
    css = 'body{font:16px/1.5 system-ui,sans-serif;color:#172536;max-width:1250px;margin:40px auto;padding:0 24px}h1,h2,h3{line-height:1.2}h2{margin-top:48px}table{border-collapse:collapse;font-size:13px;width:100%}th,td{padding:9px 12px;border-bottom:1px solid #dce3e9;text-align:left;vertical-align:top}th{background:#edf3f8;position:sticky;top:0}tr:nth-child(even){background:#f8fafc}.scroll{overflow:auto;max-height:650px;margin:18px 0 30px}.callout,.flow{background:#edf5fa;border-left:4px solid #39728e;padding:18px}pre{white-space:pre-wrap;overflow-wrap:anywhere}a{color:#1c597c}td{overflow-wrap:anywhere;min-width:90px}td:first-child{min-width:160px}'
    document = '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">' + f'<title>LZ/context family experiments</title><style>{css}</style><body>' + ''.join(sections) + '</body></html>'
    (RESULTS / "report.html").write_text(document)
    print(json.dumps({"report": str(RESULTS / "report.html"), "trials": len(trials), "coverage": dict(coverage)}))


if __name__ == "__main__":
    main()
