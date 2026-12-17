"""Self-contained framing and small integer Rice coding; no compression backend."""
from .vendor.entropy import BitReader,BitWriter,encode_uvarint,decode_uvarint

def rice_encode(data,unit=1,block=256):
 if len(data)%unit:raise ValueError('Rice alignment')
 vals=[int.from_bytes(data[i:i+unit],'little') for i in range(0,len(data),unit)]
 out=bytearray()
 for at in range(0,len(vals),block):
  values=vals[at:at+block];bits=unit*8
  k=min(range(bits+1),key=lambda k:len(values)*(k+1)+sum(v>>k for v in values))
  # Width=bits encodes raw symbols without a unary prefix.
  cost=len(values)*(k+1)+sum(v>>k for v in values)
  if cost>=len(values)*bits:k=bits
  out.append(k);w=BitWriter()
  for v in values:
   if k<bits:
    q=v>>k;w.write(0,q);w.write(1,1)
   w.write(v&((1<<k)-1),k)
  payload=w.finish();out+=encode_uvarint(len(payload));out+=payload
 return bytes(out)
def rice_decode(payload,count,unit=1,block=256):
 if count%unit:raise ValueError('Rice alignment')
 out=bytearray();pos=0;bits=unit*8
 for at in range(0,count//unit,block):
  if pos>=len(payload):raise ValueError('Rice truncation')
  k=payload[pos];pos+=1
  if k>bits:raise ValueError('Rice width')
  n,pos=decode_uvarint(payload,pos)
  if pos+n>len(payload):raise ValueError('Rice extent')
  r=BitReader(payload[pos:pos+n]);pos+=n
  for _ in range(min(block,count//unit-at)):
   q=0
   if k<bits:
    while r.read(1)==0:
     q+=1
     if q>((1<<bits)-1)>>k:raise ValueError('Rice overflow')
   v=(q<<k)+r.read(k);out+=v.to_bytes(unit,'little')
  r.finish()
 if pos!=len(payload):raise ValueError('Rice trailing bytes')
 return bytes(out)
