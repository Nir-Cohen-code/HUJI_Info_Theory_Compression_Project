"""Read-only analysis of durable measurements; never infer unmeasured cells."""
import csv
import hashlib
import html
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from .variants import mechanisms

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT = HERE / 'results'

TERMS = {
    'identity': 'Original bytes; isolates the entropy coder.',
    'lz_greedy': 'LZ77: take the longest available match immediately.',
    'lz_lazy': 'LZ77: delay one byte when the next match is longer.',
    'lz_cost': 'LZ77: dynamic programming over a restricted match graph using frozen surrogate bit costs. Not globally optimal final size.',
    'lz78': 'Build a phrase dictionary; emit a prefix index and next symbol.',
    'lzw': 'Build a phrase dictionary; emit phrase codes. This implementation serializes codes as byte varints.',
    'bwt': 'Block sorting (BWT), then move-to-front (MTF), then zero runs: three distinct transforms.',
    'repair': 'Re-Pair: repeatedly replace the most frequent nonoverlapping adjacent pair; transmit the grammar.',
    'huffman': 'One static canonical Huffman codebook, transmitted in the output.',
    'fgk': 'FGK adaptive Huffman: update a synchronized tree after each symbol.',
    'vitter': 'Vitter Algorithm A adaptive Huffman; explicit pointer/block updates, without floating-tree speed optimization.',
    'static_arithmetic': 'Arithmetic intervals using transmitted normalized frequencies.',
    'adaptive_arithmetic': 'Order-zero arithmetic coding; synchronized symbol counts learn online.',
    'rans': 'Range asymmetric numeral systems (rANS), with the same static frequencies as static arithmetic.',
    'ppm': 'Order-5 byte-context prediction with escapes/exclusion, then arithmetic coding.',
    'binary': 'Bit prediction using previous-byte context and current-byte prefix, then arithmetic coding.',
    'mixture': 'Three bit predictors plus adaptive mixing weights and arithmetic coding; complexity counted separately.',
    'block_huffman': 'A separate transmitted Huffman model for each 4,096-byte block.',
    'conditional_huffman': 'Separate Huffman models for LZ token fields, or previous-byte high nibble for original bytes.',
    'stored': 'Original bytes plus a one-byte format tag.',
    'previous_lz': 'Earlier handwritten lazy LZ/Huffman baseline, retaining its own wire format.',
    'current_simple': 'Earlier byte-context and two binary-context configurations, arithmetic coding, and smallest-output selection.',
    'current_full': 'Earlier full competition selector, including its format-specific candidates and gates.',
}


def read_json(name, default=None):
    p = OUT / name
    return json.loads(p.read_text()) if p.exists() else default


def write_csv(name, rows, columns=None):
    columns = columns or list(dict.fromkeys(k for row in rows for k in row))
    with (OUT / name).open('w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        for row in rows:
            w.writerow({k: json.dumps(v) if isinstance(v, (dict, list)) else v for k, v in row.items()})


def esc(value):
    return html.escape(str(value))


def table(columns, rows):
    return '<div class="scroll"><table><thead><tr>' + ''.join('<th>'+esc(c)+'</th>' for c in columns) + '</tr></thead><tbody>' + ''.join('<tr>'+''.join('<td>'+esc(x)+'</td>' for x in row)+'</tr>' for row in rows) + '</tbody></table></div>'


def cohort(d):
    if d['split'] == 'target':
        return 'course_targets'
    return ('fresh_' if d['phase'] == 'validation' else 'development_') + d['family']


def main():
    configs = read_json('configs.json', {})
    data = list(csv.DictReader((HERE / 'datasets.csv').open()))
    ds = {d['path']: d for d in data}
    rows = []
    journal = OUT / 'trials.jsonl'
    if journal.exists():
        for line in journal.read_text().splitlines():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                # A live writer may not have completed the final line yet.
                if line != journal.read_text().splitlines()[-1]:
                    raise
    meta = read_json('metadata.json', {})
    selection = read_json('selection.json', {})
    menus = read_json('menus.json', {})
    ok = [r for r in rows if r['status'] == 'ok']
    by = {(r['phase'], r['variant'], r['path'], r.get('removed', '')): r for r in ok if r.get('repeat', 1) == 1}
    write_csv('trials.csv', rows)
    main_names = [n for n, v in configs.items() if v['category'] in ('main', 'control')]
    coverage = []
    for d in data:
        names = main_names if d['phase'] == 'screen' else selection.get('selected', [])
        for name in names:
            r = next((r for r in rows if r['phase'] == d['phase'] and r['variant'] == name and r['path'] == d['path']), None)
            coverage.append(dict(phase=d['phase'], path=d['path'], variant=name, status=r['status'] if r else 'pending', encoded_bytes=r.get('encoded_bytes') if r else None))
    write_csv('coverage.csv', coverage)
    profile_status = []
    for name, spec in configs.items():
        attempted = sum(r['variant'] == name and r['phase'] in ('screen', 'ablation') for r in rows)
        if spec['category'] != 'ablation':
            state = 'complete' if attempted == 28 else 'pending_or_partial'
        elif not selection:
            state = 'conditional_pending_selection'
        elif name not in selection.get('ablations', []):
            state = 'condition_not_triggered'
        else:
            state = 'complete' if attempted == 28 else 'pending_or_partial'
        profile_status.append(dict(variant=name, category=spec['category'], status=state, attempted_screen_or_ablation=attempted, stages_including_selection=len(mechanisms(spec))+1, mechanisms=sorted(mechanisms(spec)), question=spec['question']))
    write_csv('profile_status.csv', profile_status)

    # A complete cohort is required for ranking; partial totals remain explicitly labeled.
    groups = defaultdict(list)
    for r in ok:
        if r.get('repeat', 1) == 1 and r['phase'] in ('screen', 'validation', 'ablation', 'menu', 'menu_removal'):
            groups[r['phase'], cohort(ds[r['path']]), r['variant'], r.get('removed', '')].append(r)
    aggregate = []
    for (phase, group, name, removed), cells in sorted(groups.items()):
        expected = sum(cohort(d) == group for d in data)
        original = sum(r['input_bytes'] for r in cells)
        encoded = sum(r['encoded_bytes'] for r in cells)
        native = sum(r['native_bytes'] for r in cells)
        aggregate.append(dict(phase=phase, cohort=group, variant=name, removed=removed, measured=len(cells), expected=expected, complete=len(cells)==expected, original_bytes=original, encoded_bytes=encoded, native_bytes=native, compressed_bits_per_original_bit=encoded/original if original else None, saved_bits_per_original_bit=1-encoded/original if original else None, native_bits_per_original_bit=native/original if original else None, worst_combined_ms=max(r['combined_ms'] for r in cells), mean_combined_ms=sum(r['combined_ms'] for r in cells)/len(cells), peak_rss_kib=max(r['peak_rss_kib'] for r in cells), over_5s_small_files=sum(r['input_bytes']<=70000 and r['combined_ms']>5000 for r in cells)))
    write_csv('cohorts.csv', aggregate)

    # Pair only identical inputs; effects never compare aggregates over unequal subsets.
    pairs = []
    for r in ok:
        if r.get('repeat', 1) != 1:
            continue
        name = r['variant']; spec = configs.get(name, {}); phase = r['phase']
        parents = []
        if spec.get('parent'):
            parents.append((spec['parent'], 'registered_parent'))
        if spec.get('category') == 'main':
            base = spec['representation']+'__huffman'
            if base != name and base in configs:
                parents.append((base, 'same_representation_huffman'))
            raw = spec['representation']+'__raw'
            if raw in selection.get('ablations', []):
                parents.append((raw, 'remove_entropy_stage'))
            parents.append(('current_simple', 'existing_simple_control'))
        if phase == 'menu':
            if name != 'menu:current_simple':
                parents.append(('menu:current_simple', 'actual_complete_menu_comparison'))
        if phase == 'menu_removal':
            # Candidate is the full menu; parent is that same menu without one branch.
            full = by.get(('menu', name, r['path'], ''))
            if full:
                gain = r['encoded_bytes'] - full['encoded_bytes']
                pairs.append(dict(phase=phase, cohort=cohort(ds[r['path']]), path=r['path'], candidate=name, parent='without '+r['removed'], comparison='retained_branch', original_bytes=r['input_bytes'], parent_bytes=r['encoded_bytes'], candidate_bytes=full['encoded_bytes'], saved_bytes=gain, extra_bits_saved_per_original_bit=gain/r['input_bytes'], candidate_minus_parent_ms=full['combined_ms']-r['combined_ms']))
            continue
        for parent, kind in dict.fromkeys(parents):
            p = by.get((phase, parent, r['path'], ''))
            if not p and phase in ('screen', 'ablation'):
                p = by.get(('screen', parent, r['path'], '')) or by.get(('ablation', parent, r['path'], ''))
            if not p:
                continue
            gain = p['encoded_bytes']-r['encoded_bytes']
            pairs.append(dict(phase=phase, cohort=cohort(ds[r['path']]), path=r['path'], candidate=name, parent=parent, comparison=kind, original_bytes=r['input_bytes'], parent_bytes=p['encoded_bytes'], candidate_bytes=r['encoded_bytes'], saved_bytes=gain, extra_bits_saved_per_original_bit=gain/r['input_bytes'], candidate_minus_parent_ms=r['combined_ms']-p['combined_ms']))
    write_csv('paired_effects.csv', pairs)
    paired_groups = defaultdict(list)
    for p in pairs:
        paired_groups[p['phase'], p['cohort'], p['candidate'], p['parent'], p['comparison']].append(p)
    effects = []
    for key, cells in sorted(paired_groups.items()):
        n = sum(c['original_bytes'] for c in cells)
        saved = sum(c['saved_bytes'] for c in cells)
        effects.append(dict(zip(('phase', 'cohort', 'candidate', 'parent', 'comparison'), key), matched_files=len(cells), saved_bytes=saved, extra_bits_saved_per_original_bit=saved/n, mean_extra_ms=sum(c['candidate_minus_parent_ms'] for c in cells)/len(cells)))
    write_csv('paired_summary.csv', effects)

    failures = []
    keys = [(r['phase'], r['variant'], r['path'], r.get('repeat', 1), r.get('removed', '')) for r in rows]
    if len(set(keys)) != len(keys): failures.append('Duplicate trial keys')
    for r in ok:
        if not all(r.get(k) for k in ('roundtrip', 'native_roundtrip', 'fresh_process_roundtrip')):
            failures.append('Missing verification: '+r['variant']+' '+r['path'])
        if r['input_sha256'] != ds[r['path']]['sha256']:
            failures.append('Input hash mismatch: '+r['path'])
        if r['encoded_bytes'] > r['input_bytes']+1:
            failures.append('Fallback size violation: '+r['variant'])
        if r.get('outer_header_bytes') is not None and r['outer_header_bytes']+r['entropy_payload_bytes'] != r['native_bytes']:
            failures.append('Frame size accounting violation: '+r['variant'])
    hashes_ok = all(hashlib.sha256((ROOT/p).read_bytes()).hexdigest()==h for p,h in meta.get('runtime_sha256',{}).items())
    if not hashes_ok: failures.append('Measured runtime source changed')
    repeats = defaultdict(set)
    for r in ok:
        repeats[r['variant'],r['path'],r.get('removed','')].add(r['encoded_sha256'])
    if any(len(h)>1 for h in repeats.values()): failures.append('Nondeterministic encoding across repeats')
    screen_done = sum(r['phase']=='screen' for r in rows)
    summary = dict(status=meta.get('status','not_started'), generated_utc=datetime.now(timezone.utc).isoformat(), recorded_trials=len(rows), status_counts=dict(Counter(r['status'] for r in rows)), screen_done=screen_done, screen_planned=1960, elapsed_seconds=max([r.get('elapsed_seconds',0) for r in rows]+[meta.get('elapsed_seconds',0)]), selected=selection.get('selected',[]), menus=menus, audit_failures=failures, runtime_hashes_unchanged=hashes_ok, metrics={'compressed_bits_per_original_bit':'encoded bytes / original bytes; lower is better','saved_bits_per_original_bit':'1 - encoded/original; higher is better','extra_bits_saved_per_original_bit':'(parent encoded bytes - candidate encoded bytes) / original bytes; higher is better'}, fresh_groups=len({d['source_id'] for d in data if d['phase']=='validation'}))
    (OUT/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    fmt=lambda x: f'{x:.5f}' if isinstance(x,float) else x
    parts=['<!doctype html><html lang="en"><meta charset="utf-8"><title>Algorithm matrix</title><style>body{font:16px system-ui;color:#182333;max-width:1250px;margin:40px auto;padding:0 24px;line-height:1.5}h1,h2{line-height:1.2}h2{margin-top:46px}table{border-collapse:collapse;font-size:13px;min-width:650px}th,td{padding:9px 12px;border:1px solid #d3dae4;text-align:left}th{background:#e9f0f8;position:sticky;top:0}tr:nth-child(even){background:#f6f8fb}.scroll{overflow:auto;max-height:650px}.flow{display:flex;gap:10px;flex-wrap:wrap;margin:24px 0}.flow span{background:#e9f0f8;padding:16px;border-radius:8px;max-width:190px}.notice{padding:18px;background:#fff2cc}a{color:#1754a1}small{color:#526171}</style><h1>Algorithm-first compression matrix</h1>',
           '<p class="notice"><b>'+esc(summary['status'])+'</b>: '+str(len(rows))+' recorded trials; '+str(screen_done)+'/1,960 screening cells. Generated '+esc(summary['generated_utc'])+'. Partial totals are not final rankings.</p>',
           '<p>All measured codecs are handwritten. Input bytes are preserved exactly. Headers, dictionaries, model tables, padding, and selector tags count. Every successful trial checks returned output, native output before raw fallback, and native decoding in a fresh process.</p>',
           '<h2>What the experiment asks</h2><div class="flow"><span>Change representation<br>Original / LZ / dictionary / sorting / grammar</span><span>→ Change coder<br>Huffman / arithmetic / rANS</span><span>→ Screen 70 profiles<br>24 development files + 4 course targets</span><span>→ Freeze finalists<br>Size, five-stage limit, runtime</span><span>→ Validate and remove<br>48 fresh files, branch and stage removals</span></div>',
           '<p>This diagram shows the ideas, not the exact encoding pipeline. Selection tries alternatives; it does not chain every algorithm. The decoder runs only the chosen inverse pipeline.</p>',
           '<h2>How to read the numbers</h2><p><b>Compressed bits per original bit = output bytes / input bytes; lower is better.</b> A value of 0.30 retains 0.30 bits per original bit and saves 0.70. Extra bits saved = (parent output − candidate output) / original input; higher is better. These are measured corpus totals, not predicted gains on arbitrary future data. Raw fallback may hide poor native size but cannot hide a native decoding failure.</p>',
           '<h2>Terms before the matrices</h2>', table(['Algorithm','Meaning'],TERMS.items()),
           '<p>Fixed settings: LZ window 32 KiB, 32 probes, maximum match 258 bytes; BWT blocks 64 KiB; PPM order 5; binary model 256 previous-byte contexts and one lane; normalized static frequency total 4,096. This is an algorithm comparison, not a parameter sweep.</p>',
           '<h2>Coverage and selection</h2><p>48 main combinations = 8 representations × 6 coders. Another 12 test context prediction; 6 test Huffman modeling; 4 are controls. Of 115 registered configurations, 45 are conditional removal controls, not 45 additional compulsory full-matrix rows.</p>',
           table(['Cohort','Files','Source groups'],[(g,sum(cohort(d)==g for d in data),len({d['source_id'] for d in data if cohort(d)==g})) for g in sorted({cohort(d) for d in data})]),
           '<p>Twenty development text/general files determine byte-size selection. Four media development files and four course targets also constrain runtime. Course files are optimization targets, not untouched validation. Related source-code/binary and video/still files remain grouped. Frozen choices: '+esc(', '.join(selection.get('selected',[])) or 'pending completion of screening')+'.</p>',
           '<h2>Size, time, and memory matrices</h2><p>Only complete cohorts support aggregate ranking. Each row shows measured/expected coverage. Peak memory includes the Python interpreter and imports. Timing includes all attempted candidates for actual menus, plus returned-stream decoding. Independent verification is outside codec latency.</p>',
           table(['Phase','Cohort','Profile','Removed','Coverage','Output B','Bits/original bit ↓','Bits saved ↑','Worst ms','Peak KiB'],[(a['phase'],a['cohort'],a['variant'],a['removed'],f"{a['measured']}/{a['expected']}",a['encoded_bytes'],fmt(a['compressed_bits_per_original_bit']),fmt(a['saved_bits_per_original_bit']),round(a['worst_combined_ms'],1),a['peak_rss_kib']) for a in aggregate]),
           '<h2>Terms before feature-removal comparisons</h2><p><b>Parent</b> is the matched comparison configuration. <b>Candidate</b> is the changed configuration. Positive savings favor the candidate. “Remove entropy stage” compares the same representation with and without coding. “Retained branch” compares the complete menu with the same menu minus one branch. Registered-parent comparisons can change a complete modeling package; they do not always isolate a single instruction.</p>',
           table(['Cohort','Candidate','Parent','Comparison','Matched files','Bytes saved','Extra bits saved ↑','Extra ms'],[(e['cohort'],e['candidate'],e['parent'],e['comparison'],e['matched_files'],e['saved_bytes'],fmt(e['extra_bits_saved_per_original_bit']),round(e['mean_extra_ms'],1)) for e in effects]),
           '<h2>Complexity and interpretation</h2><p>A stage is a distinct algorithmic mechanism, including selection. Different LZ parsing algorithms count separately if both are retained. BWT, MTF, and zero runs count separately; each mixture predictor, weight learning, and arithmetic coder count separately. Stage counts do not measure implementation difficulty. The cost parser, grammar maintenance, and adaptive Huffman trees need more explanation than a single count suggests.</p>',
           '<details><summary>Every registered profile: complexity and measurement status</summary>'+table(['Profile','Role','Status','Attempted','Stages including selection'],[(p['variant'],p['category'],p['status'],p['attempted_screen_or_ablation'],p['stages_including_selection']) for p in profile_status])+'</details>',
           table(['Frozen menu','Candidates','Stages including selection','Projected development worst ms'],[(n,', '.join(m['profiles']),m['stage_count_with_selection'],round(m['projected_worst_ms'],1)) for n,m in menus.items()]),
           '<p>Actual measured menu times, not these projections, determine the runtime result. No final submission is replaced by this experiment. Fresh-file failures are reported without tuning on the fresh set.</p>',
           '<h2>Limits and evidence</h2><p>Dictionary/grammar varint serialization and the restricted LZ cost graph affect rankings. Fresh texts emphasize literature/source code; ELF excerpts come from local installed binaries. Image controls are grayscale video-derived stills. This matrix does not establish universal compression rankings or broad color-image performance. Three course timings are planned for finalists and actual menus; broad screen cells have one timing.</p>',
           '<p>Audit failures: '+esc(failures or 'none in currently recorded cells')+'. Source hashes unchanged: '+str(hashes_ok)+'. Completion status remains '+esc(summary['status'])+'.</p>',
           '<p>Exact evidence: <a href="trials.csv">all trials</a> · <a href="coverage.csv">coverage</a> · <a href="cohorts.csv">cohort totals</a> · <a href="paired_effects.csv">per-file paired effects</a> · <a href="paired_summary.csv">paired totals</a> · <a href="summary.json">summary</a> · <a href="protocol.json">frozen protocol</a> · <a href="../correctness.json">correctness preparation</a> · <a href="../sources.json">download provenance</a>.</p></html>']
    (OUT/'handoff.html').write_text('\n'.join(parts))
    print(json.dumps({k:summary[k] for k in ('status','recorded_trials','screen_done','audit_failures')}))


if __name__ == '__main__':
    main()
