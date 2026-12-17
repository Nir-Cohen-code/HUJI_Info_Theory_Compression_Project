"""One benchmark cell in a fresh process; no input I/O inside codec timings."""
import argparse,hashlib,json,subprocess,sys,tempfile,time
from pathlib import Path
from .codec import encode_variant,decode,read_uv
from .variants import VARIANTS
ROOT=Path(__file__).resolve().parents[2]
def main():
 p=argparse.ArgumentParser();p.add_argument('variant');p.add_argument('path');p.add_argument('--repeat',type=int,default=1);args=p.parse_args()
 data=(ROOT/args.path).read_bytes();spec=VARIANTS[args.variant]['spec']
 start=time.perf_counter();encoded=encode_variant(data,spec);enc_end=time.perf_counter();decoded=decode(encoded);end=time.perf_counter()
 assert decoded==data
 native=encode_variant(data,spec,True);assert decode(native)==data
 header=None
 if native and native[0]==128:
  _,pos=read_uv(native,1);_,pos=read_uv(native,pos);pos+=1;count,pos=read_uv(native,pos)
  for _ in range(count):_,pos=read_uv(native,pos)
  header=pos
 elif native and native[0]==0:header=1
 else:
  from .vendor.codec import encode_with_stats
  from .vendor.configs import Config
  cfg=Config(lazy=spec.get('lazy',True),chain_limit=spec.get('chain',32),window=spec.get('window',32768),compact=spec.get('compact',True),entropy=spec.get('entropy',True),lz=spec.get('lz',True))
  same,stats=encode_with_stats(data,cfg,raw_fallback=False);assert same==native;header=stats['header_bytes']
 # Decoder process has only the encoded stdin and source modules; no input path.
 command='import sys;sys.path.insert(0,'+repr(str(ROOT))+');from experiments.competition.codec import decode;sys.stdout.buffer.write(decode(sys.stdin.buffer.read()))'
 with tempfile.TemporaryDirectory() as tmp:
  result=subprocess.run([sys.executable,'-I','-c',command],input=encoded,capture_output=True,cwd=tmp,check=True)
 assert result.stdout==data
 row=dict(variant=args.variant,path=args.path,repeat=args.repeat,input_bytes=len(data),input_sha256=hashlib.sha256(data).hexdigest(),encoded_bytes=len(encoded),native_bytes=len(native),native_header_bytes=header,native_payload_bytes=len(native)-header,encoded_sha256=hashlib.sha256(encoded).hexdigest(),encode_ms=(enc_end-start)*1000,decode_ms=(end-enc_end)*1000,combined_ms=(end-start)*1000,roundtrip=True,native_roundtrip=True,fresh_process_roundtrip=True,stored=encoded[0]==0,status='ok')
 print(json.dumps(row))
if __name__=='__main__':main()
