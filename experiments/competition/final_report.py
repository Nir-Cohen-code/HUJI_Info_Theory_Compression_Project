"""Readable handoff generated only from recorded measurements."""
import csv
import html
import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / 'results'


def read_jsonl(name):
    return [json.loads(line) for line in (OUT / name).read_text().splitlines()]


def csv_file(name, rows):
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with (OUT / name).open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows({key: json.dumps(value, sort_keys=True) if isinstance(value, (list, dict)) else value
                         for key, value in row.items()} for row in rows)


def esc(value):
    return html.escape(str(value))


def table(headers, rows):
    return ('<div class="scroll"><table><thead><tr>' + ''.join('<th>' + esc(x) + '</th>' for x in headers)
            + '</tr></thead><tbody>' + ''.join('<tr>' + ''.join('<td>' + esc(x) + '</td>' for x in row)
            + '</tr>' for row in rows) + '</tbody></table></div>')


def main():
    meta = json.loads((OUT / 'metadata.json').read_text())
    phase2 = json.loads((OUT / 'selector_summary.json').read_text())
    selection = json.loads((HERE / 'selection.json').read_text())
    checks = json.loads((HERE / 'selected_checks.json').read_text())
    preflight = json.loads((HERE / 'correctness.json').read_text())
    environment = json.loads((HERE / 'environment.json').read_text())
    data = list(csv.DictReader((HERE / 'datasets.csv').open()))
    basename_counts = Counter(Path(d['path']).name for d in data)
    info = {d['path']: d for d in data}
    configs = json.loads((OUT / 'configs.json').read_text())
    trials = read_jsonl('trials.jsonl')
    good = [r for r in trials if r['status'] == 'ok']
    by = {(r['path'], r['variant']): r for r in good}
    baseline_controls = read_jsonl('baseline_completion.jsonl') if (OUT/'baseline_completion.jsonl').exists() else []
    by.update({(r['path'],r['variant']):r for r in baseline_controls if r['status']=='ok'})
    if baseline_controls:csv_file('baseline_completion.csv',baseline_controls)
    selectors = read_jsonl('selector_trials.jsonl')
    old_selectors = ([json.loads(line) for line in (OUT/'selector_v1/selector_trials.jsonl').read_text().splitlines()]
                     if (OUT/'selector_v1/selector_trials.jsonl').exists() else [])
    old_full = {r['path']:r for r in old_selectors if r['status']=='ok' and not r['remove'] and r['repeat']==1}
    old_summary = json.loads((OUT/'selector_v1/selector_summary.json').read_text()) if old_selectors else None
    second_probe = read_jsonl('second_binary_development.jsonl') if (OUT/'second_binary_development.jsonl').exists() else []
    full = [r for r in selectors if r['status'] == 'ok' and not r['remove'] and r['repeat'] == 1]
    selected = {r['path']: r for r in full}
    na = {(r['path'], r['variant']) for r in json.loads((OUT / 'not_applicable.json').read_text())}
    csv_file('selector_trials.csv', selectors)
    if old_selectors:csv_file('selector_v1_trials.csv',old_selectors)
    if second_probe:csv_file('second_binary_development.csv',second_probe)
    binary = read_jsonl('binary_pilot.jsonl')
    discount = read_jsonl('discount_pilot.jsonl')
    discounted = selection['discounted_context_selection']
    selector_pilot = read_jsonl('selector_pilot.jsonl')
    bwt = read_jsonl('selected_bwt_removals.jsonl')
    bwt_media = read_jsonl('selected_bwt_media.jsonl')
    csv_file('binary_pilot.csv', binary)
    csv_file('discount_pilot.csv', discount)
    csv_file('selector_pilot.csv', selector_pilot)
    csv_file('selected_bwt_removals.csv', bwt)
    csv_file('selected_bwt_media.csv', bwt_media or [{'status':'Not needed: generic BWT settings unchanged'}])
    preliminary = []
    for name in ('pilot.jsonl', 'pilot_extension.json', 'pilot_blocks.json'):
        source = HERE / name
        rr = ([json.loads(line) for line in source.read_text().splitlines()]
              if source.suffix == '.jsonl' else json.loads(source.read_text()))
        preliminary.extend(dict(record_source=name, **r) for r in rr)
    csv_file('preliminary_pilots.csv', preliminary)
    targets = [d for d in data if d['split'] == 'target']
    courses = []
    for d in targets:
        r = selected[d['path']]
        baseline = by[(d['path'], 'B00')]['encoded_bytes']
        repeats = [x['combined_ms'] for x in selectors if x['status'] == 'ok'
                   and x['path'] == d['path'] and not x['remove']]
        courses.append(dict(input=Path(d['path']).name, input_bytes=int(d['bytes']),
                            previous_bytes=baseline, selected_bytes=r['bytes'],
                            saved_bytes=baseline-r['bytes'], chosen=r['chosen'],
                            saved_percent=100*(baseline-r['bytes'])/baseline,
                            combined_ms_median=statistics.median(repeats),
                            combined_ms_max=max(repeats), repeats=len(repeats)))
    csv_file('course_results.csv', courses)
    cohorts = []
    for split, family, synthetic in sorted({(r['split'], r['family'], r['synthetic']) for r in full}):
        rr = [r for r in full if (r['split'], r['family'], r['synthetic']) == (split, family, synthetic)]
        baseline = sum(by[(r['path'],'B00')]['encoded_bytes'] if (r['path'],'B00') in by
                       else next(a['bytes'] for a in r['attempts'] if a['name']=='lz') for r in rr)
        actual = sum(r['bytes'] for r in rr)
        cohorts.append(dict(split=split, family=family, synthetic=synthetic, cases=len(rr),
                            source_groups=len({r['source_id'] for r in rr}),
                            directly_verified_baselines=sum((r['path'],'B00') in by for r in rr),
                            input_bytes=sum(r['input_bytes'] for r in rr), baseline_bytes=baseline,
                            selected_bytes=actual, saved_bytes=baseline-actual,
                            saved_percent=100*(baseline-actual)/baseline if baseline else 0,
                            largest_combined_ms=max((r['combined_ms'] for r in rr), default=0),
                            raw_selected=sum(r['chosen']=='raw' for r in rr)))
    csv_file('cohort_results.csv', cohorts)
    assert sum(r['cases'] for r in cohorts)==len(full)
    # Byte-only drop-one calculations reuse the actual measured attempts of
    # the full selector. Direct reruns separately establish latency effects.
    candidate_names = sorted({a['name'] for r in full for a in r['attempts']})
    effects = []
    for name in candidate_names:
        for split, synthetic in sorted({(r['split'], r['synthetic']) for r in full}):
            rr = [r for r in full if (r['split'], r['synthetic']) == (split, synthetic)]
            removed_sizes = [min([r['input_bytes']+1] + [a['bytes'] for a in r['attempts'] if a['name'] != name]) for r in rr]
            effects.append(dict(feature=name, split=split, synthetic=synthetic, cases=len(rr),
                                selected_bytes=sum(r['bytes'] for r in rr),
                                without_feature_bytes=sum(removed_sizes),
                                bytes_saved_by_feature=sum(n-r['bytes'] for n, r in zip(removed_sizes, rr)),
                                uniquely_helped_files=sum(n>r['bytes'] for n,r in zip(removed_sizes,rr)),
                                method='Exact drop-one sizes derived from measured full-selector attempts; no inferred timing'))
    csv_file('feature_size_effects.csv', effects)
    generic_ids = {'lz':'B00','bwt':'W00','context1':'C01','context3':'C03','context5':'C05'}
    retained_scopes = {generic_ids[name]:['general menu'] for name in selection['generic_specs']}
    for order in discounted['selected_orders']:
        retained_scopes.pop(f'C0{order}',None)
    if selection['bwt_component_selection']['selected']['variant'] != 'with_mtf_and_runs':
        retained_scopes.pop('W00',None)
    for attribute, chosen in selection['specialist_selection'].items():
        for variant in chosen['specs']:
            retained_scopes.setdefault(variant, []).append(attribute.lower())
    decisions = []
    for variant, config in configs.items():
        paired = [(by[(d['path'],variant)], selected[d['path']]) for d in targets
                  if (d['path'],variant) in by and d['path'] in selected]
        real_dev = [(r, selected[r['path']]) for r in good if r['variant']==variant
                    and r['split']=='dev' and str(r['synthetic']).lower()!='true' and r['path'] in selected]
        decisions.append(dict(variant=variant, status='retained candidate' if variant in retained_scopes
                              else 'removal control' if variant.startswith('K_') else 'screened alternative',
                              retained_scope='; '.join(retained_scopes.get(variant,[])),
                              target_pairs=len(paired),
                              extra_target_bytes_if_added=sum(max(0,s['bytes']-r['encoded_bytes']) for r,s in paired),
                              real_dev_pairs=len(real_dev),
                              extra_real_dev_bytes_if_added=sum(max(0,s['bytes']-r['encoded_bytes']) for r,s in real_dev),
                              interpretation='Potential addition gains are byte-only comparisons; adding a candidate also costs runtime. The primary objective is course lengths; no global optimum over all families is claimed.'))
    csv_file('profile_decisions.csv', decisions)
    direct = []
    media_names = {'audio','image','video'} | {name for menu in selection['specialist_selection'].values() for name in menu['specs']}
    direct_records = [(r,2 if old_selectors else 1) for r in selectors]
    direct_records += [(r,1) for r in old_selectors if r.get('remove') in media_names]
    for r,version in direct_records:
        if r['status'] != 'ok' or not r['remove'] or r['path'] not in selected:
            continue
        base = old_full[r['path']] if old_selectors and version==1 else selected[r['path']]
        if old_selectors and version==1:
            assert selected[r['path']]['sha256']==base['sha256']
            assert selected[r['path']]['attempts']==base['attempts']
        direct.append(dict(path=r['path'], split=r['split'], family=r['family'], synthetic=r['synthetic'],
                           removed=r['remove'], selected_bytes=base['bytes'], without_bytes=r['bytes'],
                           cost_of_removal_bytes=r['bytes']-base['bytes'],
                           selected_combined_ms=base['combined_ms'], without_combined_ms=r['combined_ms'],
                           difference_ms=r['combined_ms']-base['combined_ms'],evidence_version=version,
                           shared_media_evidence=bool(old_selectors and version==1)))
    csv_file('selector_direct_removals.csv', direct)
    summary = dict(status='verified' if checks['status']=='passed' and not phase2['sample_gate_failures'] else 'incomplete',
                   first_stage_status=meta['status'], first_stage_cells=len(trials),
                   first_stage_successful_cells=len(good), first_stage_planned_cells=meta['planned_cells'],
                   selector_cells=len(selectors), selector_pilot_cells=len(selector_pilot), binary_pilot_cells=len(binary), selected_bwt_cells=len(bwt),
                   discounted_context_cells=len(discount), discounted_context_orders=discounted['selected_orders'],
                   selected_bwt_media_cells=len(bwt_media),
                   prior_selector_cells=len(old_selectors),second_binary_development_cells=len(second_probe),
                   baseline_completion_cells=len(baseline_controls),registered_matrix_measured_cells=len(good)+len(baseline_controls),
                   total_recorded_benchmark_cells=len(trials)+len(baseline_controls)+len(selectors)+len(old_selectors)+len(second_probe)+len(selector_pilot)+len(binary)+len(bwt)+len(discount)+len(bwt_media),
                   preliminary_pilot_cells_outside_main_budget=len(preliminary),
                   benchmark_seconds=phase2['total_benchmark_seconds'], benchmark_budget_seconds=phase2['total_budget_seconds'],
                   course_results=courses, course_baseline_sum=sum(r['previous_bytes'] for r in courses),
                   course_selected_sum=sum(r['selected_bytes'] for r in courses), cohorts=cohorts,
                   retained_candidate_names=candidate_names, sample_gate_failures=phase2['sample_gate_failures'],
                   submission_sha256=checks['archive_sha256'], limitations=[
                       'The four course files were optimization targets, not blind validation.',
                       'Earlier corpus validation was reused; new media validation is grouped by source.',
                       'Correlated excerpts and synthetic controls are not independent real recordings.',
                       'Color-transform development uses one RGB photograph; new held-out stills are grayscale frames from raw videos.',
                       'Real WAV evidence is limited to the acquired speech/music recordings; other bit depths and layouts have separately labeled synthetic controls.',
                       'Raw-video experiments use short QCIF clips and small crops within the course input-size bound.',
                       'Timings are for this machine without CPU affinity/frequency locking.',
                       'Finite round-trip tests do not prove correctness for every possible input.',
                       'No competition rank or victory is established by these experiments.'])
    summary['course_saved_percent'] = 100*(1-summary['course_selected_sum']/summary['course_baseline_sum'])
    (OUT / 'final_summary.json').write_text(json.dumps(summary, indent=2)+'\n')
    h = ['<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
         '<title>Competition codec — recorded experiments</title><style>',
         'body{font:16px/1.55 system-ui;color:#182438;max-width:1280px;margin:32px auto;padding:0 20px;background:#fafbfe}',
         'h1,h2,h3{line-height:1.2;color:#163b6d}h2{margin-top:44px}a{color:#2058a5}p{max-width:980px}.callout{padding:18px;background:#e9f2ff;border-left:5px solid #326ab1}',
         'table{border-collapse:collapse;min-width:100%;font-size:14px;background:white}th,td{padding:9px 12px;text-align:left;border-bottom:1px solid #dbe2ec;white-space:nowrap}th{background:#eaf0f8;position:sticky;top:0}td:first-child{font-weight:550}',
         '.scroll{overflow:auto;max-height:680px;margin:14px 0}details{background:white;border:1px solid #dbe2ec;border-radius:8px;padding:16px;margin:16px 0}summary{font-weight:700;cursor:pointer}code{font-size:13px}label{margin-right:20px}.small{font-size:14px;color:#4c5d75}.flow{display:flex;flex-wrap:wrap;gap:12px;align-items:center}.box{padding:16px;border:1px solid #9fb8d7;border-radius:8px;background:white;max-width:230px}.arrow{font-size:24px;color:#326ab1}',
         '@media print{details{break-inside:avoid}.scroll{max-height:none;overflow:visible}body{font-size:11px}table{font-size:9px}}',
         '</style><h1>Handwritten compression: measured selection</h1>',
         f'<p class="callout">The selected encoder totals <strong>{summary["course_selected_sum"]:,} bytes</strong> on the four course files, versus {summary["course_baseline_sum"]:,} for the previous handwritten baseline: <strong>{summary["course_saved_percent"]:.2f}% smaller</strong>. Sizes include every header and model byte. The encoder tries its candidates; its measured time includes those rejected attempts.</p>',
         '<p><a href="../submission/project.zip">Verified submission ZIP</a> · <a href="final_summary.json">Summary JSON</a> · <a href="../README.md">Reproduction</a> · <a href="../media_sources.json">Data sources and terms</a></p>',
         '<h2>Course results and runtime gate</h2>',
         table(['Input','Input bytes','Previous','Selected','Saved','Chosen branch','Median encode + decode','Worst of 3'],
               [[r['input'],f"{r['input_bytes']:,}",f"{r['previous_bytes']:,}",f"{r['selected_bytes']:,}",f"{r['saved_percent']:.2f}%",r['chosen'],f"{r['combined_ms_median']/1000:.3f} s",f"{r['combined_ms_max']/1000:.3f} s"] for r in courses]),
         f'<p>The combined five-second gate is evaluated conservatively on {esc(environment["cpu"])} with Python {esc(environment["python"])}. The four samples are each 65,728 bytes. Larger inputs establish scaling and correctness, not a five-second claim for 1 MiB. Historical library-backed results remain a separate reference and are never candidate backends.</p>',
         '<h2>The tested idea, before the matrices</h2><div class="flow"><div class="box">Original bytes<br><small>Recognize supported raw media; measure byte entropy.</small></div><span class="arrow">→</span><div class="box">Try bounded candidates<br><small>General models, or the measured media predictors.</small></div><span class="arrow">→</span><div class="box">Count complete outputs<br><small>Include headers, model data, residuals and motion vectors.</small></div><span class="arrow">→</span><div class="box">Keep the smallest<br><small>Raw bytes are always an option. Decode independently.</small></div></div>',
         '<p>This diagram summarizes the idea. Exact profiles, routing gates and component removals appear below. It is not a mathematical specification.</p>',
         '<h2>What each retained candidate contributes</h2><p>Each value is the extra output bytes required when that candidate is removed from the full selector, holding the other attempted candidates fixed. These exact size comparisons reuse recorded attempts. Timing effects come from separately rerun removals. Zero means the candidate was redundant in that cohort.</p>']
    columns = [('target','False'),('dev','False'),('dev','True'),('validation','False'),('validation_reused','False')]
    legend = []
    descriptions = {'lz':'Replace repeated substrings; Huffman-code tokens',
                    'bwt':'Sort blocks; apply the listed reversible symbol transforms',
                    'context':'Predict bytes from preceding byte contexts; arithmetic coding',
                    'pcm':'Predict integer audio samples; code reversible residuals',
                    'image':'Predict raw pixels from spatial neighbors',
                    'video':'Predict raw video planes from spatial or earlier-frame samples',
                    'bitplanes':'Group equal bit positions before coding',
                    'delta':'Subtract a prediction from earlier bytes at a fixed stride',
                    'shuffle':'Group byte positions into lanes'}
    for name in candidate_names:
        if name.startswith('binary'):
            profile = selection.get('binary_profiles',{}).get(name,selection['binary_profile'])
            legend.append([name,'General; subject to routing gates','Binary arithmetic context model',
                           'buckets, lanes = '+str(profile)])
            continue
        spec = selection['generic_specs'].get(name)
        scopes = ['General; subject to routing gates'] if spec else []
        for attribute, decision in selection['specialist_selection'].items():
            if name in decision['specs']:
                spec = decision['specs'][name]
                scopes.append(attribute.lower())
        settings = dict(spec)
        if name.startswith('context'):
            settings['probability_weights'] = 'discounted' if int(spec['coder'][3]) in discounted['selected_orders'] else 'baseline'
        legend.append([name,', '.join(scopes),descriptions.get(spec['family'],spec['family']),json.dumps(settings,sort_keys=True)])
    h += ['<h3>Names, parameters and purpose</h3>',table(['Name','Routing','Idea','Frozen settings'],legend)]
    effect_by = {(r['feature'],r['split'],r['synthetic']):r for r in effects}
    h.append(table(['Candidate','Course','Development real','Development synthetic','New validation','Reused validation'],
                   [[name]+[effect_by.get((name,*c),{}).get('bytes_saved_by_feature',0) for c in columns] for name in candidate_names]))
    h.append('<p><a href="feature_size_effects.csv">All derived size effects</a> · <a href="selector_direct_removals.csv">Direct removal sizes and timings</a> · <a href="profile_decisions.csv">Retained profiles and screened alternatives</a> · <a href="../selection.json">Frozen menu and development-only selection decisions</a></p>')
    if old_summary:
        failed = old_summary['sample_gate_failures']
        h += ['<h3>Why the first selector was revised</h3><p>The first complete selector passed all round trips but exceeded five seconds on two development inputs. Removing context orders 1 and 3 reduced work, while a second complementary bit model improved the course total. The discounted probability replacement was removed after it had no remaining target gain and worsened the joint development comparison. These decisions used targets and development inputs only.</p>',
              table(['Development input','First selector time','Final selector time','First bytes','Final bytes'],
                    [[Path(r['path']).name,f"{r['combined_ms']/1000:.3f} s",f"{selected[r['path']]['combined_ms']/1000:.3f} s",old_full[r['path']]['bytes'],selected[r['path']]['bytes']] for r in failed]),
              '<p>Final context entropy threshold: '+esc(selection['entropy_gate'])+' bits/byte. The revision evaluated five threshold options from measured component costs and then measured the complete encoder directly. <a href="refinement_selection.json">Decisions and estimates</a> · <a href="second_binary_development.csv">Complementary bit-model controls</a> · <a href="selector_v1_trials.csv">Every first-selector run, including the runtime failures</a>.</p>',
              '<p class="small">Media predictors were held fixed. Every full media output and attempted candidate list was verified identical between selector versions. Their direct removal evidence retains its original matched timing pairs and is labeled version 1 in the removal CSV; changed general models and routing controls were remeasured.</p>']
    gate_rows=[]
    for name in ('discount_model','entropy_gate','format_gate','audio','image','video'):
        rr=[r for r in direct if r['removed']==name]
        if rr:gate_rows.append([name,len(rr),sum(r['cost_of_removal_bytes'] for r in rr),f"{sum(r['difference_ms'] for r in rr)/1000:+.3f} s"])
    h += ['<h3>Routing and specialist-menu removals</h3>', table(['Removed','Paired files','Extra bytes without it','Change in total encode + decode time'],gate_rows),
          '<p class="small">Positive extra bytes support retaining a feature. Positive time change means removing the feature made these runs slower. Single-run timing differences can include noise; only the final course timings have three repeats.</p>',
          '<h2>Results by file family</h2><p>Split labels: <strong>dev</strong> means development, <strong>target</strong> means the four optimization targets, <strong>validation</strong> means new source-disjoint validation, and <strong>validation_reused</strong> means previously tested corpus inputs. Real media and synthetic controls are reported separately. Aggregates are byte-weighted sums over the listed files, not population estimates.</p>',
          table(['Split','Family','Synthetic','Files / sources','Previous bytes','Selected bytes','Saved','Worst total time'],
                [[r['split'],r['family'],r['synthetic'],f"{r['cases']} / {r['source_groups']}",f"{r['baseline_bytes']:,}",f"{r['selected_bytes']:,}",f"{r['saved_percent']:.2f}%",f"{r['largest_combined_ms']/1000:.3f} s"] for r in cohorts]),
          '<p><a href="cohort_results.csv">Cohort results</a> · <a href="selector_trials.csv">Every full-selector run, attempts and removals</a> · <a href="../input_metadata.csv">Dimensions, frame counts, PCM formats and provenance</a></p>',
          '<h2>Complete first-stage matrices</h2>',
          '<p>Every registered profile is included. Numbers are full returned bytes; “N/A” means a format precondition failed, and “not completed” means there is no measurement. Follow-up B00 controls complete the baseline column for every input. The complete unfiltered matrix is also available as <a href="matrix_bytes.csv">CSV</a>; <a href="baseline_completion.csv">follow-up baseline checks</a> have a separate journal.</p>',
          '<p><label>Split <select id="split" onchange="filterRows()"><option value="">All splits</option>'+''.join('<option>'+esc(s)+'</option>' for s in ('target','dev','validation','validation_reused'))+'</select></label><label>Family <select id="family" onchange="filterRows()"><option value="">All families</option>'+''.join('<option>'+esc(s)+'</option>' for s in sorted({d['family'] for d in data}))+'</select></label></p>']
    groups = [
        ('LZ search and baseline removals', lambda v: v.startswith(('B','L','K')),
         'LZ replaces repeated substrings with length/distance references. Huffman codes frequent symbols with shorter bit patterns. The baseline uses a 32 KiB window, 32-link search, lazy one-byte lookahead, matches of 3–258 bytes and compact code-length headers. Controls change one setting unless explicitly marked as an interaction.'),
        ('Byte-context arithmetic models', lambda v: v.startswith('C'),
         'PPM predicts the next byte from earlier bytes. Order is the maximum number of preceding bytes used. Escape and exclusion fall back to shorter contexts when a symbol is unseen. The handwritten arithmetic coder encodes these probabilities. Orders 0–6 and two escape-frequency rules are compared; tables reset every 65,536 bytes.'),
        ('Delta prediction and byte lanes', lambda v: v.startswith(('D','U')),
         'Delta prediction replaces a byte with a reversible difference from earlier bytes. Stride is the byte distance to that history; order is first or second difference. Byte-lane shuffle groups positions modulo 2 or 4. These profiles use order-2 PPM after the transform; C02 is their paired parent.'),
        ('WAV / PCM audio', lambda v: v.startswith('A'),
         'PCM is uncompressed integer audio. Predictor order 0–4 specifies how many prior samples of the same channel predict the next one. Stereo controls reversibly transform left/right channels. Huffman, byte-block Rice, and order-1 PPM code the residual bytes. Rice here operates on bytes, not an optimized sample-width FLAC design.'),
        ('Raw image prediction', lambda v: v.startswith('I'),
         'P5/P6 PNM and uncompressed BMP are parsed without discarding container bytes. Predictors are none, left, above, or MED (median-edge prediction from neighboring pixels). Color transforms are reversible green differences or byte lifting. Huffman and order-1 PPM are residual-coder comparisons.'),
        ('Raw video prediction', lambda v: v.startswith('V'),
         'Y4M stores raw video planes. Modes compare independent spatial prediction, the previous frame, a spatial/temporal choice, 8×8 motion search within ±4 pixels, and motion with a spatial reset option. All frame headers, first-frame data and motion vectors count. PNG/JPEG/WebP/MP4 remain opaque-byte controls.'),
        ('Bit planes and block sorting', lambda v: v.startswith(('P','W')),
         'Bit-plane grouping collects equal bit positions. BWT (Burrows–Wheeler transform) sorts cyclic rotations in blocks up to 65,536 bytes. MTF (move-to-front) replaces symbols with positions in an adaptive list. Zero-run coding represents repeated zero positions. Huffman versus order-1 PPM and transform removals are measured; W04 halves the block size.')]
    for title, predicate, terms in groups:
        ids=[v for v in configs if predicate(v)]
        h += ['<details><summary>'+esc(title)+'</summary><h3>Terms and parameters</h3><p>'+esc(terms)+'</p>',
              table(['ID','Paired parent','Question','Exact settings'],[[v,configs[v]['parent'] or '—',configs[v]['question'],json.dumps(configs[v]['spec'],sort_keys=True)] for v in ids]),
              '<h3>Full byte matrix</h3><div class="scroll"><table><thead><tr><th>Input</th><th>Split</th><th>Family</th>'+''.join('<th>'+esc(v)+'</th>' for v in ids)+'</tr></thead><tbody>']
        for d in data:
            cells=[]
            for v in ids:
                r=by.get((d['path'],v))
                value=f"{r['encoded_bytes']:,}" if r else 'N/A' if (d['path'],v) in na else 'not completed'
                tip=f"encode {r['encode_ms']:.2f} ms; decode {r['decode_ms']:.2f} ms" if r else value
                cells.append('<td title="'+esc(tip)+'">'+value+'</td>')
            label = Path(d['path']).name if basename_counts[Path(d['path']).name] == 1 else '/'.join(Path(d['path']).parts[-3:])
            h.append('<tr class="matrix-row" data-split="'+esc(d['split'])+'" data-family="'+esc(d['family'])+'"><td title="'+esc(d['path'])+'">'+esc(label)+'</td><td>'+esc(d['split'])+'</td><td>'+esc(d['family'])+'</td>'+''.join(cells)+'</tr>')
        h.append('</tbody></table></div></details>')
    h += ['<h2>Additional recorded hypotheses</h2><h3>Controlled context-probability replacement</h3><p>The first-stage winners motivated one probability-model control: give repeated symbols more weight while preserving context order, table updates, reset frequency, arithmetic coding and header length. Each cell below shows baseline → discounted-model bytes. Only recorded target results determine whether an order is replaced; eight possible replacement menus are estimated from these measurements, not counted as eight additional experiments.</p>',
          table(['Context order']+[Path(d['path']).name for d in targets],[[order]+[next(str(r['baseline_bytes'])+' → '+str(r['bytes']) for r in discount if r['path']==d['path'] and r['order']==order) for d in targets] for order in (1,3,5)]),
          '<p>Final retained replacement orders: '+esc(discounted['selected_orders'])+'. '+esc(discounted.get('final_reason',''))+' <a href="discount_pilot.csv">All paired model measurements</a> · <a href="discount_selection.json">Initial replacement decision and estimates</a>.</p>',
          '<h3>Binary arithmetic model</h3><p>This separately recorded second-stage model predicts one bit at a time, backing local counts off to a global bit-prefix model. “Buckets” groups the preceding byte into 1, 16 or 256 classes. “Lanes” separates positions modulo 1–4. The first selector limited this to one profile. The revision tests a complementary second profile while removing redundant byte-context models; complete sizes and times decide retention.</p>',
          table(['Buckets','Lanes']+[Path(d['path']).name for d in targets],[[b,l]+[next(r['bytes'] for r in binary if r['path']==d['path'] and r['buckets']==b and r['lanes']==l) for d in targets] for b,l in sorted({(r['buckets'],r['lanes']) for r in binary})]),
          '<p>Selected binary profiles: '+esc(selection.get('binary_profiles',selection['binary_profile']))+'. <a href="binary_pilot.csv">All binary pilot sizes and timings</a> · <a href="selector_pilot.csv">Four reference-selector pilot measurements</a>. Additions must pass the declared materiality and timing checks; the complete selected menu is measured directly.</p>',
          '<h3>Direct BWT removals at the selected Huffman settings</h3><p>The last row removes MTF and its dependent zero-run representation together. The separate no-run row isolates zero-run coding with MTF retained. These are branch measurements, not full-selector savings.</p>',
          table(['Variant']+[Path(d['path']).name for d in targets],[[v]+[next((r['bytes'] for r in bwt if r['path']==d['path'] and r['variant']==v),'not completed') for d in targets] for v in ('with_mtf_and_runs','without_runs','without_mtf_and_runs')]),
          '<p>The selected generic BWT variant is '+esc(selection['bwt_component_selection']['selected']['variant'])+'. <a href="bwt_selection.json">Component selection</a> · <a href="selected_bwt_media.csv">Development-media parent controls if the generic BWT settings changed</a>. Media selection uses those measured parent sizes, and may retain the original BWT profile only if it passes the same gain threshold.</p>',
          '<h2>Coverage, checks and limits</h2>',
          f'<p>The preliminary stage recorded {len(preliminary)} candidate/course measurements before the main sweep. These motivated the registered matrix; their timings overlapped correctness preparation and are not runtime-gate evidence. <a href="preliminary_pilots.csv">All preliminary records</a>. The duplicated pilot_summary.json is a summary of pilot.jsonl, not an additional experiment.</p>',
          f'<p>First stage: {len(good):,} successful cells of {meta["planned_cells"]:,} planned; status {esc(meta["status"])}. Later stages: {len(discount)} context-model cells, {len(binary)} binary-pilot cells, {len(selector_pilot)} reference-selector pilots, {len(old_selectors)} first-selector cells, {len(second_probe)} complementary-bit-model cells, {len(selectors)} final-selector cells, {len(bwt)} BWT component cells and {len(bwt_media)} BWT media-parent controls. Recorded budget charge: {phase2["total_benchmark_seconds"]/60:.1f} minutes of the {phase2["total_budget_seconds"]/60:.0f}-minute budget. The externally stopped first stage uses its recorded UTC wall span, including unfinished work and shutdown; per-cell monotonic timings are unchanged. Implementation and packaging correctness checks are outside that budget.</p>',
          f'<p>An additional {len(baseline_controls)} native/returned/fresh-process B00 controls complete every baseline comparison and agree with the final selector’s recorded LZ attempt sizes. Registered-matrix coverage is now {len(good)+len(baseline_controls):,}/{meta["planned_cells"]:,}; missing cells remain explicit. These controls are included in the total budget charge above.</p>',
          f'<p>Preflight: {preflight["native_and_returned_roundtrip_pairs"]} native/returned round-trip pairs, deterministic repeats and {preflight["malformed_rejections"]} malformed-stream rejections. Every successful main-matrix cell verifies native output even if raw fallback wins, and uses a fresh decoder process. The extracted ZIP passed {checks["independent_roundtrips"]} independent-process round trips, including {checks["maximum_size_checks"]} maximum-size inputs. Its four reported lengths match actual packaged-encoder output. Runtime imports were audited for compression libraries.</p>',
          '<ul>'+''.join('<li>'+esc(x)+'</li>' for x in summary['limitations'])+'</ul>',
          '<p><a href="../selected_checks.json">Packaged-code verification and hashes</a> · <a href="../correctness.json">Preflight checks</a> · <a href="../environment.json">Machine details</a> · <a href="trials.csv">Every first-stage measurement</a> · <a href="paired_effects.csv">All paired first-stage effects</a></p>',
          '<script>function filterRows(){const s=document.getElementById("split").value,f=document.getElementById("family").value;document.querySelectorAll(".matrix-row").forEach(r=>r.hidden=!!((s&&r.dataset.split!==s)||(f&&r.dataset.family!==f)));}</script></html>']
    (OUT / 'handoff.html').write_text('\n'.join(h))
    print({k:v for k,v in summary.items() if k not in ('course_results','cohorts','limitations')})


if __name__ == '__main__':
    main()
