"""Freeze all planned removals and interactions without performance filtering."""
import csv
import itertools
import json
from pathlib import Path
from compression_lab.common import ROOT, write_json
from .options import OPTIONS

HERE = Path(__file__).resolve().parent


def main():
    codecs = []
    catalog = []
    by_switches = {}
    def register(label, switches, question, category):
        key = tuple(sorted(switches))
        if key in by_switches:
            return by_switches[key]
        name = 'cm-isolate.'+label
        by_switches[key] = name
        mechanisms = ['binary_context','match_model','mixture_weights','apm','arithmetic','word_context','token_transform','capital_transform','priming']
        removals = {'no_match':'match_model','no_apm':'apm','no_arithmetic':'arithmetic','no_text_contexts':'word_context','no_tokens':'token_transform','no_capitals':'capital_transform','no_priming':'priming'}
        for flag, mechanism in removals.items():
            if flag in switches:
                mechanisms.remove(mechanism)
        if 'no_text_transform' in switches:
            mechanisms = [m for m in mechanisms if m not in ('token_transform','capital_transform')]
        codecs.append(dict(id=name,encode='contributions.cm_isolation.codec:encode',decode='contributions.cm_isolation.codec:decode',parameters={'disable':list(switches)},native_policy='explicit',assets=['contributions/cm_isolation/inventory.json'],mechanisms=mechanisms,description=question,complexity='Experimental isolation; mechanisms are decomposed further in the inventory. No importance cutoff.',max_input_bytes=1048576))
        catalog.append(dict(id=name,switches=list(switches),question=question,category=category))
        return name
    full=register('full',[], 'Instrumented original cm-all; exact reference payload plus constant 12-byte experiment envelope','control')
    pairs=[]
    for flag,question in OPTIONS.items():
        name=register(flag,[flag],question,'single_component')
        pairs.append(dict(parent=full,candidate=name,reason=question))
    factors=[('text',['no_tokens','no_capitals','no_text_contexts','no_priming']),('core',['no_match','no_weight_learning','no_apm']),('match_checks',['match_no_prefix_gate','match_no_bit_cancel']),('apm_interpolation',['apm_nearest_bucket','no_apm_learning'])]
    factorial=[]
    for group,flags in factors:
        grid={}
        for bits in itertools.product((0,1),repeat=len(flags)):
            switches=[f for f,b in zip(flags,bits) if b]
            name=register(group+'-'+''.join(map(str,bits)),switches,'Factorial '+group+': '+(', '.join(switches) or 'full'),'interaction')
            grid[bits]=name
        for bits,name in grid.items():
            for i,flag in enumerate(flags):
                if bits[i]:continue
                changed=list(bits);changed[i]=1
                other=grid[tuple(changed)]
                reason='Isolate '+flag+' with other '+group+' switches fixed at '+str(bits)
                pairs.append(dict(parent=name,candidate=other,reason=reason))
        factorial.append(dict(group=group,factors=flags,cells=[dict(bits=list(bits),id=name) for bits,name in grid.items()]))
    orders=register('orders',['no_text_transform','no_text_contexts','no_priming'],'Original cm-orders functionality in the same instrumented engine','control')
    pairs.append(dict(parent=full,candidate=orders,reason='Remove the three optional feature groups together; do not attribute the total to one feature'))
    # These untouched controls establish the instrumentation/framing difference.
    extra=['sagy.cm-all','sagy.cm-orders','baseline.best-size']
    write_json(ROOT/'benchmarks/codecs/cm-isolation.json',dict(schema_version=1,codecs=codecs))
    with (ROOT/'experiments/algorithm_matrix/datasets.csv').open(newline='') as f:
        data=[r for r in csv.DictReader(f) if r['split']=='target']
    with (ROOT/'benchmarks/datasets/holdout-20261217.csv').open(newline='') as f:
        holdout=list(csv.DictReader(f))
    for group in sorted({r['set'] for r in holdout}):
        rows=sorted([r for r in holdout if r['set']==group],key=lambda r:r['id'])
        if group=='text':
            selected=[r for r in rows if 'code-' in r['id']][:2]+[r for r in rows if 'gutenberg-' in r['id']][:2]
        else:selected=rows[:2]
        data.extend(selected)
    for d in data:
        d['id']=d.get('id') or d['path']
        d['original_split']=d['split']
        if d['split']!='target':d['split']='reused_validation'
    fields=list(dict.fromkeys(k for d in data for k in d))
    with (ROOT/'benchmarks/datasets/cm-isolation.csv').open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(data)
    limits=dict(cell_timeout_seconds=240,budget_seconds=43200,timing_gate_ms=5000,timing_gate_input_bytes=70000,timing_gate_mode='combined')
    plan=dict(schema_version=1,id='cm-isolation',purpose='Measure every registered component and internal modeling step, plus declared factorial interactions. Show all effects, including exact zeros, without filtering by importance.',interpretation='Course targets plus a deterministic, performance-blind sample from previously tested holdout files. Reused-data mechanism experiments, not fresh validation or model selection.',datasets=['benchmarks/datasets/cm-isolation.csv'],codecs=[c['id'] for c in codecs]+extra,repeats=1,limits=limits,pairs=pairs)
    write_json(ROOT/'benchmarks/plans/cm-isolation.json',plan)
    repeats=dict(plan,id='cm-isolation-timing',purpose='Three paired course timings for the full model and major mechanism removals',codecs=[full,orders]+['cm-isolate.'+n for n in ('no_text_transform','no_priming','no_text_contexts','no_byte_contexts','no_match','no_weight_learning','no_apm','no_arithmetic')],where={'split':['target']},repeats=3)
    repeats['pairs']=[p for p in pairs if p['parent'] in repeats['codecs'] and p['candidate'] in repeats['codecs']]
    write_json(ROOT/'benchmarks/plans/cm-isolation-timing.json',repeats)
    inventory=dict(reference_commit='a5fe2ba9a95009e07dcb5999abdff5494b0c6b42',reference='schemes/cm.py',configurations=catalog,factorials=factorial,policy='No negligible threshold, no feature promotion, no size-based selection. One-at-a-time effects are conditional on all other full-model mechanisms; factorials expose selected interactions, not every possible combination.',essential_steps=[
      'Stream flags, transformed length and token table: measured as header bytes; cannot remove decoder-required metadata without replacing the format.',
      'Inverse transforms and synchronized update order: correctness invariants, not optional compression stages.',
      'Probability bounds and log-odds lookup bounds: required for valid finite coding/table indexing; alternatives test probability precision and linear mixing, not invalid unbounded arithmetic.',
      'Arithmetic interval renormalization: required for the finite-state coder; tested by independent round trips and exact-vs-approximate interval splits.',
      'Arithmetic termination: required for a decodable stream; compare one-byte vs four-byte finish and measure payload costs.',
      'All 62 switches and fixed parameters are recorded; this is not an exhaustive 2^62 interaction search.',
      'Text token-category removals hold the original selected code assignments fixed. Their selection work remains in timing; whole-transform removal bypasses selection entirely.',
      'The experiment envelope costs the same 12 bytes for every isolation configuration. Untouched reference controls retain their original framing.',
      'Fixed token dictionary and primer literals reside in the codec; file sizes do not charge those implementation assets anew per file. Primer content usage and serialized token-map bytes are reported separately.'
    ])
    write_json(HERE/'inventory.json',inventory)
    print(json.dumps(dict(switches=len(OPTIONS),isolation_profiles=len(codecs),inputs=len(data),main_cells=len(plan['codecs'])*len(data),timing_cells=len(repeats['codecs'])*4*3)))


if __name__=='__main__':main()
