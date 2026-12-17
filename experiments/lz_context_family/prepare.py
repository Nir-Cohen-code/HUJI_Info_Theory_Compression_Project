"""Select inputs by named sources before inspecting new candidate results."""
import csv,json,platform,sys
from pathlib import Path
HERE=Path(__file__).resolve().parent;ROOT=HERE.parents[1]
def main():
 rows=list(csv.DictReader((ROOT/'experiments/competition/datasets.csv').open()))
 sources={'canterbury/alice29.txt','wikipedia_20060303','canterbury/fields.c','silesia/samba','canterbury/kennedy.xls','large/E.coli','silesia/ooffice','silesia/sao'}
 media={'excerpt_music_3s.wav','hopper.ppm','crop_foreman.y4m'}
 chosen=[]
 for r in rows:
  phase=None
  if r['split']=='target':phase='screen'
  elif r['split']=='dev' and ((r['source_id'] in sources and 'text8/' not in r['path']) or Path(r['path']).name in media):phase='screen'
  elif r['split'] in ('validation','validation_reused'):phase='validation'
  if phase:r=dict(r,phase=phase);chosen.append(r)
 assert sum(r['phase']=='screen' for r in chosen)==15
 assert sum(r['phase']=='validation' for r in chosen)==33
 with (HERE/'datasets.csv').open('w',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(chosen[0]));w.writeheader();w.writerows(chosen)
 protocol=dict(status='registered_before_measurement',question='Does LZ parsing or Huffman encoding before current context/arithmetic coding improve complete size?',scope='15-input full screen (4 course, 8 real text/general development, 3 real media development); frozen candidate shortlist validated on 24 reused text/general + 9 new-media inputs.',selection='Choose best screen-course and best screen-text/general-development profile within each non-identity preprocessing family; retain matched parent chains and identity controls. Freeze before validation. Existing validation data are reused evidence, not pristine holdout.',metrics={'ratio':'sum(output bytes)/sum(input bytes), lower better','saved_bits_per_original_bit':'1-ratio','incremental_stage_savings':'sum(parent bytes - candidate bytes)/sum(input bytes)'},safety='Every returned and native stream must decode exactly; fresh decoder is given native bytes only. No compression libraries. Intermediate expansion and every header count.',timing='Sequential workers. Encoding + returned decoding timed; native/fresh verification outside codec latency but within experiment wall time. Timeout 180s per worker. One run per broad cell, three repetitions of finalists on course files.',complexity='Count LZ, stream split, Huffman, byte model, binary model, arithmetic, and selection separately. Multiple parameter settings of same implementation share an algorithm count but still cost time.',limitations=['Screen is selected subset of prior corpus, not exhaustive.','Course files are optimization targets.','All validation sources were seen in previous study; no new holdout claim.','Fixed framing and block boundaries can differ from historical codecs.','Timed shortlisted candidates do not establish latency of trying their entire portfolio.'],python=sys.version,platform=platform.platform())
 (HERE/'protocol.json').write_text(json.dumps(protocol,indent=2)+'\n')
 print(json.dumps({'screen':15,'validation':33}))
if __name__=='__main__':main()
