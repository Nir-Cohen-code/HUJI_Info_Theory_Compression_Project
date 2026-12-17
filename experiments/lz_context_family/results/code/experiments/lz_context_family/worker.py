"""One timed candidate, verified in-process and by a fresh decoder."""
import argparse, hashlib, json, subprocess, sys, tempfile, time
from pathlib import Path
from .codec import encode_with_details, decode
ROOT=Path(__file__).resolve().parents[2]
def main():
 p=argparse.ArgumentParser();p.add_argument('variant');p.add_argument('path');a=p.parse_args()
 data=(ROOT/a.path).read_bytes()
 start=time.perf_counter();encoded,details=encode_with_details(data,a.variant);mid=time.perf_counter();out=decode(encoded);end=time.perf_counter()
 assert out==data,'returned roundtrip'
 native=details.pop('_native');details.pop('native_bytes',None)
 assert decode(native)==data,'native roundtrip'
 command='import sys;sys.path.insert(0,'+repr(str(ROOT))+');from experiments.lz_context_family.codec import decode;sys.stdout.buffer.write(decode(sys.stdin.buffer.read()))'
 with tempfile.TemporaryDirectory() as tmp:
  result=subprocess.run([sys.executable,'-I','-c',command],input=native,capture_output=True,cwd=tmp,check=True)
 assert result.stdout==data,'fresh native roundtrip'
 row=dict(variant=a.variant,path=a.path,input_bytes=len(data),input_sha256=hashlib.sha256(data).hexdigest(),encoded_bytes=len(encoded),native_bytes=len(native),encode_ms=(mid-start)*1000,decode_ms=(end-mid)*1000,combined_ms=(end-start)*1000,roundtrip=True,native_roundtrip=True,fresh_process_roundtrip=True,fresh_scope='native stream including when raw fallback won',encoded_sha256=hashlib.sha256(encoded).hexdigest(),native_sha256=hashlib.sha256(native).hexdigest(),status='ok',**details)
 print(json.dumps(row))
if __name__=='__main__':main()
