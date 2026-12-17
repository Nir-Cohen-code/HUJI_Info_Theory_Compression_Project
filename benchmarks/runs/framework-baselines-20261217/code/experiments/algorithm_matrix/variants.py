"""Algorithm-centered registration. Parameters are fixed, not a sweep."""
from .representations import METHODS
from .coders import BASE_CODERS
VARIANTS={}
def add(name,representation,coder,parent=None,question='',category='main',**extra):
    VARIANTS[name]=dict(id=len(VARIANTS),representation=representation,coder=coder,parent=parent,question=question,category=category,**extra)
for rep in METHODS:
    for coder in BASE_CODERS:
        parent=None if rep=='identity' and coder=='huffman' else (f'identity__{coder}' if rep not in ('identity','lz_lazy','lz_cost') else f'lz_greedy__{coder}' if rep=='lz_lazy' else f'lz_lazy__{coder}' if rep=='lz_cost' else 'identity__huffman')
        add(f'{rep}__{coder}',rep,coder,parent,'Change representation/parser or entropy mechanism with all serialized costs counted')
for rep in ('identity','lz_lazy','lz_cost','bwt'):
    for coder in ('ppm','binary','mixture'):
        parent=f'identity__{coder}' if rep not in ('identity','lz_cost') else f'lz_lazy__{coder}' if rep=='lz_cost' else 'identity__adaptive_arithmetic'
        add(f'{rep}__{coder}',rep,coder,parent,'Add a predictive model, or change its input representation; fixed parameters')
for rep in ('identity','lz_lazy','lz_cost'):
    for coder in ('block_huffman','conditional_huffman'):
        add(f'{rep}__{coder}',rep,coder,f'{rep}__huffman','Change the Huffman statistical model or adaptation unit, not tree parameters')
for name in ('stored','previous_lz','current_simple','current_full'):
    add(name,'baseline',name,None,'Unchanged existing control; original wire format',category='control')
assert len(VARIANTS)==70
for rep in METHODS:
    add(rep+'__raw',rep,'raw',None,'Remove the entropy stage; preserve representation and metadata',category='ablation')
for rep in ('identity','lz_lazy','lz_cost','bwt'):
    for coder in ('mixture_fixed','mixture_no_global','mixture_no_previous','mixture_no_parity'):
        add(rep+'__'+coder,rep,coder,rep+'__mixture','Remove one expert or weight learning from the identical mixture',category='ablation')
for rep in ('bwt_no_runs','bwt_no_mtf_runs'):
    for coder in (*BASE_CODERS,'ppm','binary','mixture'):
        parent='bwt__'+coder if rep=='bwt_no_runs' else 'bwt_no_runs__'+coder
        add(rep+'__'+coder,rep,coder,parent,'Remove zero runs, then move-to-front, from the BWT representation',category='ablation')
NAMES=tuple(VARIANTS)

def mechanisms(spec):
    rep=spec['representation'];coder=spec['coder'];out=set()
    if rep=='baseline':
        if coder.startswith('current_simple_'):
            return {'binary_context','arithmetic'} if coder.endswith('without_byte') else {'byte_context','binary_context','arithmetic'}
        return {'stored':set(),'previous_lz':{'lz_lazy_parser','huffman'},'current_simple':{'byte_context','binary_context','arithmetic'},'current_full':{'lz_lazy_parser','huffman','bwt','mtf','runs','byte_context','binary_context','arithmetic','media_specialists'}}[coder]
    if rep.startswith('lz_'):out.add(rep+'_parser')
    elif rep in ('lz78','lzw','repair'):out.add(rep)
    elif rep.startswith('bwt'):
        out.add('bwt')
        if rep!='bwt_no_mtf_runs':out.add('mtf')
        if rep=='bwt':out.add('runs')
    if coder in ('huffman','fgk','vitter','rans'):out.add(coder)
    elif coder in ('static_arithmetic','adaptive_arithmetic'):out.add('arithmetic')
    elif coder=='ppm':out.update(('byte_context','arithmetic'))
    elif coder=='binary':out.update(('binary_context','arithmetic'))
    elif coder.startswith('mixture'):
        out.update(('prefix_bit_model','previous_byte_bit_model','parity_bit_model','mixture_weights','arithmetic'))
        if coder=='mixture_no_global':out.remove('prefix_bit_model')
        if coder=='mixture_no_previous':out.remove('previous_byte_bit_model')
        if coder=='mixture_no_parity':out.remove('parity_bit_model')
        if coder=='mixture_fixed':out.remove('mixture_weights')
    elif coder in ('block_huffman','conditional_huffman'):out.update(('huffman',coder.replace('_huffman','_model')))
    return out
# Internal removals for the existing simple menu, only triggered if retained.
for suffix in ('without_byte','without_bit16','without_bit256'):
    add('current_simple_'+suffix,'baseline','current_simple_'+suffix,'current_simple','Remove one retained predictor from the existing simple menu',category='ablation')
NAMES=tuple(VARIANTS)
