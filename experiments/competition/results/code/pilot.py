import json,time,hashlib
from pathlib import Path
from .codec import encode_variant,decode
from .variants import VARIANTS
HERE=Path(__file__).resolve().parent;ROOT=HERE.parents[1]
def main():
 rows=[];out=HERE/'pilot.jsonl'
 with out.open('w') as f:
  for p in sorted((ROOT/'data/Sample files for publish').glob('*.bin')):
   data=p.read_bytes()
   for name,v in VARIANTS.items():
    if v['spec']['family'] not in ('lz','context','delta','shuffle') or name.startswith('K_'):continue
    a=time.perf_counter();z=encode_variant(data,v['spec']);b=time.perf_counter();restored=decode(z);c=time.perf_counter();assert restored==data
    row=dict(input=p.name,variant=name,bytes=len(z),encode_ms=(b-a)*1000,decode_ms=(c-b)*1000,roundtrip=True,sha256=hashlib.sha256(z).hexdigest());rows.append(row);f.write(json.dumps(row)+'\n');f.flush();print(p.name,name,len(z),round((c-a)*1000),flush=True)
 (HERE/'pilot_summary.json').write_text(json.dumps(rows,indent=2)+'\n')
if __name__=='__main__':main()
