"""Import the completed historical matrix without relabeling it as a new run."""
from pathlib import Path

from compression_lab.common import (
    canonical, digest, identifier, identity, read_json, repo_path, write_json,
)


def import_algorithm_matrix(root: Path, run_id: str) -> Path:
    import json
    from experiments.algorithm_matrix.variants import mechanisms

    old = root / "experiments/algorithm_matrix/results"
    meta = read_json(old / "metadata.json")
    if meta["status"] != "completed" or not meta["source_hashes_unchanged"]:
        raise ValueError("Only the completed, unchanged historical matrix can be imported")
    configs = read_json(old / "configs.json")
    menus = read_json(old / "menus.json")
    raw = (old / "trials.jsonl").read_bytes()
    original = [json.loads(line) for line in raw.splitlines()]
    if len(original) != meta["completed_trials"]:
        raise ValueError("Historical trial count differs from metadata")
    import csv
    with (old / "datasets.csv").open(newline="") as f:
        datasets = [dict(d, id=d["path"], bytes=int(d["bytes"])) for d in csv.DictReader(f)]
    source_hashes = meta["runtime_sha256"]
    for name, sha in source_hashes.items():
        if digest(repo_path(old / "code", name).read_bytes()) != sha:
            raise ValueError("Historical snapshot hash mismatch: " + name)
    env = read_json(root / "experiments/algorithm_matrix/environment.json")
    env_id = identity(env)
    codecs = {}
    rows = []
    cells = []
    for r in original:
        variant = r["variant"]
        name = "legacy." + variant.replace(":", ".")
        removed = r.get("removed", "")
        if removed:
            name += ".without." + removed
        if variant.startswith("menu:"):
            profile = menus[variant[5:]]
            retained = [n for n in profile["profiles"] if n != removed]
            stages = set().union(*(mechanisms(configs[n]) for n in retained)) | {"selection"}
            definition = {"profiles": retained, "rule": profile["rule"]}
        else:
            definition = configs[variant]
            stages = mechanisms(definition) | {"selection"}
        fingerprint = identity({"source_sha256": source_hashes, "definition": definition})
        codecs[name] = {"description": variant + (" without " + removed if removed else ""),
                        "mechanisms": sorted(stages), "complexity": "Historical; see original algorithm matrix terms",
                        "fingerprint": fingerprint, "definition": definition}
        cell = {"codec_id": name, "dataset_id": r["path"], "phase": r["phase"], "repeat": r.get("repeat", 1)}
        cell["cell_id"] = identity(cell)
        cells.append(cell)
        converted = dict(r)
        converted.update(cell, schema_version=1, run_id=run_id, codec_fingerprint=fingerprint,
                         environment_id=env_id, fresh_native_roundtrip=r.get("fresh_process_roundtrip", False),
                         fresh_returned_roundtrip=None, evidence_origin="imported historical measurement")
        # Earlier workers checked returned decoding in-process and native decoding
        # in a fresh process. Do not invent the newer fresh-returned check.
        rows.append(converted)
    pairs = []
    for name, spec in configs.items():
        parent = spec.get("parent")
        if parent and "legacy."+name in codecs and "legacy."+parent in codecs:
            pairs.append({"parent": "legacy."+parent, "candidate": "legacy."+name, "reason": spec["question"]})
    manifest = {"schema_version": 1, "kind": "legacy-import", "run_id": identifier(run_id),
                "sources": source_hashes, "codecs": codecs, "datasets": datasets, "cells": cells,
                "environment": env, "environment_id": env_id,
                "plan": {"id": "legacy-algorithm-matrix", "purpose": "Preserve and expose all 3,220 historical algorithm-matrix cells in the shared schema.",
                         "interpretation": "Historical imported evidence, not a new benchmark. Fresh-file results were validation in the original study; future reuse is regression. Only native decoding was checked in a fresh process by the old worker.",
                         "limits": {"timing_gate_mode": "combined", "timing_gate_ms": 5000, "timing_gate_input_bytes": 70000},
                         "pairs": pairs},
                "provenance": {"path": str(old.relative_to(root)), "trials_sha256": digest(raw),
                               "metadata_sha256": digest((old / "metadata.json").read_bytes()),
                               "coverage": "Cells reconstructed from the completed historical journal; consult its protocol for conditional exclusions"}}
    manifest["fingerprint"] = identity(manifest)
    out = root / "benchmarks/runs" / identifier(run_id)
    out.mkdir(parents=True, exist_ok=False)
    for name in source_hashes:
        target = out / "code" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(repo_path(old / "code", name).read_bytes())
    write_json(out / "manifest.json", manifest)
    write_json(out / "metadata.json", {"schema_version": 1, "run_id": run_id, "status": "completed",
                                      "elapsed_seconds": meta["elapsed_seconds"], "completed_cells": len(rows),
                                      "planned_cells": len(cells), "origin": "historical import; no new execution"})
    (out / "trials.jsonl").write_bytes(b"".join(canonical(r)+b"\n" for r in rows))
    return out
