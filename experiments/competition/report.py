"""Summarize committed records, preserving missing/not-applicable cells."""
import csv,hashlib,html,json
from collections import defaultdict,Counter
from pathlib import Path
HERE=Path(__file__).resolve().parent;OUT=HERE/'results'
def write_csv(name,rows,fields=None):
 if fields is None:fields=list(rows[0]) if rows else []
 with (OUT/name).open('w',newline='') as f:
  w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');w.writeheader();w.writerows(rows)
def main():
 data=list(csv.DictReader((OUT/'datasets.csv').open()));configs=json.loads((OUT/'configs.json').read_text());meta=json.loads((OUT/'metadata.json').read_text())
 blob=(OUT/'trials.jsonl').read_bytes();end=blob.rfind(b'\n')+1;screen_rows=[json.loads(x) for x in blob[:end].splitlines()]
 baseline_rows=[json.loads(x) for x in (OUT/'baseline_completion.jsonl').read_text().splitlines()] if (OUT/'baseline_completion.jsonl').exists() else []
 rows=screen_rows+baseline_rows;good=[r for r in rows if r['status']=='ok'];by={(r['variant'],r['path']):r for r in good}
 fields=list(dict.fromkeys(k for r in rows for k in r));write_csv('trials.csv',rows,fields)
 na={(r['variant'],r['path']) for r in json.loads((OUT/'not_applicable.json').read_text())}
 matrix=[]
 for d in data:
  row={k:d[k] for k in ['path','family','split','source_id','bytes','synthetic']}
  for v in configs:row[v]=by[(v,d['path'])]['encoded_bytes'] if (v,d['path']) in by else 'not_applicable' if (v,d['path']) in na else 'not_completed'
  matrix.append(row)
 write_csv('matrix_bytes.csv',matrix)
 effects=[]
 for v,config in configs.items():
  parent=config['parent']
  if not parent:continue
  pairs=[(r,by[(parent,r['path'])]) for r in good if r['variant']==v and (parent,r['path']) in by]
  for split,family in sorted({(r['split'],r['family']) for r,p in pairs}):
   rr=[(r,p) for r,p in pairs if r['split']==split and r['family']==family]
   vb=sum(r['encoded_bytes'] for r,p in rr);pb=sum(p['encoded_bytes'] for r,p in rr)
   effects.append(dict(variant=v,parent=parent,question=config['question'],split=split,family=family,paired_cases=len(rr),candidate_bytes=vb,parent_bytes=pb,saved_bytes=pb-vb,percent_saved=100*(pb-vb)/pb if pb else 0,candidate_encode_ms_sum=sum(r['encode_ms'] for r,p in rr),parent_encode_ms_sum=sum(p['encode_ms'] for r,p in rr),synthetic_cases=sum(str(r['synthetic']).lower()=='true' for r,p in rr)))
 write_csv('paired_effects.csv',effects)
 targets=[d for d in data if d['split']=='target'];target_results=[]
 for v,c in configs.items():
  rr=[by.get((v,d['path'])) for d in targets]
  if all(rr):target_results.append(dict(variant=v,bytes=[r['encoded_bytes'] for r in rr],total=sum(r['encoded_bytes'] for r in rr),worst_combined_ms=max(r['combined_ms'] for r in rr)))
 target_results.sort(key=lambda r:r['total'])
 baseline=next((r for r in target_results if r['variant']=='B00'),None)
 oracle=[]
 for d in targets:
  rr=[r for r in good if r['path']==d['path']]
  if rr:
   best=min(rr,key=lambda r:r['encoded_bytes']);oracle.append(dict(input=Path(d['path']).name,variant=best['variant'],bytes=best['encoded_bytes']))
 summary=dict(status=meta['status'],recorded_successes=len(good),recorded_non_successes=len(rows)-len(good),planned_cells=meta.get('planned_cells',len(data)*len(configs)-len(na)),committed_prefix_bytes=end,committed_prefix_sha256=hashlib.sha256(blob[:end]).hexdigest(),targets=target_results,baseline=baseline,per_file_oracle_not_a_measured_selector=oracle,completed_by_family=dict(Counter(r['family'] for r in good)),elapsed_seconds=meta.get('elapsed_seconds',max((r['elapsed_seconds'] for r in rows),default=0)))
 summary['initial_sweep_cells']=len(screen_rows);summary['followup_baseline_cells']=len(baseline_rows);summary['committed_prefix_source']='trials.jsonl; baseline_completion.jsonl is a separate follow-up journal'
 summary['initial_sweep_elapsed_seconds']=summary['elapsed_seconds']
 summary['baseline_completion_seconds']=json.loads((OUT/'baseline_completion_summary.json').read_text())['elapsed_seconds'] if (OUT/'baseline_completion_summary.json').exists() else 0
 summary['elapsed_seconds']+=summary['baseline_completion_seconds']
 (OUT/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
 body=['<!doctype html><html><meta charset="utf-8"><title>Handwritten compression experiments</title><style>body{font:16px system-ui;margin:40px;max-width:1200px;color:#172033}table{border-collapse:collapse;width:100%;font-size:14px}th,td{padding:9px;text-align:left;border-bottom:1px solid #ddd}th{background:#eef2fa}h1,h2{color:#293e8b}.note{background:#f1f4f8;padding:16px}a{color:#174aa0}</style>', '<h1>Handwritten compression experiment matrix</h1>',f'<p class="note">Status: {html.escape(meta["status"])}. {len(good):,} successful cells; {len(rows)-len(good)} other recorded cells. All values are complete output bytes. A per-file best is an oracle, not a measured selector.</p>', '<p><a href="matrix_bytes.csv">Full size matrix</a> · <a href="paired_effects.csv">Matched feature effects</a> · <a href="trials.csv">Timing and correctness records</a> · <a href="configs.json">Exact settings</a> · <a href="../README.md">Methods and limitations</a></p>', '<h2>Four course targets</h2><table><tr><th>Configuration</th>'+''.join('<th>'+html.escape(Path(d['path']).name)+'</th>' for d in targets)+'<th>Sum</th><th>Worst encode + decode (ms)</th></tr>']
 for r in target_results:body.append('<tr><td>'+html.escape(r['variant'])+'</td>'+''.join(f'<td>{v:,}</td>' for v in r['bytes'])+f'<td>{r["total"]:,}</td><td>{r["worst_combined_ms"]:.1f}</td></tr>')
 body+=['</table><h2>Matched changes on the course targets</h2><table><tr><th>Change</th><th>Parent</th><th>Cases</th><th>Bytes saved</th><th>Percent saved</th></tr>']
 for r in effects:
  if r['split']=='target':body.append(f'<tr><td>{html.escape(r["variant"]+": "+r["question"])}</td><td>{r["parent"]}</td><td>{r["paired_cases"]}</td><td>{r["saved_bytes"]:,}</td><td>{r["percent_saved"]:.2f}%</td></tr>')
 body+=['</table><p>Course targets were used for optimization. Existing corpus validation was reused. Real and synthetic media are labeled in datasets.csv; frames and crops share source groups. A finite test suite does not prove correctness for all byte strings.</p></html>']
 (OUT/'report.html').write_text('\n'.join(body));print({k:v for k,v in summary.items() if k not in ('targets','per_file_oracle_not_a_measured_selector')})
if __name__=='__main__':main()
