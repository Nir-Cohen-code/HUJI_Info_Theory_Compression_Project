"""Isolated cell: full encoding, returned decoding, native and fresh checks."""
import argparse,hashlib,json,resource,subprocess,sys,tempfile,time
from pathlib import Path
from .codec import encode_with_details,decode
ROOT=Path(__file__).resolve().parents[2]
def main():
 p=argparse.ArgumentParser();p.add_argument('variant');p.add_argument('path');a=p.parse_args();data=(ROOT/a.path).read_bytes()
 t=time.perf_counter();z,details=encode_with_details(data,a.variant);mid=time.perf_counter();out=decode(z);end=time.perf_counter();peak=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
 assert out==data,'Returned mismatch';native=details.pop('_native');assert decode(native)==data,'Native mismatch'
 cmd='import sys;sys.path.insert(0,'+repr(str(ROOT))+');from experiments.algorithm_matrix.codec import decode;sys.stdout.buffer.write(decode(sys.stdin.buffer.read()))'
 with tempfile.TemporaryDirectory() as tmp:
  result=subprocess.run([sys.executable,'-I','-c',cmd],input=native,capture_output=True,cwd=tmp,check=True)
 assert result.stdout==data,'Fresh mismatch'
 row=dict(variant=a.variant,path=a.path,input_bytes=len(data),input_sha256=hashlib.sha256(data).hexdigest(),encoded_bytes=len(z),encoded_sha256=hashlib.sha256(z).hexdigest(),native_sha256=hashlib.sha256(native).hexdigest(),encode_ms=(mid-t)*1000,decode_ms=(end-mid)*1000,combined_ms=(end-t)*1000,peak_rss_kib=peak,rss_scope='Worker process peak through first returned decode; includes imports; Linux ru_maxrss',roundtrip=True,native_roundtrip=True,fresh_process_roundtrip=True,status='ok',**details)
 print(json.dumps(row))
if __name__=='__main__':main()
