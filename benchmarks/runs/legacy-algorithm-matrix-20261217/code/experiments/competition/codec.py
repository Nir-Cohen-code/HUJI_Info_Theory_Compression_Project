"""Competition candidate engine. All compression algorithms are handwritten."""
from .vendor import codec as legacy
from .vendor.configs import Config
from .vendor.entropy import encode_uvarint as uv,decode_uvarint as read_uv
from . import context,transforms,coding,blocksort
LIMIT=1<<20
BASE=Config(lazy=True)

def body_encode(data,coder):
 if coder=='huff':return legacy.encode(data,Config(lz=False))
 if coder=='lz':return legacy.encode(data,BASE)
 if coder.startswith('ppm'):return context.encode(data,int(coder[3]),coder.endswith('e'))
 if coder=='rice':return coding.rice_encode(data)
 if coder=='raw':return data
 raise ValueError('Unknown coder')
CODERS=['raw','huff','lz','ppm0','ppm1','ppm2','ppm3','ppm4','rice','ppm5','ppm6','ppm4e','ppm6e']
def body_decode(data,n,coder):
 if coder in ('huff','lz'):out=legacy.decode(data)
 elif coder.startswith('ppm'):out=context.decode(data,n,int(coder[3]),coder.endswith('e'))
 elif coder=='rice':out=coding.rice_decode(data,n)
 else:out=data
 if len(out)!=n:raise ValueError('Body size mismatch')
 return out

def encode_variant(data,spec,native=False):
 if type(data)!=bytes or len(data)>LIMIT:raise ValueError('Input must be <=1 MiB bytes')
 family=spec['family'];desc=[0]
 if family=='raw':return b'\x00'+data
 if family=='lz':
  cfg=Config(lazy=spec.get('lazy',True),chain_limit=spec.get('chain',32),window=spec.get('window',32768),compact=spec.get('compact',True),entropy=spec.get('entropy',True),lz=spec.get('lz',True))
  payload,stats=legacy.encode_with_stats(data,cfg,raw_fallback=not native)
  # All old format tags remain valid; extension tag 128 is outside its flags.
  return payload
 if family=='delta':desc=[1,spec['stride'],spec.get('order',1)]
 elif family=='shuffle':desc=[2,spec['unit']]
 elif family=='pcm':
  region=transforms.wav_region(data)
  if not region:return b'\x00'+data
  start,n,unit,ch=region
  if spec.get('stereo',0) and ch!=2:return b'\x00'+data
  desc=[3,start,n,unit,ch,spec['order'],spec.get('stereo',0)]
 elif family=='image':
  region=transforms.image_region(data)
  if not region:return b'\x00'+data
  start,n,w,step=region
  if spec.get('color',0) and (step!=3 or w%3):return b'\x00'+data
  desc=[4,start,n,w,step,spec['predictor'],spec.get('color',0)]
 elif family=='video':
  if not transforms.y4m_regions(data):return b'\x00'+data
  desc=[5,spec['mode'],len(data)]
 elif family=='bitplanes':desc=[6]
 elif family=='bwt':desc=[7,len(data),spec.get('block',65536),int(spec.get('mtf',True)),int(spec.get('rle',True))]
 elif family!='context':raise ValueError('Unknown family')
 transformed=blocksort.bitplanes(data) if desc[0]==6 else blocksort.encode(data,*desc[2:]) if desc[0]==7 else transforms.video_transform(data,desc[1]) if desc[0]==5 else transforms.transform(data,desc)
 if len(transformed)>LIMIT:return b'\x00'+data
 coder=spec.get('coder','huff');payload=body_encode(transformed,coder)
 header=b'\x80'+uv(len(data))+uv(len(transformed))+bytes([CODERS.index(coder)])+uv(len(desc))+b''.join(uv(v) for v in desc)
 encoded=header+payload
 return encoded if native or len(encoded)<len(data)+1 else b'\x00'+data

def decode(data):
 if not data:raise ValueError('Empty encoded input')
 if data[0]!=128:return legacy.decode(data)
 n,pos=read_uv(data,1);m,pos=read_uv(data,pos)
 if n>LIMIT or m>LIMIT*2 or pos>=len(data):raise ValueError('Frame limits')
 ci=data[pos];pos+=1
 if ci>=len(CODERS):raise ValueError('Coder id')
 dc,pos=read_uv(data,pos)
 if not 1<=dc<=8:raise ValueError('Descriptor size')
 desc=[]
 for _ in range(dc):v,pos=read_uv(data,pos);desc.append(v)
 sizes={0:1,1:3,2:2,3:7,4:7,5:3,6:1,7:5}
 if len(desc)!=sizes.get(desc[0]):raise ValueError('Descriptor format')
 if desc[0]==1 and (not 1<=desc[1]<=LIMIT or not 0<=desc[2]<=4):raise ValueError('Delta parameters')
 if desc[0]==2 and not 1<=desc[1]<=8:raise ValueError('Shuffle parameters')
 if desc[0]==5 and (desc[1]>4 or desc[2]!=n):raise ValueError('Video parameters')
 if desc[0]==7 and (desc[1]!=n or desc[2] not in (16384,32768,65536) or desc[3] not in (0,1) or desc[4] not in (0,1)):raise ValueError('BWT parameters')
 transformed=body_decode(data[pos:],m,CODERS[ci])
 out=blocksort.bitplanes(transformed,True) if desc[0]==6 else blocksort.decode(transformed,*desc[1:]) if desc[0]==7 else transforms.video_transform(transformed,desc[1],True,desc[2]) if desc[0]==5 else transforms.transform(transformed,desc,True)
 if len(out)!=n:raise ValueError('Output size')
 return out
