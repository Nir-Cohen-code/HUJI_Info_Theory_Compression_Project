#!/usr/bin/env python3
"""One isolated measurement, or a fresh decoder receiving encoded stdin only."""
import hashlib
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
from codec import decode, encode_with_stats
from configs import Config


def main():
    if sys.argv[1:] == ["--decode"]:
        sys.stdout.buffer.write(decode(sys.stdin.buffer.read()))
        return
    request = json.load(sys.stdin)
    data = (ROOT / request["path"]).read_bytes()
    if hashlib.sha256(data).hexdigest() != request["sha256"]:
        raise ValueError("Input differs from recorded dataset hash")
    config = Config(**request["config"])
    start = time.perf_counter_ns()
    native, stats = encode_with_stats(data, config, raw_fallback=False)
    encoded = b"\x00" + data if len(native) >= len(data) + 1 else native
    middle = time.perf_counter_ns()
    reconstructed = decode(encoded)
    end = time.perf_counter_ns()
    if reconstructed != data:
        raise AssertionError("Returned stream failed exact round trip")
    # A stored fallback must never conceal a broken native compressed stream.
    if encoded != native and decode(native) != data:
        raise AssertionError("Native stream failed exact round trip")
    fresh_ms = ""
    if request["fresh"]:
        with tempfile.TemporaryDirectory(prefix="huji-homegrown-decode-") as cwd:
            fresh_start = time.perf_counter_ns()
            result = subprocess.run([sys.executable, "-I", str(Path(__file__).resolve()), "--decode"],
                                    input=encoded, capture_output=True, cwd=cwd, timeout=15, check=True)
            fresh_ms = (time.perf_counter_ns() - fresh_start) / 1e6
            if result.stdout != data:
                raise AssertionError("Fresh decoder failed exact round trip")
    output = {
        "input_bytes": len(data), "native_bytes": len(native), "encoded_bytes": len(encoded),
        "native_header_bytes": stats["header_bytes"], "native_body_bytes": stats["body_bytes"],
        "stored": encoded[0] == 0, "encode_ms": (middle - start) / 1e6,
        "decode_ms": (end - middle) / 1e6, "combined_ms": (end - start) / 1e6,
        "fresh_decode_ms": fresh_ms, "roundtrip": True, "native_roundtrip": True,
        "encoded_sha256": hashlib.sha256(encoded).hexdigest(),
        "native_sha256": hashlib.sha256(native).hexdigest(), "status": "ok", "error": "",
    }
    for name in ("literal_count", "match_count", "matched_bytes", "mean_match_length", "max_distance", "hash_probes"):
        output[name] = stats[name]
    print(json.dumps(output))


if __name__ == "__main__":
    main()
