"""Canonical records, atomic metadata and path validation."""
import hashlib
import json
import os
import platform
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def identity(value: object) -> str:
    return digest(canonical(value))


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("wb") as f:
        f.write(json.dumps(value, indent=2, sort_keys=True, allow_nan=False).encode() + b"\n")
        f.flush()
        os.fsync(f.fileno())
    temporary.replace(path)


def read_json(path: Path):
    return json.loads(path.read_text())


def repo_path(root: Path, name: str) -> Path:
    p = (root / name).resolve()
    if not p.is_relative_to(root.resolve()):
        raise ValueError(f"Path escapes repository: {name}")
    return p


def identifier(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", value):
        raise ValueError(f"Invalid identifier: {value!r}")
    return value


def environment() -> dict:
    return {"python": sys.version, "implementation": platform.python_implementation(),
            "system": platform.platform(), "machine": platform.machine(), "host": platform.node(),
            "processor": platform.processor(), "cpu_count": os.cpu_count(),
            "timing": "sequential isolated workers; no CPU frequency/isolation guarantee",
            "peak_rss": "worker process through returned decode, includes interpreter/imports"}


def read_trials(path: Path) -> list[dict]:
    if not path.exists():
        return []
    raw = path.read_bytes()
    if raw and not raw.endswith(b"\n"):
        raise ValueError(f"Incomplete journal tail in {path}; preserve it and repair explicitly before resume")
    rows = [json.loads(line) for line in raw.splitlines()]
    keys = [row["cell_id"] for row in rows]
    if len(keys) != len(set(keys)):
        raise ValueError("Duplicate cell IDs in trial journal")
    return rows
