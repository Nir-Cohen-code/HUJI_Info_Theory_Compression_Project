"""Exercise the real collaborator Huffman interface without merging its branch.

This integration check exports reviewed Python sources from a fixed Git commit
to a temporary checkout, then uses the normal shared framework. No remote write
or compression library is involved. The source commit is in the frozen plan.
"""
import argparse
import csv
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from compression_lab.common import identifier, read_json, write_json
from compression_lab.report import report
from compression_lab.runner import run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ref", default="origin/collab/sagy")
    parser.add_argument("--run-id", default="sagy-interface-20261217")
    args = parser.parse_args()
    destination = ROOT / "benchmarks/runs" / identifier(args.run_id)
    if destination.exists():
        raise ValueError("Run already exists; choose another run ID")
    commit = subprocess.check_output(["git", "rev-parse", "--verify", args.ref+"^{commit}"], cwd=ROOT, text=True).strip()
    files = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", commit], cwd=ROOT, text=True).splitlines()
    files = [p for p in files if p.startswith("lib/") and p.endswith(".py") or p in ("schemes/__init__.py", "schemes/huffman.py")]
    with tempfile.TemporaryDirectory(prefix="collaborator_interface_") as temporary:
        root = Path(temporary)
        shutil.copytree(ROOT / "compression_lab", root / "compression_lab", ignore=shutil.ignore_patterns("__pycache__"))
        for name in files:
            p = root / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(subprocess.check_output(["git", "show", commit+":"+name], cwd=ROOT))
        for name in ("codecs", "datasets", "plans"):
            (root / "benchmarks" / name).mkdir(parents=True)
        shutil.copyfile(ROOT / "benchmarks/examples/sagy-huffman.json", root / "benchmarks/codecs/sagy.json")
        with (ROOT / "experiments/algorithm_matrix/datasets.csv").open(newline="") as f:
            targets = [r for r in csv.DictReader(f) if r["split"] == "target"]
        with (ROOT / "benchmarks/datasets/smoke.csv").open(newline="") as f:
            targets += list(csv.DictReader(f))
        fields = list(dict.fromkeys(k for r in targets for k in r))
        with (root / "benchmarks/datasets/compatibility.csv").open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader(); writer.writerows(targets)
        for row in targets:
            dest = root / row["path"]
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / row["path"], dest)
        plan = read_json(ROOT / "benchmarks/plans/baseline-regression.json")
        plan.update(id="sagy-interface", codecs=["sagy.huffman"], pairs=[],
                    datasets=["benchmarks/datasets/compatibility.csv"], where={},
                    purpose="Verify the existing collaborator Huffman codec works through the shared byte-only contract",
                    interpretation="Compatibility/regression, not a new winner or generalization claim. Original collaborator source commit: "+commit)
        plan_path = root / "benchmarks/plans/compatibility.json"
        write_json(plan_path, plan)
        result = run(root, plan_path, args.run_id)
        summary = report(result)
        if summary["status"] != "completed" or summary["audit"]["status"] != "passed":
            raise RuntimeError("Collaborator interface check failed: " + str(summary["audit"]))
        shutil.copytree(result, destination)
    print("Verified collaborator interface:", destination.relative_to(ROOT), "source", commit)


if __name__ == "__main__":
    main()
