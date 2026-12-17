"""python3 -m compression_lab --help"""
import argparse
import json
import sys

from compression_lab.common import ROOT, identifier, repo_path
from compression_lab.registry import load_registry, resolve_plan
from compression_lab.report import compare, report, verify


def main() -> int:
    parser = argparse.ArgumentParser(description="Shared handwritten compression matrix framework")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="List codec IDs without importing their code")
    validate = commands.add_parser("validate", help="Validate a plan, provenance and codec import closure")
    validate.add_argument("plan")
    run = commands.add_parser("run", help="Freeze and execute a matrix, or resume the identical one")
    run.add_argument("plan")
    run.add_argument("--run-id", required=True)
    run.add_argument("--resume", action="store_true")
    run.add_argument("--budget-seconds", type=float, help="Total cumulative budget; recorded on each resume")
    for name in ("report", "verify"):
        cmd = commands.add_parser(name)
        cmd.add_argument("run_id")
    combined = commands.add_parser("compare", help="Compare runs on matching inputs without pooling timings")
    combined.add_argument("run_ids", nargs="+")
    combined.add_argument("--out", required=True)
    legacy = commands.add_parser("import-legacy", help="Import the existing 3,220-cell matrix once")
    legacy.add_argument("--run-id", default="legacy-algorithm-matrix-20261217")
    new = commands.add_parser("scaffold", help="Create an independent codec, registration and ablation plan")
    new.add_argument("name")
    args = parser.parse_args()
    try:
        if args.command == "list":
            for name, spec in load_registry(ROOT).items():
                print(name + "\t" + spec["description"])
        elif args.command == "validate":
            plan = resolve_plan(ROOT, repo_path(ROOT, args.plan))
            print(json.dumps({"status": "valid", "codecs": len(plan["codecs"]), "datasets": len(plan["datasets"]), "cells": len(plan["cells"])}))
        elif args.command == "run":
            from compression_lab.runner import run
            out = run(ROOT, repo_path(ROOT, args.plan), args.run_id, resume=args.resume, budget_seconds=args.budget_seconds)
            summary = report(out)
            print(json.dumps({"status": summary["status"], "audit": summary["audit"], "report": str(out / "report.html")}))
            return 0 if summary["status"] == "completed" and summary["audit"]["status"] == "passed" else 1
        elif args.command in ("report", "verify"):
            out = ROOT / "benchmarks/runs" / identifier(args.run_id)
            result = verify(out) if args.command == "verify" else report(out)
            print(json.dumps(result if args.command == "verify" else {"status": result["status"], "audit": result["audit"]}))
            return 0 if (result if args.command == "verify" else result["audit"])["status"] == "passed" else 1
        elif args.command == "compare":
            compare([ROOT / "benchmarks/runs" / identifier(n) for n in args.run_ids], repo_path(ROOT, args.out))
            print("Comparison written to " + args.out)
        elif args.command == "import-legacy":
            from compression_lab.legacy import import_algorithm_matrix
            out = import_algorithm_matrix(ROOT, args.run_id)
            result = report(out)
            print(json.dumps({"status": result["status"], "audit": result["audit"]}))
            return 0 if result["audit"]["status"] == "passed" else 1
        elif args.command == "scaffold":
            from compression_lab.scaffold import scaffold
            print(scaffold(ROOT, args.name).relative_to(ROOT))
    except (ValueError, KeyError, RuntimeError, OSError) as e:
        print("Error: " + str(e), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
