"""Matched context-probability screen, using course targets only for selection."""
import hashlib
import json
import math
import random
import time
from collections import Counter
from pathlib import Path
from . import context_discount
from .codec import decode as base_decode
from .vendor.entropy import encode_uvarint as uv

ROOT = Path(__file__).resolve().parents[2]


def screen(targets, first_by, output, remaining, fresh_decode):
    started = time.monotonic()
    rng = random.Random(1726)
    checks = 0
    rejected = 0
    for order in (1, 3, 5):
        for data in (b'', b'x', bytes(range(256)), rng.randbytes(1025), b'abba'*500):
            z = context_discount.encode(data, order, native=True)
            assert context_discount.decode(z) == data
            assert context_discount.encode(data, order, native=True) == z
            checks += 1
            for bad in (z[:-1], z+b'\xff'):
                try:
                    context_discount.decode(bad)
                except (ValueError, IndexError):
                    rejected += 1
                else:
                    raise AssertionError('Malformed discounted-context stream accepted')
    rows = []
    entropies = {}
    with (output / 'discount_pilot.jsonl').open('w', buffering=1) as f:
        for row in targets:
            data = (ROOT / row['path']).read_bytes()
            entropies[row['path']] = -sum(c/len(data)*math.log2(c/len(data)) for c in Counter(data).values())
            for order in (1, 3, 5):
                if remaining() < 180:
                    raise RuntimeError('Budget reserve reached during context screen')
                start = time.perf_counter()
                encoded = context_discount.encode(data, order)
                encoded_at = time.perf_counter()
                recovered = context_discount.decode(encoded) if encoded[0] == 130 else base_decode(encoded)
                decoded_at = time.perf_counter()
                assert recovered == data
                native = context_discount.encode(data, order, native=True)
                assert context_discount.decode(native) == data
                assert 4+2*len(uv(len(data))) == first_by[(f'C0{order}',row['path'])]['native_header_bytes']
                fresh_decode(encoded, data)
                result = dict(path=row['path'], order=order, bytes=len(encoded),
                              native_bytes=len(native), header_matches_baseline=True,
                              encode_ms=(encoded_at-start)*1000, decode_ms=(decoded_at-encoded_at)*1000,
                              combined_ms=(decoded_at-start)*1000, roundtrip=True,
                              native_roundtrip=True, fresh_process=True,
                              baseline_bytes=first_by[(f'C0{order}',row['path'])]['encoded_bytes'])
                rows.append(result)
                f.write(json.dumps(result)+'\n')
                print('discounted context', Path(row['path']).name, order, len(encoded), flush=True)
    by = {(r['order'], r['path']): r for r in rows}
    combinations = []
    for mask in range(8):
        orders = [order for i,order in enumerate((1,3,5)) if mask & (1<<i)]
        sizes = []
        latencies = []
        for row in targets:
            path = row['path']
            candidates = [dict(bytes=int(row['bytes'])+1, encode_ms=0, decode_ms=0)]
            for variant in ('B00','W00'):
                r = first_by[(variant,path)]
                candidates.append(dict(bytes=r['encoded_bytes'],encode_ms=r['encode_ms'],decode_ms=r['decode_ms']))
            if entropies[path] <= 7.5:
                for order in (1,3,5):
                    if order in orders:
                        candidates.append(by[(order,path)])
                    else:
                        r = first_by[(f'C0{order}',path)]
                        candidates.append(dict(bytes=r['encoded_bytes'],encode_ms=r['encode_ms'],decode_ms=r['decode_ms']))
            winner = min(candidates,key=lambda r:r['bytes'])
            sizes.append(winner['bytes'])
            latencies.append(sum(r['encode_ms'] for r in candidates)+winner['decode_ms'])
        combinations.append(dict(orders=orders, bytes=sizes, total_bytes=sum(sizes),
                                 projected_worst_combined_ms=max(latencies)))
    eligible = [r for r in combinations if r['projected_worst_combined_ms'] < 4500]
    chosen = min(eligible,key=lambda r:(r['total_bytes'],len(r['orders'])),default=combinations[0])
    gain = combinations[0]['total_bytes']-chosen['total_bytes']
    if gain < max(64,combinations[0]['total_bytes']*.0025):
        chosen = combinations[0]
        gain = 0
    result = dict(selected_orders=chosen['orders'], incremental_target_bytes=gain,
                  minimum_gain='max(64 bytes, 0.25% of reference course sum)',
                  selection='All 8 replacement combinations evaluated from recorded component sizes and costs; no additional encodes for these estimates',
                  native_deterministic_checks=checks, pilot_cells=len(rows), combinations=combinations,
                  malformed_rejections=rejected,
                  source_sha256=hashlib.sha256((Path(__file__).parent/'context_discount.py').read_bytes()).hexdigest(),
                  elapsed_seconds=time.monotonic()-started)
    (output / 'discount_selection.json').write_text(json.dumps(result,indent=2)+'\n')
    return result
