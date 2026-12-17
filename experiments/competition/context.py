"""Handwritten finite-precision arithmetic coding with sparse PPM-C contexts.
Exclusion removes higher-order symbols after escape. Tables are learned only
from already reconstructed bytes; reset every 65536 bytes bounds memory.
"""
from .vendor.entropy import BitWriter, BitReader
TOP=(1<<32)-1; HALF=1<<31; Q=1<<30; Q3=3<<30
class Encoder:
 def __init__(self):self.lo=0;self.hi=TOP;self.pending=0;self.w=BitWriter()
 def emit(self,bit):
  self.w.write(bit,1)
  for _ in range(self.pending):self.w.write(1-bit,1)
  self.pending=0
 def interval(self,a,b,total):
  size=self.hi-self.lo+1;self.hi=self.lo+size*b//total-1;self.lo+=size*a//total
  while True:
   if self.hi<HALF:self.emit(0)
   elif self.lo>=HALF:self.emit(1);self.lo-=HALF;self.hi-=HALF
   elif self.lo>=Q and self.hi<Q3:self.pending+=1;self.lo-=Q;self.hi-=Q
   else:break
   self.lo*=2;self.hi=self.hi*2+1
 def finish(self):
  self.pending+=1;self.emit(0 if self.lo<Q else 1);self.w.write(0,30)
  return self.w.finish()
class Decoder:
 def __init__(self,data):
  self.r=BitReader(data);self.code=self.r.read(32);self.lo=0;self.hi=TOP
 def slot(self,total):return ((self.code-self.lo+1)*total-1)//(self.hi-self.lo+1)
 def interval(self,a,b,total):
  size=self.hi-self.lo+1;self.hi=self.lo+size*b//total-1;self.lo+=size*a//total
  while True:
   if self.hi<HALF:pass
   elif self.lo>=HALF:self.lo-=HALF;self.hi-=HALF;self.code-=HALF
   elif self.lo>=Q and self.hi<Q3:self.lo-=Q;self.hi-=Q;self.code-=Q
   else:break
   self.lo*=2;self.hi=self.hi*2+1;self.code=self.code*2+self.r.read(1)
 def finish(self):
  if self.code!=(Q if self.lo<Q else HALF):raise ValueError('Arithmetic final state')
  self.r.finish()
def process(data,count,order,decoding=False,escape_one=False):
 if not 0<=order<=6 or not 0<=count<=1048576:raise ValueError('PPM limits')
 if count==0:
  if decoding and data:raise ValueError('Empty PPM payload')
  return b''
 engine=Decoder(data) if decoding else Encoder();out=bytearray();tables={};history=bytearray()
 for pos in range(count):
  if pos%65536==0:tables={};history=bytearray()
  symbol=None if decoding else data[pos];excluded=set()
  for k in range(min(order,len(history)),-1,-1):
   key=bytes(history[-k:]) if k else b'';table=tables.get(key)
   if not table:continue
   items=[(s,c) for s,c in table.items() if s not in excluded]
   if not items:continue
   total=sum(c for s,c in items);escape=1 if escape_one else len(items);den=total+escape
   target=engine.slot(den) if decoding else None;low=0;found=False
   for s,c in items:
    if (target is not None and low<=target<low+c) or (not decoding and s==symbol):
     engine.interval(low,low+c,den);symbol=s;found=True;break
    low+=c
   if found:break
   engine.interval(total,den,den);excluded.update(table)
  else:
   available=[s for s in range(256) if s not in excluded]
   slot=engine.slot(len(available)) if decoding else available.index(symbol)
   if not 0<=slot<len(available):raise ValueError('PPM uniform slot')
   symbol=available[slot];engine.interval(slot,slot+1,len(available))
  for k in range(min(order,len(history)),-1,-1):
   key=bytes(history[-k:]) if k else b'';t=tables.setdefault(key,{})
   t[symbol]=t.get(symbol,0)+1
   # Individual counts are bounded; no unbounded arithmetic frequency total.
   if t[symbol]>=128:
    for s in t:t[s]=(t[s]+1)//2
  history.append(symbol)
  if len(history)>order:del history[0]
  if decoding:out.append(symbol)
 if decoding:engine.finish();return bytes(out)
 return engine.finish()
def encode(data,order=3,escape_one=False):return process(data,len(data),order,False,escape_one)
def decode(payload,count,order=3,escape_one=False):return process(payload,count,order,True,escape_one)
