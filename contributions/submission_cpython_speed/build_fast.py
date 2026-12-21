"""Build a static, standalone CPython implementation; no runtime generation."""
from pathlib import Path
import re

ROOT=Path(__file__).resolve().parent


def main():
    original=(ROOT/'original.py').read_text()
    modular=(ROOT/'reference_modular.py').read_text()
    start=modular.index('def _apm_init(')
    stop=modular.index('\ndef _primer(',start)
    model=modular[start:stop]
    aliases={'TBITS':'TABLE_BITS','LIMIT':'COUNT_LIMIT','CB':'COUNT_BITS','LR':'MIX_RATE','W0':'MIX_W0','MINLEN':'MATCH_MIN','APMW':'APM_SHARE','RT':'_RATE','BinEncoder':'Encoder','BinDecoder':'Decoder'}
    model=re.sub(r'\b('+ '|'.join(aliases)+r')\b',lambda m:aliases[m[0]],model)
    a=model.index('def _run(')
    init=model[:a]
    template=model[a:]
    kernels=[]
    for text,ncontexts in ((False,5),(True,6)):
        name='_run_text' if text else '_run_binary'
        s=template.replace('def _run(',f'def {name}(').replace('if is_text:',f'if {text}:')
        s=s.replace('nin = (5 if is_text else 4) + 2',f'nin = {ncontexts+1}')
        s=s.replace('    np = len(primer)','''    # Keep arithmetic-coder state local throughout the hot loop.
    encoding = enc is not None
    coder = enc if encoding else dec
    lo, hi = coder.x1, coder.x2
    encoded_out = enc.out if encoding else None
    code = 0 if encoding else dec.x
    stream = b"" if encoding else dec.data
    cursor = 0 if encoding else dec.pos
    stream_length = len(stream)
    np = len(primer)''')
        a=s.index('            idx = ')
        b=s.index('            ebit = -1',a)
        s=s[:a]+'\n'.join(f'            i{k} = bases[{k}] ^ sc\n            v{k} = t[i{k}]\n            s{k} = st[v{k} >> sh]' for k in range(ncontexts))+'\n'+s[b:]
        s=s.replace('                sts.append(s if ebit else -s)','                sm = s if ebit else -s').replace('                sts.append(0)','                sm = 0')
        scores=[f's{k}' for k in range(ncontexts)]+['sm']
        s=s.replace('            dot = sum(map(mul, ws, sts)) >> 16','            dot = ('+' + '.join(f'ws[{k}] * {v}' for k,v in enumerate(scores))+') >> 16')
        s=s.replace('            pf = min(max(pf, 1), 4095)','            pf = 1 if pf < 1 else 4095 if pf > 4095 else pf')
        a=s.index('            if not coding:\n')
        b=s.index('            err =',a)
        s=s[:a]+'''            if not coding:
                bit = (x >> j) & 1
            elif encoding:
                bit = (x >> j) & 1
                mid = lo + ((hi - lo) >> 12) * pf
                if bit:
                    hi = mid
                else:
                    lo = mid + 1
                while not (lo ^ hi) & 0xFF000000:
                    encoded_out.append(hi >> 24)
                    lo = (lo << 8) & 0xFFFFFFFF
                    hi = ((hi << 8) & 0xFFFFFFFF) | 255
            else:
                mid = lo + ((hi - lo) >> 12) * pf
                if code <= mid:
                    bit, hi = 1, mid
                else:
                    bit, lo = 0, mid + 1
                while not (lo ^ hi) & 0xFF000000:
                    lo = (lo << 8) & 0xFFFFFFFF
                    hi = ((hi << 8) & 0xFFFFFFFF) | 255
                    code = ((code << 8) & 0xFFFFFFFF) | (stream[cursor] if cursor < stream_length else 255)
                    cursor += 1

'''+s[b:]
        s=s.replace('            weights[wi] = [w + ((s * err) >> 12) for w, s in zip(ws, sts)]','\n'.join(f'            ws[{k}] += ({v} * err) >> 12' for k,v in enumerate(scores)))
        a=s.index('            for i, v in zip(idx, vs):')
        b=s.index('            if ebit >= 0:',a)
        s=s[:a]+'\n'.join(f'            c = v{k} & cmask\n            t[i{k}] = v{k} + ((((target - (v{k} >> COUNT_BITS)) * rt[c]) >> 16) << COUNT_BITS) + (c < COUNT_LIMIT)' for k in range(ncontexts))+'\n'+s[b:]
        s=s.replace('    return bytes(out)','''    coder.x1, coder.x2 = lo, hi
    if not encoding:
        dec.x, dec.pos = code, cursor
    return bytes(out)''')
        kernels.append(s)
    prefix=original[:original.index('# 5. Context models')]
    prefix=prefix[:prefix.rfind('# ======================================================================')]
    suffix=original[original.index('def _put_varint('):]
    a=suffix.index('def encode(');b=suffix.index('# ======================================================================',a)
    suffix=suffix[:a]+'''def encode(data: bytes) -> bytes:
    """Encode with exactly the original lean-c model and wire format."""
    text = is_text(data)
    coder = Encoder()
    kernel = _run_text if text else _run_binary
    kernel(data, len(data), (WIKI if text else b"") + MAT_HEADER, text, coder, None)
    return _put_varint(len(data)) + bytes([text]) + coder.finish()


def decode(blob: bytes) -> bytes:
    """Decode original or optimized streams; the bytes are identical."""
    n, pos = _get_varint(blob)
    text = bool(blob[pos] & 1)
    coder = Decoder(blob, pos + 1)
    kernel = _run_text if text else _run_binary
    return kernel(b"", n, (WIKI if text else b"") + MAT_HEADER, text, None, coder)

'''+suffix[b:]
    notes='''# CPython implementation optimization: the same six/seven predictor inputs,
# updates, primer and coder, fused into two static loops. All table values are
# read before any update so hash-slot collisions behave exactly as before.
# Generated offline by contributions/submission_cpython_speed/build_fast.py.
_RATE = [65536 * 2 // (2 * n + 3) for n in range(1 << COUNT_BITS)]

'''
    output=prefix+notes+init+'\n'.join(kernels)+'\n'+suffix
    output=output.replace('Lossless compressor: bitwise context mixing (cm-lean-c).','Lossless compressor: bitwise context mixing (cm-lean-c, CPython optimized).').replace('python3 cm_lean_c.py','python3 cm_lean_c_fast.py')
    (ROOT/'cm_lean_c_fast.py').write_text(output)


if __name__=='__main__':main()
