"""Load declarative contributions without importing or executing their code."""
import ast
import csv
import importlib.util
import re
import sys
from pathlib import Path

from compression_lab.common import digest, identifier, identity, read_json, repo_path

FORBIDDEN = {"zlib", "gzip", "bz2", "lzma", "zipfile", "tarfile", "compression",
             "brotli", "zstandard", "lz4", "ctypes", "cffi", "subprocess",
             "importlib", "os", "socket", "pickle", "marshal"}


class ImportedModule(ast.NodeTransformer):
    """Our workers import modules; standalone-script branches cannot run."""

    def __init__(self, packaged: bool):
        self.packaged = packaged

    def visit_If(self, node):
        node = self.generic_visit(node)
        if isinstance(node.test, ast.Name) and node.test.id == "__package__":
            return node.body if self.packaged else node.orelse
        test = node.test
        if (isinstance(test, ast.Compare) and isinstance(test.left, ast.Name)
                and test.left.id == "__name__" and len(test.ops) == 1
                and isinstance(test.ops[0], ast.Eq) and len(test.comparators) == 1
                and isinstance(test.comparators[0], ast.Constant)
                and test.comparators[0].value == "__main__"):
            return node.orelse
        return node


def entrypoint(value: str) -> tuple[str, str]:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*:[A-Za-z_]\w*", value):
        raise ValueError(f"Expected module:function, got {value!r}")
    return tuple(value.split(":"))


def module_file(root: Path, module: str) -> Path | None:
    stem = root.joinpath(*module.split("."))
    for p in (stem.with_suffix(".py"), stem / "__init__.py"):
        if p.is_file():
            repo_path(root, str(p.relative_to(root)))
            return p
    return None


def dependencies(root: Path, entries: list[str]) -> dict[str, str]:
    """Static local import closure, including package initializers.

    This enforces a reviewable codec policy, not a security sandbox. Trusted
    contributor code must declare data assets and must not dynamically import.
    """
    pending = [entrypoint(e)[0] for e in entries]
    seen = set()
    files = {}
    while pending:
        module = pending.pop()
        if module in seen:
            continue
        seen.add(module)
        p = module_file(root, module)
        if p is None:
            top = module.split(".")[0]
            if top in FORBIDDEN or top not in sys.stdlib_module_names:
                # Namespace packages may have no __init__.py.
                if root.joinpath(*module.split(".")).is_dir():
                    continue
                raise ValueError(f"Codec import outside allowed standard library: {module}")
            continue
        files[str(p.relative_to(root))] = digest(p.read_bytes())
        parts = module.split(".")
        for i in range(1, len(parts)):
            if (root.joinpath(*parts[:i]) / "__init__.py").exists():
                pending.append(".".join(parts[:i]))
        package = module if p.name == "__init__.py" else module.rpartition(".")[0]
        tree = ImportedModule(bool(package)).visit(ast.parse(p.read_text(), filename=str(p)))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                pending.extend(n.name for n in node.names)
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    base = importlib.util.resolve_name("." * node.level + base, package)
                if base:
                    pending.append(base)
                for alias in node.names:
                    candidate = base + "." + alias.name
                    if module_file(root, candidate):
                        pending.append(candidate)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"__import__", "eval", "exec", "open"}:
                raise ValueError(f"Codec uses disallowed dynamic execution or file I/O: {p}:{node.lineno}")
        if module.split(".")[0] in FORBIDDEN:
            raise ValueError(f"Forbidden codec module: {module}")
    return dict(sorted(files.items()))


def load_registry(root: Path, directory: str = "benchmarks/codecs") -> dict[str, dict]:
    root = root.resolve()
    registry = {}
    for path in sorted(repo_path(root, directory).glob("*.json")):
        document = read_json(path)
        if document.get("schema_version") != 1:
            raise ValueError(f"Unsupported codec manifest schema: {path}")
        for original in document["codecs"]:
            spec = dict(original)
            name = identifier(spec["id"])
            if name in registry:
                raise ValueError(f"Duplicate codec ID: {name}")
            for field in ("encode", "decode"):
                entrypoint(spec[field])
            if not isinstance(spec.get("parameters", {}), dict):
                raise ValueError("Encoder parameters must be an object")
            if spec.get("native_policy") not in ("explicit", "no_fallback"):
                raise ValueError(f"Declare explicit native output or no_fallback: {name}")
            if not spec.get("description") or not spec.get("mechanisms") or not spec.get("complexity"):
                raise ValueError(f"Describe algorithm mechanisms and complexity: {name}")
            if len(set(spec["mechanisms"])) != len(spec["mechanisms"]):
                raise ValueError(f"Duplicate mechanism names: {name}")
            spec["manifest"] = str(path.relative_to(root))
            registry[name] = spec
    return registry


def load_datasets(root: Path, manifests: list[str]) -> list[dict]:
    output = []
    ids = set()
    groups = {}
    hashes = {}
    for manifest in manifests:
        with repo_path(root, manifest).open(newline="") as f:
            rows = list(csv.DictReader(f))
        for row in rows:
            name = row.get("id") or row["path"]
            if name in ids:
                raise ValueError(f"Duplicate dataset ID: {name}")
            ids.add(name)
            blob = repo_path(root, row["path"]).read_bytes()
            if digest(blob) != row["sha256"] or len(blob) != int(row["bytes"]):
                raise ValueError(f"Dataset hash/size mismatch: {name}")
            source = row["source_id"]
            split = row["split"]
            if not source or not split or not row["family"]:
                raise ValueError(f"Missing provenance/split/family: {name}")
            for mapping, key in ((groups, source), (hashes, row["sha256"])):
                if key in mapping and mapping[key] != split:
                    raise ValueError(f"Source or identical bytes cross dataset splits: {name}")
                mapping[key] = split
            output.append(dict(row, id=name, bytes=len(blob), manifest=manifest))
    return output


def resolve_plan(root: Path, path: Path, registry_dir: str = "benchmarks/codecs") -> dict:
    plan = read_json(path)
    if plan.get("schema_version") != 1:
        raise ValueError("Unsupported plan schema")
    identifier(plan["id"])
    if not plan.get("purpose") or not plan.get("interpretation"):
        raise ValueError("Plan must state purpose and interpretation (development/validation/reused)")
    registry = load_registry(root, registry_dir)
    names = plan["codecs"]
    if not names or len(set(names)) != len(names):
        raise ValueError("Choose nonempty, unique codec IDs")
    codecs = {name: registry[name] for name in names}
    datasets = load_datasets(root, plan["datasets"])
    for field, values in plan.get("where", {}).items():
        if field not in ("id", "family", "split", "phase", "source_id") or not isinstance(values, list):
            raise ValueError(f"Invalid dataset filter: {field}")
        datasets = [d for d in datasets if d.get(field) in values]
    if not datasets:
        raise ValueError("Plan selects no datasets")
    repeats = plan.get("repeats", 1)
    if type(repeats) is not int or not 1 <= repeats <= 100:
        raise ValueError("repeats must be an integer from 1 to 100")
    limits = plan["limits"]
    for key in ("cell_timeout_seconds", "budget_seconds", "timing_gate_ms", "timing_gate_input_bytes"):
        value = limits[key]
        if type(value) not in (int, float) or not 0 < value < 1e9:
            raise ValueError(f"Invalid positive limit: {key}")
    if limits["timing_gate_mode"] not in ("combined", "each"):
        raise ValueError("timing_gate_mode must be combined or each")
    for pair in plan.get("pairs", []):
        if pair["parent"] not in codecs or pair["candidate"] not in codecs or not pair.get("reason"):
            raise ValueError("Pair needs registered parent/candidate and a justification")
    for name, spec in codecs.items():
        maximum = spec.get("max_input_bytes", 1 << 20)
        if any(d["bytes"] > maximum for d in datasets):
            raise ValueError(f"Input exceeds declared codec limit: {name}")
        sources = dependencies(root, [spec["encode"], spec["decode"]])
        for asset in spec.get("assets", []):
            sources[asset] = digest(repo_path(root, asset).read_bytes())
        spec["source_sha256"] = sources
        spec["fingerprint"] = identity({"definition": spec, "sources": sources})
    cells = []
    for repeat in range(1, repeats + 1):
        for d in datasets:
            for name in names:
                cell = {"codec_id": name, "dataset_id": d["id"], "repeat": repeat, "phase": "matrix"}
                cells.append(dict(cell, cell_id=identity(cell)))
    return {"schema_version": 1, "kind": "native", "plan": plan, "codecs": codecs,
            "datasets": datasets, "cells": cells}
