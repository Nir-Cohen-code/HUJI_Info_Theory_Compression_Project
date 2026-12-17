"""Entropy coders and predictive packages; all arithmetic/ANS implementations
are handwritten local modules. Static arithmetic and rANS share identical
normalized frequency tables AND serialization. Models and padding count.
"""
from collections import Counter
from experiments.competition.vendor.entropy import (BitWriter,BitReader,HuffmanDecoder,build_lengths,canonical_codes,pack_lengths,unpack_lengths,encode_uvarint as uv,decode_uvarint as read_uv)
from experiments.competition import context,binary_context
from experiments.stream_coding import arithmetic,rans
from experiments.stream_coding.probability import normalize_counts
from . import adaptive_huffman
BASE_CODERS=('huffman','fgk','vitter','static_arithmetic','adaptive_arithmetic','rans')

def huff_encode(data):
    counts=[0]*256
    for b in data:counts[b]+=1
    lengths=build_lengths(counts);model=pack_lengths(lengths,compact=True);codes=canonical_codes(lengths);w=BitWriter()
    for b in data:w.write(*codes[b])
    return uv(len(model))+model+w.finish(),len(model)
def huff_decode(data,n):
    size,p=read_uv(data,0)
    if p+size>len(data):raise ValueError('Huffman model extent')
    lengths,end=unpack_lengths(data[p:p+size],0,256,compact=True)
    if end!=size:raise ValueError('Huffman model trailing')
    decoder=HuffmanDecoder(lengths);r=BitReader(data[p+size:]);out=bytes(decoder.read(r) for _ in range(n));r.finish();return out

def static_encode(data,method):
    counts=[0]*256
    for b in data:counts[b]+=1
    freq=normalize_counts(counts);model=bytearray(uv(sum(bool(x) for x in freq)))
    for i,f in enumerate(freq):
        if f:model.append(i);model+=uv(f)
    body=(arithmetic if method=='static_arithmetic' else rans).encode(data,freq)
    return uv(len(model))+model+body,len(model)
def static_decode(data,n,method):
    size,p=read_uv(data,0);end=p+size
    if end>len(data):raise ValueError('Static model extent')
    count,p=read_uv(data,p)
    if count>256:raise ValueError('Static alphabet')
    freq=[0]*256;last=-1
    for _ in range(count):
        if p>=end:raise ValueError('Static symbol')
        value=data[p];p+=1;f,p=read_uv(data,p)
        if value<=last or f<=0:raise ValueError('Static model')
        last=value;freq[value]=f
    if p!=end:raise ValueError('Static model trailing')
    return bytes((arithmetic if method=='static_arithmetic' else rans).decode(data[p:],freq,n))

class Frequencies:
    def __init__(self):self.counts=[1]*256;self.rebuild()
    def rebuild(self):
        self.tree=[0]*257;self.total=sum(self.counts)
        for i,c in enumerate(self.counts):
            j=i+1
            while j<=256:self.tree[j]+=c;j+=j&-j
    def prefix(self,value):
        total=0
        while value:total+=self.tree[value];value-=value&-value
        return total
    def symbol(self,target):
        index=0;bit=256
        while bit:
            nxt=index+bit
            if nxt<=256 and self.tree[nxt]<=target:target-=self.tree[nxt];index=nxt
            bit>>=1
        if index>=256:raise ValueError('Adaptive symbol')
        return index
    def update(self,b):
        self.counts[b]+=1;self.total+=1;j=b+1
        while j<=256:self.tree[j]+=1;j+=j&-j
        if self.total>=16384:
            self.counts=[(c+1)//2 for c in self.counts];self.rebuild()
def adaptive_process(data,n,decoding=False):
    if not n:
        if data and decoding:raise ValueError('Empty arithmetic')
        return b''
    model=Frequencies();engine=context.Decoder(data) if decoding else context.Encoder();out=bytearray()
    for i in range(n):
        b=model.symbol(engine.slot(model.total)) if decoding else data[i]
        low=model.prefix(b);engine.interval(low,low+model.counts[b],model.total);model.update(b)
        if decoding:out.append(b)
    if decoding:engine.finish();return bytes(out)
    return engine.finish()

def mix_process(data,n,decoding=False,experts=(0,1,2),adaptive_weights=True):
    """Three separately learned bit predictors: prefix, prev-high-nibble+prefix,
    parity+prefix. Fixed-share multiplicative likelihood weights are updated
    from decoded bits. All probability and weight arithmetic is integer."""
    if not n:
        if decoding and data:raise ValueError('Empty mixture')
        return b''
    from array import array
    sizes=(256,4096,512);zero=[array('H',[1])*s for s in sizes];one=[array('H',[1])*s for s in sizes]
    weights=[21845]*3;previous=0;out=bytearray();engine=context.Decoder(data) if decoding else context.Encoder()
    for i in range(n):
        prefix=1;value=0
        for shift in range(7,-1,-1):
            indices=(prefix,(previous>>4)*256+prefix,(i%2)*256+prefix)
            probs=[max(1,min(4095,one[e][indices[e]]*4096//(zero[e][indices[e]]+one[e][indices[e]]))) for e in experts]
            total=sum(weights[e] for e in experts);p=sum(weights[e]*q for e,q in zip(experts,probs))//total;split=4096-p
            bit=int(engine.slot(4096)>=split) if decoding else (data[i]>>shift)&1
            engine.interval(split if bit else 0,4096 if bit else split,4096)
            if adaptive_weights:
                likelihoods=[weights[e]*(q if bit else 4096-q) for e,q in zip(experts,probs)];norm=sum(likelihoods)
                for e,v in zip(experts,likelihoods):weights[e]=128+v*(65536-128*len(experts))//norm
            for e in experts:
                j=indices[e]
                if bit:one[e][j]+=1
                else:zero[e][j]+=1
                if zero[e][j]+one[e][j]>=4096:zero[e][j]=(zero[e][j]+1)//2;one[e][j]=(one[e][j]+1)//2
            value=value*2+bit;prefix=prefix*2+bit
        previous=value if decoding else data[i]
        if decoding:out.append(value)
    if decoding:engine.finish();return bytes(out)
    return engine.finish()

def ctx_next(state,b,fields):
    if not fields:return b>>4
    if state==0:
        if b not in (0,1):raise ValueError('LZ field kind')
        return 1 if b==0 else 2
    return 0 if state in (1,4) else state+1

def conditional_encode(data,fields):
    count=5 if fields else 16;freq=[[0]*256 for _ in range(count)];state=0
    for b in data:freq[state][b]+=1;state=ctx_next(state,b,fields)
    codes=[];header=bytearray();models=0
    for f in freq:
        lengths=build_lengths(f);model=pack_lengths(lengths,compact=True);header+=uv(len(model))+model;models+=len(model);codes.append(canonical_codes(lengths))
    w=BitWriter();state=0
    for b in data:w.write(*codes[state][b]);state=ctx_next(state,b,fields)
    return bytes(header)+w.finish(),models
def conditional_decode(data,n,fields):
    count=5 if fields else 16;p=0;decoders=[]
    for _ in range(count):
        size,p=read_uv(data,p)
        if p+size>len(data):raise ValueError('Conditional table extent')
        lengths,end=unpack_lengths(data[p:p+size],0,256,compact=True)
        if end!=size:raise ValueError('Conditional table length')
        decoders.append(HuffmanDecoder(lengths));p+=size
    r=BitReader(data[p:]);state=0;out=bytearray()
    for _ in range(n):
        b=decoders[state].read(r);out.append(b);state=ctx_next(state,b,fields)
    r.finish();return bytes(out)

def encode(data,method,representation='identity'):
    if method=='raw':return data,0
    if method=='huffman':return huff_encode(data)
    if method in ('fgk','vitter'):return adaptive_huffman.encode(data,method),0
    if method in ('static_arithmetic','rans'):return static_encode(data,method)
    if method=='adaptive_arithmetic':return adaptive_process(data,len(data)),0
    if method=='ppm':return context.encode(data,5),0
    if method=='binary':return binary_context.encode(data,256,1,native=True),0
    if method.startswith('mixture'):
        experts={'mixture_no_global':(1,2),'mixture_no_previous':(0,2),'mixture_no_parity':(0,1)}.get(method,(0,1,2))
        return mix_process(data,len(data),experts=experts,adaptive_weights=method!='mixture_fixed'),0
    if method=='conditional_huffman':return conditional_encode(data,representation.startswith('lz_'))
    if method=='block_huffman':
        out=bytearray();models=0
        for start in range(0,len(data),4096):
            z,m=huff_encode(data[start:start+4096]);out+=uv(len(z))+z;models+=m
        return bytes(out),models
    raise ValueError('Coder')
def decode(data,n,method,representation='identity'):
    if method=='raw':out=data
    elif method=='huffman':out=huff_decode(data,n)
    elif method in ('fgk','vitter'):out=adaptive_huffman.decode(data,n,method)
    elif method in ('static_arithmetic','rans'):out=static_decode(data,n,method)
    elif method=='adaptive_arithmetic':out=adaptive_process(data,n,True)
    elif method=='ppm':out=context.decode(data,n,5)
    elif method=='binary':out=binary_context.decode(data)
    elif method.startswith('mixture'):
        experts={'mixture_no_global':(1,2),'mixture_no_previous':(0,2),'mixture_no_parity':(0,1)}.get(method,(0,1,2))
        out=mix_process(data,n,True,experts=experts,adaptive_weights=method!='mixture_fixed')
    elif method=='conditional_huffman':out=conditional_decode(data,n,representation.startswith('lz_'))
    elif method=='block_huffman':
        out=bytearray();p=0
        for start in range(0,n,4096):
            size,p=read_uv(data,p)
            if p+size>len(data):raise ValueError('Block Huffman extent')
            out+=huff_decode(data[p:p+size],min(4096,n-start));p+=size
        if p!=len(data):raise ValueError('Block Huffman trailing')
        out=bytes(out)
    else:raise ValueError('Coder')
    if len(out)!=n:raise ValueError('Entropy decoded length')
    return out
