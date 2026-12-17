"""Fixed profile registry; IDs and settings are part of the experimental format."""
VARIANTS = {}

def add(name, preprocess, coder, parent=None, question='', **kwargs):
    VARIANTS[name] = dict(id=len(VARIANTS), preprocess=preprocess, coder=coder,
                          parent=parent, question=question, lazy=True, chain=32,
                          **kwargs)

add('raw', 'none', 'raw', question='Framed uncompressed control')
for coder in ('huff', 'ppm0', 'ppm3', 'ppm5', 'bit16x2', 'bit256x1'):
    add('direct_'+coder, 'none', coder, 'raw', 'No preprocessing; fixed entropy/model control')
for layout in ('inter', 'split'):
    for coder in ('raw', 'huff', 'ppm0', 'ppm3', 'ppm5', 'bit16x2', 'bit256x1'):
        parent = ('raw' if coder == 'raw' else 'direct_'+coder) if layout == 'inter' else 'lz_inter_'+coder
        question = ('Add LZ with explicit reversible token bytes' if layout == 'inter' else
                    'Same LZ tokens: group fields and reset models separately; joint layout/model-boundary effect')
        add('lz_'+layout+'_'+coder, 'lz_'+layout, coder, parent, question)
add('legacy_lzhuff', 'lzhuff', 'raw', 'direct_huff', 'Legacy structured LZ/Huffman complete native stream')
for pre in ('huff', 'lzhuff'):
    for coder in ('ppm5', 'bit16x2', 'bit256x1'):
        add(pre+'_then_'+coder, pre, coder,
            'direct_huff' if pre == 'huff' else 'legacy_lzhuff',
            'Recompress complete native '+pre+' stream with current context/arithmetic model')
# Focused parser controls change just one parser knob.
for layout in ('inter', 'split'):
    name='lz_'+layout+'_ppm5_greedy'
    add(name, 'lz_'+layout, 'ppm5', 'lz_'+layout+'_ppm5', 'Remove lazy lookahead; same byte representation and coder')
    VARIANTS[name]['lazy']=False
add('lz_split_ppm5_deep', 'lz_split', 'ppm5', 'lz_split_ppm5', 'Increase search chain from 32 to 128 only')
VARIANTS['lz_split_ppm5_deep']['chain']=128
NAMES = tuple(VARIANTS)
