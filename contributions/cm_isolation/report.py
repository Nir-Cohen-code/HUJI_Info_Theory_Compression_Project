"""All measured effects, with no importance threshold or automatic selection."""
import csv
import itertools
from pathlib import Path
from compression_lab.common import ROOT, read_json, read_trials, write_json, utc
from compression_lab.report import csv_file, table, verify

HERE=Path(__file__).resolve().parent
MAIN='cm-isolation-20261218-001'
TIMING='cm-isolation-timing-20261218-001'


def main():
    out=HERE/'results';out.mkdir(exist_ok=True)
    run=ROOT/'benchmarks/runs'/MAIN
    inventory=read_json(HERE/'inventory.json')
    if not (run/'manifest.json').exists():
        print('Measured run has not started');return
    manifest=read_json(run/'manifest.json');meta=read_json(run/'metadata.json')
    rows=read_trials(run/'trials.jsonl')
    data={d['id']:d for d in manifest['datasets']}
    cells={(r['codec_id'],r['dataset_id']):r for r in rows if r['status']=='ok' and r['repeat']==1}
    full='cm-isolate.full'
    def group(d):
        if d['split']=='target':return 'course'
        if d.get('set')=='text':return 'source_code' if 'code-' in d['id'] else 'literature'
        return d.get('set',d['family'])
    groups={'all':list(data)}
    for name,d in data.items():groups.setdefault(group(d),[]).append(name)
    sizes=[];effects=[];per_file=[]
    for spec in inventory['configurations']:
        name=spec['id']
        for cohort,ids in groups.items():
            measured=[cells[name,i] for i in ids if (name,i) in cells]
            total=sum(r['encoded_bytes'] for r in measured);original=sum(r['input_bytes'] for r in measured)
            sizes.append(dict(configuration=name,category=spec['category'],cohort=cohort,measured=len(measured),expected=len(ids),complete=len(measured)==len(ids),original_bytes=original,encoded_bytes=total if measured else None,compressed_bits_per_original_bit=total/original if original else None,saved_bits_per_original_bit=1-total/original if original else None,max_combined_ms=max((r['combined_ms'] for r in measured),default=None)))
            paired=[(cells[name,i],cells[full,i]) for i in ids if (name,i) in cells and (full,i) in cells]
            n=sum(a['input_bytes'] for a,b in paired)
            # Positive means retaining the full-model feature helped compression.
            saved=sum(a['encoded_bytes']-b['encoded_bytes'] for a,b in paired)
            effects.append(dict(configuration=name,category=spec['category'],question=spec['question'],cohort=cohort,matched_files=len(paired),expected_files=len(ids),complete=len(paired)==len(ids),original_bytes=n,bytes_saved_by_full_over_changed=saved if paired else None,extra_bits_saved_per_original_bit=saved/n if n else None,mean_full_minus_changed_ms=sum(b['combined_ms']-a['combined_ms'] for a,b in paired)/len(paired) if paired else None,changed_smaller_files=sum(a['encoded_bytes']<b['encoded_bytes'] for a,b in paired),full_smaller_files=sum(a['encoded_bytes']>b['encoded_bytes'] for a,b in paired),equal_files=sum(a['encoded_bytes']==b['encoded_bytes'] for a,b in paired)))
        for i,d in data.items():
            if (name,i) not in cells or (full,i) not in cells:continue
            a,b=cells[name,i],cells[full,i];n=a['input_bytes'];details=a.get('details',{})
            per_file.append(dict(configuration=name,dataset=i,cohort=group(d),original_bytes=n,full_bytes=b['encoded_bytes'],changed_bytes=a['encoded_bytes'],bytes_saved_by_full=a['encoded_bytes']-b['encoded_bytes'],extra_bits_saved_per_original_bit=(a['encoded_bytes']-b['encoded_bytes'])/n if n else None,full_ms=b['combined_ms'],changed_ms=a['combined_ms'],envelope_bytes=details.get('experiment_header_bytes'),model_header_bytes=details.get('model_header_bytes'),entropy_payload_bytes=details.get('entropy_payload_bytes'),transformed_bytes=details.get('transformed_bytes'),primer_replayed_bytes=details.get('primer_replayed_bytes'),selected_tokens=details.get('selected_tokens'),capital_conversion=details.get('capital_conversion'),peak_rss_kib=a.get('peak_rss_kib')))
    interactions=[]
    for experiment in inventory['factorials']:
        factors=experiment['factors'];grid={tuple(c['bits']):c['id'] for c in experiment['cells']}
        for ai,bi in itertools.combinations(range(len(factors)),2):
            others=[i for i in range(len(factors)) if i not in (ai,bi)]
            for background in itertools.product((0,1),repeat=len(others)):
                base=[0]*len(factors)
                for i,b in zip(others,background):base[i]=b
                configurations=[]
                for av,bv in ((0,0),(1,0),(0,1),(1,1)):
                    bits=base.copy();bits[ai]=av;bits[bi]=bv;configurations.append(grid[tuple(bits)])
                for cohort,ids in groups.items():
                    matched=[i for i in ids if all((name,i) in cells for name in configurations)]
                    totals=[sum(cells[name,i]['encoded_bytes'] for i in matched) for name in configurations]
                    n=sum(data[i]['bytes'] for i in matched)
                    c00,c10,c01,c11=totals
                    interactions.append(dict(group=experiment['group'],factor_a=factors[ai],factor_b=factors[bi],other_disabled_flags=','.join(factors[i] for i in others if base[i]),cohort=cohort,matched_files=len(matched),expected_files=len(ids),complete=len(matched)==len(ids),a_enabled_gain_with_b_enabled=c10-c00 if matched else None,a_enabled_gain_with_b_disabled=c11-c01 if matched else None,interaction_bytes=c10+c01-c00-c11 if matched else None,interaction_bits_per_original_bit=(c10+c01-c00-c11)/n if n else None))
    csv_file(out/'configurations.csv',sizes)
    csv_file(out/'effects.csv',effects)
    csv_file(out/'per_file.csv',per_file)
    csv_file(out/'interactions.csv',interactions)
    timing_path=ROOT/'benchmarks/runs'/TIMING
    timing_meta=read_json(timing_path/'metadata.json') if (timing_path/'metadata.json').exists() else {'status':'pending','completed_cells':0,'planned_cells':120}
    timing_rows=read_trials(timing_path/'trials.jsonl') if (timing_path/'trials.jsonl').exists() else []
    timing_pairs=[];by={(r['codec_id'],r['dataset_id'],r['repeat']):r for r in timing_rows if r['status']=='ok'}
    for (name,i,repeat),r in by.items():
        if name==full or (full,i,repeat) not in by:continue
        b=by[full,i,repeat]
        timing_pairs.append(dict(configuration=name,dataset=i,repeat=repeat,full_ms=b['combined_ms'],changed_ms=r['combined_ms'],full_minus_changed_ms=b['combined_ms']-r['combined_ms'],full_bytes=b['encoded_bytes'],changed_bytes=r['encoded_bytes']))
    csv_file(out/'timing_repeats.csv',timing_pairs,['configuration','dataset','repeat','full_ms','changed_ms','full_minus_changed_ms','full_bytes','changed_bytes'])
    audit=verify(run)
    summary=dict(generated_utc=utc(),main_status=meta['status'],main_completed=len(rows),main_planned=len(manifest['cells']),timing_status=timing_meta['status'],timing_completed=len(timing_rows),timing_planned=120,audit=audit,scope=inventory['policy'],importance_filter=None)
    write_json(out/'summary.json',summary)
    def fmt(x):return 'pending' if x is None else f'{x:.8f}' if isinstance(x,float) else x
    overall=[r for r in effects if r['cohort']=='all' and r['configuration']!=full]
    terms=[['Order-k expert','Predicts each bit from k preceding bytes and the current partial byte.'],['Match model','Predicts the continuation of a repeated six-byte context.'],['Mixer','Combines expert log-odds with learned context-specific weights.'],['APM','Adaptive probability map: previous-byte-conditioned calibration of mixer probabilities.'],['Priming','Replay shared fixed bytes through models before coding the actual input.'],['Token / capital transforms','Reversible preprocessing; its selected codes are transmitted.'],['Removal vs replacement','Some rows remove a feature; others replace a required computation with a defined alternative. Read each row’s question.'],['Positive saved-by-full','The full model outputs fewer bytes than the changed model. Negative means the change improves compression.']]
    doc=['<!doctype html><html lang="en"><meta charset="utf-8"><title>CM component isolation</title><style>body{font:16px system-ui;max-width:1400px;margin:40px auto;padding:20px;line-height:1.5}th,td{border:1px solid #ccd5df;padding:8px;text-align:left}table{border-collapse:collapse;font-size:13px}.scroll{overflow:auto;max-height:750px}th{background:#e8f1f8}h2{margin-top:40px}</style>',
      '<h1>Context mixing: component and internal-step isolation</h1>',
      f'<p>Main: {meta["status"]}, {len(rows)}/{len(manifest["cells"])} cells. Timing repeats: {timing_meta["status"]}, {len(timing_rows)}/120. No importance threshold is applied. Partial rows are not final effects.</p>',
      '<h2>Ideas tested</h2><p>Token/capital transform → primer replay → byte/word/match predictors → learned mixer → calibration → arithmetic coding. Tests remove a component or replace one internal choice, keeping the rest fixed. Factorial tests measure selected interactions. This is not a claim to test all possible combinations.</p>',
      '<h2>Terms</h2>',table(['Term','Meaning'],terms),
      '<p>Complete stream bytes count, including the same 12-byte experimental envelope on every isolation variant. Differences between isolation variants therefore cancel that fixed cost. Untouched collaborator controls have their original framing. Probability bounds, synchronized decoding, renormalization and essential headers cannot simply be deleted from a valid codec; their alternatives, accounting and correctness checks are in the inventory.</p>',
      '<h2>Every change: full model versus changed model</h2><p>Extra bits saved per original bit = (changed output bytes − full output bytes) / original bytes. It is an observed effect on these files, not an expectation over arbitrary future inputs. Exact zeros and negative effects remain visible. Effects are conditional and must not be added together.</p>',
      table(['Changed configuration','Question','Coverage','Bytes saved by full ↑','Extra bits saved/original bit ↑','Full − changed ms','Full wins / changed wins / ties'],[[r['configuration'],r['question'],f"{r['matched_files']}/{r['expected_files']}",fmt(r['bytes_saved_by_full_over_changed']),fmt(r['extra_bits_saved_per_original_bit']),fmt(r['mean_full_minus_changed_ms']),f"{r['full_smaller_files']} / {r['changed_smaller_files']} / {r['equal_files']}"] for r in overall]),
      '<h2>Interaction terms</h2><p>Positive interaction means retaining A helps more when B is also retained. The effect equals C10+C01−C00−C11, with 1 meaning the corresponding switch is disabled/replaced. Other factor states are fixed as shown. Zero individual effects can coexist with a joint effect.</p>',
      table(['Group','A','B','Other disabled','Coverage','A gain with B','A gain without B','Interaction bytes'],[[r['group'],r['factor_a'],r['factor_b'],r['other_disabled_flags'],f"{r['matched_files']}/{r['expected_files']}",fmt(r['a_enabled_gain_with_b_enabled']),fmt(r['a_enabled_gain_with_b_disabled']),fmt(r['interaction_bytes'])] for r in interactions if r['cohort']=='all']),
      '<h2>Exact data and limits</h2><p><a href="per_file.csv">Every file and byte-accounting detail</a> · <a href="effects.csv">Effects by file type</a> · <a href="configurations.csv">All absolute sizes</a> · <a href="interactions.csv">All interactions by type</a> · <a href="timing_repeats.csv">Paired timing repeats</a> · <a href="../inventory.json">Inventory and essential-step scope</a> · <a href="../correctness.json">Correctness preparation</a>.</p>',
      '<p>The 20 inputs were chosen deterministically before measurements: four course targets and two per former holdout source category, with source code and literature represented separately. They are reused data. Broad cells have one timing; major removals have three additional paired course measurements. The instrumented engine has branch overhead, so its timing is compared to its own full-model control. The original codec is measured separately. No feature is selected, removed or declared negligible by this report.</p></html>']
    (out/'report.html').write_text('\n'.join(doc))
    print(summary)


if __name__=='__main__':main()
