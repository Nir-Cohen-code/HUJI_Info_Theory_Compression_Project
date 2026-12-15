#!/usr/bin/env python3
"""One isolated stream-coding trial; --decode receives encoded stdin only."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
from stream_codec import choose, decode, encode_with_stats, from_dict


def main():
    if sys.argv[1:] == ["--decode"]:
        sys.stdout.buffer.write(decode(sys.stdin.buffer.read()))
        return
    if sys.argv[1:]:
        raise SystemExit("Expected a JSON trial request, or --decode")
    request = json.load(sys.stdin)
    path = (ROOT / request["path"]).resolve()
    if not path.is_relative_to(ROOT):
        raise ValueError("Dataset path escapes repository")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != request["sha256"]:
        raise ValueError("Input differs from the recorded dataset hash")
    config = from_dict(request["config"])

    start = time.perf_counter_ns()
    native, stats = encode_with_stats(data, config, raw_fallback=False, profile=False)
    encoded = choose(native, data)
    middle = time.perf_counter_ns()
    reconstructed = decode(encoded)
    end = time.perf_counter_ns()
    if reconstructed != data:
        raise AssertionError("Returned stream failed exact reconstruction")
    if encoded != native and decode(native) != data:
        raise AssertionError("Native stream failed exact reconstruction")
    if len(encoded) > len(data) + 1:
        raise AssertionError("Stored-fallback size bound violated")
    header_bytes = stats["native_header_bytes"]
    body_bytes = stats["native_body_bytes"]
    if header_bytes + body_bytes != len(native):
        raise AssertionError("Native header/body accounting disagrees with bytes")
    components = stats["components"]
    if components and sum(item["payload_bytes"] for item in components) != body_bytes:
        raise AssertionError("Component payload accounting disagrees with body")

    fresh_ms = ""
    if request["fresh"]:
        with tempfile.TemporaryDirectory(prefix="huji-stream-decode-") as directory:
            fresh_start = time.perf_counter_ns()
            fresh = subprocess.run(
                [sys.executable, "-I", str(Path(__file__).resolve()), "--decode"],
                input=encoded, capture_output=True, cwd=directory, timeout=100, check=True)
            fresh_ms = (time.perf_counter_ns() - fresh_start) / 1e6
            if fresh.stdout != data:
                raise AssertionError("Fresh isolated decoder failed reconstruction")

    stored = encoded[:1] == b"\x00"
    result = {
        "status": "ok", "error": "", "input_bytes": len(data),
        "native_bytes": len(native), "encoded_bytes": len(encoded),
        "native_header_bytes": header_bytes, "native_body_bytes": body_bytes,
        "returned_header_bytes": 1 if stored else header_bytes,
        "returned_body_bytes": len(data) if stored else body_bytes,
        "header_raw_bytes": stats["header_raw_bytes"],
        "model_raw_bytes": stats["model_raw_bytes"],
        "header_structure_raw_bytes": stats["header_structure_raw_bytes"],
        "outer_framing_bytes": stats.get("outer_framing_bytes", ""),
        "stored": stored, "layout": stats["layout"],
        "encode_ms": (middle - start) / 1e6,
        "decode_ms": (end - middle) / 1e6,
        "combined_ms": (end - start) / 1e6,
        "fresh_decode_ms": fresh_ms, "roundtrip": True, "native_roundtrip": True,
        "encoded_sha256": hashlib.sha256(encoded).hexdigest(),
        "native_sha256": hashlib.sha256(native).hexdigest(),
        "components": components,
    }
    for field in ("literal_count", "match_count", "matched_bytes", "mean_match_length",
                  "max_distance", "hash_probes"):
        result[field] = stats.get(field, "")
    print(json.dumps(result, separators=(",", ":")))


if __name__ == "__main__":
    main()
