"""Fresh-process full selector timing and independent decoder check."""
import argparse,hashlib,json,subprocess,sys,tempfile,time
from pathlib import Path
from .selector import encode_with_details,decode
ROOT=Path(__file__).resolve().parents[2]
def main():
 p=argparse.ArgumentParser();p.add_argument('path');p.add_argument('--remove',default='');p.add_argument('--repeat',type=int,default=1);args=p.parse_args();d=(ROOT/args.path).read_bytes()
 removed=args.remove
 start=time.perf_counter();z,details=encode_with_details(d,disabled=[removed] if removed else [],entropy_gate=removed!='entropy_gate',format_gate=removed!='format_gate');e=time.perf_counter();out=decode(z);end=time.perf_counter();assert out==d
 command='import sys;sys.path.insert(0,'+repr(str(ROOT))+');from experiments.competition.selector import decode;sys.stdout.buffer.write(decode(sys.stdin.buffer.read()))'
 with tempfile.TemporaryDirectory() as tmp:r=subprocess.run([sys.executable,'-I','-c',command],cwd=tmp,input=z,capture_output=True,check=True)
 assert r.stdout==d
 print(json.dumps(dict(path=args.path,remove=removed,repeat=args.repeat,input_bytes=len(d),bytes=len(z),encode_ms=(e-start)*1000,decode_ms=(end-e)*1000,combined_ms=(end-start)*1000,sha256=hashlib.sha256(z).hexdigest(),roundtrip=True,fresh_process=True,**details)))
if __name__=='__main__':main()
