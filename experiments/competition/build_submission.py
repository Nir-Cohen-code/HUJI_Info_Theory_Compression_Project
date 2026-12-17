"""Build a stored ZIP and verify its API outside the repository.

This is packaging/correctness work, not a new timed benchmark. The submitted
runtime contains no archive or compression-library imports.
"""
import ast
import hashlib
import json
import random
import struct
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT = HERE / 'submission'
RUNTIME = ['codec.py', 'context.py', 'transforms.py', 'coding.py',
           'blocksort.py', 'selector.py', 'binary_context.py',
           'vendor/__init__.py', 'vendor/codec.py', 'vendor/configs.py',
           'vendor/entropy.py', 'vendor/lz77.py']
FORBIDDEN = {'zlib', 'bz2', 'lzma', 'brotli', 'zstandard', 'compression',
             'PIL', 'cv2', 'soundfile', 'ffmpeg', 'subprocess', 'ctypes'}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def fixtures():
    rng = random.Random(20261217)
    cases = [('empty', b''), ('zero', b'\0'), ('ff', b'\xff'),
             ('all_bytes', bytes(range(256))), ('periodic', b'abca' * 2048)]
    cases += [(f'random_{n}', rng.randbytes(n))
              for n in (2, 3, 7, 31, 127, 255, 256, 257, 1023, 4095, 65536)]
    for bits in (8, 16, 24, 32):
        for channels in (1, 2):
            body = rng.randbytes(48 * channels * (bits // 8))
            align = channels * (bits // 8)
            fmt = struct.pack('<HHIIHH', 1, channels, 8000, 8000 * align, align, bits)
            data = (b'RIFF' + struct.pack('<I', 36 + len(body)) + b'WAVEfmt '
                    + struct.pack('<I', 16) + fmt + b'data'
                    + struct.pack('<I', len(body)) + body)
            cases.append((f'pcm_{bits}_{channels}', data))
    for color in (False, True):
        width, height = 7, 5
        pixels = bytes([10, 32, 35, 0, 255]) + rng.randbytes(width * height * (3 if color else 1) - 5)
        header = (b'P6' if color else b'P5') + b'\n# preserved comment\n7 5\n255\n'
        cases.append(('pnm_color' if color else 'pnm_gray', header + pixels + b'trailer'))
    for bits in (8, 24, 32):
        width, height = 3, 4
        stride = (width * (bits // 8) + 3) & ~3
        palette = bytes(range(256)) * 4 if bits == 8 else b''
        start = 54 + len(palette)
        body = rng.randbytes(stride * height)
        header = b'BM' + struct.pack('<IHHI', start + len(body), 0, 0, start)
        header += struct.pack('<IiiHHIIiiII', 40, width, -height, 1, bits, 0,
                              len(body), 0, 0, 256 if bits == 8 else 0, 0)
        cases.append((f'bmp_{bits}', header + palette + body))
    for chroma, frame_bytes in [('mono', 64), ('420jpeg', 96), ('444', 192)]:
        data = f'YUV4MPEG2 W8 H8 F25:1 Ip A1:1 C{chroma}\n'.encode()
        data += b'FRAME Xtest=1\n' + rng.randbytes(frame_bytes)
        data += b'FRAME\n' + bytes(frame_bytes)
        cases.append(('y4m_' + chroma, data))
    # These are arbitrary byte strings, regardless of their misleading prefixes.
    cases += [('bad_pnm_comment', b'P5\n# no newline'),
              ('bad_pnm_dimensions', b'P6\n999999999 999999999\n255\nx'),
              ('bad_wav', b'RIFF\xff\xff\xff\xffWAVEfmt '),
              ('bad_bmp', b'BM' + bytes(53)),
              ('bad_y4m', b'YUV4MPEG2 W8 H8 C420jpeg\nFRAME\nshort')]
    cases += [('max_zero', bytes(1 << 20)),
              ('max_periodic', bytes(range(256)) * 4096),
              ('max_random', rng.randbytes(1 << 20))]
    return cases


def main():
    started = time.monotonic()
    selection = json.loads((HERE / 'selection.json').read_text())
    summary = json.loads((HERE / 'results/selector_summary.json').read_text())
    if summary['status'] != 'completed' or summary['sample_gate_failures']:
        raise RuntimeError('A completed selector matrix and passing sample gate are required')
    assert sha((HERE / 'selector.py').read_bytes()) == selection['frozen_sha256']
    for name, digest in selection['source_sha256'].items():
        assert sha((HERE / name).read_bytes()) == digest, (name, 'changed since selector measurements')
    runtime = {name: (HERE / name).read_bytes() for name in RUNTIME}
    imports = []
    for name, blob in runtime.items():
        for node in ast.walk(ast.parse(blob, filename=name)):
            if isinstance(node, ast.Import):
                names = [x.name for x in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or '']
            else:
                continue
            assert not FORBIDDEN.intersection(n.split('.')[0] for n in names), (name, names)
            imports.extend(names)
    lengths = [summary['target_lengths'][f'Samp{i}.bin'] for i in range(1, 5)]
    files = {'encode.py': b'"""Lossless encoder, handwritten Python only."""\nfrom codec_core.selector import encode\n',
             'decode.py': b'"""Decode using only the supplied encoded bytes."""\nfrom codec_core.selector import decode\n',
             'lengths.txt': ','.join(map(str, lengths)).encode(),
             'codec_core/__init__.py': b''}
    files.update({'codec_core/' + name: blob for name, blob in runtime.items()})
    OUT.mkdir(exist_ok=True)
    archive = OUT / 'project.zip'
    with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_STORED) as z:
        for name, blob in sorted(files.items()):
            info = zipfile.ZipInfo(name, date_time=(2026, 12, 17, 0, 0, 0))
            info.compress_type = zipfile.ZIP_STORED
            info.external_attr = 0o644 << 16
            z.writestr(info, blob)
    (OUT / 'lengths.txt').write_bytes(files['lengths.txt'])
    rows = []
    targets = [(f'Samp{i}.bin', (ROOT / 'data/Sample files for publish' / f'Samp{i}.bin').read_bytes())
               for i in range(1, 5)]
    with tempfile.TemporaryDirectory(prefix='competition_submission_') as temporary:
        target = Path(temporary)
        with zipfile.ZipFile(archive) as z:
            z.extractall(target)
        # Only extracted code is importable from this explicitly isolated path.
        # A decoder subprocess receives the encoded stream, never its original.
        prefix = 'import sys;sys.path.insert(0,' + repr(str(target)) + ');'
        encoder = prefix + 'from encode import encode;sys.stdout.buffer.write(encode(sys.stdin.buffer.read()))'
        decoder = prefix + 'from decode import decode;sys.stdout.buffer.write(decode(sys.stdin.buffer.read()))'
        def run(script, data):
            r = subprocess.run([sys.executable, '-I', '-c', script], cwd=target,
                               input=data, capture_output=True, timeout=600)
            if r.returncode:
                raise AssertionError(r.stderr.decode(errors='replace')[-3000:])
            return r.stdout
        for name, data in targets + fixtures():
            z = run(encoder, data)
            assert run(decoder, z) == data, name
            assert len(z) <= len(data) + 1, name
            if name.startswith('Samp'):
                assert len(z) == lengths[int(name[4]) - 1]
                assert run(encoder, data) == z
                (OUT / (name + '.encoded')).write_bytes(z)
            rows.append(dict(case=name, input_bytes=len(data), encoded_bytes=len(z),
                             sha256=sha(z), roundtrip=True, independent_process=True))
            if len(rows) % 10 == 0 or name.startswith('max_'):
                print('submission verified', len(rows), name, len(z), flush=True)
        rejected = 0
        for bad in [b'', b'\x80', b'\x80' + b'\xff' * 20, b'\x81\x03', b'\x7f']:
            r = subprocess.run([sys.executable, '-I', '-c', decoder], cwd=target,
                               input=bad, capture_output=True, timeout=10)
            assert r.returncode, bad
            rejected += 1
        for name, blob in files.items():
            assert (target / name).read_bytes() == blob
    report = dict(status='passed', archive=str(archive.relative_to(ROOT)),
                  verification_script_sha256=sha(Path(__file__).read_bytes()),
                  archive_sha256=sha(archive.read_bytes()), storage='ZIP_STORED; no library compression',
                  sample_lengths=lengths, independent_roundtrips=len(rows),
                  repeated_target_encodings=4, malformed_stream_rejections=rejected,
                  maximum_size_checks=3, runtime_imports=sorted(set(imports)),
                  runtime_sha256={name: sha(blob) for name, blob in runtime.items()},
                  archive_members_sha256={name: sha(blob) for name, blob in files.items()},
                  elapsed_seconds=time.monotonic() - started, checks=rows,
                  scope='Packaging correctness, excluded from benchmark timing and budget')
    (HERE / 'selected_checks.json').write_text(json.dumps(report, indent=2) + '\n')
    print({k: v for k, v in report.items() if k not in
           ('checks', 'runtime_imports', 'runtime_sha256', 'archive_members_sha256')}, flush=True)


if __name__ == '__main__':
    main()
