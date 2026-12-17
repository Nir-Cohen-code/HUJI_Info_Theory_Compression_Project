"""Test the retained block-sort pipeline before freezing its component choices."""
import json
import math
import time
from collections import Counter
from pathlib import Path
from .codec import encode_variant, decode

ROOT = Path(__file__).resolve().parents[2]
SPECS = {
    'with_mtf_and_runs': {'family':'bwt','coder':'huff'},
    'without_runs': {'family':'bwt','coder':'huff','rle':False},
    'without_mtf_and_runs': {'family':'bwt','coder':'huff','mtf':False,'rle':False},
}


def screen(targets, first_by, output, remaining, fresh_decode):
    rows = []
    entropy = {}
    with (output/'selected_bwt_removals.jsonl').open('w', buffering=1) as f:
        for row in targets:
            if remaining() < 180:
                raise RuntimeError('Budget reserve reached in BWT component screen')
            data = (ROOT/row['path']).read_bytes()
            entropy[row['path']] = -sum(c/len(data)*math.log2(c/len(data)) for c in Counter(data).values())
            for name, spec in SPECS.items():
                start = time.perf_counter()
                encoded = encode_variant(data,spec)
                encoded_at = time.perf_counter()
                recovered = decode(encoded)
                decoded_at = time.perf_counter()
                assert recovered == data
                native = encode_variant(data,spec,True)
                assert decode(native) == data
                fresh_decode(encoded,data)
                result = dict(path=row['path'],variant=name,spec=spec,bytes=len(encoded),native_bytes=len(native),
                              encode_ms=(encoded_at-start)*1000,decode_ms=(decoded_at-encoded_at)*1000,
                              combined_ms=(decoded_at-start)*1000,roundtrip=True,native_roundtrip=True,fresh_process=True)
                rows.append(result)
                f.write(json.dumps(result)+'\n')
                print('BWT components',Path(row['path']).name,name,len(encoded),flush=True)
    by = {(r['variant'],r['path']):r for r in rows}
    choices = []
    for name,spec in SPECS.items():
        sizes = []
        for row in targets:
            path = row['path']
            other = ['B00']+(['C01','C03','C05'] if entropy[path]<=7.5 else [])
            sizes.append(min([by[(name,path)]['bytes']]+[first_by[(v,path)]['encoded_bytes'] for v in other]))
        choices.append(dict(variant=name,spec=spec,estimated_menu_bytes=sizes,total_bytes=sum(sizes),
                            retained_transform_steps=1+int(spec.get('mtf',True))+int(spec.get('rle',True))))
    # On equal course sizes prefer fewer transforms. Unlike adding a costly
    # candidate, removing an unhelpful transform needs no minimum savings.
    chosen = min(choices,key=lambda r:(r['total_bytes'],r['retained_transform_steps']))
    decision = dict(selected=chosen,choices=choices,selection='Measured complete outputs; compare the course menu total, then fewer BWT steps on ties',cells=len(rows))
    (output/'bwt_selection.json').write_text(json.dumps(decision,indent=2)+'\n')
    return decision, rows


def media_controls(data, first_by, spec, output, remaining, fresh_decode):
    """Measure the actual new generic BWT parent before choosing media extras."""
    rows = []
    with (output/'selected_bwt_media.jsonl').open('w', buffering=1) as f:
        if spec == SPECS['with_mtf_and_runs']:
            return rows
        for row in data:
            if row['split'] != 'dev' or row['family'] not in ('audio','image','video'):
                continue
            if ('B00',row['path']) not in first_by or ('W00',row['path']) not in first_by:
                continue
            if remaining() < 180:
                raise RuntimeError('Budget reserve reached in BWT media controls')
            original = (ROOT/row['path']).read_bytes()
            start = time.perf_counter()
            encoded = encode_variant(original,spec)
            encoded_at = time.perf_counter()
            assert decode(encoded) == original
            decoded_at = time.perf_counter()
            native = encode_variant(original,spec,True)
            assert decode(native) == original
            fresh_decode(encoded,original)
            result = dict(path=row['path'],split=row['split'],family=row['family'],synthetic=row['synthetic'],
                          spec=spec,bytes=len(encoded),native_bytes=len(native),
                          original_bwt_bytes=first_by[('W00',row['path'])]['encoded_bytes'],
                          encode_ms=(encoded_at-start)*1000,decode_ms=(decoded_at-encoded_at)*1000,
                          combined_ms=(decoded_at-start)*1000,roundtrip=True,native_roundtrip=True,fresh_process=True)
            rows.append(result)
            f.write(json.dumps(result)+'\n')
    return rows
