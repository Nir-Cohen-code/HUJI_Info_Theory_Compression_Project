"""One isolated measurement; fresh decoders receive encoded bytes only."""
import importlib
import json
import resource
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from compression_lab.api import validate_output
from compression_lab.common import digest


def function(reference: str):
    module, name = reference.split(":")
    return getattr(importlib.import_module(module), name)


def bootstrap(root: Path) -> str:
    return ("import sys;sys.path.insert(0," + repr(str(root)) + ");"
            "from compression_lab.worker import main;main()")


def measure(request: dict) -> dict:
    spec = request["codec"]
    data = Path(request["input_path"]).read_bytes()
    if digest(data) != request["input_sha256"]:
        raise ValueError("Input changed after plan freeze")
    encode = function(spec["encode"])
    decode = function(spec["decode"])
    start = time.perf_counter()
    output = validate_output(encode(data, **spec.get("parameters", {})), spec["native_policy"])
    mid = time.perf_counter()
    restored = decode(output.returned)
    end = time.perf_counter()
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if type(restored) is not bytes or restored != data:
        raise ValueError("Returned stream did not round-trip")
    if decode(output.native) != data:
        raise ValueError("Native stream did not round-trip")
    # Decoder parameters are deliberately not supplied. They must be in the
    # format or fixed in the implementation, never learned from the input path.
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="compression_decode_") as tmp:
        for blob in dict.fromkeys((output.returned, output.native)):
            result = subprocess.run(
                [sys.executable, "-I", "-c", bootstrap(root), "decode", spec["decode"]],
                input=blob, capture_output=True, cwd=tmp, check=True,
            )
            if result.stdout != data:
                raise ValueError("Fresh decoder mismatch")
    return {
        "status": "ok", "input_bytes": len(data), "input_sha256": digest(data),
        "encoded_bytes": len(output.returned), "native_bytes": len(output.native),
        "encoded_sha256": digest(output.returned), "native_sha256": digest(output.native),
        "encode_ms": (mid - start) * 1000, "decode_ms": (end - mid) * 1000,
        "combined_ms": (end - start) * 1000,
        "peak_rss_kib": rss / 1024 if sys.platform == "darwin" else rss,
        "roundtrip": True, "native_roundtrip": True,
        "fresh_returned_roundtrip": True, "fresh_native_roundtrip": True,
        "details": output.details,
    }


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "decode":
        decoded = function(sys.argv[2])(sys.stdin.buffer.read())
        if type(decoded) is not bytes:
            raise TypeError("decode must return bytes")
        sys.stdout.buffer.write(decoded)
    else:
        print(json.dumps(measure(json.load(sys.stdin)), allow_nan=False))


if __name__ == "__main__":
    main()
