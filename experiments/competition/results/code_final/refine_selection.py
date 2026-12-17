"""Remove redundant models after measured latency failures; verify the revision.

Selection uses course targets and development cases only. Prior validation
results remain recorded. The new version is independently checked on all inputs.
"""
import csv
import hashlib
import json
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from . import binary_context
from .codec import decode as base_decode

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT = HERE/'results'
PROFILES = {'binary16x2':(16,2), 'binary256x1':(256,1)}


def jsonl(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def selector_source(selection, threshold):
    generic = {k:v for k,v in selection['generic_specs'].items() if k in ('lz','bwt','context5')}
    menus = selection['specialist_selection']
    return '''"""Measured bounded selector; compression and decompression are handwritten."""
from collections import Counter
import math
from .codec import encode_variant, decode as base_decode
from . import transforms, binary_context
GENERAL = '''+repr(generic)+'''
BINARY_PROFILES = '''+repr(PROFILES)+'''
CONTEXT_ENTROPY_LIMIT = '''+repr(threshold)+'''
AUDIO = '''+repr(menus['AUDIO']['specs'])+'''
IMAGE = '''+repr(menus['IMAGE']['specs'])+'''
VIDEO = '''+repr(menus['VIDEO']['specs'])+'''

def identify(data):
    for name, parse in [('audio',transforms.wav_region),('image',transforms.image_region),('video',transforms.y4m_regions)]:
        try:
            if parse(data): return name
        except (ValueError, IndexError, OverflowError):
            pass
    return 'general'

def encode_with_details(data, disabled=(), entropy_gate=True, format_gate=True):
    if type(data) != bytes or len(data) > 1048576:
        raise ValueError('Input must be bytes up to 1 MiB')
    disabled = set(disabled)
    kind = identify(data)
    counts = Counter(data)
    entropy = -sum(c/len(data)*math.log2(c/len(data)) for c in counts.values()) if data else 0
    specs = {k:v for k,v in GENERAL.items() if k not in disabled}
    if (entropy_gate and entropy > CONTEXT_ENTROPY_LIMIT) or (format_gate and kind != 'general'):
        specs.pop('context5', None)
    extra = {'audio':AUDIO,'image':IMAGE,'video':VIDEO}.get(kind,{})
    if kind not in disabled:
        specs.update({k:v for k,v in extra.items() if k not in disabled})
    winner = b'\\0'+data
    chosen = 'raw'
    attempts = []
    for name, spec in specs.items():
        candidate = encode_variant(data,spec)
        attempts.append({'name':name,'bytes':len(candidate)})
        if len(candidate) < len(winner): winner, chosen = candidate, name
    if 'binary' not in disabled and (kind == 'general' or not format_gate):
        for name, profile in BINARY_PROFILES.items():
            if name in disabled: continue
            candidate = binary_context.encode(data,*profile)
            attempts.append({'name':name,'bytes':len(candidate)})
            if len(candidate) < len(winner): winner, chosen = candidate, name
    return winner, {'chosen':chosen,'kind':kind,'empirical_byte_entropy':entropy,'attempts':attempts}

def encode(data):
    return encode_with_details(data)[0]

def decode(data):
    return binary_context.decode(data) if data and data[0] == 129 else base_decode(data)
'''


def main():
    started = time.monotonic()
    previous = json.loads((OUT/'selector_summary.json').read_text())
    assert previous['status'] == 'completed'
    previous_seconds = previous['total_benchmark_seconds']
    def remaining(): return 7200-previous_seconds-(time.monotonic()-started)
    if remaining() < 600:
        raise RuntimeError('Insufficient budget for a new complete selector verification')
    selection = json.loads((HERE/'selection.json').read_text())
    for name,digest in selection['source_sha256'].items():
        assert hashlib.sha256((HERE/name).read_bytes()).hexdigest() == digest
    archive = OUT/'selector_v1'
    archive.mkdir(exist_ok=False)
    for name in ('selector_trials.jsonl','selector_summary.json'):
        shutil.copy2(OUT/name,archive/name)
    shutil.copy2(HERE/'selection.json',archive/'selection.json')
    shutil.copy2(HERE/'selector.py',archive/'selector.py')
    original = jsonl(archive/'selector_trials.jsonl')
    full = {r['path']:r for r in original if r['status']=='ok' and not r['remove'] and r['repeat']==1}
    data = list(csv.DictReader((HERE/'datasets.csv').open()))
    first = {(r['path'],r['variant']):r for r in jsonl(OUT/'trials.jsonl') if r['status']=='ok'}
    targets = [r for r in data if r['split']=='target']
    cohort = [r for r in data if r['split'] in ('target','dev') and full[r['path']]['kind']=='general']
    probe = []
    command = 'import sys;sys.path.insert(0,'+repr(str(ROOT))+');from experiments.competition.selector import decode;sys.stdout.buffer.write(decode(sys.stdin.buffer.read()))'
    with (OUT/'second_binary_development.jsonl').open('w',buffering=1) as journal:
        for row in cohort:
            if remaining() < 450:
                raise RuntimeError('Budget reserve reached during second-profile verification')
            d = (ROOT/row['path']).read_bytes()
            t = time.perf_counter();z = binary_context.encode(d,256,1);e = time.perf_counter()
            recovered = binary_context.decode(z) if z[0]==129 else base_decode(z)
            end = time.perf_counter();assert recovered == d
            native = binary_context.encode(d,256,1,native=True)
            assert binary_context.decode(native) == d
            fresh = subprocess.run([sys.executable,'-I','-c',command],cwd='/tmp',input=native,capture_output=True,check=True,timeout=60)
            assert fresh.stdout == d
            result = dict(path=row['path'],split=row['split'],family=row['family'],synthetic=row['synthetic'],input_bytes=len(d),
                          buckets=256,lanes=1,bytes=len(z),native_bytes=len(native),encode_ms=(e-t)*1000,
                          decode_ms=(end-e)*1000,combined_ms=(end-t)*1000,roundtrip=True,native_roundtrip=True,fresh_process=True)
            probe.append(result);journal.write(json.dumps(result)+'\n')
            if len(probe)%10==0:print('second binary profile',len(probe),'/',len(cohort),flush=True)
    probe_by = {r['path']:r for r in probe}
    old_binary = [r for r in jsonl(OUT/'binary_pilot.jsonl') if (r['buckets'],r['lanes'])==(16,2)]
    # The existing bit model has fixed per-bit work. Use the slowest measured
    # course per-byte rate plus 15% margin for projection; final times are direct.
    encode_rate = max(r['encode_ms']/int(full[r['path']]['input_bytes']) for r in old_binary)*1.15
    decode_rate = max(r['decode_ms']/int(full[r['path']]['input_bytes']) for r in old_binary)*1.15
    gate_options = []
    for threshold in (5.5,6.0,6.5,7.0,7.5):
        sizes = {};projections = {}
        for row in cohort:
            path = row['path'];old = full[path];n = int(row['bytes'])
            candidates = [dict(bytes=n+1,encode_ms=0,decode_ms=0)]
            for name in ['B00','W00']+(['C05'] if old['empirical_byte_entropy']<=threshold else []):
                r = first[(path,name)]
                candidates.append(dict(bytes=r['encoded_bytes'],encode_ms=r['encode_ms'],decode_ms=r['decode_ms']))
            b = next(a['bytes'] for a in old['attempts'] if a['name']=='binary')
            candidates.append(dict(bytes=b,encode_ms=n*encode_rate,decode_ms=n*decode_rate if b<n+1 else 0))
            candidates.append(probe_by[path])
            winner = min(candidates,key=lambda r:r['bytes'])
            sizes[path] = winner['bytes']
            projections[path] = sum(r['encode_ms'] for r in candidates)+winner['decode_ms']
        gate_options.append(dict(threshold=threshold,target_bytes=[sizes[r['path']] for r in targets],
                                 target_sum=sum(sizes[r['path']] for r in targets),
                                 dev_sum=sum(sizes[r['path']] for r in cohort if r['split']=='dev'),
                                 projected_worst_combined_ms=max(projections.values()),
                                 projected_cases=projections))
    eligible = [r for r in gate_options if r['projected_worst_combined_ms']<4250]
    if not eligible:raise RuntimeError('No conservative gate candidate; preserve failed evidence')
    chosen = min(eligible,key=lambda r:(r['target_sum'],r['dev_sum'],-r['threshold']))
    previous_target_sum = sum(previous['target_lengths'].values())
    assert previous_target_sum-chosen['target_sum'] >= max(64,previous_target_sum*.0025)
    # Record the discounted model's joint effect before removing it.
    probability_effects = []
    for row in data:
        if row['split'] not in ('target','dev'):continue
        r = full[row['path']];alternatives=[r['input_bytes']+1]
        for a in r['attempts']:
            alternatives.append(first[(row['path'],'C0'+a['name'][-1])]['encoded_bytes'] if a['name'] in ('context1','context3') else a['bytes'])
        probability_effects.append(dict(path=row['path'],split=row['split'],synthetic=row['synthetic'],with_discount=r['bytes'],
                                        with_original_weights=min(alternatives),discount_saved_bytes=min(alternatives)-r['bytes']))
    decision = dict(reason='Two development inputs exceeded 5 seconds. Context order 1 saved only 1 development byte; order 3 had no target benefit. Discounted weights lost bytes jointly after bit-model selection.',
                    primary_incremental_bytes=previous_target_sum-chosen['target_sum'],
                    binary_profiles=PROFILES,removed_generic_orders=[1,3],discounted_weights_retained=False,
                    probability_effects=probability_effects,gate_candidates=gate_options,chosen_gate=chosen,
                    selection_data='Course targets and development only; no validation compression scores used',
                    earlier_gate_failures=previous['sample_gate_failures'],
                    projection_note='First-stage unchanged component timings and measured new bit model; old bit-model rate conservatively scaled. Complete encoder times are measured below.')
    (OUT/'refinement_selection.json').write_text(json.dumps(decision,indent=2)+'\n')
    (HERE/'selector.py').write_text(selector_source(selection,chosen['threshold']))
    for cached in (HERE/'__pycache__').glob('selector.*.pyc'):cached.unlink()
    selection['version']=2
    selection['generic_specs']={k:v for k,v in selection['generic_specs'].items() if k in ('lz','bwt','context5')}
    selection['generic_branches']=list(selection['generic_specs'])
    selection['binary_profiles']={k:list(v) for k,v in PROFILES.items()}
    selection['binary_profile']=None
    selection['entropy_gate']=chosen['threshold']
    selection['discounted_context_selection']['initially_selected_orders']=selection['discounted_context_selection']['selected_orders']
    selection['discounted_context_selection']['selected_orders']=[]
    selection['discounted_context_selection']['final_reason']='Joint target/development comparison after bit-model selection: no target gain and net development loss.'
    selection['refinement']=decision
    selection['validation_note']='Prior selector validation is recorded. Revision choices use targets/development; the revised selector is rechecked on every validation input.'
    selection['source_sha256']['refine_selection.py']=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    selection['source_sha256']['selector.py']=hashlib.sha256((HERE/'selector.py').read_bytes()).hexdigest()
    selection['frozen_sha256']=selection['source_sha256']['selector.py']
    selection['frozen_utc']=datetime.now(timezone.utc).isoformat()
    for name,digest in selection['source_sha256'].items():
        blob=(HERE/name).read_bytes();assert hashlib.sha256(blob).hexdigest()==digest
        dest=OUT/'code_final'/name;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(blob)
    (HERE/'selection.json').write_text(json.dumps(selection,indent=2)+'\n')
    tasks=[]
    for row in data:
        for repeat in range(1,4 if row['split']=='target' else 2):tasks.append((row,'',repeat))
    for remove in list(selection['generic_specs'])+list(PROFILES)+['binary','entropy_gate','format_gate']:
        for row in data:
            if remove=='format_gate':
                if row['split']!='dev' or row['family'] not in ('audio','image','video'):continue
            elif row['split']!='target':continue
            tasks.append((row,remove,1))
    results=[]
    with (OUT/'selector_trials.jsonl').open('w',buffering=1) as journal:
        for i,(row,remove,repeat) in enumerate(tasks):
            if remaining()<45:break
            wall=time.monotonic()
            try:
                run=subprocess.run([sys.executable,'-m','experiments.competition.final_worker',row['path'],'--remove',remove,'--repeat',str(repeat)],
                                   cwd=ROOT,text=True,capture_output=True,timeout=min(120,remaining()-15))
                if run.returncode:raise RuntimeError(run.stderr[-2000:])
                result=json.loads(run.stdout);result['status']='ok'
                if not remove and repeat==1 and result['kind']!='general':
                    assert result['sha256']==full[row['path']]['sha256'] and result['attempts']==full[row['path']]['attempts']
                    result['shared_media_pipeline_identical_to_v1']=True
            except Exception as error:
                result=dict(path=row['path'],remove=remove,repeat=repeat,status='error',reason=str(error))
            result.update(split=row['split'],family=row['family'],source_id=row['source_id'],synthetic=row['synthetic'],
                          worker_wall_seconds=time.monotonic()-wall,selector_version=2)
            results.append(result);journal.write(json.dumps(result)+'\n')
            if i%10==0:print('final revision',i+1,'/',len(tasks),Path(row['path']).name,remove,result['status'],flush=True)
            if result['status']!='ok':break
    for name,digest in selection['source_sha256'].items():assert hashlib.sha256((HERE/name).read_bytes()).hexdigest()==digest
    repeat_checks={row['path']:{'repeats':len(rr),'identical':len({r['sha256'] for r in rr})==1}
                   for row in targets for rr in [[r for r in results if r['status']=='ok' and r['path']==row['path'] and not r['remove']]]}
    complete=len(results)==len(tasks) and all(r['status']=='ok' for r in results)
    if complete:assert all(r['repeats']==3 and r['identical'] for r in repeat_checks.values())
    elapsed=time.monotonic()-started
    summary=dict(status='completed' if complete else 'failed' if any(r['status']=='error' for r in results) else 'budget_exhausted',
                 version=2,cells=len(results),planned_cells=len(tasks),successful=sum(r['status']=='ok' for r in results),
                 elapsed_seconds=elapsed,total_benchmark_seconds=previous_seconds+elapsed,total_budget_seconds=7200,
                 budget_remaining_seconds=max(0,remaining()),prior_selector_cells=previous['cells'],additional_profile_probe_cells=len(probe),
                 target_lengths={Path(r['path']).name:r['bytes'] for r in results if r['status']=='ok' and not r['remove'] and r['split']=='target'},
                 target_repeat_determinism=repeat_checks,
                 sample_gate_failures=[{k:r[k] for k in ('path','remove','combined_ms')} for r in results if r['status']=='ok' and not r['remove'] and r['input_bytes']<=70000 and r['combined_ms']>=5000],
                 shared_media_checks=sum(r.get('shared_media_pipeline_identical_to_v1',False) for r in results),
                 media_removal_evidence='selector_v1/selector_trials.jsonl: same complete outputs and attempted media candidates verified in this revision; matched timing pairs remain from v1')
    (OUT/'selector_summary.json').write_text(json.dumps(summary,indent=2)+'\n');print(json.dumps(summary),flush=True)


if __name__=='__main__':main()
