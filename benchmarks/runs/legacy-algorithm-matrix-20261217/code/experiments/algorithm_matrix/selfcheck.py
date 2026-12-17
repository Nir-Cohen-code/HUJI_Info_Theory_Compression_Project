"""Round trips plus algorithm invariants and independent reference constructions."""
import argparse,collections,functools,hashlib,heapq,json,random,time
from pathlib import Path
from . import codec,coders,representations as rep,adaptive_huffman as ah
from .variants import VARIANTS
from experiments.competition.prepare_data import wav
from experiments.competition.vendor.entropy import encode_uvarint as uv,build_lengths
HERE=Path(__file__).resolve().parent

def naive_repair(data):
 seq=list(data);rules=[]
 while True:
  pairs=set(zip(seq,seq[1:]));counts={}
  for pair in pairs:
   i=count=0
   while i+1<len(seq):
    if (seq[i],seq[i+1])==pair:count+=1;i+=2
    else:i+=1
   counts[pair]=count
  if not counts:break
  pair=min(counts,key=lambda p:(-counts[p],p))
  if counts[pair]<2:break
  code=256+len(rules);rules.append(pair);new=[];i=0
  while i<len(seq):
   if i+1<len(seq) and (seq[i],seq[i+1])==pair:new.append(code);i+=2
   else:new.append(seq[i]);i+=1
  seq=new
 out=bytearray(uv(len(rules)))
 for a,b in rules:out+=uv(a)+uv(b)
 out+=uv(len(seq))
 for x in seq:out+=uv(x)
 return bytes(out)
def dictionary_reference(data,method):
 if method=='lz78':
  d={b'':0};word=b'';out=bytearray()
  for b in data:
   new=word+bytes([b])
   if new in d:word=new
   else:out+=uv(d[word])+uv(b+1);d[new]=len(d);word=b''
  if word:out+=uv(d[word])+b'\0'
  return bytes(out)
 if not data:return b''
 d={bytes([i]):i for i in range(256)};word=data[:1];out=bytearray()
 for b in data[1:]:
  new=word+bytes([b])
  if new in d:word=new
  else:out+=uv(d[word]);d[new]=len(d);word=bytes([b])
 out+=uv(d[word]);return bytes(out)
def dp_reference(data):
 L,D=rep.matches(data);tokens,stats=rep.cost_parse(data,L,D);ref=rep.simple_parse(data,L,D,True)
 lit=[1]*256;kind=[1]*257;dist=[1]*16
 for t in ref:
  if isinstance(t,int):lit[t]+=1;kind[0]+=1
  else:kind[t[0]-2]+=1;dist[t[1].bit_length()-1]+=1
 a,b,c=map(build_lengths,(lit,kind,dist))
 @functools.lru_cache(None)
 def visit(i):
  if i==len(data):return 0
  candidates=[a[data[i]]+b[0]+visit(i+1)]
  if L[i]:
   slot=D[i].bit_length()-1;candidates.extend(c[slot]+slot+b[k-2]+visit(i+k) for k in range(3,L[i]+1))
  return min(candidates)
 assert visit(0)==stats['reference_estimated_bits']
 actual=sum(a[t]+b[0] if isinstance(t,int) else b[t[0]-2]+c[t[1].bit_length()-1]+t[1].bit_length()-1 for t in tokens)
 assert actual==visit(0)

def main():
 p=argparse.ArgumentParser();p.add_argument('--large',action='store_true');a=p.parse_args();start=time.monotonic();rng=random.Random(20261218)
 cases={'empty':b'','single':b'x','all_bytes':bytes(range(256)),'run':b'a'*2048,'periodic':b'abacabadabacaba'*111,'random':rng.randbytes(1537),'binary_lanes':bytes(x for i in range(512) for x in [i%256,0]),'text':b'The compressor predicts the next byte. '*40,'lzw_kwkwk':b'ABABABAABABABA','pcm':wav([rng.randrange(65536) for _ in range(96)],16,2),'pgm':b'P5\n16 16\n255\n'+rng.randbytes(256),'y4m':b'YUV4MPEG2 W16 H16 F25:1 Ip A1:1 Cmono\n'+b''.join(b'FRAME\n'+bytes((i+t)%256 for i in range(256)) for t in range(3))}
 records=[];rejects=0
 for name in VARIANTS:
  for case,data in cases.items():
   z,d=codec.encode_with_details(data,name);native=d['_native'];assert codec.decode(z)==data and codec.decode(native)==data,(name,case)
   again,d2=codec.encode_with_details(data,name);assert again==z and d2['_native']==native
   if native.startswith(codec.MAGIC):
    for bad in (b'',native[:-1],native+b'\0'):
     try:codec.decode(bad)
     except (ValueError,IndexError):rejects+=1
     else:raise AssertionError((name,case,'malformed accepted'))
    assert d['outer_header_bytes']+d['entropy_payload_bytes']==len(native)
   records.append(dict(variant=name,case=case,input_bytes=len(data),encoded_bytes=len(z),native_bytes=len(native),sha256=hashlib.sha256(z).hexdigest()))
 invariant_steps=0
 for method in ('fgk','vitter'):
  for alphabet in (2,8,32,256):
   for k in range(12):
    data=bytes(rng.randrange(alphabet) for _ in range(512));z=ah.encode(data,method,True);assert ah.decode(z,len(data),method)==data;invariant_steps+=len(data)
 reference_checks=0
 for k in range(160):
  data=bytes(rng.randrange(3+k%9) for _ in range(k%160))
  z,_=rep.repair_encode(data);assert z==naive_repair(data),('grammar reference',k)
  for method,fn in [('lz78',rep.lz78_encode),('lzw',rep.lzw_encode)]:assert fn(data)[0]==dictionary_reference(data,method)
  dp_reference(data[:28]);reference_checks+=4
 large=[]
 if a.large:
  maximum=1<<20
  for name,data in [('identity__huffman',rng.randbytes(maximum)),('lz_greedy__huffman',rng.randbytes(maximum)),('lz78__huffman',rng.randbytes(maximum)),('lzw__huffman',rng.randbytes(maximum)),('repair__huffman',b'A'*maximum),('lz_cost__huffman',b'abcd'*(maximum//4)),('identity__fgk',b'A'*maximum),('identity__vitter',b'A'*maximum)]:
   z,d=codec.encode_with_details(data,name);assert codec.decode(z)==data and codec.decode(d['_native'])==data
   large.append(dict(variant=name,input_bytes=len(data),encoded_bytes=len(z),native_bytes=d['native_bytes'],representation_bytes=d['representation_bytes']))
   print(json.dumps({'large_pass':name}),flush=True)
 try:codec.encode(b'x'*((1<<20)+1),'stored')
 except ValueError:rejects+=1
 else:raise AssertionError('Oversize accepted')
 result=dict(status='passed',profiles=len(VARIANTS),fixtures=len(cases),native_and_returned_roundtrip_pairs=len(records),deterministic_pairs=len(records),malformed_rejections=rejects,huffman_invariant_updates=invariant_steps,independent_algorithm_reference_checks=reference_checks,large_checks=large,elapsed_seconds=time.monotonic()-start,measurements=records,scope='Implementation correctness preparation, excluded from main benchmark timing')
 (HERE/'correctness.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps({k:v for k,v in result.items() if k!='measurements'}),flush=True)
if __name__=='__main__':main()
