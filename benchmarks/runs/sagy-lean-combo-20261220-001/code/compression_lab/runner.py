"""Frozen, resumable matrices; a journal cell is never overwritten."""
import fcntl
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

from compression_lab.common import (
    canonical, digest, environment, identifier, identity, read_json,
    read_trials, repo_path, utc, write_json,
)
from compression_lab.registry import resolve_plan
from compression_lab.worker import bootstrap


@contextmanager
def exclusive_timing(root: Path):
    path = root / "benchmarks/runs/.timing.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as e:
            raise RuntimeError("Another framework run is timing on this checkout") from e
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def execute(command: list[str], request: dict, timeout: float, cwd: str) -> dict:
    """A timeout kills the whole worker group, including its fresh decoders."""
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, cwd=cwd, start_new_session=True)
    try:
        stdout, stderr = process.communicate(canonical(request), timeout=timeout)
    except BaseException:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.communicate()
        raise
    if process.returncode:
        raise RuntimeError(stderr.decode(errors="replace")[-3000:])
    return json.loads(stdout)


def freeze(root: Path, plan_path: Path, run_id: str, registry_dir: str) -> dict:
    manifest = resolve_plan(root, plan_path, registry_dir)
    sources = {}
    for spec in manifest["codecs"].values():
        sources.update(spec["source_sha256"])
    for p in sorted((root / "compression_lab").glob("*.py")):
        sources[str(p.relative_to(root))] = digest(p.read_bytes())
    manifest["sources"] = dict(sorted(sources.items()))
    manifest["environment"] = environment()
    manifest["environment_id"] = identity(manifest["environment"])
    manifest["run_id"] = identifier(run_id)
    manifest["fingerprint"] = identity(manifest)
    return manifest


def run(root: Path, plan_path: Path, run_id: str, *, resume: bool = False,
        budget_seconds: float | None = None, registry_dir: str = "benchmarks/codecs") -> Path:
    with exclusive_timing(root):
        manifest = freeze(root, plan_path, run_id, registry_dir)
        out = root / "benchmarks/runs" / identifier(run_id)
        if out.exists() and not resume:
            raise ValueError("Run exists; choose a new run ID or explicitly --resume")
        if resume and not (out / "manifest.json").exists():
            raise ValueError("Cannot resume a missing run")
        prior = 0.0
        if resume:
            old = read_json(out / "manifest.json")
            if old != manifest:
                raise ValueError("Plan, codec, inputs, framework, or environment changed; use a new run ID")
            metadata = read_json(out / "metadata.json")
            prior = metadata["elapsed_seconds"]
            for name, sha in manifest["sources"].items():
                if digest(repo_path(out / "code", name).read_bytes()) != sha:
                    raise ValueError("Frozen source changed: " + name)
        else:
            out.mkdir(parents=True)
            for name, sha in manifest["sources"].items():
                blob = repo_path(root, name).read_bytes()
                if digest(blob) != sha:
                    raise ValueError("Source changed while freezing: " + name)
                target = out / "code" / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(blob)
            write_json(out / "manifest.json", manifest)
            metadata = {"schema_version": 1, "run_id": run_id, "started_utc": utc(),
                        "elapsed_seconds": 0, "budget_history": []}
        rows = read_trials(out / "trials.jsonl")
        known = {c["cell_id"] for c in manifest["cells"]}
        if any(r["cell_id"] not in known for r in rows):
            raise ValueError("Journal contains a cell not present in the frozen plan")
        seen = {r["cell_id"] for r in rows}
        prior = max([prior] + [r["elapsed_seconds"] for r in rows])
        limit = budget_seconds if budget_seconds is not None else manifest["plan"]["limits"]["budget_seconds"]
        if not 0 < limit < 1e9:
            raise ValueError("Budget must be a finite positive number")
        if len(seen) == len(known):
            return out
        metadata["budget_history"].append({"utc": utc(), "total_budget_seconds": limit})
        metadata.update(status="running", finished_utc=None)
        write_json(out / "metadata.json", metadata)
        datasets = {d["id"]: d for d in manifest["datasets"]}
        start = time.monotonic()
        status = "interrupted"
        def checkpoint():
            metadata.update(status=status, elapsed_seconds=prior + time.monotonic() - start,
                            completed_cells=len(rows), planned_cells=len(known),
                            status_counts=dict(Counter(r["status"] for r in rows)))
            write_json(out / "metadata.json", metadata)
        try:
            with (out / "trials.jsonl").open("a") as journal, tempfile.TemporaryDirectory(prefix="compression_worker_") as tmp:
                for cell in manifest["cells"]:
                    if cell["cell_id"] in seen:
                        continue
                    remaining = limit - prior - (time.monotonic() - start)
                    if remaining <= 0:
                        status = "budget_exhausted"
                        break
                    d = datasets[cell["dataset_id"]]
                    spec = manifest["codecs"][cell["codec_id"]]
                    timeout = manifest["plan"]["limits"]["cell_timeout_seconds"]
                    request = {"codec": spec, "input_path": str(repo_path(root, d["path"])),
                               "input_sha256": d["sha256"]}
                    wall = time.monotonic()
                    try:
                        result = execute([sys.executable, "-I", "-c", bootstrap(out / "code")],
                                         request, min(timeout, remaining), tmp)
                    except subprocess.TimeoutExpired:
                        if remaining < timeout:
                            metadata["interrupted_cell"] = cell["cell_id"]
                            status = "budget_exhausted"
                            break  # No completed measurement: resume retries this cell.
                        result = {"status": "timeout", "reason": "Cell time limit exceeded"}
                    except Exception as e:
                        result = {"status": "error", "reason": str(e)}
                    row = dict(result, **cell, schema_version=1, run_id=run_id,
                               codec_fingerprint=spec["fingerprint"], environment_id=manifest["environment_id"],
                               input_sha256=d["sha256"], input_bytes=d["bytes"],
                               family=d["family"], split=d["split"], source_id=d["source_id"],
                               worker_wall_seconds=time.monotonic()-wall,
                               elapsed_seconds=prior+time.monotonic()-start, recorded_utc=utc())
                    journal.write(canonical(row).decode() + "\n")
                    journal.flush()
                    os.fsync(journal.fileno())
                    rows.append(row)
                    seen.add(cell["cell_id"])
                    status = "running"
                    checkpoint()
                    print(json.dumps({"run": run_id, "completed": len(rows), "planned": len(known),
                                      "codec": cell["codec_id"], "status": row["status"]}), flush=True)
                else:
                    status = "completed" if all(r["status"] == "ok" for r in rows) else "completed_with_failures"
        except KeyboardInterrupt:
            status = "interrupted"
        except Exception as e:
            status = "failed"
            metadata["reason"] = str(e)
            raise
        finally:
            metadata["finished_utc"] = utc()
            checkpoint()
        return out
