"""Handwritten binary context probabilities with a global backoff prior.
Optional second-stage hypothesis: reducing sparse byte-table escape costs.
This module is not part of the already-frozen first-stage matrix.
"""
from array import array
from .context import Encoder,Decoder
from .vendor.entropy import encode_uvarint as uv,decode_uvarint as read_uv

def process(data,n,buckets=16,lanes=1,decode=False):
 if buckets not in (1,16,256) or lanes not in (1,2,3,4) or not 0<=n<=1048576:raise ValueError('Binary context bounds')
 if not n:
  if data and decode:raise ValueError('Empty binary payload')
  return b''
 engine=Decoder(data) if decode else Encoder();g0=[1]*256;g1=[1]*256;size=buckets*lanes*256
 c0=array('H',[0])*size;c1=array('H',[0])*size;out=bytearray();previous=0
 for i in range(n):
  prefix=1;base=((i%lanes)*buckets+(previous*buckets//256))*256;value=0
  for shift in range(7,-1,-1):
   idx=base+prefix;a,b=c0[idx],c1[idx];gt=g0[prefix]+g1[prefix]
   probability=max(1,min(4095,((b*gt+8*g1[prefix])*4096)//((a+b+8)*gt)))
   split=4096-probability
   bit=int(engine.slot(4096)>=split) if decode else ((data[i]>>shift)&1)
   engine.interval(split if bit else 0,4096 if bit else split,4096)
   if bit:c1[idx]+=1;g1[prefix]+=1
   else:c0[idx]+=1;g0[prefix]+=1
   if a+b>=1023:c0[idx]//=2;c1[idx]//=2
   if gt>=4096:g0[prefix]=(g0[prefix]+1)//2;g1[prefix]=(g1[prefix]+1)//2
   prefix=prefix*2+bit;value=value*2+bit
  previous=value if decode else data[i]
  if decode:out.append(value)
 if decode:engine.finish();return bytes(out)
 return engine.finish()
def encode(data,buckets=16,lanes=1,native=False):
 z=b'\x81'+bytes([{1:0,16:1,256:2}[buckets],lanes])+uv(len(data))+process(data,len(data),buckets,lanes)
 return z if native or len(z)<len(data)+1 else b'\x00'+data
def decode(data):
 if not data or data[0]!=129:raise ValueError('Binary frame')
 if len(data)<4 or data[1]>2:raise ValueError('Binary header')
 buckets=[1,16,256][data[1]];lanes=data[2];n,p=read_uv(data,3)
 return process(data[p:],n,buckets,lanes,True)
