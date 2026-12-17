"""Finite unit, integration, malformed-stream and independent-process checks."""
import ast,hashlib,json,random,subprocess,sys,time
from pathlib import Path
from .codec import encode_variant,decode
from .variants import VARIANTS
from .prepare_data import wav
HERE=Path(__file__).resolve().parent;ROOT=HERE.parents[1]
def main():
 started=time.monotonic();rng=random.Random(811);cases=[('empty',b''),('one',b'x'),('all_bytes',bytes(range(256))),('repeats',b'abcd'*513),('random',rng.randbytes(2071)),('text',b'Alice is writing a letter. '*100)]
 for bits in [8,16,24,32]:
  for ch in [1,2]:cases.append((f'pcm{bits}_{ch}',wav([rng.randrange(1<<bits) for _ in range(48*ch)],bits,ch)))
 cases.extend([('rgb',b'P6\n16 16\n255\n'+rng.randbytes(768)),('gray',b'P5\n16 16\n255\n'+rng.randbytes(256)),('video',b'YUV4MPEG2 W16 H16 F25:1 Ip A1:1 Cmono\n'+b''.join(b'FRAME\n'+bytes((x+y+t)%256 for y in range(16) for x in range(16)) for t in range(3)))])
 rows=[];rejects=0;fresh=0
 for name,data in cases:
  for id,v in VARIANTS.items():
   native=encode_variant(data,v['spec'],True);z=encode_variant(data,v['spec']);assert decode(native)==data;assert decode(z)==data;assert encode_variant(data,v['spec'])==z
   rows.append(dict(case=name,variant=id,input_bytes=len(data),bytes=len(z),native_bytes=len(native),sha256=hashlib.sha256(z).hexdigest()))
   # One genuine supported representative per family/coder is decoded outside process.
   if (name in ('text','rgb','video','pcm16_2') and (v['spec']['family'] in ('context','bwt','bitplanes','delta','shuffle') and name=='text' or v['spec']['family']=='image' and name=='rgb' or v['spec']['family']=='video' and name=='video' or v['spec']['family']=='pcm' and name=='pcm16_2')):
    command='import sys;sys.path.insert(0,'+repr(str(ROOT))+');from experiments.competition.codec import decode;sys.stdout.buffer.write(decode(sys.stdin.buffer.read()))'
    run=subprocess.run([sys.executable,'-I','-c',command],input=z,capture_output=True,cwd='/tmp',check=True);assert run.stdout==data;fresh+=1
   if native and native[0]==128 and len(native)>10:
    for bad in [native[:1],native[:-2],native+b'\xff']:
     try:decode(bad)
     except (ValueError,IndexError):rejects+=1
     else:raise AssertionError(('Malformed input accepted',name,id))
 # Maximum-size arithmetic and LZ/raw checks, separately from 66 KB speed gate.
 edge=b'\0'*(1<<20)
 for id in ['B00','C01','W00','P00']:
  z=encode_variant(edge,VARIANTS[id]['spec']);assert decode(z)==edge
 # Static dependency audit: runtime may use only these ordinary Python utilities.
 runtime=['codec.py','context.py','transforms.py','coding.py','blocksort.py','vendor/codec.py','vendor/configs.py','vendor/entropy.py','vendor/lz77.py']
 forbidden={'zlib','bz2','lzma','brotli','zstandard','PIL','cv2','soundfile','ffmpeg','subprocess','ctypes'}
 imports=[]
 for file in runtime:
  for node in ast.walk(ast.parse((HERE/file).read_text())):
   if isinstance(node,ast.Import):names=[a.name for a in node.names]
   elif isinstance(node,ast.ImportFrom):names=[node.module or '']
   else:continue
   assert not any(n.split('.')[0] in forbidden for n in names),(file,names)
   imports.extend(names)
 report=dict(status='passed',cases=len(cases),variants=len(VARIANTS),native_and_returned_roundtrip_pairs=len(rows),determinism_pairs=len(rows),fresh_process_checks=fresh,malformed_rejections=rejects,maximum_size_checks=4,elapsed_seconds=time.monotonic()-started,runtime_imports=sorted(set(imports)),runtime_sha256={f:hashlib.sha256((HERE/f).read_bytes()).hexdigest() for f in runtime},measurements=rows)
 (HERE/'correctness.json').write_text(json.dumps(report,indent=2)+'\n');print({k:v for k,v in report.items() if k not in ('measurements','runtime_sha256','runtime_imports')},flush=True)
if __name__=='__main__':main()
