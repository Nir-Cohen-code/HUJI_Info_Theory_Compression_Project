"""Deterministic native/returned correctness controls, separate from benchmark timing."""
import argparse
import hashlib
import json
import random
import time
from pathlib import Path
from .codec import encode_with_details, decode, LIMIT
from .variants import VARIANTS


def run(large=False):
    rng=random.Random(20261217)
    fixtures={
        'empty':b'', 'zero':b'\0', 'ff':b'\xff', 'two':b'ab',
        'all_bytes':bytes(range(256)), 'overlap':b'a'*2048,
        'periodic':b'abracadabra'*173,
        'sparse_zero':bytes(rng.randrange(256) if i%37==0 else 0 for i in range(1024)),
        'random_511':rng.randbytes(511),
        'alternating_lanes':bytes(v for i in range(512) for v in (i%256,0)),
        'literal_match_boundaries':rng.randbytes(61)*9+b'x'+b'ab'*261,
    }
    started=time.monotonic();rows=[];rejections=0
    for name in VARIANTS:
        for case,data in fixtures.items():
            z,details=encode_with_details(data,name);native=details['_native']
            assert decode(z)==data and decode(native)==data,(name,case)
            again,d2=encode_with_details(data,name)
            assert again==z and d2['_native']==native,(name,case,'determinism')
            assert len(z)<=len(data)+1
            assert details['header_bytes']+details['body_bytes']==len(native)
            for bad in (b'',native[:-1],native+b'\0'):
                try:decode(bad)
                except (ValueError,IndexError):rejections+=1
                else:raise AssertionError((name,case,'malformed accepted'))
            rows.append(dict(variant=name,case=case,input_bytes=len(data),returned_bytes=len(z),
                             native_bytes=len(native),sha256=hashlib.sha256(z).hexdigest()))
    extra=[]
    if large:
        # Expanded LZ bytes cross the 1MiB coder boundary on incompressible input.
        data=rng.randbytes(LIMIT)
        for name in ('raw','lz_inter_raw','lz_split_raw','lz_inter_huff'):
            z,d=encode_with_details(data,name)
            assert decode(z)==data and decode(d['_native'])==data
            extra.append(dict(variant=name,input_bytes=len(data),native_bytes=d['native_bytes'],blocks=d['blocks']))
        # Independently check each entropy block coder on a bounded periodic stream.
        from .codec import _encode_block,_decode_block
        for coder in ('ppm5','bit16x2','bit256x1'):
            payload=b'periodic block boundary'*48
            assert _decode_block(_encode_block(payload,coder),len(payload),coder)==payload
    try:encode_with_details(b'a'*(LIMIT+1),'raw')
    except ValueError:rejections+=1
    else:raise AssertionError('Oversize input accepted')
    return dict(status='passed',profiles=len(VARIANTS),fixtures=len(fixtures),
                native_roundtrips=len(rows),returned_roundtrips=len(rows),determinism_pairs=len(rows),
                malformed_rejections=rejections,large_checks=extra,
                elapsed_seconds=time.monotonic()-started,checks=rows,
                scope='Correctness preparation, not timed compression benchmark')


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--large',action='store_true');parser.add_argument('--output')
    args=parser.parse_args();result=run(args.large)
    if args.output:Path(args.output).write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k!='checks'},indent=2))
