#!/usr/bin/env python3
"""Build a source-driven, 27-slide compression experiment handoff.

Reads recorded evidence only; never imports or runs a compressor. The stream
study snapshot uses complete committed journal lines, not progress estimates.
Outputs a reference-style 4:3 PDF, editable SVGs, PNG previews and evidence indexes.
"""

import argparse
import csv
import hashlib
import io
import json
import math
import os
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, Circle
from matplotlib.font_manager import FontProperties
from matplotlib.textpath import TextToPath


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
W, H = 192, 144
PAGE_COUNT = 27
INK, MUTED, BLUE = "#111111", "#555555", "#3333B2"
STATUS = {"COMPLETED": "#21845B", "RUNNING": "#BD7718", "PLANNED": "#7D8996"}
PALE = {"COMPLETED": "#EAF5EE", "RUNNING": "#FFF4E1", "PLANNED": "#F0F3F6"}
EXPLORE = ("model_gamma", "header_huffman", "model_gamma_header_huffman", "low_flat_arithmetic",
           "low_flat_rans", "low_position_raw", "low_position_arithmetic", "low_position_rans", "per_stream_auto")
SNAPSHOTS = {}
DRAWN_IDS = set()
TEXT_METRICS = TextToPath()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_bytes(relative):
    if relative not in SNAPSHOTS:
        SNAPSHOTS[relative] = (ROOT / relative).read_bytes()
    return SNAPSHOTS[relative]


def read_json(relative, default=None):
    return json.loads(read_bytes(relative)) if (ROOT / relative).exists() else default


def read_csv(relative):
    return list(csv.DictReader(io.StringIO(read_bytes(relative).decode("utf-8"))))


def committed(relative):
    data = read_bytes(relative)
    end = data.rfind(b"\n") + 1
    return [json.loads(line) for line in data[:end].splitlines()], end


def good(row):
    return row.get("status", "ok") == "ok" and str(row.get("roundtrip", True)).lower() == "true"


def method_record(code, study, name, config, rows, cases=66, repeats=1, sources=()):
    accepted = [row for row in rows if good(row)]
    counts = Counter(row.get("path", row.get("dataset_id")) for row in accepted)
    all_paths = {row.get("path", row.get("dataset_id")) for row in rows}
    complete = len(counts) == cases and min(counts.values(), default=0) >= repeats
    status = "COMPLETED" if complete else "RUNNING" if rows else "PLANNED"
    return {
        "id": code, "study": study, "entity_kind": "configuration", "identifier": name,
        "parameters": config, "status": status, "successful_trials": len(accepted),
        "successful_input_pairs": len(counts), "attempted_inputs": len(all_paths),
        "failed_attempts": len(rows) - len(accepted), "expected_core_inputs": cases,
        "target_repeats": repeats, "minimum_repeats_observed": min(counts.values(), default=0),
        "maximum_repeats_observed": max(counts.values(), default=0),
        "phase_counts": dict(Counter(row.get("phase", "recorded_run") for row in rows)),
        "source_paths": list(sources),
    }


def support(code, study, name, source, counts, category="verification"):
    return {"id": code, "study": study, "entity_kind": category, "identifier": name,
            "parameters": counts, "status": "COMPLETED", "successful_trials": None,
            "successful_input_pairs": None, "attempted_inputs": None, "failed_attempts": 0,
            "expected_core_inputs": None, "target_repeats": None, "minimum_repeats_observed": None,
            "maximum_repeats_observed": None, "phase_counts": {}, "source_paths": [source]}


def gather():
    inventory = []
    manifest = read_csv("data/benchmarks/manifest.csv")
    corpus_counts = Counter(row["variant"] for row in manifest)
    core = read_csv("experiments/text_general/datasets.csv")
    common = {"core_inputs": len(core), "splits": dict(Counter(row["split"] for row in core)),
              "sizes": dict(Counter(row["size_class"] for row in core)), "corpus_counts": dict(corpus_counts)}
    # Library controls and both measured selectors.
    libroot = "experiments/text_general/"
    specs = read_json(libroot + "results/development/method_specs.json")
    lib_rows, measurements, trial_paths = [], [], []
    for run in ("development", "validation", "recommended", "text_only"):
        trial = libroot + f"results/{run}/trials.csv"
        trial_paths.append(trial)
        lib_rows += read_csv(trial)
        measurements += read_csv(libroot + f"results/{run}/measurements.csv")
        read_json(libroot + f"results/{run}/metadata.json")
    core_by_path = {row["path"]: row for row in core}
    for row in lib_rows:
        source = core_by_path[row["dataset_id"]]
        row.update(path=row["dataset_id"], split=source["split"], family=source["family"],
                   size_class=source["size_class"], source_id=source["source_id"], input_bytes=int(source["bytes"]),
                   combined_ms=float(row["encode_ms"])+float(row["decode_ms"]))
    lib_config = list(specs.items())
    for selector, selection_path in (("recommended", "selection.json"), ("text_only", "text_selection.json")):
        selection = read_json(libroot + selection_path)
        lib_config.append((selector, {"members": selection["members"], "scope": selection.get("scope", "Frozen general selector")}))
    libraries = []
    for index, (name, cfg) in enumerate(lib_config, 1):
        row = method_record(f"L{index:02d}", "library", name, cfg,
                            [r for r in lib_rows if r["method"] == name], repeats=3, sources=trial_paths)
        row["entity_kind"] = "selector" if name in {"recommended", "text_only"} else "configuration"
        inventory.append(row); libraries.append(row)
    lib_checks = read_json(libroot + "results/candidate_checks.json")
    inventory.append(support("LV1", "library", "candidate boundary/matrix/fresh/API checks", libroot + "results/candidate_checks.json",
                             {"property_inputs": lib_checks["property_input_count"], "matrix_inputs": lib_checks["matrix_input_count"],
                              "fresh_decoders": lib_checks["fresh_process_checks"], "api_checks": len(lib_checks["api_checks"])}))
    library = {"methods": libraries, "rows": lib_rows, "measurements": measurements,
               "checks": lib_checks, "trial_paths": trial_paths,
               "ablations": read_csv(libroot + "results/ablations.csv")}
    # Completed handwritten codec, retaining extension results separately.
    hgroot = "experiments/homegrown/"
    hour = hgroot + "results/hour_run/"
    hg_trials = read_csv(hour + "trials.csv")
    core_paths = {r["path"] for r in core}
    hg_core = [r for r in hg_trials if r["path"] in core_paths]
    hg_extensions = [r for r in hg_trials if r["path"] not in core_paths]
    hg_configs = read_json(hour + "configs.json")
    hg_methods = []
    for index, (name, spec) in enumerate(hg_configs.items(), 1):
        row = method_record(f"H{index:02d}", "homegrown", name, spec["config"],
                            [r for r in hg_core if r["variant"] == name], repeats=3, sources=[hour + "trials.csv", hour + "configs.json"])
        row["extension_successful_trials"] = sum(good(r) and r["variant"] == name for r in hg_extensions)
        inventory.append(row); hg_methods.append(row)
    hg_check = read_json(hgroot + "correctness.json")
    hg_pilot = read_json(hgroot + "pilot.json")
    hg_wrapper = read_json(hour + "selected_checks.json")
    inventory += [
        support("HV1", "homegrown", "preflight native/returned/malformed/fresh", hgroot + "correctness.json",
                {"native": hg_check["native_roundtrips"], "returned": hg_check["fallback_roundtrips"],
                 "malformed": len(hg_check["malformed_checks"]), "fresh": hg_check["fresh_process_checks"]}),
        support("HP1", "homegrown", "development cost pilot", hgroot + "pilot.json", {"measurements": len(hg_pilot["measurements"])}, "pilot"),
        support("HV2", "homegrown", "selected wrapper/core/boundary/CLI checks", hour + "selected_checks.json",
                {"core": hg_wrapper["core_case_count"], "boundary": hg_wrapper["boundary_case_count"],
                 "fresh_including_CLI": hg_wrapper["fresh_process_checks"]}),
    ]
    homegrown = {"methods": hg_methods, "trials": hg_trials, "core": hg_core, "extensions": hg_extensions,
                 "configs": hg_configs, "selection": read_json(hour + "selection.json"),
                 "metadata": read_json(hour + "metadata.json"), "summary": read_json(hour + "summary_metadata.json"),
                 "checks": hg_check, "pilot": hg_pilot, "wrapper": hg_wrapper,
                 "ablations": read_csv(hour + "ablations.csv"), "measured": read_csv(hour + "measured.csv")}
    # Live study: use complete canonical journal records only.
    scroot = "experiments/stream_coding/"
    main = scroot + "results/main/"
    journal, committed_bytes = committed(main + "trial_records.jsonl")
    stream_rows = [record["row"] for record in journal]
    sc_configs = read_json(main + "configs.json")
    sc_meta = read_json(main + "metadata.json")
    sc_selection = read_json(main + "selection.json", {})
    family = set(sc_selection.get("selected_family", []))
    stream_methods = []
    for index, (name, spec) in enumerate(sc_configs.items(), 1):
        row = method_record(f"S{index:02d}", "streams", name, spec["config"],
                            [r for r in stream_rows if r["variant"] == name], repeats=3 if name in family else 1,
                            sources=[main + "trial_records.jsonl", main + "configs.json"])
        row.update(parent=spec.get("parent"), change=spec.get("change"), question=spec.get("question"))
        inventory.append(row); stream_methods.append(row)
    checkfiles = ("correctness.json", "arithmetic_checks.json", "rans_tests.json", "adaptive_checks.json")
    checks = {name: read_json(scroot + name) for name in checkfiles}
    for number, name in enumerate(checkfiles, 1):
        data = checks[name]
        counts = {k: v for k, v in data.items() if isinstance(v, (int, float)) and k not in {"seed", "elapsed_seconds", "elapsed_seconds_correctness_suite"}}
        counts.update({"case_categories": len(data.get("cases", []))})
        inventory.append(support(f"SV{number}", "streams", name.removesuffix(".json"), scroot + name, counts))
    inventory.append(support("SV5", "streams", "layout inversion and malformed checks (documented record)", scroot + "LAYOUTS.md",
                             {"roundtrips": 278, "rejections": 44, "record_type": "Documentation record; no standalone JSON"}))
    pilot = read_json(scroot + "pilot.json")
    inventory.append(support("SP1", "streams", "two-development-sample pilot", scroot + "pilot.json",
                             {"measurements": len(pilot["measurements"]), "inputs": len({r['path'] for r in pilot['measurements']})}, "pilot"))
    stream = {"methods": stream_methods, "configs": sc_configs, "metadata": sc_meta,
              "selection": sc_selection, "rows": stream_rows, "journal": journal,
              "committed_bytes": committed_bytes, "checks": checks, "pilot": pilot,
              "phase": stream_rows[-1]["phase"] if stream_rows else "setup",
              "process_interruption_records": [path.relative_to(ROOT).as_posix()
                  for path in sorted((ROOT / main / "interruptions").glob("*exit143*.json"))]}
    return common, library, homegrown, stream, inventory


def put(ax, x, y, text, size=11, color=INK, weight="normal", ha="left", url=None):
    result = ax.text(x, y, text, fontsize=size, color=color, fontweight=weight,
                     va="top", ha=ha, linespacing=1.18, fontfamily="DejaVu Sans")
    if url:
        result.set_url(url)
    return result


def para(ax, x, y, text, width, size=11, color=INK, weight="normal"):
    font = FontProperties(family="DejaVu Sans", size=size, weight=weight)
    max_points = width * 72 / 25.4
    lines = []
    for part in text.split("\n"):
        current = ""
        for word in part.split():
            trial = (current + " " + word).strip()
            measured = TEXT_METRICS.get_text_width_height_descent(trial, font, ismath=False)[0]
            if current and measured > max_points:
                lines.append(current)
                current = word
            else:
                current = trial
        lines.append(current)
    put(ax, x, y, "\n".join(lines), size, color, weight)
    return y - len(lines) * size * .35278 * 1.18


def panel(ax, x, y, width, height, title, fill="#FFFFFF"):
    ax.add_patch(FancyBboxPatch((x, y), width, height, boxstyle="round,pad=0,rounding_size=2",
                               linewidth=.7, edgecolor="#D2DDE6", facecolor=fill, zorder=0))
    put(ax, x + 4, y + height - 5, title, 13, BLUE, "bold")


def status_dot(ax, x, y, status, radius=1.15):
    ax.add_patch(Circle((x, y - 1.8), radius, color=STATUS[status], zorder=3))


def stage(ax, x, y, width, title, lines, fill="#EDF4FA"):
    ax.add_patch(FancyBboxPatch((x, y), width, 27, boxstyle="round,pad=0,rounding_size=2",
                               linewidth=.8, edgecolor="#8BAAC5", facecolor=fill))
    put(ax, x + width / 2, y + 23, title, 12, BLUE, "bold", ha="center")
    put(ax, x + width / 2, y + 16, "\n".join(lines), 10.7, INK, ha="center")


def flow(ax, titles, descriptions, y=210):
    gap = 9
    width = (400 - gap * (len(titles) - 1)) / len(titles)
    for i, (title, lines) in enumerate(zip(titles, descriptions)):
        x = 10 + i * (width + gap)
        stage(ax, x, y, width, title, lines)
        if i:
            ax.add_patch(FancyArrowPatch((x - gap + 1, y + 13), (x - 1, y + 13),
                                         arrowstyle="-|>", mutation_scale=12, lw=1.4, color=BLUE))


def new_page(number, title, subtitle, snapshot, state):
    fig = plt.figure(figsize=(W / 25.4, H / 25.4), facecolor="#F7FAFC")
    ax = fig.add_axes([0, 0, 1, 1]); ax.set_xlim(0, W); ax.set_ylim(0, H); ax.axis("off")
    ax.add_patch(FancyBboxPatch((0, 272), 420, 25, boxstyle="square,pad=0", facecolor=INK, linewidth=0))
    put(ax, 10, 289, f"{number:02d}", 23, "white", "bold")
    put(ax, 29, 289, title, 23, "white", "bold")
    put(ax, 10, 278, subtitle, 11.5, "#DDEAF5")
    put(ax, 407, 289, f"{number}/3", 14, "#DDEAF5", ha="right")
    x = 259
    for label in ("COMPLETED", "RUNNING", "PLANNED"):
        status_dot(ax, x, 265.5, label, 1.1)
        put(ax, x + 3, 266, label, 10.2, STATUS[label], "bold")
        x += 51
    put(ax, 10, 266, f"Study status: {state}   •   Snapshot {snapshot}", 10.5, MUTED)
    return fig, ax


def footer(ax, primary, guide, note):
    para(ax, 10, 27.5, note, 400, 10.1, MUTED)
    links = [(10, "OPEN EXACT MATRIX / JOURNAL", primary), (135, "ALL CONFIGURATIONS + PARAMETERS", "test_inventory.csv"),
             (268, "FULL LOCAL SOURCE INDEX", "source_index.md"), (365, "CODE GUIDE", guide)]
    for x, title, url in links:
        put(ax, x, 14, title, 10.1, BLUE, "bold", url=url)
    put(ax, 10, 7, "Authoritative path: " + primary, 10, MUTED)


def draw_method(ax, x, y, method, label=None, size=10.5, counts=False):
    DRAWN_IDS.add(method["id"])
    status_dot(ax, x, y, method["status"], .9)
    text = method["id"] + "  " + (label or method["identifier"])
    if counts:
        text += f"  {method['successful_input_pairs']}/66"
    put(ax, x + 3, y, text, size, INK, "bold" if method["identifier"] == "lz_huff_lazy" else "normal")


def slide(number, title, subtitle):
    fig = plt.figure(figsize=(W / 25.4, H / 25.4), facecolor="white")
    ax = fig.add_axes([0, 0, 1, 1]); ax.set_xlim(0, W); ax.set_ylim(0, H); ax.axis("off")
    put(ax, 7, 139, title, 18, "#3333B2")
    put(ax, 7, 129, subtitle, 10.2, "#111111")
    put(ax, 188, 5, f"{number}/{PAGE_COUNT}", 9.5, "#111111", ha="right")
    return fig, ax


def rule(ax, y, x1=7, x2=185):
    ax.plot([x1, x2], [y, y], color="#555555", linewidth=.45)


def slide_links(ax, primary, guide):
    for x, label, target in ((7, "Matrix / records", primary), (49, "IDs + parameters", "test_inventory.csv"),
                             (97, "Evidence index", "source_index.md"), (143, "Methods", guide)):
        put(ax, x, 5, label, 8.5, "#3333B2", url=target)


def totals(rows, method_key="variant", split="holdout", family="text"):
    by = defaultdict(dict)
    for row in rows:
        if good(row) and row["split"] == split and row["family"] == family and row["size_class"] != "stress_1mib":
            by[row[method_key]][row["path"]] = int(row["encoded_bytes"])
    return {name: sum(cases.values()) for name, cases in by.items()}


def pct(candidate, baseline):
    return 100 * (candidate - baseline) / baseline


def page_library(common, lib, snapshot):
    fig, ax = slide(1, "Library tests: which settings matter?", "Matched inputs → change one setting → count full output + time → freeze → validate")
    put(ax, 7, 122, "66 inputs: 33 DEV / 29 validation / 4 course; 43 × 65,728 B, 12 smaller, 11 × 1 MiB.", 10)
    text = totals(lib["measurements"], "method"); general = totals(lib["measurements"], "method", family="general")
    by = {(r["candidate"], r["baseline"]): r for r in lib["ablations"] if r["split"] == "holdout"
          and r["family"] == "text" and r["size_group"] == "sample_and_small"}
    delta = lambda a,b: float(by[(a,b)]["delta_pct_vs_baseline"])
    put(ax, 7, 113, "Question / exact tested IDs", 10.5, "#111111", "bold")
    put(ax, 111, 113, "Validation effect", 10.5, "#111111", "bold")
    put(ax, 160, 113, "Decision", 10.5, "#111111", "bold")
    rule(ax, 110)
    rows = [
        ("L01 store; L04 bzip2_9", f"{text['bzip2_9']:,} B bzip2", "References"),
        ("L02 → L03: DEFLATE level 6 → 9", f"{delta('deflate9','deflate6'):+.2f}% text", "Small gain"),
        ("L05 → L06: LZMA2 fast → normal", f"{delta('lzma2','lzma2_fast'):+.2f}% text", "Normal"),
        ("L06 → L07: dictionary 1 → 8 MiB", "0 B saved", "Drop larger"),
        ("L06 → L08: raw LZMA2 → XZ", f"+{text['xz_lzma2'] - text['lzma2']:,} B text", "Drop XZ"),
        ("L09 → L10 → L11: Brotli 5 → 9 → 11", f"{delta('brotli9','brotli5'):+.2f}% / {delta('brotli11','brotli9'):+.2f}%", "Quality 11"),
        ("L06 → L12 / L13: add delta 1 / 4", f"{delta('delta1_lzma2','lzma2'):+.2f}% / {delta('delta4_lzma2','lzma2'):+.2f}%", "Drop delta"),
        ("L15 → L14: raw + B11 → add LZMA2", f"0 text; −{general['text_only']-general['recommended']:,} B general", "General only"),
    ]
    for i,(question,effect,decision) in enumerate(rows):
        y=106-i*6.6
        put(ax,7,y,question,10.1,"#111111");put(ax,111,y,effect,10,"#111111");put(ax,160,y,decision,10,"#111111")
    DRAWN_IDS.update(r["id"] for r in lib["methods"])
    rule(ax, 55)
    put(ax, 7, 51, f"Text L15: {text['text_only']:,} B; general L14: {general['recommended']:,} B (26.31% / 33.69% of input).", 10.7,"#111111","bold")
    para(ax, 7, 43, "L15 = text_only; L14 = recommended. Primary selection balanced text/general DEV ratios. The text-only removal was supplementary, after primary validation.",178,10,"#111111")
    put(ax, 7, 30, f"Completed: {len(lib['rows']):,} lossless trials (66 × 15 × 3); 990 distinct pairs / fresh decoders; zero failures.", 10,"#111111")
    para(ax, 7, 23, "Sources: 54 originals → 590 ≤1 MiB regions + 120 sample slices. Derived regions are not new independent sources. Validation: 16 text / 996,615 B; 8 general / 481,600 B.",178,9.5,"#444444")
    slide_links(ax,"../text_general/results/matrix_bytes.csv","../text_general/ALGORITHMS.md")
    return fig


def page_homegrown(common, hg, snapshot):
    fig, ax=slide(2,"Homegrown tests: retain only material features", "Selected H07: lazy parsing, 32 KiB history, chain 32; one global literal model and compact tables.")
    put(ax,7,122,"Completed core: 19 profiles × 66 inputs × 3 repeats; six direct removals at selected settings.",10)
    put(ax,7,113,"Remove / reduce from H07",10.5,"#111111","bold")
    put(ax,87,113,"DEV text",10.5,"#111111","bold",ha="right");put(ax,113,113,"VAL text",10.5,"#111111","bold",ha="right")
    rule(ax,110,7,113)
    by={(r["change"],r["split"]):r for r in hg["ablations"] if r["relation"]=="final_direct_knockout" and r["dataset_group"]=="core" and r["family"]=="text" and r["size_group"]=="sample_and_small"}
    labels=(("without_lz","H02: remove LZ matching"),("without_lazy","H06: lazy → greedy"),("shallower_search","H17: chain 32 → 8"),("smaller_window","H18: history 32 → 8 KiB"),("without_entropy_package","H05: Huffman → fixed"),("without_compact_header","H19: compact → dense tables"))
    for i,(change,label) in enumerate(labels):
        y=105-i*7
        put(ax,7,y,label,10,"#111111")
        for split,x in (("dev",87),("holdout",113)):
            put(ax,x,y,f"+{float(by[(change,split)]['delta_percent_vs_baseline']):.2f}%",10.4,"#111111",ha="right")
    put(ax,122,113,"19-profile coverage",10.5,"#111111","bold")
    rule(ax,110,122,185)
    groups=["H01 store", "H02/H03 literals: 1/2 models", "H04/H05 fixed: greedy/lazy", "H06/H07 global Huff: greedy/lazy", "H08/H09 boundary Huff: greedy/lazy", "H10 dense; H11/H12 chain 8/128", "H13/H14/H15 history 8/128/1,024 KiB", "H16 minimum match 4", "H17/H18/H19 lazy removals: see left"]
    y=105
    for group in groups:
        y=para(ax,122,y,group,63,9.6,"#111111")-1.1
    DRAWN_IDS.update(r["id"] for r in hg["methods"])
    put(ax,7,59,"All six removals exceed 1% on DEV → retain them.",10.4,"#111111","bold")
    para(ax,7,52,"Using two boundary literal models saves 1,250 body B but adds 1,424 header B: +174 B complete output on validation text → reject.",108,10,"#111111")
    rule(ax,38)
    put(ax,7,34,"Selected VAL: text 315,040 B; general 209,341 B (31.61% / 43.47% of input).",10.7,"#111111","bold")
    para(ax,7,27,"Deeper search, larger history and minimum-match 4 were tested around greedy parsing, not fully crossed with lazy. Validation is reused; the selection objective is non-stress DEV TEXT.",178,9.8,"#444444")
    put(ax,7,16,"4,556 lossless trials; 2,048 fresh checks; 0 codec failures. 3,600.007 active seconds, interrupted/resumed.",9.5,"#444444")
    put(ax,7,11,"794 extra trials cover 114 known-source regions; one deadline interruption has no measured result.",9.3,"#444444")
    slide_links(ax,"../homegrown/results/hour_run/matrix_bytes.csv","../homegrown/ALGORITHM.md")
    return fig


def page_streams(common, sc, snapshot):
    complete=sc["metadata"].get("status") in {"completed","completed_with_failures"}
    successes=[r for r in sc["rows"] if good(r)]
    byname={r["identifier"]:r for r in sc["methods"]}
    scores=sc["selection"].get("development_scores",{})
    baseline=scores["legacy_selected"]["encoded_bytes"]
    dev=lambda name:scores[name]["encoded_bytes"]
    effect=lambda name,base="legacy_selected":f"{pct(dev(name),dev(base)):+.2f}%"
    interruptions=len(sc["process_interruption_records"])
    subtitle=f"{'Completed' if complete else 'Running'}: {len(successes):,} lossless trials; {len({(r['path'],r['variant']) for r in successes}):,} fresh decoders; {len(sc['rows'])-len(successes)} codec errors."
    if interruptions: subtitle+=f" {interruptions} process interruption{'s' if interruptions != 1 else ''}."
    fig,ax=slide(3,"Stream tests: small text gains, general-data tradeoffs",subtitle)
    put(ax,7,122,"29 × 66; S01/S02 timed ×3. DEV: 12 non-stress text inputs / 569,525 B; +Δ = larger full output.",10)
    put(ax,7,115,"Fixed parse: initial 20, DEV Δ versus S01",10.5,"#111111","bold")
    put(ax,126,115,"Exploration: DEV Δ versus S04",10.5,"#111111","bold")
    rule(ax,112)
    put(ax,7,109,"Layout",10,"#111111","bold")
    for x,coder in ((49,"Huffman"),(78,"Arithmetic"),(108,"rANS")):
        put(ax,x,109,coder,9.6,"#111111",ha="center")
    for i,layout in enumerate(("combined","split","sequence")):
        y=103-i*6
        put(ax,7,y,layout,10,"#111111")
        for x,coder in ((49,"huffman"),(78,"arithmetic"),(108,"rans")):
            name=f"{layout}_{coder}"
            put(ax,x,y,f"{byname[name]['id']} {effect(name)}",9.5,"#111111",ha="center")
    put(ax,7,84,"One-field Δ versus S02; other fields keep Huffman",10,"#111111","bold")
    for i,field in enumerate(("token","literal","dist_slot")):
        y=78-i*5.5
        put(ax,7,y,field,10,"#111111")
        for x,coder in ((78,"arithmetic"),(108,"rans")):
            name=f"combined_only_{field}_{coder}"
            put(ax,x,y,f"{byname[name]['id']} {effect(name,'combined_huffman')}",9.6,"#111111",ha="center")
    put(ax,7,60,f"Adaptive literals: S04→S17 {effect('combined_rans_literal_adaptive0','combined_rans')}; S17→S18 (16ctx) {effect('combined_rans_literal_adaptive16','combined_rans_literal_adaptive0')}",9.7,"#111111")
    put(ax,7,54,f"Sequence low bits vs S09/S10: S19 {effect('sequence_all_arithmetic','sequence_arithmetic')}; S20 {effect('sequence_all_rans','sequence_rans')}",9.7,"#111111")
    explore_labels=("gamma models","Huffman header","both changes","flat bits: arith.","flat bits: rANS","positions: raw","positions: arith.","positions: rANS","coder auto-choice")
    for i,(change,label) in enumerate(zip(EXPLORE,explore_labels)):
        item=next(r for r in sc["methods"] if r.get("change")==change and r["identifier"].startswith("explore"))
        y=108-i*5.6
        put(ax,126,y,f"{item['id']} {label}",9.5,"#111111")
        put(ax,185,y,effect(item["identifier"],"combined_rans"),9.5,"#111111",ha="right")
    put(ax,126,54,"Final control: S02 (existing ID).",9.3,"#444444")
    DRAWN_IDS.update(r["id"] for r in sc["methods"])
    best=min(scores,key=lambda name:scores[name]["encoded_bytes"])
    put(ax,7,47,f"DEV: S18 {dev(best):,} B vs S01 {baseline:,} B; saves 0.470%. Keep S01 (1% simplicity rule).",10.4,"#111111","bold")
    text=totals(successes);general=totals(successes,family="general")
    put(ax,7,38,"Validation tradeoff (reused data)",10.2,"#111111","bold")
    put(ax,121,38,"Text: 16 inputs",10.2,"#111111","bold",ha="right")
    put(ax,185,38,"General: 8 (secondary)",10.2,"#111111","bold",ha="right")
    rule(ax,35)
    for i,(name,label) in enumerate((("legacy_selected","S01 frozen legacy"),("combined_rans_literal_adaptive16","S18 adaptive 16 literal contexts"),("explore_low_position_arithmetic","S27 arithmetic by low-bit position"))):
        y=32-i*6
        put(ax,7,y,label,10,"#111111")
        for values,x in ((text,121),(general,185)):
            suffix="" if name=="legacy_selected" else f" ({pct(values[name],values['legacy_selected']):+.2f}%)"
            put(ax,x,y,f"{values[name]:,} B"+suffix,10,"#111111",ha="right")
    plane="explore_low_position_arithmetic"; flat="explore_low_flat_arithmetic"
    put(ax,7,12,f"Position vs flat arithmetic: text {text[plane]-text[flat]:+,} B; general {general[plane]-general[flat]:+,} B. Reused validation.",9.3,"#444444")
    slide_links(ax,"../stream_coding/results/main/matrix_bytes.csv","../stream_coding/FORMAT.md")
    return fig


def data_grid(ax, headers, rows, widths, y=115, size=10, min_height=5.4, x=7, row_gap=.5):
    """Simple ruled table, wrapping cells by actual font metrics."""
    positions=[x]
    for width in widths[:-1]: positions.append(positions[-1]+width)
    header_bottom=y
    for pos,width,header in zip(positions,widths,headers):
        header_bottom=min(header_bottom,para(ax,pos,y,str(header),width-2,size,"#111111","bold"))
    rule(ax,header_bottom-1,x,x+sum(widths)); y=header_bottom-3
    for row in rows:
        bottom=y
        for pos,width,cell in zip(positions,widths,row):
            bottom=min(bottom,para(ax,pos,y,str(cell),width-2,size,"#111111"))
        y=min(y-min_height,bottom-row_gap)
    return y


def deck_slide(number,title,subtitle):
    fig,ax=slide(number,title,"")
    para(ax,7,129,subtitle,178,10.4,"#111111")
    return fig,ax


def report_metrics(rows,name,key="variant"):
    result=[]
    for split,family in (("dev","text"),("dev","general"),("holdout","text"),("holdout","general")):
        result.append(totals(rows,key,split,family)[name])
    sample=[r for r in rows if good(r) and r[key]==name and r["size_class"]=="sample_65728"]
    result.append(max(float(r.get("combined_ms_max",r.get("combined_ms"))) for r in sample))
    return result


def registry_rows(methods,rows,labels,key="variant"):
    result=[]
    for item in methods:
        values=report_metrics(rows,item["identifier"],key)
        result.append([item["id"]+" "+labels[item["identifier"]],*[f"{v:,}" for v in values[:4]],f"{values[4]:.1f}" if values[4] >= .1 else "<0.1"])
        DRAWN_IDS.add(item["id"])
    return result


def paired_rows(source, pairs, key="variant", include_dev_general=False):
    cohorts=[totals(source,key,s,f) for s,f in (("dev","text"),("holdout","text"),("holdout","general"))]
    return [[label,*[f"{pct(c[candidate],c[parent]):+.2f}%" for c in cohorts]] for label,candidate,parent in pairs]


def expanded_pages(common,lib,hg,sc,snapshot):
    pages=[]
    terms = {item["before"]: item for item in read_json("experiments/handoff/terms_slides.json")}
    def begin(title,subtitle):
        if title in terms:
            item = terms[title]
            fig, ax = deck_slide(len(pages)+1,item["title"],item["subtitle"])
            data_grid(ax,["Term","Short explanation","Tested parameters"],item["rows"],
                      [36,88,54],y=116,size=11,min_height=9,row_gap=3)
            finish(fig,item["slug"],"test_inventory.csv",item["guide"])
        return deck_slide(len(pages)+1,title,subtitle)
    def finish(fig,slug,primary,guide):
        slide_links(fig.axes[0],primary,guide)
        pages.append((fig,f"page_{len(pages)+1:02d}_{slug}"))
    def note(ax,y,text):
        return para(ax,7,y,text,178,11.4)
    def matrix(ax,methods,rows,labels,key="variant",y=116):
        return data_grid(ax,["ID / tested setting","D text","D gen.","V text","V gen.","Max ms"],registry_rows(methods,rows,labels,key),[78,20,20,20,20,20],y=y,size=10.5,min_height=7)
    def controls(ax,pairs,rows,key="variant",y=116):
        return data_grid(ax,["Control → changed setting","D text","V text","V general"],paired_rows(rows,pairs,key),[91,29,29,29],y=y,size=11,min_height=7)
    # Definitions precede all abbreviated column headings.
    fig,ax=begin("How to read the experiments", "63 tested profiles across library, homegrown and separate-stream studies.")
    note(ax,117,"D / DEV = development: choose settings. V / VAL = validation: evaluate frozen settings.")
    data_grid(ax,["Non-stress cohort","Inputs / source groups","Original bytes"],
        [["D text (selection in studies 2/3)","12 / 11","569,525"],["D general","8 / 8","498,336"],["V text","16 / 16","996,615"],["V general","8 / 8","481,600"]],[79,64,35],y=99,size=11,min_height=8)
    note(ax,55,"All sizes include headers, models, framing, states and padding. Smaller is better; +Δ means larger output. Ratios = encoded / original bytes.")
    note(ax,33,"Totals count each input once. Repeats measure timing and determinism. Max ms = worst encode + decode on 65,728-byte inputs; the time gate is 5,000 ms.")
    finish(fig,"reading_guide","tested_inputs.csv","../text_general/protocol.json")
    fig,ax=begin("Ideas tested: the experiment roadmap", "Simplified conceptual flow; the following matrices give exact configurations and controls.")
    def box(x,y,w,h,title,body):
        panel(ax,x,y,w,h,title,fill="#F3F5FC")
        para(ax,x+4,y+h-14,body,w-8,11)
    def arrow(a,b):
        ax.add_patch(FancyArrowPatch(a,b,arrowstyle="-|>",mutation_scale=13,lw=1.3,color=BLUE))
    box(7,88,54,30,"1. Baseline codecs","Existing codecs, levels, delta filters, selector branches")
    box(69,88,54,30,"2. Our codec","Repeated strings → matches; remaining bytes → literals")
    box(131,88,54,30,"3. Split streams","Token, literal, distance and low-bit streams")
    arrow((61,103),(69,103)); arrow((123,103),(131,103))
    box(7,40,54,35,"Remove a feature","Lazy parsing, search depth, history size, Huffman and compact tables")
    box(69,40,54,35,"Try stream coders","Huffman / arithmetic / rANS; layouts; literal contexts")
    box(131,40,54,35,"Count every byte","Model/header coding, low-bit coding, automatic per-stream choice")
    arrow((96,88),(34,75)); arrow((158,88),(96,75)); arrow((158,88),(158,75))
    note(ax,29,"For every change: compare with its parent → count complete output → verify decoding → keep only justified complexity.")
    finish(fig,"ideas_flowchart","test_inventory.csv","../homegrown/ALGORITHM.md")
    labels={"store":"store (one tag + bytes)","deflate6":"DEFLATE level 6, raw, window 32 KiB","deflate9":"DEFLATE level 9, raw, window 32 KiB",
            "bzip2_9":"bzip2 level 9","lzma2_fast":"LZMA2 preset 3, dictionary 1 MiB, raw","lzma2":"LZMA2 preset 6, dictionary 1 MiB, raw",
            "lzma2_dict8m":"LZMA2 preset 6, dictionary 8 MiB, raw","xz_lzma2":"LZMA2 preset 6 / 1 MiB, XZ + CRC64",
            "brotli5":"Brotli quality 5, window 1 MiB, generic","brotli9":"Brotli quality 9, window 1 MiB, generic","brotli11":"Brotli quality 11, window 1 MiB, generic",
            "delta1_lzma2":"Delta distance 1 → L06 settings","delta4_lzma2":"Delta distance 4 → L06 settings",
            "recommended":"Selector: store + Brotli11 + LZMA2","text_only":"Selector: store + Brotli11"}
    fig,ax=begin("Library matrix 1/2: store, DEFLATE and LZMA", "Complete bytes for each cohort; every profile ran on 66 inputs × 3 repeats.")
    matrix(ax,lib["methods"][:8],lib["rows"],labels,"method")
    note(ax,36,"Read across a row to compare text and general data. Read down a column to compare settings on exactly the same inputs.")
    finish(fig,"library_1","../text_general/results/matrix_bytes.csv","../text_general/ALGORITHMS.md")
    fig,ax=begin("Library matrix 2/2: Brotli, filters and selectors", "Selectors time all attempted encoders and return the smallest tagged output.")
    matrix(ax,lib["methods"][8:],lib["rows"],labels,"method")
    note(ax,42,"Selection gave equal weight to D text/general ratios. Adding LZMA2 improved that balanced score by 1.1635%, so the general selector retained it.")
    note(ax,23,"On V: the extra branch saves 0 text bytes and 2,727 general bytes. The text-only removal was a later supplementary test.")
    finish(fig,"library_2","../text_general/results/matrix_bytes.csv","../text_general/selection.json")
    libpairs=[("L02 → L03: DEFLATE 6 → 9","deflate9","deflate6"),("L05 → L06: faster → normal parsing","lzma2","lzma2_fast"),
        ("L06 → L07: dictionary 1 → 8 MiB","lzma2_dict8m","lzma2"),("L06 → L08: add XZ framing","xz_lzma2","lzma2"),
        ("L09 → L10: Brotli 5 → 9","brotli9","brotli5"),("L10 → L11: Brotli 9 → 11","brotli11","brotli9"),
        ("L06 → L12: add delta-1","delta1_lzma2","lzma2"),("L06 → L13: add delta-4","delta4_lzma2","lzma2"),
        ("L15 → L14: add LZMA2 selector branch","recommended","text_only")]
    fig,ax=begin("Library controls: what helped?", "Matched changes in complete output. Negative = smaller; positive = larger.")
    controls(ax,libpairs,lib["rows"],"method")
    note(ax,36,"Delta filters and the larger dictionary were dropped. XZ framing adds 926 validation-text bytes.")
    note(ax,20,"LLM compression was deferred: it was not measured or shown inferior.")
    finish(fig,"library_controls","../text_general/results/ablations.csv","../text_general/selection.json")
    hlabels={"store":"raw store; other mechanisms off","huff_only":"literal Huffman only; one compact model","huff_boundary":"literal Huffman only; two compact models",
      "lz_fixed":"greedy LZ + fixed codes; compact off","lz_fixed_lazy":"lazy LZ + fixed codes; compact off","lz_huff":"default H06","lz_huff_lazy":"H06 + one-byte lazy parsing (selected)",
      "lz_huff_boundary":"H06 + two boundary literal models","lz_huff_boundary_lazy":"H07 + two boundary literal models","lz_huff_dense":"H06: compact tables → dense","lz_huff_chain8":"H06: chain 32 → 8","lz_huff_chain128":"H06: chain 32 → 128","lz_huff_window8k":"H06: history 32 → 8 KiB","lz_huff_window128k":"H06: history 32 → 128 KiB","lz_huff_window1m":"H06: history 32 → 1,024 KiB","lz_huff_min4":"H06: minimum match 3 → 4","prune0_shallower_search":"H07: chain 32 → 8","prune0_smaller_window":"H07: history 32 → 8 KiB","prune0_without_compact_header":"H07: compact tables → dense"}
    fig,ax=begin("Homegrown matrix 1/2: build the baseline", "H06 default: greedy LZ + global Huffman; history 32 KiB, chain 32, matches 3–258.")
    matrix(ax,hg["methods"][:10],hg["core"],hlabels)
    note(ax,27,"Compact model tables and raw fallback are on by default. H07 adds one-byte lazy parsing and is the selected profile.")
    finish(fig,"homegrown_1","../homegrown/results/hour_run/matrix_bytes.csv","../homegrown/results/hour_run/configs.json")
    fig,ax=begin("Homegrown matrix 2/2: search and removals", "H11–H16 change greedy H06. H17–H19 remove features from selected lazy H07.")
    matrix(ax,hg["methods"][10:],hg["core"],hlabels)
    note(ax,34,"Each profile: 66 inputs × 3 repeats. Boundary models use start/previous whitespace versus other; whitespace = TAB, LF, CR or space.")
    finish(fig,"homegrown_2","../homegrown/results/hour_run/matrix_bytes.csv","../homegrown/results/hour_run/configs.json")
    hpairs=[("H07 → H02: remove LZ","huff_only","lz_huff_lazy"),("H07 → H06: remove lazy parsing","lz_huff","lz_huff_lazy"),
      ("H07 → H17: chain 32 → 8","prune0_shallower_search","lz_huff_lazy"),("H07 → H18: history 32 → 8 KiB","prune0_smaller_window","lz_huff_lazy"),
      ("H07 → H05: entropy package → fixed","lz_fixed_lazy","lz_huff_lazy"),("H07 → H19: compact → dense tables","prune0_without_compact_header","lz_huff_lazy")]
    fig,ax=begin("Six removals justify the selected features", "Each comparison starts from selected H07. All six exceed the 1% D-text allowance.")
    controls(ax,hpairs,hg["core"])
    note(ax,53,"Retain LZ, lazy parsing, chain 32, 32 KiB history, the Huffman package and compact tables: removing each worsens the primary objective.")
    note(ax,32,"Adding two boundary models (H07 → H09) saved 1,250 payload bytes but added 1,424 header bytes on V text: 174 bytes worse overall. Reject.")
    finish(fig,"homegrown_removals","../homegrown/results/hour_run/ablations.csv","../homegrown/results/hour_run/selection.json")
    gpairs=[("H06 → H08: add boundary context","lz_huff_boundary","lz_huff"),("H06 → H10: compact → dense tables","lz_huff_dense","lz_huff"),
      ("H06 → H11: chain 32 → 8","lz_huff_chain8","lz_huff"),("H06 → H12: chain 32 → 128","lz_huff_chain128","lz_huff"),("H06 → H13: history 32 → 8 KiB","lz_huff_window8k","lz_huff"),
      ("H06 → H14: history 32 → 128 KiB","lz_huff_window128k","lz_huff"),("H06 → H15: history 32 → 1 MiB","lz_huff_window1m","lz_huff"),
      ("H06 → H16: minimum match 3 → 4","lz_huff_min4","lz_huff")]
    fig,ax=begin("Greedy controls: useful, but a different parent", "These eight comparisons start from H06, without lazy parsing.")
    controls(ax,gpairs,hg["core"])
    note(ax,38,"Deeper search, larger windows and minimum match 4 were not crossed with lazy parsing. These tests do not establish their effects on final H07.")
    finish(fig,"homegrown_greedy","../homegrown/results/hour_run/ablations.csv","../homegrown/results/hour_run/selection.json")
    fig,ax=begin("The one-hour run: measured coverage", "3,600.007 active seconds across resumed sessions; not an uninterrupted calendar hour.")
    data_grid(ax,["Work","Coverage"],[["Core","19 × 66 × 3 = 3,762 trials"],["Extension pool","631 available; 114 known-source regions reached"],["Extensions","794 trials: 113 full 7-profile sets + one set of 3"],["Total / fresh decoders","4,556 successes / 2,048 distinct pairs"],["Deadline attempt","1 unfinished attempt excluded; not a codec failure"]],[60,118],y=116,size=11,min_height=7)
    selected_core={r["path"]:r for r in hg["core"] if good(r) and r["variant"]=="lz_huff_lazy"}
    random_example=[r for r in selected_core.values() if r["family"]=="edge" and r["size_class"]=="stress_1mib"]
    rawrows=[]
    for label,rr in (("All 66 core inputs",list(selected_core.values())),("Example: 1 MiB random",random_example)):
        native=sum(int(r["native_bytes"]) for r in rr);returned=sum(int(r["encoded_bytes"]) for r in rr)
        rawrows.append([label,f"{native:,}",f"{returned:,}",f"{native-returned:,}",str(sum(str(r["stored"]).lower()=="true" for r in rr))])
    data_grid(ax,["Raw fallback","Native B","Returned B","Saved B","Cases"],rawrows,[53,34,34,33,24],y=65,size=10.7,min_height=7)
    note(ax,38,"Pilot: 16 profiles × Alice/lcet10 (65,728 B) and Bible (1 MiB) = 48 measurements. H07: 24,552 / 23,502 / 286,761 B. Pilot costs did not select the winner.")
    finish(fig,"hour_coverage","../homegrown/results/hour_run/test_matrix.xlsx","../homegrown/README.md")
    slabels={"legacy_selected":"legacy H07 complete format (reference)","combined_huffman":"combined / Huffman (separate framing)","combined_arithmetic":"combined / arithmetic","combined_rans":"combined / rANS","split_huffman":"split kind/length / Huffman","split_arithmetic":"split kind/length / arithmetic","split_rans":"split kind/length / rANS","sequence_huffman":"literal-run sequence / Huffman","sequence_arithmetic":"literal-run sequence / arithmetic","sequence_rans":"literal-run sequence / rANS","combined_only_token_arithmetic":"S02: only token → arithmetic","combined_only_literal_arithmetic":"S02: only literal → arithmetic","combined_only_dist_slot_arithmetic":"S02: only distance slot → arithmetic","combined_only_token_rans":"S02: only token → rANS","combined_only_literal_rans":"S02: only literal → rANS","combined_only_dist_slot_rans":"S02: only distance slot → rANS","combined_rans_literal_adaptive0":"S04: literals → adaptive global","combined_rans_literal_adaptive16":"S04: literals → adaptive 16-context","sequence_all_arithmetic":"S09: also arithmetic-code run/distance low bits","sequence_all_rans":"S10: also rANS-code run/distance low bits"}
    fig,ax=begin("Stream matrix 1/2: layouts and coders", "Keep the H07 matches fixed. Change the organization and coding of the resulting fields.")
    matrix(ax,sc["methods"][:10],sc["rows"],slabels)
    note(ax,26,"Default: combined layout, Huffman main fields, flat raw low bits, RLE-varint model tables and plain header. S01/S02 ×3 repeats; others ×1, all 66 inputs.")
    finish(fig,"streams_layouts","../stream_coding/results/main/matrix_bytes.csv","../stream_coding/FORMAT.md")
    fig,ax=begin("Stream matrix 2/2: individual fields and context", "S11–S16 replace one Huffman field. S17–S18 test adaptive literal coding.")
    matrix(ax,sc["methods"][10:20],sc["rows"],slabels)
    note(ax,26,"Arith/rANS total = 4,096. Adaptive: global / 16 prior-literal buckets; local weight 4, Laplace 1, rescale 32,768; no literal model sent. Distinct from boundary models.")
    finish(fig,"streams_fields","../stream_coding/results/main/matrix_bytes.csv","../stream_coding/ADAPTIVE.md")
    xlabels={"explore_model_gamma":"RLE-varint models → gamma runs","explore_header_huffman":"Huffman-code the entire internal header","explore_model_gamma_header_huffman":"Gamma models + Huffman header","explore_low_flat_arithmetic":"Flat low bits: raw → arithmetic","explore_low_flat_rans":"Flat low bits: raw → rANS","explore_low_position_raw":"Low bits: flat → bit-position streams, raw","explore_low_position_arithmetic":"Bit-position low bits + arithmetic","explore_low_position_rans":"Bit-position low bits + rANS","explore_per_stream_auto":"Try raw / Huffman / arithmetic / rANS per stream"}
    fig,ax=begin("Nine more controls: headers and low bits", "All S21–S29 start from S04 (combined rANS). Matches stay fixed.")
    matrix(ax,sc["methods"][20:],sc["rows"],xlabels)
    note(ax,31,"Automatic stream choice tries raw, Huffman, arithmetic and rANS. Every attempt is timed; choosing the smallest local stream need not minimize a jointly coded header.")
    finish(fig,"streams_exploration","../stream_coding/results/main/matrix_bytes.csv","../stream_coding/results/main/configs.json")
    fig,ax=begin("Smaller payloads can lose to metadata", "Validation text: actual on-wire header + body = complete output.")
    wire=[]
    for name,label in (("combined_huffman","S02 Huffman"),("combined_arithmetic","S03 arithmetic"),("combined_rans","S04 rANS"),("combined_rans_literal_adaptive16","S18 adaptive16"),("explore_model_gamma","S21 gamma"),("explore_header_huffman","S22 coded header")):
        rr={r["path"]:r for r in sc["rows"] if good(r) and r["variant"]==name and r["split"]=="holdout" and r["family"]=="text" and r["size_class"]!="stress_1mib"}
        wire.append([label,*[f"{sum(int(r[k]) for r in rr.values()):,}" for k in ("native_header_bytes","native_body_bytes","encoded_bytes")]])
    data_grid(ax,["Profile","Header B","Body B","Complete B"],wire,[80,34,32,32],y=116,size=11,min_height=7)
    note(ax,60,"rANS vs Huffman: save 1,352 body bytes, add 387 header bytes → save 965 bytes overall. Do not add raw model diagnostics again under a compressed header.")
    pilot=[]
    for fragment,label in (("alice29","Alice"),("lcet10","lcet10")):
        chosen=[r for r in sc["pilot"]["measurements"] if fragment in r["path"]]
        pilot.append([label,*[f"{next(r['bytes'] for r in chosen if r['variant']==name):,}" for name in ("legacy_selected","combined_huffman","combined_rans","combined_rans_literal_adaptive16")]])
    put(ax,7,39,"Pre-run pilot: 20 profiles × 2 D samples = 40 measurements",11,INK,"bold")
    data_grid(ax,["65,728 B input","Legacy","Sep. Huff.","rANS","Adaptive16"],pilot,[42,34,34,34,34],y=31,size=10.7,min_height=6)
    finish(fig,"metadata_pilot","../stream_coding/results/main/header_accounting.csv","../stream_coding/pilot.json")
    spairs=[("S02 → S11: token Huffman → arithmetic","combined_only_token_arithmetic","combined_huffman"),("S02 → S12: literal Huffman → arithmetic","combined_only_literal_arithmetic","combined_huffman"),("S02 → S13: distance Huffman → arithmetic","combined_only_dist_slot_arithmetic","combined_huffman"),("S02 → S14: token Huffman → rANS","combined_only_token_rans","combined_huffman"),("S02 → S15: literal Huffman → rANS","combined_only_literal_rans","combined_huffman"),("S02 → S16: distance Huffman → rANS","combined_only_dist_slot_rans","combined_huffman"),("S04 → S17: static → adaptive global literals","combined_rans_literal_adaptive0","combined_rans"),("S17 → S18: global → 16 literal contexts","combined_rans_literal_adaptive16","combined_rans_literal_adaptive0"),("S09 → S19: also code sequence low bits","sequence_all_arithmetic","sequence_arithmetic"),("S10 → S20: also code sequence low bits","sequence_all_rans","sequence_rans"),("S24 → S27: flat → bit-position arithmetic","explore_low_position_arithmetic","explore_low_flat_arithmetic")]
    fig,ax=begin("Stream controls: one change at a time", "The named parent matters. Values are changes in complete bytes, not payload alone.")
    controls(ax,spairs,sc["rows"])
    note(ax,22,"The pilot suggested limited static-coder gains, motivating context and metadata tests. Final decisions use full development cohorts.")
    finish(fig,"stream_controls","../stream_coding/results/main/ablations.csv","../stream_coding/results/main/selection.json")
    fig,ax=begin("Final choice: keep the simpler text profile", "Select on non-stress D text; within 1% of best, prefer simpler settings that pass the time gate.")
    note(ax,116,"Best D text: S18 = 175,733 B. Legacy S01 = 176,563 B. Saving = 830 B (0.470%) → keep S01 under the 1% rule.")
    vt=totals(sc["rows"]);vg=totals(sc["rows"],family="general")
    tr=[]
    for name,label in (("legacy_selected","S01 frozen legacy"),("combined_rans_literal_adaptive16","S18 adaptive16 literals"),("explore_model_gamma","S21 gamma models"),("explore_low_position_arithmetic","S27 bit-position arithmetic"),("explore_per_stream_auto","S29 per-stream auto")):
        tr.append([label,f"{vt[name]:,}",f"{pct(vt[name],vt['legacy_selected']):+.2f}%",f"{vg[name]:,}",f"{pct(vg[name],vg['legacy_selected']):+.2f}%"])
    data_grid(ax,["Validation profile","Text B","Δ vs S01","General B","Δ vs S01"],tr,[67,29,27,29,26],y=96,size=11,min_height=8)
    note(ax,43,"General-data improvements are real but secondary to this selection objective. A different objective could choose a different profile.")
    note(ax,25,"Final direct family: S01 and existing S02. No new stream feature retained; conditional raw/context/menu removals were not triggered.")
    finish(fig,"selection","../stream_coding/results/main/selection.json","../stream_coding/README.md")
    fig,ax=begin("Course inputs and corpus coverage", "Course inputs were not used to tune settings; original MAT-prefix bytes were preserved.")
    course=[]
    sources=[(lib["rows"],"method","text_only"),(lib["rows"],"method","recommended"),(hg["core"],"variant","lz_huff_lazy"),(sc["rows"],"variant","combined_rans_literal_adaptive16"),(sc["rows"],"variant","explore_low_position_arithmetic")]
    for i in range(1,5):
        vals=[]
        for rr,key,name in sources:
            v=next(r for r in rr if good(r) and r[key]==name and r["path"].endswith(f"Samp{i}.bin")); vals.append(f"{int(v['encoded_bytes']):,}")
        course.append([f"Samp{i} (65,728 B)",*vals])
    data_grid(ax,["Course input","L15 text","L14 gen.","H07=S01","S18","S27"],course,[49,26,27,28,24,24],y=116,size=11,min_height=8)
    note(ax,70,"Core: 66 inputs / 54 known source groups: 33 D, 29 V, 4 course. Sizes: 43 × 65,728 B, 12 smaller, 11 × 1 MiB. Stress and edge cases are outside the primary objective.")
    note(ax,45,"54 downloaded originals: Canterbury 11, Calgary 18, artificial 4, large 3, misc 1, Silesia 12; enwik8, text8, Pizza & Chili pitches, proteins, world-leaders: one each.")
    note(ax,21,"Derived: 590 regions ≤1 MiB + 120 sample slices. Exact origins, offsets, hashes and observed coverage are linked below.")
    finish(fig,"course_corpus","tested_inputs.csv","input_coverage.json")
    fig,ax=begin("Timing: sample gate versus stress tests", "Sequential worker; input I/O excluded. Fresh-process startup/decode recorded separately.")
    timed=[]
    for rr,key,name,label in ((lib["rows"],"method","text_only","L15 text selector"),(lib["rows"],"method","recommended","L14 general selector"),(hg["core"],"variant","lz_huff_lazy","H07 hour selection"),(sc["rows"],"variant","legacy_selected","S01 follow-up legacy")):
        values=[]
        for size in ("sample_65728","stress_1mib"):
            values.append(max(float(r["combined_ms"]) for r in rr if good(r) and r[key]==name and r["size_class"]==size))
        timed.append([label,f"{values[0]:.3f}",f"{values[1]:.3f}","66 × 3"])
    data_grid(ax,["Observed maximum","65,728 B: ms","1 MiB: ms","Repeats"],timed,[75,36,36,31],y=116,size=11,min_height=8)
    note(ax,70,"The 5,000 ms gate applies only to 65,728-byte samples. S01's 5,020.410 ms stress result is not a sample-gate failure. H07/S01 outputs are identical; timings do not establish a speedup.")
    note(ax,43,"Timed: native encode + raw choice + returned decode. Native/fresh checks are outside this timing. Raw fallback = one tag + exact input, bounding expansion to one byte.")
    note(ax,20,"CPython 3.12.3 / Core Ultra 7 155H / WSL2; no CPU isolation. Stream study: 2,248.977 active seconds, 5 segments, 1 interruption; gaps/uncommitted work excluded.")
    finish(fig,"timing","../stream_coding/results/main/metadata.json","../homegrown/README.md")
    fig,ax=begin("Verification: what actually completed", "9,704 successful main trials. Implementation checks are separate from compression comparisons.")
    data_grid(ax,["Study / checks","Recorded evidence"],[
      ["Library","2,970 successes / 990 fresh. Both selectors: 76 property + 66 matrix inputs; 284 fresh; 4 API checks."],
      ["Homegrown","4,556 successes / 2,048 fresh; 1 excluded deadline attempt. Preflight: 144 native + 144 returned, 39 rejects, 32 fresh. Wrapper: 66 core + 30 boundary, 97 fresh incl. CLI."],
      ["Streams","2,178 successes / 1,914 fresh. Integration: 232 native + 232 returned + 232 determinism, 61 fresh, 448 rejects, 8 model vectors, 3 large cases."],
      ["Arithmetic / rANS","Arithmetic: 12 fixtures, 399 checks, 306 rejects. rANS: 41 fixtures, 40 rejects, independent encode/decode oracles."],
      ["Adaptive / layouts","Adaptive: 16 fixtures, 321,062 checks, 450 rejects. Layouts (documented): 278 round trips, 44 rejects."]],[40,138],y=116,size=11,min_height=9,row_gap=3)
    note(ax,24,"These finite checks support the recorded results; they do not prove exhaustive correctness or universal speed.")
    finish(fig,"verification","../stream_coding/results/main/audit_results.json","../homegrown/CORRECTNESS.md")
    fig,ax=begin("Handoff: conclusions, limits and evidence", "63 profiles, 252 cohort totals and 63 sample-time maxima; every tested configuration remains included.")
    note(ax,116,"Keep the six justified homegrown features. Stream coding helps some outputs, but the declared text objective keeps legacy. The 1% allowance is an engineering policy, not a significance test.")
    note(ax,92,"Limits: validation is reused; extensions are known-source regions. Duplicate sources and enwik8/text8 are grouped. Only tested interactions are supported. Arithmetic/rANS quantize models; Huffman uses original counts.")
    data_grid(ax,["Find the detail","Evidence"],[["Inputs and coverage","tested_inputs.csv; input_coverage.json"],["Settings and paired parents","test_inventory.csv; configs / selection JSON"],["Per-file sizes and trial times","Study matrix/trials CSVs; test_matrix.xlsx"],["Component costs / frozen code","components / header_accounting; metadata / audits"]],[66,112],y=64,size=11,min_height=8)
    put(ax,7,22,"Rebuild: python3 experiments/handoff/build_handoff.py",11,INK,"bold")
    para(ax,7,15,"Reports: homegrown/summarize.py; stream_coding/report.py --workbook. Raw trial rows remain linked; see each README for commands and limits.",178,10.3)
    finish(fig,"evidence_limits","source_index.md","../stream_coding/README.md")
    return pages

def indexes(output, inventory, common, library, homegrown, stream, snapshot):
    extra_sources = [
        "compression_project_guidelines.pdf", "data/benchmarks/sources.json", "data/benchmarks/README.md",
        "experiments/text_general/protocol.json", "experiments/text_general/README.md", "experiments/text_general/ALGORITHMS.md",
        "experiments/text_general/results/matrix_bytes.csv", "experiments/text_general/results/cohorts.csv",
        "experiments/homegrown/README.md", "experiments/homegrown/ALGORITHM.md", "experiments/homegrown/CORRECTNESS.md",
        "experiments/homegrown/core_datasets.csv", "experiments/homegrown/extension_datasets.csv",
        "experiments/homegrown/results/hour_run/matrix_bytes.csv", "experiments/homegrown/results/hour_run/matrix_native_bytes.csv",
        "experiments/stream_coding/protocol.json", "experiments/stream_coding/variants.py", "experiments/stream_coding/README.md",
        "experiments/stream_coding/FORMAT.md", "experiments/stream_coding/LAYOUTS.md", "experiments/stream_coding/ARITHMETIC.md",
        "experiments/stream_coding/RANS.md", "experiments/stream_coding/ADAPTIVE.md",
        "experiments/stream_coding/results/main/core_datasets.csv", "experiments/stream_coding/results/main/trials.csv",
        "experiments/stream_coding/results/main/components.jsonl",
        "experiments/stream_coding/report.py", "experiments/stream_coding/audit_results.py",
        "experiments/handoff/tested_inputs.csv", "experiments/handoff/input_coverage.json",
        "experiments/handoff/build_input_inventory.py",
        "experiments/handoff/presentation_data_audit.json",
    ]
    for relative in extra_sources:
        if (ROOT / relative).exists():
            read_bytes(relative)
    # Include final derived tables, plots, workbook, audit output and frozen code
    # whenever present. This also supports a draft before reporting is finished.
    for path in sorted((ROOT / "experiments/stream_coding/results/main").rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts and path.suffix in {".csv", ".json", ".jsonl", ".xlsx", ".png", ".svg", ".py", ".md"}:
            read_bytes(path.relative_to(ROOT).as_posix())
    source_rows = []
    for relative, data in sorted(SNAPSHOTS.items()):
        source_rows.append({"repository_path": relative, "relative_from_handoff": os.path.relpath(ROOT / relative, output),
                            "snapshot_bytes": len(data), "snapshot_sha256": digest(data),
                            "note": "Live journal; only complete committed lines counted" if relative.endswith("stream_coding/results/main/trial_records.jsonl") else "Recorded evidence or code/documentation source"})
    with (output / "source_index.csv").open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(source_rows[0])); writer.writeheader(); writer.writerows(source_rows)
    markdown = ["# Local evidence index", "", f"Snapshot: {snapshot}. Paths are relative to this handoff directory.", "",
                "The live stream-study journal may grow after this snapshot. Its committed byte count and hash are recorded in handoff_inventory.json. No uncommitted work is counted.", "",
                "| Exact source | Purpose / snapshot bytes |", "| --- | --- |"]
    for row in source_rows:
        target = row["relative_from_handoff"]
        markdown.append(f"| [{row['repository_path']}](<{target}>) | {row['note']}; {row['snapshot_bytes']:,} B |")
    (output / "source_index.md").write_text("\n".join(markdown) + "\n")
    fields = ["id", "study", "entity_kind", "identifier", "status", "successful_trials", "successful_input_pairs",
              "attempted_inputs", "failed_attempts", "expected_core_inputs", "target_repeats", "minimum_repeats_observed",
              "maximum_repeats_observed", "parameters_json", "phase_counts_json", "source_paths_json", "parent", "change"]
    with (output / "test_inventory.csv").open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields); writer.writeheader()
        for row in inventory:
            record = {field: row.get(field) for field in fields}
            for key in ("parameters", "phase_counts", "source_paths"):
                record[key + "_json"] = json.dumps(row[key], sort_keys=True)
            writer.writerow(record)
    missing = {row["id"] for row in inventory if row["entity_kind"] in {"configuration", "selector"}} - DRAWN_IDS
    if missing:
        raise AssertionError(f"Configuration IDs missing from the presentation: {sorted(missing)}")
    journal_path = "experiments/stream_coding/results/main/trial_records.jsonl"
    result = {
        "snapshot_local": snapshot, "generated_utc": datetime.now(timezone.utc).isoformat(), "pages": PAGE_COUNT,
        "page_size": "4:3 landscape, 192 × 144 mm", "minimum_intended_font_pt": 8.5, "body_font_pt": "10.3–11.4",
        "generator_sha256": digest(Path(__file__).read_bytes()), "common_data": common,
        "configuration_count": sum(row["entity_kind"] in {"configuration", "selector"} for row in inventory),
        "inventory": inventory, "source_index": source_rows,
        "stream_snapshot": {"status": stream["metadata"].get("status"), "last_committed_phase": stream["phase"],
                            "committed_records": len(stream["rows"]), "committed_bytes": stream["committed_bytes"],
                            "committed_prefix_sha256": digest(SNAPSHOTS[journal_path][:stream["committed_bytes"]]),
                            "successful_trials": sum(good(row) for row in stream["rows"]),
                            "registered_configurations": len(stream["methods"]),
                            "process_interruption_records": stream["process_interruption_records"],
                            "selection": stream["selection"] or None},
        "planned_exploration_templates": list(EXPLORE),
        "interpretation": ["Method/control identifiers expand exactly through the matrix labels and test_inventory.csv.",
                           "COMPLETED means required successful core cells/repeats; RUNNING means partial observed coverage; PLANNED means no recorded cells.",
                           "Later validation reuses earlier data. Derived regions are not independent new source documents.",
                           "Corpus sizes and ratios count each input once; repeat trials are timing/determinism evidence.",
                           "Full metadata/padding and every attempted encoder count. Native statistics can differ from returned raw output.",
                           "The first hour used interrupted/resumed active time; the stream study is completed and finite.",
                           "Finite verification and observed time gates do not establish exhaustive correctness or universal speed."],
    }
    (output / "handoff_inventory.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=HERE)
    args = parser.parse_args()
    output = args.output_dir.resolve(); output.mkdir(parents=True, exist_ok=True)
    plt.rcParams.update({"svg.fonttype": "none", "pdf.fonttype": 42, "font.family": "DejaVu Sans"})
    common, library, homegrown, stream, inventory = gather()
    snapshot = datetime.now(timezone.utc).astimezone(ZoneInfo("Asia/Jerusalem")).strftime("%Y-%m-%d %H:%M:%S Jerusalem")
    built_pages = expanded_pages(common, library, homegrown, stream, snapshot)
    figures = [figure for figure,_ in built_pages]
    # Validate actual editable text, not merely the IDs registered by the layout.
    rendered_ids = set()
    for figure in figures:
        figure.canvas.draw()
        renderer = figure.canvas.get_renderer()
        for axes in figure.axes:
            for artist in axes.texts:
                rendered_ids.update(re.findall(r"\b[LHS]\d\d\b", artist.get_text()))
                bounds = artist.get_window_extent(renderer)
                if bounds.x0 < -1 or bounds.y0 < -1 or bounds.x1 > figure.bbox.width + 1 or bounds.y1 > figure.bbox.height + 1:
                    raise AssertionError("Text exceeds page bounds: " + artist.get_text())
    expected_ids = {row["id"] for row in inventory if row["entity_kind"] in {"configuration", "selector"}}
    if rendered_ids != expected_ids:
        raise AssertionError(f"Rendered inventory mismatch: missing={expected_ids-rendered_ids}; extra={rendered_ids-expected_ids}")
    names = tuple(name for _,name in built_pages)
    if len(figures) != PAGE_COUNT:
        raise AssertionError("Wrong number of presentation pages")
    archive = output / "archive_three_slide"
    for name in ("page_1_library", "page_2_homegrown", "page_3_streams"):
        for suffix in (".svg", ".png"):
            old = output / (name + suffix)
            if old.exists():
                archive.mkdir(exist_ok=True)
                old.replace(archive / old.name)
    for old in list(output.glob("page_*.svg")) + list(output.glob("page_*.png")):
        if old.stem not in names:
            previous = output / "archive_previous_slides"
            previous.mkdir(exist_ok=True)
            old.replace(previous / old.name)
    index_lines = ["# Editable slides and previews", "", "[Open the 27-slide PDF](compression_test_matrix_handoff.pdf)", "", "| Slide | Topic | SVG | PNG |", "| --- | --- | --- | --- |"]
    for number, (figure, name) in enumerate(built_pages, 1):
        title = figure.axes[0].texts[0].get_text()
        index_lines.append(f"| {number} | {title} | [SVG]({name}.svg) | [PNG]({name}.png) |")
    (output / "slide_index.md").write_text("\n".join(index_lines) + "\n")
    pdf = output / "compression_test_matrix_handoff.pdf"
    with PdfPages(pdf, metadata={"Title": "Compression experiments: 27-slide teammate handoff", "Author": "HUJI compression project",
                                  "Subject": "Source-driven method matrices, flow diagrams, exact accounting and live status"}) as document:
        for figure, name in zip(figures, names):
            document.savefig(figure)
            figure.savefig(output / (name + ".svg"))
            figure.savefig(output / (name + ".png"), dpi=150)
            plt.close(figure)
    result = indexes(output, inventory, common, library, homegrown, stream, snapshot)
    print(json.dumps({"pdf": str(pdf), "pages": PAGE_COUNT, "configurations": result["configuration_count"],
                      "stream_snapshot": {key: result["stream_snapshot"][key] for key in ("status", "committed_records", "registered_configurations")}}, indent=2))


if __name__ == "__main__":
    main()
