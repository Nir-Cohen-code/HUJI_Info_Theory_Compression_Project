"""Create separate contribution files instead of editing a shared registry."""
from pathlib import Path

from compression_lab.common import identifier, write_json


def scaffold(root: Path, name: str) -> Path:
    identifier(name)
    if not name.isidentifier():
        raise ValueError("Use a Python identifier for the contributor name")
    codec_path = root / "contributions" / name / "codec.py"
    manifest_path = root / "benchmarks/codecs" / (name + ".json")
    plan_path = root / "benchmarks/plans" / (name + ".json")
    if any(p.exists() for p in (codec_path, manifest_path, plan_path)):
        raise ValueError("Contribution name already exists; nothing was overwritten")
    codec_path.parent.mkdir(parents=True)
    codec_path.write_bytes((root / "compression_lab/example_codec.py").read_bytes())
    codecs = []
    for suffix, enabled in (("raw", False), ("rle", True)):
        codecs.append({"id": name+"."+suffix, "encode": "contributions."+name+".codec:encode",
                       "decode": "contributions."+name+".codec:decode", "parameters": {"use_runs": enabled},
                       "native_policy": "explicit", "mechanisms": ["selection"] + (["run_length"] if enabled else []),
                       "complexity": "Low; replace this explanation when changing the algorithm",
                       "description": "Onboarding example " + suffix + "; replace with your hypothesis",
                       "max_input_bytes": 1 << 20})
    write_json(manifest_path, {"schema_version": 1, "codecs": codecs})
    write_json(plan_path, {"schema_version": 1, "id": name, "purpose": "Demonstrate one justified feature and its removal",
                          "interpretation": "Synthetic smoke fixtures, not performance/generalization evidence",
                          "datasets": ["benchmarks/datasets/smoke.csv"], "codecs": [s["id"] for s in codecs],
                          "repeats": 1, "pairs": [{"parent": name+".raw", "candidate": name+".rle", "reason": "Does run-length coding earn its stage?"}],
                          "limits": {"cell_timeout_seconds": 30, "budget_seconds": 120,
                                     "timing_gate_ms": 5000, "timing_gate_input_bytes": 70000, "timing_gate_mode": "combined"}})
    return plan_path
