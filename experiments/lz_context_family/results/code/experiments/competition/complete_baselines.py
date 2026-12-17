"""Complete missing baseline controls without repeating the broad sweep."""
import csv
import hashlib
import json
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT = HERE/'results'


def main():
    started = time.monotonic()
    summary = json.loads((OUT/'selector_summary.json').read_text())
    assert summary['status']=='completed' and not summary['sample_gate_failures']
    previous_seconds = summary['total_benchmark_seconds']
    first = [json.loads(x) for x in (OUT/'trials.jsonl').read_text().splitlines()]
    present = {r['path'] for r in first if r['variant']=='B00' and r['status']=='ok'}
    final = {r['path']:r for r in [json.loads(x) for x in (OUT/'selector_trials.jsonl').read_text().splitlines()]
             if r['status']=='ok' and not r['remove'] and r['repeat']==1}
    data = list(csv.DictReader((HERE/'datasets.csv').open()))
    tasks = [r for r in data if r['path'] not in present]
    checks = json.loads((HERE/'correctness.json').read_text())
    for name,digest in checks['runtime_sha256'].items():assert hashlib.sha256((HERE/name).read_bytes()).hexdigest()==digest
    results = []
    with (OUT/'baseline_completion.jsonl').open('w',buffering=1) as journal:
        for row in tasks:
            remaining = 7200-previous_seconds-(time.monotonic()-started)
            if remaining < 10:break
            wall = time.monotonic()
            run = subprocess.run([sys.executable,'-m','experiments.competition.worker','B00',row['path']],
                                 cwd=ROOT,text=True,capture_output=True,timeout=min(90,remaining))
            if run.returncode:raise RuntimeError(run.stderr[-2000:])
            result = json.loads(run.stdout)
            assert result['status']=='ok'
            assert result['encoded_bytes']==next(a['bytes'] for a in final[row['path']]['attempts'] if a['name']=='lz')
            result.update(stage='baseline_completion',split=row['split'],family=row['family'],source_id=row['source_id'],
                          synthetic=row['synthetic'],worker_wall_seconds=time.monotonic()-wall,
                          elapsed_seconds=time.monotonic()-started,selector_attempt_bytes_match=True)
            results.append(result);journal.write(json.dumps(result)+'\n')
    assert len(results)==len(tasks),'Incomplete baseline controls'
    elapsed = time.monotonic()-started
    report = dict(status='completed',cells=len(results),elapsed_seconds=elapsed,
                  total_benchmark_seconds=previous_seconds+elapsed,total_budget_seconds=7200,
                  status_counts=dict(Counter(r['status'] for r in results)),
                  source_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  role='Fresh native/returned/fresh-process baseline checks; every size matches the final selector LZ attempt')
    (OUT/'baseline_completion_summary.json').write_text(json.dumps(report,indent=2)+'\n')
    summary['baseline_completion_cells']=len(results)
    summary['baseline_completion_seconds']=elapsed
    summary['total_benchmark_seconds']=previous_seconds+elapsed
    summary['budget_remaining_seconds']=max(0,7200-summary['total_benchmark_seconds'])
    (OUT/'selector_summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    print(json.dumps(report),flush=True)


if __name__=='__main__':main()
