#!/usr/bin/env python3
"""Integration checks for complete streams, framing, native fallback and process isolation."""
import hashlib
import json
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from stream_codec import Config, encode_with_stats, encode, decode
from variants import INITIAL, explore_variants
import model_headers

HERE = Path(__file__).resolve().parent


def hashes():
    names=("stream_codec.py","legacy.py","model_headers.py","probability.py","arithmetic.py",
           "rans.py","layouts.py","variants.py","adaptive.py","worker.py","check_codec.py")
    return {name: hashlib.sha256((HERE/name).read_bytes()).hexdigest() for name in names}


def main():
    start = time.monotonic()
    source = hashes()
    rng = random.Random(20261215)
    cases = [b"", b"A", b"AB", b"A" * 259, b"abcabcabc ", bytes(range(256)),
             rng.randbytes(4096), (b"alpha beta 012345\n" * 401)[:4097]]
    variants = {**INITIAL, **explore_variants(Config(layout="sequence", coder="rans"))}
    report = {"status": "running", "source_sha256": source, "native_roundtrips": 0,
              "returned_roundtrips": 0, "determinism_checks": 0, "fresh_decoders": 0,
              "framing_rejections": 0, "model_vector_roundtrips": 0, "large_cases": []}
    try:
        for style in ("rle", "gamma"):
            for values in ([0]*257, [4096]+[0]*255, [0,1,2,7,16,128,4096,0],
                           [rng.randrange(33) for _ in range(257)]):
                assert model_headers.unpack(model_headers.pack(values,style),len(values),style)==values
                report["model_vector_roundtrips"] += 1
        with tempfile.TemporaryDirectory(prefix="stream-codec-check-") as cwd:
            for name, cfg in variants.items():
                for i, data in enumerate(cases):
                    native, stats = encode_with_stats(data, cfg, raw_fallback=False)
                    assert decode(native) == data, (name, i)
                    assert stats["native_header_bytes"] + stats["native_body_bytes"] == len(native)
                    if not cfg.legacy:
                        assert sum(c["payload_bytes"] for c in stats["components"]) == stats["native_body_bytes"]
                    returned = encode(data, cfg)
                    assert decode(returned) == data and len(returned) <= len(data)+1
                    assert encode_with_stats(data,cfg,raw_fallback=False)[0] == native
                    report["native_roundtrips"] += 1
                    report["returned_roundtrips"] += 1
                    report["determinism_checks"] += 1
                    if i in (0, 7):
                        result = subprocess.run([sys.executable, "-I", str(HERE/"worker.py"), "--decode"],
                            input=native, cwd=cwd, capture_output=True, timeout=30, check=True)
                        assert result.stdout == data
                        report["fresh_decoders"] += 1
                    if not cfg.legacy:
                        for bad in (native[:-1], native+b"\x00"):
                            try:
                                decode(bad)
                            except (ValueError, IndexError):
                                report["framing_rejections"] += 1
                            else:
                                raise AssertionError((name, "accepted altered framing"))
            large = [(Config(coder="arithmetic"), rng.randbytes(1<<20)),
                     (Config(layout="sequence", coder="rans", low_bits="position",low_coder="rans",
                             model_style="gamma",header_huffman=True), b"ABCD " * ((1<<20)//5)+b"!"),
                     (INITIAL["combined_rans_literal_adaptive16"], rng.randbytes(65728))]
            for cfg,data in large:
                native,stats=encode_with_stats(data,cfg,raw_fallback=False)
                assert decode(native)==data
                returned=encode(data,cfg)
                assert decode(returned)==data and len(returned)<=len(data)+1
                result=subprocess.run([sys.executable,"-I",str(HERE/"worker.py"),"--decode"],
                    input=native,cwd=cwd,capture_output=True,timeout=120,check=True)
                assert result.stdout==data
                report["fresh_decoders"]+=1
                report["large_cases"].append({"config":cfg.dictionary(),"input_bytes":len(data),
                    "native_bytes":len(native),"encoded_bytes":len(returned),"passed":True})
        if hashes()!=source:
            raise AssertionError("Sources changed during integration checks; rerun checks before freezing")
        report["status"]="passed"
    except BaseException as exc:
        report.update(status="failed",error=repr(exc))
        raise
    finally:
        report["elapsed_seconds"]=time.monotonic()-start
        (HERE/"correctness.json").write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps({k:v for k,v in report.items() if k not in {"source_sha256","large_cases"}},indent=2))


if __name__=="__main__":
    main()
