"""Summarize paired fresh-process CPython measurements without dropping outliers."""
import csv
import hashlib
import json
from pathlib import Path
import statistics

HERE=Path(__file__).resolve().parent


def main():
    rows=[json.loads(l) for l in (HERE/'trials.jsonl').read_text().splitlines()]
    progress=json.loads((HERE/'progress.json').read_text())
    manifest=json.loads((HERE/'manifest.json').read_text())
    results=[]
    lines=['# CPython standalone runtime results','', f'State: **{progress["status"]}**, {len(rows)}/24 round trips recorded. Normal CPython, four course files, three repetitions per implementation.', '', 'Every operation launches a fresh isolated process. Times include startup, imports, model allocation, priming and file I/O. All complete compressed bytes must match the original master submission; no compression-size tradeoff.', '', '| File | Bytes | Original encode median s | Fast encode median s | Original decode median s | Fast decode median s | Fast worst operation s |','|---|---:|---:|---:|---:|---:|---:|']
    for name in ('Samp1.bin','Samp2.bin','Samp3.bin','Samp4.bin'):
        groups={v:[r for r in rows if r['file']==name and r['variant']==v and r['status']=='ok'] for v in ('original','optimized')}
        if not all(len(rs)==3 for rs in groups.values()):continue
        b,f=groups['original'],groups['optimized']
        assert len({r['encoded_sha256'] for r in b+f})==1
        result={'file':name,'bytes':f[0]['encoded_bytes'],'original_encode_median':statistics.median(r['encode_seconds'] for r in b),'fast_encode_median':statistics.median(r['encode_seconds'] for r in f),'original_decode_median':statistics.median(r['decode_seconds'] for r in b),'fast_decode_median':statistics.median(r['decode_seconds'] for r in f),'fast_max':max(max(r['encode_seconds'],r['decode_seconds']) for r in f)}
        results.append(result)
        lines.append(f'| {name} | {result["bytes"]:,} | {result["original_encode_median"]:.3f} | {result["fast_encode_median"]:.3f} | {result["original_decode_median"]:.3f} | {result["fast_decode_median"]:.3f} | {result["fast_max"]:.3f} |')
    failed=[r for r in rows if r['status']!='ok']
    fast=[r for r in rows if r['variant']=='optimized' and r['status']=='ok']
    if len(results)==4:
        enc=sum(r['original_encode_median'] for r in results)/sum(r['fast_encode_median'] for r in results)
        dec=sum(r['original_decode_median'] for r in results)/sum(r['fast_decode_median'] for r in results)
        lines += ['', f'Across the four files, summed medians give **{enc:.2f}× faster encoding** and **{dec:.2f}× faster decoding**. Total compressed output stays **{sum(r["bytes"] for r in results):,} bytes**, byte-for-byte identical.', '', f'Optimized operations below five seconds: **{sum(r[op]<5 for r in fast for op in ("encode_seconds","decode_seconds"))}/{2*len(fast)}**. Maximum optimized operation: **{max(r[op] for r in fast for op in ("encode_seconds","decode_seconds")):.3f}s**. This is a measured host-specific result, not a universal real-time guarantee.']
    if fast:
        lines += ['', f'Optimized peak process RSS: **{min(r[op] for r in fast for op in ("encode_rss_kib","decode_rss_kib"))/1024:.1f}–{max(r[op] for r in fast for op in ("encode_rss_kib","decode_rss_kib"))/1024:.1f} MiB**. All raw repeats, including timing outliers, are retained in `trials.jsonl` and `matrix.csv`.']
    lines += ['', '## What changed','', '- Fuse per-bit prediction, arithmetic coding and updates into one local-variable loop.', '- Unroll only the fixed context/mixer input counts, removing temporary containers and nested iteration.', '- Keep arithmetic interval state local and update mixer weights in place.', '', 'No predictor, context, model parameter, primer, arithmetic-coding rule or header was changed. No compression libraries, alternative interpreter, compiled backend, or runtime-generated code.', '', '## Verification','', f'{len(rows)-len(failed)} successful round trips; {len(failed)} failures. Each successful optimized stream exactly matches the original master stream, and a separate decoder process reconstructs the input. Five initial synthetic cases also passed reference equality and cross-decoding before measurement.', '', 'Baseline commit: `bfac410229ef08b8c35f854f88fbbb4f0d10664e`. Source hashes and interpreter details are in `manifest.json`.', '', 'Candidate: [cm_lean_c_fast.py](cm_lean_c_fast.py). Local branch: `experiments/submission-cpython-speed` in `/tmp/cm-master-submission-review`. The original master submission is unchanged; nothing was pushed.', '', '```sh','python3 cm_lean_c_fast.py compress input.bin output.cm','python3 cm_lean_c_fast.py decompress output.cm restored.bin','```','']
    for r in failed:lines.append(f'- FAILED {r["file"]} / {r["variant"]}: {r.get("error")}')
    (HERE/'results.md').write_text('\n'.join(lines))
    keys=sorted({k for r in rows for k in r})
    with (HERE/'matrix.csv').open('w') as f:
        w=csv.DictWriter(f,fieldnames=keys);w.writeheader();w.writerows(rows)
    if len(results)==4:
        with (HERE/'summary.csv').open('w') as f:
            w=csv.DictWriter(f,fieldnames=list(results[0]));w.writeheader();w.writerows(results)
    if progress['status']=='completed':
        assert len(rows)==24 and not failed
        for name,path in (('original',HERE/'original.py'),('optimized',HERE/'cm_lean_c_fast.py')):
            assert hashlib.sha256(path.read_bytes()).hexdigest()==manifest['sources'][name]['sha256']
        (HERE/'audit.json').write_text(json.dumps({'status':'passed','trials':24,'optimized_roundtrips':12,'bit_identical':True,'sources_unchanged':True,'interpreter':manifest['implementation']},indent=2)+'\n')


if __name__=='__main__':main()
