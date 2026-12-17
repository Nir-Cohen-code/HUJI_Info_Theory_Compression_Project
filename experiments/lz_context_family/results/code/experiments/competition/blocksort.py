"""Handwritten cyclic BWT, move-to-front and zero-run representation.
Prefix doubling constructs rotations. Blocks cap memory and sorting cost.
"""
from .vendor.entropy import encode_uvarint as uv,decode_uvarint as read_uv

def bwt(data):
 n=len(data)
 if not n:return b'',0
 ranks=list(data);order=list(range(n));k=1
 while k<n:
  order.sort(key=lambda i:(ranks[i],ranks[(i+k)%n]));new=[0]*n;rank=0;prev=None
  for i in order:
   pair=(ranks[i],ranks[(i+k)%n])
   if prev is not None and pair!=prev:rank+=1
   new[i]=rank;prev=pair
  ranks=new
  if rank==n-1:break
  k*=2
 return bytes(data[(i-1)%n] for i in order),order.index(0)
def unbwt(data,primary):
 n=len(data)
 if not n:return b''
 if not 0<=primary<n:raise ValueError('BWT primary')
 counts=[0]*256
 for v in data:counts[v]+=1
 total=0
 for i in range(256):c=counts[i];counts[i]=total;total+=c
 mapping=[0]*n
 for i,v in enumerate(data):mapping[i]=counts[v];counts[v]+=1
 out=bytearray(n);idx=primary
 for i in range(n-1,-1,-1):out[i]=data[idx];idx=mapping[idx]
 return bytes(out)
def mtf(data,inverse=False):
 table=list(range(256));out=bytearray()
 for v in data:
  i=v if inverse else table.index(v);value=table.pop(i);out.append(value if inverse else i);table.insert(0,value)
 return bytes(out)
def rle(data,inverse=False,limit=65536):
 out=bytearray();i=0
 while i<len(data):
  v=data[i];i+=1
  if v:out.append(v)
  elif inverse:
   n,i=read_uv(data,i)
   if not n or len(out)+n>limit:raise ValueError('BWT run')
   out.extend(b'\0'*n)
  else:
   start=i-1
   while i<len(data) and data[i]==0:i+=1
   out+=b'\0'+uv(i-start)
 if inverse and len(out)>limit:raise ValueError('BWT block size')
 return bytes(out)
def encode(data,block=65536,move=True,runs=True):
 out=bytearray()
 for i in range(0,len(data),block):
  z,primary=bwt(data[i:i+block]);z=mtf(z) if move else z;z=rle(z) if runs else z;out+=uv(primary)+uv(len(z))+z
 return bytes(out)
def decode(data,n,block=65536,move=True,runs=True):
 out=bytearray();pos=0
 for i in range(0,n,block):
  primary,pos=read_uv(data,pos);size,pos=read_uv(data,pos)
  if pos+size>len(data):raise ValueError('BWT extent')
  z=data[pos:pos+size];pos+=size;expected=min(block,n-i);z=rle(z,True,expected) if runs else z
  if len(z)!=expected:raise ValueError('BWT length')
  z=mtf(z,True) if move else z;out+=unbwt(z,primary)
 if pos!=len(data):raise ValueError('BWT trailing')
 return bytes(out)

def bitplanes(data,inverse=False):
 n=len(data);full=n//8*8;out=bytearray(n)
 if not inverse:
  for plane in range(8):
   for b in range(full//8):
    v=0
    for j in range(8):v=(v<<1)|((data[b*8+j]>>(7-plane))&1)
    out[plane*(full//8)+b]=v
 else:
  for b in range(full//8):
   for j in range(8):
    v=0
    for plane in range(8):v=(v<<1)|((data[plane*(full//8)+b]>>(7-j))&1)
    out[b*8+j]=v
 out[full:]=data[full:];return bytes(out)
