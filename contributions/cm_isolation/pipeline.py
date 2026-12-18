"""Execute both registered matrices and generate all-effects reports on completion."""
import subprocess
import sys
from pathlib import Path
from compression_lab.common import ROOT, read_json, digest
from compression_lab.runner import run
from compression_lab.report import report
from .report import main as focused_report, MAIN, TIMING


def main():
    correctness=read_json(Path(__file__).parent/'correctness.json')
    if correctness['status']!='passed':raise RuntimeError('Correctness preparation did not pass')
    for name in ('codec.py','options.py'):
        p=Path(__file__).parent/name
        key=str(p.relative_to(ROOT))
        if digest(p.read_bytes())!=correctness['source_sha256'][key]:
            raise RuntimeError('Codec changed after correctness preparation: '+name)
    subprocess.run([sys.executable,'-m','unittest','discover','-s','tests','-v'],cwd=ROOT,check=True)
    try:
        for plan,run_id in [('cm-isolation.json',MAIN),('cm-isolation-timing.json',TIMING)]:
            existing=(ROOT/'benchmarks/runs'/run_id/'manifest.json').exists()
            out=run(ROOT,ROOT/'benchmarks/plans'/plan,run_id,resume=existing)
            result=report(out)
            focused_report()
            if result['status']!='completed' or result['audit']['status']!='passed':
                raise RuntimeError('Matrix incomplete or failed: '+run_id)
    finally:
        focused_report()
    print('Both registered isolation matrices completed; every effect is retained in the report.',flush=True)


if __name__=='__main__':main()
