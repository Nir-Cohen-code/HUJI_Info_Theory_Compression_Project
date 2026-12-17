"""Self-contained reversible experimental frames; all coders are handwritten.

Frame: 0 || original bytes, or LF1 || profile ID || original length ||
stream count || (stream length, block count, (block length, payload length,
payload)*)*. All integers are unsigned varints. Outer headers count in sizes.

LZ representation is identical token values in two orders: interleaved tokens,
or separate kind/literal/length/distance-low/distance-high byte streams. Kinds
are 0 for literal and 1 for match; lengths are length-3, distances uint16 LE.
Thus the layout comparison changes field order AND model reset boundaries;
it does not claim to isolate model boundaries from byte reordering.

Huffman preprocessing always emits its NATIVE complete stream, even when that
expands; only the final outer comparison may fall back to raw. Maximum entropy
block is 1MiB, preserving existing coders' single arithmetic stream on normal
inputs. Expanded intermediates are chunked; every restart is explicitly framed.
"""
from .variants import VARIANTS, NAMES
from experiments.competition import context, binary_context
from experiments.competition.vendor import codec as legacy
from experiments.competition.vendor.configs import Config
from experiments.competition.vendor.lz77 import tokenize
from experiments.competition.vendor.entropy import encode_uvarint as uv, decode_uvarint as read_uv

LIMIT=1<<20
BLOCK=LIMIT
INTERMEDIATE_LIMIT=4*LIMIT
MAGIC=b'LF\x01'


def _huffman(data, lz=False, spec=None):
    spec=spec or {}
    cfg=Config(lz=lz, lazy=spec.get('lazy',True), chain_limit=spec.get('chain',32))
    return legacy.encode_with_stats(data,cfg,raw_fallback=False)[0]


def _preprocess(data,spec):
    pre=spec['preprocess']
    if pre=='none':return [data]
    if pre in ('huff','lzhuff'):return [_huffman(data,pre=='lzhuff',spec)]
    tokens,_=tokenize(data,lazy=spec['lazy'],chain_limit=spec['chain'],window=32768)
    if pre=='lz_inter':
        out=bytearray()
        for t in tokens:
            if isinstance(t,int):out.extend((0,t))
            else:
                length,distance=t;out.extend((1,length-3,distance&255,distance>>8))
        return [bytes(out)]
    if pre=='lz_split':
        parts=[bytearray() for _ in range(5)]
        for t in tokens:
            if isinstance(t,int):parts[0].append(0);parts[1].append(t)
            else:
                length,distance=t
                for part,value in zip((parts[0],parts[2],parts[3],parts[4]),(1,length-3,distance&255,distance>>8)):part.append(value)
        return [bytes(p) for p in parts]
    raise ValueError('Preprocessor')


def _restore(parts,n,pre):
    if pre=='none':out=parts[0]
    elif pre in ('huff','lzhuff'):out=legacy.decode(parts[0])
    else:
        out=bytearray()
        def emit(kind,value,distance=0):
            if kind==0:
                if len(out)>=n:raise ValueError('Too many literals')
                out.append(value)
            elif kind==1:
                length=value+3
                if not 1<=distance<=min(32768,len(out)) or len(out)+length>n:raise ValueError('Match bounds')
                for _ in range(length):out.append(out[-distance])
            else:raise ValueError('Token kind')
        if pre=='lz_inter':
            data=parts[0];p=0
            while p<len(data):
                if p+2>len(data):raise ValueError('Token truncated')
                kind,value=data[p:p+2];p+=2
                if kind==0:emit(kind,value)
                elif kind==1:
                    if p+2>len(data):raise ValueError('Distance truncated')
                    emit(kind,value,data[p]+256*data[p+1]);p+=2
                else:raise ValueError('Token kind')
        elif pre=='lz_split':
            kinds,literals,lengths,lows,highs=parts;li=mi=0
            if not len(lengths)==len(lows)==len(highs):raise ValueError('Match stream lengths')
            for kind in kinds:
                if kind==0:
                    if li>=len(literals):raise ValueError('Missing literal')
                    emit(kind,literals[li]);li+=1
                elif kind==1:
                    if mi>=len(lengths):raise ValueError('Missing match')
                    emit(kind,lengths[mi],lows[mi]+256*highs[mi]);mi+=1
                else:raise ValueError('Token kind')
            if li!=len(literals) or mi!=len(lengths):raise ValueError('Unused token fields')
        else:raise ValueError('Preprocessor')
        out=bytes(out)
    if len(out)!=n:raise ValueError('Restored length')
    return out


def _encode_block(data,coder):
    if coder=='raw':return data
    if coder=='huff':return _huffman(data)
    if coder.startswith('ppm'):return context.encode(data,int(coder[3:]))
    if coder=='bit16x2':return binary_context.encode(data,16,2,native=True)
    if coder=='bit256x1':return binary_context.encode(data,256,1,native=True)
    raise ValueError('Coder')


def _decode_block(data,n,coder):
    if coder=='raw':out=data
    elif coder=='huff':out=legacy.decode(data)
    elif coder.startswith('ppm'):out=context.decode(data,n,int(coder[3:]))
    elif coder.startswith('bit'):out=binary_context.decode(data)
    else:raise ValueError('Coder')
    if len(out)!=n:raise ValueError('Block length')
    return out


def encode_with_details(data,name):
    if type(data)!=bytes or len(data)>LIMIT:raise ValueError('Input must be bytes <=1MiB')
    spec=VARIANTS[name];parts=_preprocess(data,spec)
    head=MAGIC+uv(spec['id'])+uv(len(data))+uv(len(parts));out=bytearray(head)
    header_bytes=len(head);payload_bytes=0;block_count=0
    for part in parts:
        count=(len(part)+BLOCK-1)//BLOCK
        h=uv(len(part))+uv(count);out+=h;header_bytes+=len(h)
        for i in range(0,len(part),BLOCK):
            block=part[i:i+BLOCK];payload=_encode_block(block,spec['coder'])
            h=uv(len(block))+uv(len(payload));out+=h+payload;header_bytes+=len(h)
            payload_bytes+=len(payload);block_count+=1
    native=bytes(out);raw=b'\0'+data;stored=len(raw)<=len(native)
    result=raw if stored else native
    return result,dict(native_bytes=len(native),header_bytes=header_bytes,
                       transformed_bytes=sum(map(len,parts)),body_bytes=payload_bytes,
                       stream_lengths=list(map(len,parts)),blocks=block_count,
                       stored=stored,_native=native,
                       header_scope='Outer frame only; nested coder headers are included in body_bytes')


def encode(data,name,native=False):
    result,details=encode_with_details(data,name)
    return details['_native'] if native else result


def decode(data):
    if type(data)!=bytes or not data:raise ValueError('Missing frame')
    if data[0]==0:
        if len(data)-1>LIMIT:raise ValueError('Raw size')
        return data[1:]
    if not data.startswith(MAGIC) or len(data)>INTERMEDIATE_LIMIT+65536:raise ValueError('Frame magic/size')
    p=len(MAGIC)
    def integer():
        nonlocal p
        start=p;value,p=read_uv(data,p)
        if data[start:p]!=uv(value):raise ValueError('Noncanonical varint')
        return value
    profile=integer();n=integer();scount=integer()
    if profile>=len(NAMES) or n>LIMIT:raise ValueError('Profile or output bound')
    spec=VARIANTS[NAMES[profile]];expected=5 if spec['preprocess']=='lz_split' else 1
    if scount!=expected:raise ValueError('Stream count')
    parts=[];total=0
    for _ in range(scount):
        size=integer();count=integer();total+=size
        if total>INTERMEDIATE_LIMIT or count!=(size+BLOCK-1)//BLOCK:raise ValueError('Stream bound/count')
        out=bytearray()
        for _ in range(count):
            length=integer();encoded_length=integer()
            if length!=min(BLOCK,size-len(out)) or length<=0 or p+encoded_length>len(data):raise ValueError('Block extent')
            out+=_decode_block(data[p:p+encoded_length],length,spec['coder']);p+=encoded_length
        parts.append(bytes(out))
    if p!=len(data):raise ValueError('Trailing bytes')
    return _restore(parts,n,spec['preprocess'])
