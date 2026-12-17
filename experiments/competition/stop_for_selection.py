"""Orderly budget reallocation for an already running first-stage sweep.

Only the explicitly identified run_matrix process and its own children can be
interrupted. Complete journal records are preserved; uncommitted work is logged.
"""
import argparse
import json
import os
import signal
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

OUT = Path(__file__).resolve().parent/'results'


def arguments(pid):
    try:
        return (Path('/proc')/str(pid)/'cmdline').read_bytes().split(b'\0')
    except OSError:
        return []


def children(pid):
    result = []
    try:
        direct = (Path('/proc')/str(pid)/'task'/str(pid)/'children').read_text().split()
    except OSError:
        return result
    for value in direct:
        child = int(value)
        result.append(child)
        result.extend(children(child))
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--pid',type=int,required=True)
    parser.add_argument('--minimum-seconds',type=float,default=5400)
    args = parser.parse_args()
    meta = json.loads((OUT/'metadata.json').read_text())
    start = datetime.fromisoformat(meta['start_utc'])
    elapsed = (datetime.now(timezone.utc)-start).total_seconds()
    if meta['status']!='running' or elapsed<args.minimum_seconds:
        raise RuntimeError('No eligible running sweep at the requested budget checkpoint')
    argv = arguments(args.pid)
    if b'experiments.competition.run_matrix' not in argv:
        raise RuntimeError('PID does not identify this matrix runner')
    descendants = children(args.pid)
    active = [{'pid':pid,'arguments':[x.decode(errors='replace') for x in arguments(pid) if x]}
              for pid in descendants]
    os.kill(args.pid,signal.SIGINT)
    for pid in reversed(descendants):
        try:
            os.kill(pid,signal.SIGTERM)
        except ProcessLookupError:
            pass
    for _ in range(50):
        if not arguments(args.pid):
            break
        time.sleep(.1)
    if arguments(args.pid):
        raise RuntimeError('Runner has not exited; do not start another worker')
    if any(arguments(pid) for pid in descendants):
        raise RuntimeError('A worker has not exited; do not overlap benchmarks')
    blob = (OUT/'trials.jsonl').read_bytes()
    end = blob.rfind(b'\n')+1
    if end != len(blob):
        (OUT/'trials_uncommitted_tail.txt').write_bytes(blob[end:])
        (OUT/'trials.jsonl').write_bytes(blob[:end])
    rows = [json.loads(line) for line in blob[:end].splitlines()]
    now = datetime.now(timezone.utc)
    elapsed = (now-start).total_seconds()
    progress = json.loads((OUT/'progress.json').read_text())
    event = dict(reason='Reserve remaining confirmed benchmark budget for full-selector checks and removals',
                 checkpoint_seconds=args.minimum_seconds,actual_elapsed_seconds=elapsed,
                 utc=now.isoformat(),interrupted_descendants=active,
                 discarded_uncommitted_journal_bytes=len(blob)-end,
                 completed_records_preserved=len(rows))
    (OUT/'run_interruption.json').write_text(json.dumps(event,indent=2)+'\n')
    meta.update(status='stopped_for_selector_reserve',elapsed_seconds=elapsed,
                completed_cells=len(rows),planned_cells=progress['planned'],
                status_counts=dict(Counter(r['status'] for r in rows)),
                end_utc=now.isoformat(),budget_remaining_seconds=max(0,meta['budget_seconds']-elapsed),
                stop_reason=event['reason'])
    (OUT/'metadata.json').write_text(json.dumps(meta,indent=2)+'\n')
    print(json.dumps({k:v for k,v in meta.items() if k not in ('runtime_sha256',)}),flush=True)


if __name__=='__main__':
    main()
