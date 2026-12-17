"""Sequential finite matrix with a 7200-second execution ceiling and durable cells."""
import argparse,csv,hashlib,json,os,subprocess,sys,time
from collections import Counter
from datetime import datetime,timezone
from pathlib import Path
from .variants import VARIANTS
from .transforms import wav_region,image_region,y4m_regions
HERE=Path(__file__).resolve().parent;ROOT=HERE.parents[1];OUT=HERE/'results'
def applicable(spec,data):
 family=spec['family']
 if family=='pcm':
  r=wav_region(data);return bool(r and (not spec.get('stereo',0) or r[3]==2))
 if family=='image':
  r=image_region(data);return bool(r and (not spec.get('color',0) or r[3]==3 and r[2]%3==0))
 if family=='video':return bool(y4m_regions(data))
 return True

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--budget',type=float,default=7200);args=parser.parse_args();OUT.mkdir(exist_ok=True)
 rows=list(csv.DictReader((HERE/'datasets.csv').open()));checks=json.loads((HERE/'correctness.json').read_text());assert checks['status']=='passed'
 runtime={p.relative_to(HERE).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in HERE.rglob('*.py') if 'results' not in p.parts}
 for f,h in checks['runtime_sha256'].items():assert runtime[f]==h,(f,'changed after correctness')
 for p in HERE.rglob('*.py'):
  if 'results' not in p.parts:
   dest=OUT/'code'/p.relative_to(HERE);dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(p.read_bytes())
 (OUT/'configs.json').write_text(json.dumps(VARIANTS,indent=2)+'\n')
 (OUT/'datasets.csv').write_bytes((HERE/'datasets.csv').read_bytes())
 meta=dict(status='running',start_utc=datetime.now(timezone.utc).isoformat(),budget_seconds=args.budget,runtime_sha256=runtime,objective='Course target lengths, reported individually and summed as working metric',timing='One benchmark worker at a time; I/O and fresh/native checks outside encode+decode latency, but inside execution budget',pilot_caveat='Pilot timings were collected during correctness preparation; only main sequential timings are used for the gate.')
 (OUT/'metadata.json').write_text(json.dumps(meta,indent=2)+'\n')
 started=time.monotonic();done=set();previous=[]
 journal=OUT/'trials.jsonl'
 if journal.exists():
  previous=[json.loads(x) for x in journal.read_text().splitlines()];done={(r['variant'],r['path'],r.get('repeat',1)) for r in previous}
 tasks=[];not_applicable=[]
 # Target/development before validation; no claim of blind course targets.
 ordered=sorted(rows,key=lambda r:({'target':0,'dev':1,'validation':2,'validation_reused':3}[r['split']],int(r['bytes'])))
 for data in ordered:
  source=(ROOT/data['path']).read_bytes();assert hashlib.sha256(source).hexdigest()==data['sha256']
  for name,v in VARIANTS.items():
   if applicable(v['spec'],source):tasks.append((name,data,1))
   else:not_applicable.append({'variant':name,'path':data['path'],'reason':'format or channel/layout precondition not met'})
 (OUT/'not_applicable.json').write_text(json.dumps(not_applicable,indent=2)+'\n')
 completed=list(previous);last_notice=0
 with journal.open('a',buffering=1) as f:
  for index,(name,data,repeat) in enumerate(tasks):
   if (name,data['path'],repeat) in done:continue
   remaining=args.budget-(time.monotonic()-started)
   if remaining<1:break
   wall=time.monotonic()
   try:
    command=[sys.executable,'-m','experiments.competition.worker',name,data['path'],'--repeat',str(repeat)]
    result=subprocess.run(command,cwd=ROOT,text=True,capture_output=True,timeout=min(90,remaining))
    if result.returncode:raise RuntimeError(result.stderr[-2500:])
    row=json.loads(result.stdout)
   except subprocess.TimeoutExpired:row=dict(variant=name,path=data['path'],repeat=repeat,status='timeout',reason='worker or remaining budget limit')
   except Exception as e:row=dict(variant=name,path=data['path'],repeat=repeat,status='error',reason=str(e))
   row.update(split=data['split'],family=data['family'],source_id=data['source_id'],synthetic=data['synthetic'],worker_wall_seconds=time.monotonic()-wall,elapsed_seconds=time.monotonic()-started)
   f.write(json.dumps(row)+'\n');f.flush();completed.append(row)
   if time.monotonic()-last_notice>25:
    progress=dict(completed=len(completed),planned=len(tasks),elapsed_seconds=time.monotonic()-started,current=name,input=data['path'],status_counts=dict(Counter(r['status'] for r in completed)))
    (OUT/'progress.json').write_text(json.dumps(progress,indent=2)+'\n');print(json.dumps(progress),flush=True);last_notice=time.monotonic()
   if row['status']=='error':break
 elapsed=time.monotonic()-started
 meta.update(status='completed' if len(completed)==len(tasks) else 'failed' if any(r['status']=='error' for r in completed) else 'budget_exhausted',elapsed_seconds=elapsed,planned_cells=len(tasks),completed_cells=len(completed),status_counts=dict(Counter(r['status'] for r in completed)),end_utc=datetime.now(timezone.utc).isoformat(),budget_remaining_seconds=max(0,args.budget-elapsed))
 (OUT/'metadata.json').write_text(json.dumps(meta,indent=2)+'\n');print(json.dumps(meta),flush=True)
if __name__=='__main__':main()
