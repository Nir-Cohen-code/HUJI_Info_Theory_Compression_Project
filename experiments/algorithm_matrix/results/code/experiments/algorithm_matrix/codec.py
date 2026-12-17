"""Measured complete codec frames; headers, dictionaries, padding all count.
New frame AM1 | profile | original length | representation length | blocks |
(block decoded length | block payload length | payload)*. Varints throughout.
Legacy controls retain original frames and are decoded by their frozen code.
"""
from . import representations,coders
from .variants import VARIANTS,NAMES
from experiments.competition.vendor.entropy import encode_uvarint as uv,decode_uvarint as read_uv
from experiments.competition import codec as old_codec,binary_context,selector
from experiments.competition.vendor import codec as legacy
from experiments.competition.vendor.configs import Config
LIMIT=1<<20;INTERMEDIATE=4*LIMIT;BLOCK=LIMIT;MAGIC=b'AM1'
def encode_with_details(data,name):
    if type(data)!=bytes or len(data)>LIMIT:raise ValueError('Input must be bytes <=1MiB')
    spec=VARIANTS[name]
    if spec['representation']=='baseline':
        if name=='stored':native=b'\0'+data;stats={}
        elif name=='previous_lz':native,stats=legacy.encode_with_stats(data,Config(lazy=True),raw_fallback=False)
        elif name.startswith('current_simple'):
            candidates=[]
            if not name.endswith('without_byte'):candidates.append(old_codec.encode_variant(data,{'family':'context','coder':'ppm5'},native=True))
            if not name.endswith('without_bit16'):candidates.append(binary_context.encode(data,16,2,native=True))
            if not name.endswith('without_bit256'):candidates.append(binary_context.encode(data,256,1,native=True))
            native=min(candidates,key=len);stats={'attempt_sizes':list(map(len,candidates))}
        else:
            native,stats=selector.encode_with_details(data)
        raw=b'\0'+data;z=raw if len(raw)<=len(native) else native
        return z,dict(_native=native,native_bytes=len(native),outer_header_bytes=None,entropy_payload_bytes=None,model_bytes=None,representation_bytes=len(data),representation_stats=stats,stored=z[0]==0,scope='Historical wire format; full control reports selected-stream native size')
    payload,stats=representations.forward(data,spec['representation'])
    if len(payload)>INTERMEDIATE:raise ValueError('Representation expansion limit')
    count=(len(payload)+BLOCK-1)//BLOCK
    head=MAGIC+uv(spec['id'])+uv(len(data))+uv(len(payload))+uv(count);out=bytearray(head);headers=len(head);models=0;body=0
    for i in range(0,len(payload),BLOCK):
        block=payload[i:i+BLOCK];z,m=coders.encode(block,spec['coder'],spec['representation']);h=uv(len(block))+uv(len(z));out+=h+z;headers+=len(h);models+=m;body+=len(z)
    native=bytes(out);raw=b'\0'+data;z=raw if len(raw)<=len(native) else native
    return z,dict(_native=native,native_bytes=len(native),outer_header_bytes=headers,entropy_payload_bytes=body,model_bytes=models,representation_bytes=len(payload),representation_stats=stats,blocks=count,stored=z[0]==0,scope='model_bytes is inside entropy_payload_bytes; representation metadata is entropy-coded and not additive')
def encode(data,name,native=False):
    z,d=encode_with_details(data,name);return d['_native'] if native else z
def decode(data):
    if not data:raise ValueError('Empty frame')
    if not data.startswith(MAGIC):return selector.decode(data)
    p=len(MAGIC)
    def integer():
        nonlocal p
        start=p;value,p=read_uv(data,p)
        if uv(value)!=data[start:p]:raise ValueError('Noncanonical varint')
        return value
    index=integer();n=integer();size=integer();count=integer()
    if index>=len(NAMES) or n>LIMIT or size>INTERMEDIATE or count!=(size+BLOCK-1)//BLOCK:raise ValueError('Frame bounds')
    spec=VARIANTS[NAMES[index]]
    if spec['representation']=='baseline':raise ValueError('Baseline extension frame')
    transformed=bytearray()
    for _ in range(count):
        k=integer();encoded=integer()
        if k!=min(BLOCK,size-len(transformed)) or k<=0 or p+encoded>len(data):raise ValueError('Block bounds')
        transformed+=coders.decode(data[p:p+encoded],k,spec['coder'],spec['representation']);p+=encoded
    if p!=len(data):raise ValueError('Frame trailing')
    return representations.reverse(bytes(transformed),n,spec['representation'])
