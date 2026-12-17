"""Freeze the datasets and algorithm-first protocol before timed screening."""
import csv,hashlib,json,platform,sys
from collections import Counter
from pathlib import Path
from .variants import VARIANTS,mechanisms
HERE=Path(__file__).resolve().parent;ROOT=HERE.parents[1]
def main():
 old=list(csv.DictReader((ROOT/'experiments/competition/datasets.csv').open()));new=list(csv.DictReader((HERE/'validation.csv').open()));rows=[]
 media={'excerpt_music_3s.wav','0_jackson_0.wav','hopper.ppm','crop_foreman.y4m'}
 for r in old:
  if r['split']=='target' or r['split']=='dev' and r['synthetic']=='False' and (r['family'] in ('text','general') or Path(r['path']).name in media):
   rows.append({**r,'phase':'screen'})
 rows.extend({**r,'phase':'validation'} for r in new)
 assert sum(r['phase']=='screen' and r['split']=='dev' for r in rows)==24
 assert sum(r['split']=='target' for r in rows)==4 and len(new)==48
 fields=list(dict.fromkeys(k for r in rows for k in r))
 with (HERE/'datasets.csv').open('w',newline='') as f:
  w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
 # Source novelty checks use data only; never run a compressor on validation here.
 prior=[(ROOT/r['path']).read_bytes() for r in old];overlap=[]
 for r in new:
  data=(ROOT/r['path']).read_bytes();chunks=[data[i:i+64] for i in range(0,max(0,len(data)-63),4096)]
  hits=sum(any(chunk in p for p in prior) for chunk in chunks if len(set(chunk))>4)
  meaningful=sum(len(set(chunk))>4 for chunk in chunks)
  overlap.append({'path':r['path'],'sampled_informative_64byte_chunks':meaningful,'chunks_found_in_previous_inputs':hits,'note':'Sparse overlap diagnostic, not proof of source independence'})
 (HERE/'novelty_checks.json').write_text(json.dumps(dict(exact_hash_overlap=False,declared_source_group_overlap=False,fresh_files=48,fresh_source_groups=len(set(r['source_id'] for r in new)),sampled_overlap=overlap),indent=2)+'\n')
 protocol=dict(status='registered_before_timed_screen',objective='Explain algorithm differences on text/general data; course targets reported separately.',primary_metric='sum(encoded bytes)/sum(original bytes), lower better',incremental_metric='sum(parent bytes-candidate bytes)/sum(original bytes), positive means extra bits saved per original bit',main_profiles=70,main_screen_cells=70*28,screen={'development_text_general':20,'development_media':4,'course_targets':4},fresh_validation={'text':32,'general_local_ELF':8,'audio':2,'image':2,'video':4,'files':48,'source_groups':44},selection_rule='For each of eight representations choose smallest total encoded bytes on20developmenttext/general files among complete successful profiles with <=5mechanisms including selection and <=5000ms on every screened input<=70000B. If no eligible profile, validate size-best as explicitly ineligible evidence. Add unchanged stored, previous_lz, current_simple, current_full controls. Up to2 unconstrained challengers only if >1% smaller development aggregate than best eligible single profile.',timing='One worker at a time; encoding+returned decoding timed. Native/fresh checks outside codec latency but inside experimental walltime. Worker-process peakRSS includes interpreter/imports. Three total measurements per finalist/course pair.',menus='Before fresh validation, greedy training-size selection from eligible representation finalists plus current_simple and previous_lz; require >=0.25% incremental training-byte gain, union<=5 mechanisms including selection and projected <=4500ms on screened <=70KB cases. Measure full menu latency separately. Also test removing each selected branch. No validation-driven retuning.',ablations='For each representation finalist remove entropy coding (raw representation control); use existing representation/parser/model parents, add BWT run/MTF removals for selected BWT coder. If mixture wins unconstrained challenge, remove each expert and adaptive weights. If current_simple enters the menu, remove each of its three predictor configurations separately. Ablation inputs are the same28screen inputs; do not select new candidates from these post-selection results.',fixed_settings={'lz_window':32768,'lz_search_probes':32,'lz_max_length':258,'bwt_block':65536,'entropy_chunk':1048576,'ppm_max_order':5,'binary_profile':[256,1],'static_normalized_total':4096,'block_huffman_bytes':4096,'repair_rule_cap':65536},limitations=['LZ cost parser is optimal only on its declared restricted graph for frozen surrogate costs.','Dictionary and grammar methods use varint byte serialization; rankings are not universal rankings of those algorithm families.','Explicit-pointer Vitter update implements the algorithm without the paper floating-tree speed optimization.','Fresh texts emphasize literature and source code; binaries are local ELF excerpts.','Fresh stills are grayscale frames sharing video source groups; no broad color-image claim.','Fresh source-group disjointness is checked at declared provenance granularity; sampled text overlap diagnostic is not a proof.','Candidate stage count is not a measure of implementation difficulty.','Parameter variants are fixed from prior evidence; no broad tuning sweep.'])
 (HERE/'protocol.json').write_text(json.dumps(protocol,indent=2)+'\n')
 (HERE/'environment.json').write_text(json.dumps(dict(python=sys.version,platform=platform.platform(),cpu=next((line.split(':',1)[1].strip() for line in Path('/proc/cpuinfo').read_text().splitlines() if line.startswith('model name')),''),worker_concurrency=1,cpu_affinity_or_frequency_lock=False),indent=2)+'\n')
 (HERE/'algorithm_catalog.json').write_text(json.dumps({n:{**v,'mechanisms':sorted(mechanisms(v)),'mechanisms_including_selection':len(mechanisms(v))+1} for n,v in VARIANTS.items()},indent=2)+'\n')
 print(json.dumps({'screen':28,'fresh_validation':48,'main_profiles':70,'conditional_ablations':45,'novelty_warning_files':[r['path'] for r in overlap if r['chunks_found_in_previous_inputs']>2]}))
if __name__=='__main__':main()
