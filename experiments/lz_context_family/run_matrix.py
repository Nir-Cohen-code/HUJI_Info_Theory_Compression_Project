"""Sequential staged matrix; shortlist frozen before validation."""
import argparse,csv,hashlib,json,shutil,subprocess,sys,time
from collections import Counter
from datetime import datetime,timezone
from pathlib import Path
from .variants import VARIANTS
HERE=Path(__file__).resolve().parent;ROOT=HERE.parents[1];OUT=HERE/'results'
def dump(path,obj):path.write_text(json.dumps(obj,indent=2)+'\n')
def runtime_files():
 dirs=[HERE,ROOT/'experiments/competition']
 return [p for d in dirs for p in d.rglob('*.py') if 'results' not in p.parts and p.name not in ('report.py','prepare.py')]
def main():
 p=argparse.ArgumentParser();p.add_argument('--budget',type=float,default=3600);a=p.parse_args()
 OUT.mkdir(exist_ok=True)
 checks=json.loads((HERE/'correctness.json').read_text());assert checks['status']=='passed'
 datasets=list(csv.DictReader((HERE/'datasets.csv').open()))
 for d in datasets:assert hashlib.sha256((ROOT/d['path']).read_bytes()).hexdigest()==d['sha256']
 hashes={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in runtime_files()}
 if (OUT/'metadata.json').exists():
  old=json.loads((OUT/'metadata.json').read_text());assert old['runtime_sha256']==hashes,'Source changed since recorded run'
 for p in runtime_files():
  dst=OUT/'code'/p.relative_to(ROOT);dst.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(p,dst)
 dump(OUT/'configs.json',VARIANTS);shutil.copyfile(HERE/'datasets.csv',OUT/'datasets.csv')
 prior=[];journal=OUT/'trials.jsonl'
 if journal.exists():prior=[json.loads(l) for l in journal.read_text().splitlines()]
 seen={(r['variant'],r['path'],r['phase'],r['repeat']) for r in prior}
 rows=list(prior);started=time.monotonic();prev_elapsed=json.loads((OUT/'metadata.json').read_text()).get('elapsed_seconds',0) if (OUT/'metadata.json').exists() else 0
 meta=dict(status='running',start_utc=datetime.now(timezone.utc).isoformat(),budget_seconds=a.budget,previous_elapsed_seconds=prev_elapsed,runtime_sha256=hashes,screen_inputs=15,validation_inputs=33,screen_planned_cells=15*len(VARIANTS),timing='Sequential workers; one run each, final course repeats. Native/fresh verification counted in wall time, not encode+decode.')
 dump(OUT/'metadata.json',meta)
 f=journal.open('a',buffering=1)
 def run(name,d,phase,repeat=1):
  key=(name,d['path'],phase,repeat)
  if key in seen:return
  remaining=a.budget-prev_elapsed-(time.monotonic()-started)
  if remaining<1:raise TimeoutError('Experiment wall budget exhausted')
  t=time.monotonic()
  try:
   result=subprocess.run([sys.executable,'-m','experiments.lz_context_family.worker',name,d['path']],cwd=ROOT,capture_output=True,text=True,timeout=min(180,remaining))
   if result.returncode:raise RuntimeError(result.stderr[-3000:])
   row=json.loads(result.stdout)
  except subprocess.TimeoutExpired:row=dict(variant=name,path=d['path'],status='timeout',reason='180s worker or remaining overall budget')
  except Exception as e:row=dict(variant=name,path=d['path'],status='error',reason=str(e))
  row.update(phase=phase,repeat=repeat,split=d['split'],family=d['family'],source_id=d['source_id'],synthetic=d['synthetic'],worker_wall_seconds=time.monotonic()-t,elapsed_seconds=prev_elapsed+time.monotonic()-started)
  f.write(json.dumps(row)+'\n');f.flush();rows.append(row);seen.add(key)
  progress=dict(completed=len(rows),elapsed_seconds=row['elapsed_seconds'],phase=phase,variant=name,path=d['path'],status_counts=dict(Counter(r['status'] for r in rows)))
  dump(OUT/'progress.json',progress)
  if len(rows)%10==0:print(json.dumps(progress),flush=True)
  if row['status']!='ok':raise RuntimeError(str(row))
 try:
  for d in sorted([d for d in datasets if d['phase']=='screen'],key=lambda d:(d['split']!='target',d['path'])):
   for name in VARIANTS:run(name,d,'screen')
  selection_path=OUT/'selection.json'
  if selection_path.exists():selection=json.loads(selection_path.read_text())
  else:
   screen=[r for r in rows if r['phase']=='screen' and r['status']=='ok']
   scores=[];chosen=[]
   for pre in dict.fromkeys(v['preprocess'] for v in VARIANTS.values()):
    if pre=='none':continue
    for cohort in ('target','dev_text_general'):
     subset=[r for r in screen if r['split']=='target'] if cohort=='target' else [r for r in screen if r['split']=='dev' and r['family'] in ('text','general')]
     score={n:sum(r['encoded_bytes'] for r in subset if r['variant']==n) for n,v in VARIANTS.items() if v['preprocess']==pre}
     winner=min(score,key=lambda n:(score[n],VARIANTS[n]['id']))
     chosen.append(winner);scores.append(dict(preprocess=pre,cohort=cohort,scores=score,winner=winner))
   controls=[n for n,v in VARIANTS.items() if v['preprocess']=='none']+['legacy_lzhuff']
   chosen=list(dict.fromkeys(chosen));all_names=set(controls+chosen)
   for name in list(all_names):
    parent=VARIANTS[name].get('parent')
    while parent:
     all_names.add(parent);parent=VARIANTS[parent].get('parent')
   controls=[n for n in VARIANTS if n in all_names and n not in chosen]
   selection=dict(chosen=chosen,controls=controls,scores=scores,rule='Best course sum and best eight-file real text/general development sum per preprocessing family; ties registry order. All identity controls + matched ancestor chains.',frozen_before_validation=True,frozen_after_cells=len(rows),frozen_utc=datetime.now(timezone.utc).isoformat())
   dump(selection_path,selection)
  selected=[n for n in VARIANTS if n in set(selection['chosen']+selection['controls'])]
  meta['validation_profiles']=selected;meta['validation_planned_cells']=33*len(selected)
  dump(OUT/'metadata.json',meta)
  print(json.dumps({'selection':selection['chosen'],'controls':selection['controls']}),flush=True)
  for d in [d for d in datasets if d['phase']=='validation']:
   for name in selected:run(name,d,'validation')
  for repeat in (2,3):
   for d in [d for d in datasets if d['split']=='target']:
    for name in selection['chosen']:run(name,d,'repeat',repeat)
  meta['status']='completed'
 except Exception as e:
  meta['status']='budget_exhausted' if isinstance(e,TimeoutError) else 'failed';meta['reason']=str(e);print(str(e),flush=True)
 finally:
  f.close();meta.update(elapsed_seconds=prev_elapsed+time.monotonic()-started,completed_cells=len(rows),status_counts=dict(Counter(r['status'] for r in rows)),end_utc=datetime.now(timezone.utc).isoformat())
  meta['source_hashes_unchanged']=all(hashlib.sha256((ROOT/p).read_bytes()).hexdigest()==h for p,h in hashes.items())
  dump(OUT/'metadata.json',meta);print(json.dumps(meta),flush=True)
 if meta['status']!='completed':sys.exit(1)
if __name__=='__main__':main()
