"""Actual complete selector timing, including every rejected attempt."""
import argparse,hashlib,json,resource,subprocess,sys,tempfile,time
from pathlib import Path
from .codec import encode_with_details,decode
ROOT=Path(__file__).resolve().parents[2]
def main():
 p=argparse.ArgumentParser();p.add_argument('menu');p.add_argument('path');p.add_argument('--remove',default='');a=p.parse_args()
 plans=json.loads((Path(__file__).resolve().parent/'results/menus.json').read_text());names=plans[a.menu]['profiles'];names=[n for n in names if n!=a.remove]
 data=(ROOT/a.path).read_bytes();t=time.perf_counter();raw=b'\0'+data;best=raw;native=None;attempts=[]
 for name in names:
  z,d=encode_with_details(data,name);attempts.append({'variant':name,'encoded_bytes':len(z),'native_bytes':len(d['_native'])})
  if len(z)<len(best):best=z
  if native is None or len(d['_native'])<len(native):native=d['_native']
 if native is None:native=raw
 mid=time.perf_counter();out=decode(best);end=time.perf_counter();peak=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
 assert out==data and decode(native)==data
 cmd='import sys;sys.path.insert(0,'+repr(str(ROOT))+');from experiments.algorithm_matrix.codec import decode;sys.stdout.buffer.write(decode(sys.stdin.buffer.read()))'
 with tempfile.TemporaryDirectory() as tmp:
  check=subprocess.run([sys.executable,'-I','-c',cmd],input=native,capture_output=True,cwd=tmp,check=True)
 assert check.stdout==data
 print(json.dumps(dict(variant='menu:'+a.menu,removed=a.remove,path=a.path,input_bytes=len(data),input_sha256=hashlib.sha256(data).hexdigest(),encoded_bytes=len(best),native_bytes=len(native),encoded_sha256=hashlib.sha256(best).hexdigest(),native_sha256=hashlib.sha256(native).hexdigest(),encode_ms=(mid-t)*1000,decode_ms=(end-mid)*1000,combined_ms=(end-t)*1000,peak_rss_kib=peak,attempts=attempts,profiles=names,roundtrip=True,native_roundtrip=True,fresh_process_roundtrip=True,status='ok')))
if __name__=='__main__':main()
