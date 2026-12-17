"""Pilot a complementary bit model, then freeze and verify the full selector.
Run only after the first matrix worker exits, to keep timings sequential.
"""
import argparse,csv,hashlib,json,random,subprocess,sys,time
from pathlib import Path
from . import binary_context
from .codec import decode as base_decode
HERE=Path(__file__).resolve().parent;ROOT=HERE.parents[1];OUT=HERE/'results'
def main():
 parser=argparse.ArgumentParser();parser.add_argument('--total-budget',type=float,default=7200);args=parser.parse_args()
 started=time.monotonic();meta=json.loads((OUT/'metadata.json').read_text());assert meta['status']!='running'
 remaining_at_start=args.total_budget-meta['elapsed_seconds']
 if remaining_at_start<180:raise RuntimeError('Insufficient recorded budget for selection; preserve first-stage evidence')
 def remaining():return remaining_at_start-(time.monotonic()-started)
 def fresh_decode(encoded,original):
  command='import sys;sys.path.insert(0,'+repr(str(ROOT))+');from experiments.competition.selector import decode;sys.stdout.buffer.write(decode(sys.stdin.buffer.read()))'
  result=subprocess.run([sys.executable,'-I','-c',command],cwd='/tmp',input=encoded,capture_output=True,check=True,timeout=60)
  assert result.stdout==original
 data=list(csv.DictReader((HERE/'datasets.csv').open()));targets=[d for d in data if d['split']=='target'];first=[json.loads(x) for x in (OUT/'trials.jsonl').read_text().splitlines()];by={(r['variant'],r['path']):r for r in first if r['status']=='ok'}
 from .bwt_screen import screen as bwt_screen,media_controls
 bwt_decision,bwt_removals=bwt_screen(targets,by,OUT,remaining,fresh_decode)
 bwt_choice=bwt_decision['selected'];p=HERE/'selector.py';source=p.read_text();source=source.replace(" 'bwt':{'family':'bwt','coder':'huff'},"," 'bwt':"+repr(bwt_choice['spec'])+",");p.write_text(source)
 # The selector estimates use the newly measured BWT settings on targets.
 # Development controls measure the actual generic BWT choice. The original
 # BWT profile may compete as a specialist under the same materiality rule.
 for r in bwt_removals:
  if r['variant']==bwt_choice['variant']:by[('W00',r['path'])]={**r,'encoded_bytes':r['bytes']}
 bwt_media=media_controls(data,by,bwt_choice['spec'],OUT,remaining,fresh_decode)
 bwt_baseline={r['path']:{**r,'encoded_bytes':r['bytes']} for r in bwt_media}
 from .discount_screen import screen
 discounted=screen(targets,by,OUT,remaining,fresh_decode)
 p=HERE/'selector.py';source=p.read_text();source=source.replace('DISCOUNT_ORDERS = ()','DISCOUNT_ORDERS = '+repr(tuple(discounted['selected_orders'])));p.write_text(source)
 # Check direct native coder behavior even when raw storage would win.
 rng=random.Random(20261217);profiles=[(1,1),(16,1),(256,1),(16,2),(16,3),(16,4)]
 checks=0
 for profile in profiles:
  for d in [b'',b'x',bytes(range(256)),rng.randbytes(1025),b'abba'*100]:
   z=binary_context.encode(d,*profile,native=True);assert binary_context.decode(z)==d;checks+=1
 (HERE/'binary_correctness.json').write_text(json.dumps(dict(status='passed',native_roundtrips=checks,profiles=profiles),indent=2)+'\n')
 pilot=[]
 with (OUT/'binary_pilot.jsonl').open('w',buffering=1) as f:
  for row in targets:
   d=(ROOT/row['path']).read_bytes()
   for buckets,lanes in profiles:
    if remaining()<120:raise RuntimeError('Budget reserve reached during binary pilot')
    t=time.perf_counter();z=binary_context.encode(d,buckets,lanes);e=time.perf_counter();out=binary_context.decode(z) if z[0]==129 else base_decode(z);end=time.perf_counter();assert out==d
    fresh_decode(z,d)
    r=dict(path=row['path'],buckets=buckets,lanes=lanes,bytes=len(z),encode_ms=(e-t)*1000,decode_ms=(end-e)*1000,combined_ms=(end-t)*1000,roundtrip=True,fresh_process=True);pilot.append(r);f.write(json.dumps(r)+'\n');print('binary',Path(row['path']).name,buckets,lanes,len(z),round((end-t)*1000),flush=True)
 # Candidate menu is fixed from the first-stage target evidence. Select at most
 # one binary profile by incremental target bytes, requiring <=2.5s encode
 # and a projected full encode+decode below 4.5s. Full repeated tests follow.
 from . import selector
 existing={};selector_pilot=[]
 for row in targets:
  d=(ROOT/row['path']).read_bytes();t=time.perf_counter();z,info=selector.encode_with_details(d);e=time.perf_counter();assert selector.decode(z)==d;end=time.perf_counter();existing[row['path']]=len(z)
  selector_pilot.append(dict(path=row['path'],bytes=len(z),encode_ms=(e-t)*1000,decode_ms=(end-e)*1000,combined_ms=(end-t)*1000,roundtrip=True,**info))
 (OUT/'selector_pilot.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in selector_pilot))
 pilot_by={r['path']:r for r in selector_pilot};binary_decisions=[]
 candidates=[]
 for profile in profiles:
  rr=[r for r in pilot if (r['buckets'],r['lanes'])==profile]
  gain=sum(existing[r['path']]-min(existing[r['path']],r['bytes']) for r in rr)
  projected=max(pilot_by[r['path']]['encode_ms']+r['encode_ms']+(r['decode_ms'] if r['bytes']<existing[r['path']] else pilot_by[r['path']]['decode_ms']) for r in rr)
  eligible=gain>=max(64,sum(existing.values())*.0025) and max(r['encode_ms'] for r in rr)<2500 and projected<4500
  binary_decisions.append(dict(profile=profile,incremental_bytes_saved=gain,projected_worst_combined_ms=projected,eligible=eligible))
  if eligible:candidates.append((gain,profile))
 chosen=max(candidates,default=(0,None))[1]
 if chosen:
  p=HERE/'selector.py';s=p.read_text();s=s.replace('BINARY = None','BINARY = '+repr(chosen));p.write_text(s)
 selection=dict(status='frozen_for_full_selector_checks',binary_profile=chosen,binary_incremental_target_savings=max(candidates,default=(0,None))[0],binary_decisions=binary_decisions,binary_minimum_gain='max(64 bytes, 0.25% of reference-selector target sum)',generic_branches=list(selector.GENERAL),format_branches={'audio':list(selector.AUDIO),'image':list(selector.IMAGE),'video':list(selector.VIDEO)},entropy_gate=7.5,based_on='Course targets and predeclared menus; no new validation-driven parameter change',binary_checks=checks,frozen_sha256=hashlib.sha256((HERE/'selector.py').read_bytes()).hexdigest(),stage2_start_utc=__import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat())
 (HERE/'selection.json').write_text(json.dumps(selection,indent=2)+'\n')
 selection['discounted_context_selection']=discounted
 selection['bwt_component_selection']=bwt_decision
 selection['generic_specs']=dict(selector.GENERAL)
 # Select specialist menus on development cells only, requiring a measured
 # >=0.25% family reduction and >=64 bytes per added candidate. This is an
 # engineering materiality rule, fixed before this selection executes.
 from .variants import VARIANTS
 menu_selection={}
 for family,attribute in [('audio','AUDIO'),('image','IMAGE'),('video','VIDEO')]:
  cases=[r for r in data if r['split']=='dev' and r['family']==family and ('B00',r['path']) in by and ('W00',r['path']) in by]
  current={r['path']:min(by[('B00',r['path'])]['encoded_bytes'],bwt_baseline.get(r['path'],by[('W00',r['path'])])['encoded_bytes']) for r in cases}
  # Development evidence: bit planes and a two-byte delta improve real music;
  # BWT with order-1 contexts improves repeated raw-video frames. These are
  # already registered first-stage profiles, routed only to measured families.
  extras={'audio':['P00','P01','D11','U02','U04','W01'],'image':['P01','W01'],'video':['W01']}[family]
  if bwt_choice['variant']!='with_mtf_and_runs':extras+=['W00']
  candidates=[v for v,c in VARIANTS.items() if c['spec']['family']=={'audio':'pcm','image':'image','video':'video'}[family]]+extras
  chosen_menu={};decisions=[];cost={r['path']:by[('B00',r['path'])]['encode_ms']+bwt_baseline.get(r['path'],by[('W00',r['path'])])['encode_ms'] for r in cases}
  decoding={r['path']:min([by[('B00',r['path'])],bwt_baseline.get(r['path'],by[('W00',r['path'])])],key=lambda x:x['encoded_bytes'])['decode_ms'] for r in cases}
  evaluations=[]
  while candidates and current:
   scored=[];round_evaluations={}
   for priority,v in enumerate(candidates):
    gain=sum(max(0,current[r['path']]-by[(v,r['path'])]['encoded_bytes']) for r in cases if (v,r['path']) in by)
    real_cases=[r for r in cases if str(r['synthetic']).lower()!='true']
    real_gain=sum(max(0,current[r['path']]-by[(v,r['path'])]['encoded_bytes']) for r in real_cases if (v,r['path']) in by)
    projected=max((cost[r['path']]+by[(v,r['path'])]['encode_ms']+(by[(v,r['path'])]['decode_ms'] if by[(v,r['path'])]['encoded_bytes']<current[r['path']] else decoding[r['path']]) for r in cases if int(r['bytes'])<=70000 and (v,r['path']) in by),default=0)
    eligible=gain>=max(64,sum(current.values())*.0025) and real_gain>=max(64,sum(current[r['path']] for r in real_cases)*.0025) and projected<4500
    evaluation=dict(round=len(decisions)+1,variant=v,incremental_dev_bytes_saved=gain,incremental_real_dev_bytes_saved=real_gain,projected_worst_combined_ms=projected,eligible=eligible)
    evaluations.append(evaluation);round_evaluations[v]=evaluation
    if eligible:scored.append((gain,-priority,v))
   if not scored:break
   gain,_,v=max(scored);chosen_menu[v]=VARIANTS[v]['spec'];decisions.append(round_evaluations[v]);candidates.remove(v)
   for r in cases:
    if (v,r['path']) in by:
     if by[(v,r['path'])]['encoded_bytes']<current[r['path']]:decoding[r['path']]=by[(v,r['path'])]['decode_ms']
     current[r['path']]=min(current[r['path']],by[(v,r['path'])]['encoded_bytes']);cost[r['path']]+=by[(v,r['path'])]['encode_ms']
  menu_selection[attribute]={'specs':chosen_menu,'decisions':decisions,'candidate_evaluations':evaluations,'dev_cases':len(cases),'minimum_incremental_gain':'max(64 bytes, 0.25%) required both across the family and on real development files','latency_projection':'Combined encode+decode below 4500ms on development inputs up to 70000 bytes','tie_break':'Earlier declared profile; simpler predictor/coder controls precede extensions','eligible_extra_profiles':extras}
 # Replace the proposed specialist menus with literal measured settings.
 p=HERE/'selector.py';source=p.read_text();start=source.index('AUDIO=');end=source.index('\ndef identify',start)
 frozen_menus='\n'.join(attribute+'='+repr(decision['specs']) for attribute,decision in menu_selection.items())+'\n'
 p.write_text(source[:start]+frozen_menus+source[end:])
 selection['specialist_selection']=menu_selection
 selection['format_branches']={family:list(menu_selection[attribute]['specs']) for attribute,family in [('AUDIO','audio'),('IMAGE','image'),('VIDEO','video')]}
 selection['frozen_sha256']=hashlib.sha256((HERE/'selector.py').read_bytes()).hexdigest()
 frozen_files=['selector.py','binary_context.py','context_discount.py','discount_screen.py','bwt_screen.py','final_worker.py','phase_two.py']+list(json.loads((HERE/'correctness.json').read_text())['runtime_sha256'])
 selection['source_sha256']={}
 for file in frozen_files:
  blob=(HERE/file).read_bytes();selection['source_sha256'][file]=hashlib.sha256(blob).hexdigest()
  dest=OUT/'code_phase_two'/file;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(blob)
 (HERE/'selection.json').write_text(json.dumps(selection,indent=2)+'\n')
 # Full selector on all inputs once; three target repeats. Direct removals on
 # targets/dev plus each specialist's own dev family, keeping validation frozen.
 tasks=[]
 for row in data:
  for rep in range(1,4 if row['split']=='target' else 2):tasks.append((row,'',rep))
 specialist_names={}
 for attribute,family in [('AUDIO','audio'),('IMAGE','image'),('VIDEO','video')]:
  for v in menu_selection[attribute]['specs']:specialist_names.setdefault(v,set()).add(family)
 removals=list(selector.GENERAL)+(['binary'] if chosen else [])+(['discount_model'] if discounted['selected_orders'] else [])+['entropy_gate','format_gate','audio','image','video']+list(specialist_names)
 for removal in removals:
  for row in data:
   if row['split'] not in ('target','dev'):continue
   if removal in ('audio','image','video') and row['family']!=removal:continue
   if removal in specialist_names and row['family'] not in specialist_names[removal]:continue
   if removal in list(selector.GENERAL)+['binary','entropy_gate','discount_model'] and row['split']!='target':continue
   if removal=='format_gate' and row['family'] not in ('audio','image','video'):continue
   tasks.append((row,removal,1))
 results=[]
 with (OUT/'selector_trials.jsonl').open('w',buffering=1) as f:
  for i,(row,removal,repeat) in enumerate(tasks):
   if remaining()<90:break
   t=time.monotonic()
   try:
    command=[sys.executable,'-m','experiments.competition.final_worker',row['path'],'--remove',removal,'--repeat',str(repeat)]
    r=subprocess.run(command,cwd=ROOT,text=True,capture_output=True,timeout=min(120,remaining()-30))
    if r.returncode:raise RuntimeError(r.stderr[-2000:])
    result=json.loads(r.stdout);result['status']='ok'
   except Exception as error:result=dict(path=row['path'],remove=removal,repeat=repeat,status='error',reason=str(error))
   result.update(split=row['split'],family=row['family'],source_id=row['source_id'],synthetic=row['synthetic'],worker_wall_seconds=time.monotonic()-t);f.write(json.dumps(result)+'\n');results.append(result)
   if i%10==0:print('selector',i+1,'/',len(tasks),Path(row['path']).name,removal,result['status'],flush=True)
   if result['status']!='ok':break
 elapsed=time.monotonic()-started
 for file,digest in selection['source_sha256'].items():assert hashlib.sha256((HERE/file).read_bytes()).hexdigest()==digest,(file,'changed during selector measurements')
 repeat_checks={}
 for row in targets:
  rr=[r for r in results if r['status']=='ok' and r['path']==row['path'] and not r['remove']]
  repeat_checks[row['path']]=dict(repeats=len(rr),identical=len({r['sha256'] for r in rr})==1)
 if len(results)==len(tasks):assert all(r['repeats']==3 and r['identical'] for r in repeat_checks.values()),'Target repetitions were not deterministic'
 summary=dict(status='completed' if len(results)==len(tasks) and all(r['status']=='ok' for r in results) and len(bwt_removals)==12 else 'failed' if any(r['status']=='error' for r in results) else 'budget_exhausted',cells=len(results),planned_cells=len(tasks),elapsed_seconds=elapsed,total_benchmark_seconds=meta['elapsed_seconds']+elapsed,total_budget_seconds=args.total_budget,budget_remaining_seconds=max(0,remaining()),bwt_removal_cells=len(bwt_removals),successful=sum(r['status']=='ok' for r in results),sample_gate_failures=[{k:r[k] for k in ('path','remove','combined_ms')} for r in results if r['status']=='ok' and not r['remove'] and r['input_bytes']<=70000 and r['combined_ms']>=5000],target_lengths={Path(r['path']).name:r['bytes'] for r in results if r['status']=='ok' and r['split']=='target' and not r['remove']})
 summary['target_repeat_determinism']=repeat_checks
 summary['discount_pilot_cells']=discounted['pilot_cells'];summary['binary_pilot_cells']=len(pilot);summary['bwt_media_control_cells']=len(bwt_media)
 (OUT/'selector_summary.json').write_text(json.dumps(summary,indent=2)+'\n');print(json.dumps(summary),flush=True)
if __name__=='__main__':main()
