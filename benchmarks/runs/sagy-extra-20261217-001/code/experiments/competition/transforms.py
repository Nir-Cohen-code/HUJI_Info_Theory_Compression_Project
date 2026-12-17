"""Exactly reversible byte/sample prediction, with self-contained descriptors."""
import re,struct,math
COEFF=((),(1,),(2,-1),(3,-3,1),(4,-6,4,-1))
def wav_region(data):
 if data[:4]!=b'RIFF' or data[8:12]!=b'WAVE':return None
 pos=12;fmt=None
 while pos+8<=len(data):
  tag=data[pos:pos+4];n=int.from_bytes(data[pos+4:pos+8],'little');start=pos+8
  if start+n>len(data):return None
  if tag==b'fmt ' and n>=16:
   typ,ch,rate,br,align,bits=struct.unpack_from('<HHIIHH',data,start)
   if typ!=1 or ch not in (1,2) or bits not in (8,16,24,32) or align!=ch*(bits//8):return None
   fmt=(bits//8,ch)
  if tag==b'data' and fmt and n%(fmt[0]*fmt[1])==0:return (start,n,*fmt)
  pos=start+n+(n&1)
 return None

def image_region(data):
 if data[:2] in (b'P5',b'P6'):
  # Parse whitespace/comments without consuming arbitrary first pixel bytes.
  pos=2;vals=[]
  while len(vals)<3:
   while pos<len(data) and data[pos] in b' \t\r\n':pos+=1
   if pos<len(data) and data[pos]==35:
    pos=data.index(b'\n',pos)+1;continue
   end=pos
   while end<len(data) and 48<=data[end]<=57:end+=1
   if end==pos:return None
   vals.append(int(data[pos:end]));pos=end
  w,h,m=vals
  if not 0<w<=1048576 or not 0<h<=1048576 or m!=255 or pos>=len(data) or data[pos] not in b' \t\r\n':return None
  pos+=2 if data[pos:pos+2]==b'\r\n' else 1
  step=3 if data[:2]==b'P6' else 1;n=w*h*step
  if pos+n<=len(data):return (pos,n,w*step,step)
 if data[:2]==b'BM' and len(data)>=54:
  start=int.from_bytes(data[10:14],'little');dib=int.from_bytes(data[14:18],'little')
  w,h=struct.unpack_from('<ii',data,18);planes,bits=struct.unpack_from('<HH',data,26);compression=int.from_bytes(data[30:34],'little')
  if dib>=40 and w>0 and h and planes==1 and bits in (8,24,32) and compression==0:
   step=bits//8;stride=(w*step+3)&~3;n=stride*abs(h)
   if start>=54 and start+n<=len(data):return (start,n,stride,step)
 return None

def y4m_regions(data):
 if not data.startswith(b'YUV4MPEG2 '):return None
 end=data.find(b'\n');header=data[:end].split();meta={x[:1]:x[1:] for x in header[1:]}
 try:w=int(meta[b'W']);h=int(meta[b'H'])
 except (KeyError,ValueError):return None
 if w<=0 or h<=0 or w*h>1048576:return None
 chroma=meta.get(b'C',b'420jpeg')
 if chroma in (b'420',b'420jpeg',b'420mpeg2',b'420paldv'):shapes=[(w,h),(w//2,h//2),(w//2,h//2)]
 elif chroma==b'mono':shapes=[(w,h)]
 elif chroma==b'444':shapes=[(w,h)]*3
 else:return None
 if chroma.startswith(b'420') and (w%2 or h%2):return None
 size=sum(a*b for a,b in shapes);pos=end+1;frames=[]
 while pos<len(data):
  if not data[pos:pos+5]==b'FRAME':return None
  end=data.find(b'\n',pos)
  if end<0 or end+1+size>len(data):return None
  pos=end+1;planes=[]
  for width,height in shapes:planes.append((pos,width*height,width,1));pos+=width*height
  frames.append(planes)
 return frames or None

def color(data,mode,inverse=False):
 out=bytearray(data)
 for i in range(0,len(data)-2,3):
  a,b,c=data[i:i+3]
  if mode==1:
   vals=((a+b)&255,b,(c+b)&255) if inverse else ((a-b)&255,b,(c-b)&255)
  elif mode==2:
   if inverse:
    t=(a-(c>>1))&255;g=(c+t)&255;bl=(t-(b>>1))&255;vals=((b+bl)&255,g,bl)
   else:
    co=(a-c)&255;t=(c+(co>>1))&255;cg=(b-t)&255;vals=((t+(cg>>1))&255,co,cg)
  else:vals=(a,b,c)
  out[i:i+3]=bytes(vals)
 return bytes(out)

def spatial(data,width,step,mode,inverse=False):
 out=bytearray(len(data));src=out if inverse else data
 for i,value in enumerate(data):
  x=i%width;a=src[i-step] if x>=step else 0;b=src[i-width] if i>=width else 0;c=src[i-width-step] if i>=width and x>=step else 0
  pred=0 if mode==0 else a if mode==1 else b if mode==2 else (min(a,b) if c>=max(a,b) else max(a,b) if c<=min(a,b) else a+b-c)
  out[i]=(value+pred if inverse else value-pred)&255
 return bytes(out)

def pcm(data,unit,channels,order,stereo,inverse=False):
 count=len(data)//unit;mask=(1<<(8*unit))-1;half=(mask+1)//2
 vals=[int.from_bytes(data[i*unit:(i+1)*unit],'little') for i in range(count)]
 if channels==2 and count%2:raise ValueError('Unaligned stereo')
 if not inverse and stereo:
  for i in range(0,count,2):
   l,r=vals[i:i+2];side=(l-r)&mask
   vals[i:i+2]=[l,side] if stereo==1 else [(r+(side>>1))&mask,side]
 out=[0]*count
 for i,v in enumerate(vals):
  past=out if inverse else vals;pred=sum(c*past[i-(k+1)*channels] for k,c in enumerate(COEFF[order]) if i>=(k+1)*channels)
  if inverse:
   signed=(v>>1)^-(v&1);out[i]=(signed+pred)&mask
  else:
   diff=(v-pred)&mask;signed=diff if diff<half else diff-(mask+1);out[i]=(signed<<1)^(signed>>(8*unit))
 if inverse and stereo:
  for i in range(0,count,2):
   a,side=out[i:i+2];r=(a-side)&mask if stereo==1 else (a-(side>>1))&mask;l=(r+side)&mask;out[i:i+2]=[l,r]
 return b''.join(v.to_bytes(unit,'little') for v in out)+data[count*unit:]

def transform(data,desc,inverse=False):
 kind,*p=desc
 if kind==0:return data
 if kind==1:
  stride,order=p;out=bytearray(len(data));src=out if inverse else data
  for i,v in enumerate(data):
   pred=sum(c*src[i-(k+1)*stride] for k,c in enumerate(COEFF[order]) if i>=(k+1)*stride)
   out[i]=(v+pred if inverse else v-pred)&255
  return bytes(out)
 if kind==2:
  unit=p[0];out=bytearray(len(data));offset=0
  if not inverse:return b''.join(data[lane::unit] for lane in range(unit))
  for lane in range(unit):
   n=len(range(lane,len(data),unit));out[lane::unit]=data[offset:offset+n];offset+=n
  return bytes(out)
 if kind==3:
  start,n,unit,ch,order,stereo=p
  if start+n>len(data) or unit not in (1,2,3,4) or ch not in (1,2) or not 0<=order<=4 or stereo not in (0,1,2) or (stereo and ch!=2):raise ValueError('PCM descriptor')
  return data[:start]+pcm(data[start:start+n],unit,ch,order,stereo,inverse)+data[start+n:]
 if kind==4:
  start,n,width,step,mode,col=p
  if start+n>len(data) or width<step or step not in (1,3,4) or mode not in (0,1,2,3) or col not in (0,1,2) or (col and step!=3):raise ValueError('Image descriptor')
  body=data[start:start+n]
  if inverse:body=spatial(body,width,step,mode,True);body=color(body,col,True) if col else body
  else:body=color(body,col) if col else body;body=spatial(body,width,step,mode)
  return data[:start]+body+data[start+n:]
 raise ValueError('Unknown transform')

def video_transform(data,mode,inverse=False,original_size=None):
 """Per-frame spatial/temporal/motion modes. Side bytes follow original extent."""
 n=original_size if inverse else len(data);base=data[:n];frames=y4m_regions(base)
 if not frames:raise ValueError('Unsupported Y4M')
 out=bytearray(base);side=memoryview(data)[n:] if inverse else bytearray();cursor=0
 for fi,planes in enumerate(frames):
  frame_mode=0 if fi==0 or mode==0 else 2 if mode>=3 else 1
  if inverse:
   if cursor>=len(side):raise ValueError('Missing video mode')
   frame_mode=side[cursor];cursor+=1
   if frame_mode>2 or (not fi and frame_mode!=0):raise ValueError('Video reference mode')
  elif fi and mode in (2,4):
   # Select spatial vs temporal on measured signed-residual magnitude;
   # this proxy is not claimed to minimize final encoded size.
   spatial_score=temporal_score=0
   for pi,(start,size,w,step) in enumerate(planes):
    prior=frames[fi-1][pi][0];body=base[start:start+size]
    spatial_score+=sum(min(v,256-v) for v in spatial(body,w,1,3))
    temporal_score+=sum(min((base[start+j]-base[prior+j])&255,(base[prior+j]-base[start+j])&255) for j in range(size))
   if spatial_score<=temporal_score:frame_mode=0
  if not inverse:side.append(frame_mode)
  for pi,(start,size,w,step) in enumerate(planes):
   body=base[start:start+size]
   if frame_mode==0:out[start:start+size]=spatial(body,w,1,3,inverse);continue
   prior=frames[fi-1][pi][0];reference=out if inverse else base
   if frame_mode==1:
    out[start:start+size]=bytes((body[j]+reference[prior+j] if inverse else body[j]-reference[prior+j])&255 for j in range(size));continue
   height=size//w
   for by in range(0,height,8):
    for bx in range(0,w,8):
     bh=min(8,height-by);bw=min(8,w-bx)
     if inverse:
      if cursor+2>len(side):raise ValueError('Missing motion vector')
      dx,dy=side[cursor]-4,side[cursor+1]-4;cursor+=2
      if not(-4<=dx<=4 and -4<=dy<=4 and 0<=bx+dx<=w-bw and 0<=by+dy<=height-bh):raise ValueError('Invalid motion vector')
     else:
      best=None;dx=dy=0
      for sy in range(max(-4,-by),min(4,height-by-bh)+1):
       for sx in range(max(-4,-bx),min(4,w-bx-bw)+1):
        score=sum(abs(base[start+(by+y)*w+bx+x]-base[prior+(by+y+sy)*w+bx+x+sx]) for y in range(0,bh,2) for x in range(0,bw,2))
        key=(score,abs(sx)+abs(sy),sy,sx)
        if best is None or key<best:best=key;dx=sx;dy=sy
      side.extend((dx+4,dy+4))
     for y in range(bh):
      for x in range(bw):
       j=(by+y)*w+bx+x;prediction=reference[prior+(by+y+dy)*w+bx+x+dx]
       out[start+j]=(body[j]+prediction if inverse else body[j]-prediction)&255
 if inverse:
  if cursor!=len(side):raise ValueError('Unused video side bytes')
  return bytes(out)
 return bytes(out)+bytes(side)
