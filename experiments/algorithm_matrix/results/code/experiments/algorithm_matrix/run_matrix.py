"""Sequential algorithm-first screen, frozen selection, fresh validation and menus."""
import argparse,csv,hashlib,json,shutil,subprocess,sys,time
from collections import Counter
from datetime import datetime,timezone
from pathlib import Path
from .variants import VARIANTS,mechanisms
from .representations import METHODS
HERE=Path(__file__).resolve().parent;ROOT=HERE.parents[1];OUT=HERE/'results'
def dump(path,data):path.write_text(json.dumps(data,indent=2)+'\n')
def runtime_files():
 own=[p for p in HERE.glob('*.py') if p.name not in ('report.py','fetch_validation.py','prepare.py')]
 comp=ROOT/'experiments/competition';stream=ROOT/'experiments/stream_coding'
 dependencies=[comp/x for x in ['__init__.py','codec.py','context.py','binary_context.py','selector.py','blocksort.py','transforms.py','coding.py','vendor/__init__.py','vendor/codec.py','vendor/configs.py','vendor/entropy.py','vendor/lz77.py']]+[stream/x for x in ['arithmetic.py','rans.py','probability.py']]
 return sorted(set(own+dependencies))
def select(rows,datasets):
 screen=[r for r in rows if r['phase']=='screen' and r['status']=='ok'];by={(r['path'],r['variant']):r for r in screen};dev=[d for d in datasets if d['split']=='dev' and d['family'] in ('text','general')];screen_data=[d for d in datasets if d['phase']=='screen'];scores={};eligible={}
 for name,v in VARIANTS.items():
  if v['category'] not in ('main','control'):continue
  complete=all((d['path'],name) in by for d in screen_data)
  if not complete:continue
  score=sum(by[d['path'],name]['encoded_bytes'] for d in dev);worst=max(by[d['path'],name]['combined_ms'] for d in screen_data if int(d['bytes'])<=70000)
  scores[name]={'bytes':score,'worst_small_ms':worst,'mechanisms':sorted(mechanisms(v)),'stage_count_with_selection':len(mechanisms(v))+1,'eligible':worst<=5000 and len(mechanisms(v))+1<=5}
  eligible[name]=scores[name]['eligible']
 winners=[];choices=[]
 for rep in METHODS:
  candidates=[n for n in scores if VARIANTS[n]['representation']==rep and VARIANTS[n]['category']=='main']
  good=[n for n in candidates if eligible[n]]
  if not candidates:choices.append({'representation':rep,'status':'no_complete_candidate'});continue
  winner=min(good or candidates,key=lambda n:(scores[n]['bytes'],VARIANTS[n]['id']));winners.append(winner);choices.append({'representation':rep,'winner':winner,'eligible':bool(good)})
 controls=['stored','previous_lz','current_simple','current_full'];challengers=[]
 best=min((scores[n]['bytes'] for n in scores if eligible[n] and VARIANTS[n]['category']=='main'),default=10**20)
 for name in sorted(scores,key=lambda n:(scores[n]['bytes'],VARIANTS[n]['id'])):
  if VARIANTS[name]['category']=='main' and name not in winners and not eligible[name] and scores[name]['bytes']<best*.99:challengers.append(name)
  if len(challengers)==2:break
 selected=list(dict.fromkeys(winners+controls+challengers))
 # Greedy full menu uses only training data and actually measured attempt costs.
 candidates=[n for n in winners+['current_simple','previous_lz'] if eligible.get(n)]
 chosen=[];log=[]
 def size(names,ds):return sum(min([int(d['bytes'])+1]+[by[d['path'],n]['encoded_bytes'] for n in names]) for d in ds)
 def projected(names):
  worst=0
  for d in screen_data:
   if int(d['bytes'])>70000:continue
   attempts=[by[d['path'],n] for n in names];winner=min(attempts,key=lambda r:r['encoded_bytes']) if attempts else None
   ms=sum(r['encode_ms'] for r in attempts)+(winner['decode_ms'] if winner and winner['encoded_bytes']<int(d['bytes'])+1 else by[d['path'],'stored']['decode_ms'])
   worst=max(worst,ms)
  return worst
 while True:
  current=size(chosen,dev);options=[]
  for name in candidates:
   if name in chosen:continue
   new=chosen+[name];union=set().union(*(mechanisms(VARIANTS[n]) for n in new));gain=current-size(new,dev);latency=projected(new)
   ok=len(union)+1<=5 and latency<=4500 and gain>=max(64,current*.0025)
   log.append({'menu_before':list(chosen),'candidate':name,'gain_bytes':gain,'projected_worst_ms':latency,'stage_count_with_selection':len(union)+1,'eligible':ok})
   if ok:options.append((gain,-VARIANTS[name]['id'],name))
  if not options:break
  chosen.append(max(options)[2])
 # A later addition may make an earlier branch redundant; prune with same rule.
 changed=True
 while changed and len(chosen)>1:
  changed=False
  for name in list(chosen):
   without=[n for n in chosen if n!=name];cost=size(without,dev)-size(chosen,dev)
   if cost<max(64,size(without,dev)*.0025):chosen=without;changed=True;break
 menus={'five_stage':{'profiles':chosen,'stage_count_with_selection':len(set().union(*(mechanisms(VARIANTS[n]) for n in chosen)))+1 if chosen else 1,'training_bytes':size(chosen,dev),'projected_worst_ms':projected(chosen),'selection_log':log,'rule':'Greedy development savings, <=5 distinct mechanisms including selection; projected<=4500ms; min gain max(64B,0.25%); prune redundant branches.'},'current_simple':{'profiles':['current_simple'],'stage_count_with_selection':4,'training_bytes':size(['current_simple'],dev),'projected_worst_ms':projected(['current_simple']),'rule':'Unchanged reference, even if runtime gate fails'}}
 ablations=[]
 for name in winners+challengers:
  v=VARIANTS[name];rep=v['representation'];coder=v['coder']
  if rep in METHODS:ablations.append(rep+'__raw')
  if rep=='bwt':ablations.extend(['bwt_no_runs__'+coder,'bwt_no_mtf_runs__'+coder])
  if coder=='mixture':ablations.extend(rep+'__'+c for c in ['mixture_fixed','mixture_no_global','mixture_no_previous','mixture_no_parity'])
 if 'current_simple' in chosen:ablations.extend('current_simple_'+s for s in ('without_byte','without_bit16','without_bit256'))
 ablations=[n for n in dict.fromkeys(ablations) if n in VARIANTS]
 selection={'frozen_utc':datetime.now(timezone.utc).isoformat(),'frozen_after_screen_cells':len([r for r in rows if r['phase']=='screen']),'winners':winners,'controls':controls,'challengers':challengers,'selected':selected,'representation_choices':choices,'scores':scores,'ablations':ablations,'selection_data':'20 development text/general inputs; screen runtime checks include4course and4media; fresh validation scores not read'}
 return selection,menus

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--budget',type=float,default=10800);args=parser.parse_args();OUT.mkdir(exist_ok=True)
 assert json.loads((HERE/'correctness.json').read_text())['status']=='passed'
 datasets=list(csv.DictReader((HERE/'datasets.csv').open()))
 for d in datasets:assert hashlib.sha256((ROOT/d['path']).read_bytes()).hexdigest()==d['sha256']
 files=runtime_files();hashes={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in files};previous=0
 if (OUT/'metadata.json').exists():
  old=json.loads((OUT/'metadata.json').read_text());assert old['runtime_sha256']==hashes,'Changed measured source';previous=old.get('elapsed_seconds',0)
  if (OUT/'progress.json').exists():previous=max(previous,json.loads((OUT/'progress.json').read_text())['elapsed_seconds'])
 for p in files:
  dest=OUT/'code'/p.relative_to(ROOT);dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(p,dest)
 dump(OUT/'configs.json',VARIANTS);shutil.copyfile(HERE/'datasets.csv',OUT/'datasets.csv');shutil.copyfile(HERE/'protocol.json',OUT/'protocol.json')
 journal=OUT/'trials.jsonl';rows=[json.loads(l) for l in journal.read_text().splitlines()] if journal.exists() else [];seen={(r['variant'],r['path'],r['phase'],r.get('repeat',1),r.get('removed','')) for r in rows};start=time.monotonic();f=journal.open('a',buffering=1)
 main_names=[n for n,v in VARIANTS.items() if v['category'] in ('main','control')];screen=[d for d in datasets if d['phase']=='screen'];validation=[d for d in datasets if d['phase']=='validation'];target=[d for d in screen if d['split']=='target']
 meta={'status':'running','start_utc':datetime.now(timezone.utc).isoformat(),'budget_seconds':args.budget,'previous_elapsed_seconds':previous,'runtime_sha256':hashes,'screen_planned':len(screen)*len(main_names),'main_profiles':len(main_names),'validation_inputs':len(validation)};dump(OUT/'metadata.json',meta)
 def run(name,d,phase,repeat=1,removed=''):
  key=(name,d['path'],phase,repeat,removed)
  if key in seen:return
  remaining=args.budget-previous-(time.monotonic()-start)
  if remaining<1:raise TimeoutError('Execution budget exhausted')
  command=[sys.executable,'-m','experiments.algorithm_matrix.'+('menu_worker' if name.startswith('menu:') else 'worker'),name[5:] if name.startswith('menu:') else name,d['path']]
  if name.startswith('menu:') and removed:command+=['--remove',removed]
  wall=time.monotonic()
  try:
   result=subprocess.run(command,cwd=ROOT,capture_output=True,text=True,timeout=min(180,remaining))
   if result.returncode:raise RuntimeError(result.stderr[-4000:])
   row=json.loads(result.stdout)
  except subprocess.TimeoutExpired:row=dict(variant=name,path=d['path'],status='timeout',reason='Worker180s or remaining execution budget')
  except Exception as e:row=dict(variant=name,path=d['path'],status='error',reason=str(e))
  row.update(phase=phase,repeat=repeat,removed=removed,split=d['split'],family=d['family'],source_id=d['source_id'],synthetic=d.get('synthetic','False'),worker_wall_seconds=time.monotonic()-wall,elapsed_seconds=previous+time.monotonic()-start)
  f.write(json.dumps(row)+'\n');f.flush();rows.append(row);seen.add(key)
  progress={'completed':len(rows),'phase':phase,'variant':name,'path':d['path'],'elapsed_seconds':row['elapsed_seconds'],'status_counts':dict(Counter(r['status'] for r in rows))};dump(OUT/'progress.json',progress)
  if len(rows)%20==0:print(json.dumps(progress),flush=True)
  if row['status']=='error':raise RuntimeError(str(row))
 try:
  for d in sorted(screen,key=lambda d:(d['split']!='target',d['path'])):
   for name in main_names:run(name,d,'screen')
  if (OUT/'selection.json').exists():selection=json.loads((OUT/'selection.json').read_text());menus=json.loads((OUT/'menus.json').read_text())
  else:
   selection,menus=select(rows,datasets);dump(OUT/'selection.json',selection);dump(OUT/'menus.json',menus)
  meta.update(validation_profiles=selection['selected'],validation_planned=len(validation)*len(selection['selected']),ablation_profiles=selection['ablations'],ablation_planned=len(screen)*len(selection['ablations']));dump(OUT/'metadata.json',meta)
  print(json.dumps({'frozen_winners':selection['winners'],'challengers':selection['challengers'],'menu':menus['five_stage']['profiles']}),flush=True)
  for d in screen:
   for name in selection['ablations']:run(name,d,'ablation')
  for d in validation:
   for name in selection['selected']:run(name,d,'validation')
  for repeat in (2,3):
   for d in target:
    for name in selection['winners']+selection['challengers']:run(name,d,'repeat',repeat)
  # Full selectors and branch removals are frozen before any fresh validation.
  for d in target+validation:
   for name in menus:run('menu:'+name,d,'menu')
   for name in menus['five_stage']['profiles']:run('menu:five_stage',d,'menu_removal',removed=name)
  for repeat in (2,3):
   for d in target:
    for name in menus:run('menu:'+name,d,'menu_repeat',repeat)
  meta['status']='completed'
 except Exception as e:meta['status']='budget_exhausted' if isinstance(e,TimeoutError) else 'failed';meta['reason']=str(e);print(str(e),flush=True)
 finally:
  f.close();meta.update(elapsed_seconds=previous+time.monotonic()-start,end_utc=datetime.now(timezone.utc).isoformat(),completed_trials=len(rows),status_counts=dict(Counter(r['status'] for r in rows)),source_hashes_unchanged=all(hashlib.sha256((ROOT/p).read_bytes()).hexdigest()==h for p,h in hashes.items()));dump(OUT/'metadata.json',meta);print(json.dumps({k:v for k,v in meta.items() if k!='runtime_sha256'}),flush=True)
 if meta['status']!='completed':sys.exit(1)
if __name__=='__main__':main()
