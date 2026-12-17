"""Record real media provenance and produce raw fixtures without codec libraries."""
import csv,hashlib,json,math,random,struct
from pathlib import Path
from .transforms import wav_region,y4m_regions,image_region
HERE=Path(__file__).resolve().parent;ROOT=HERE.parents[1];OUT=HERE/'inputs'
def wav(samples,bits=16,channels=1,rate=16000):
 body=b''.join((v&((1<<bits)-1)).to_bytes(bits//8,'little') for v in samples)
 return b'RIFF'+struct.pack('<I',36+len(body))+b'WAVEfmt '+struct.pack('<IHHIIHH',16,1,channels,rate,rate*channels*(bits//8),channels*(bits//8),bits)+b'data'+struct.pack('<I',len(body))+body

def main():
 OUT.mkdir(exist_ok=True);rows=[]
 def add(name,data,family,split,group,origin,detail,synthetic=False,url=''):
  assert len(data)<=1048576
  p=OUT/name
  if p.exists() and p.read_bytes()!=data:raise ValueError('Changed fixture '+str(p))
  p.write_bytes(data)
  rows.append(dict(path=p.relative_to(ROOT).as_posix(),bytes=len(data),sha256=hashlib.sha256(data).hexdigest(),family=family,split=split,source_id=group,size_class='stress_1mib' if len(data)>100000 else 'sample' if len(data)>30000 else 'small',origin=origin,preparation=detail,synthetic=synthetic,url=url))
 for r in csv.DictReader((ROOT/'experiments/homegrown/core_datasets.csv').open()):
  if r['size_class']=='stress_1mib':continue
  rows.append(dict(path=r['path'],bytes=int(r['bytes']),sha256=r['sha256'],family=r['family'],split='validation_reused' if r['split']=='holdout' else 'target' if r['split']=='course' else r['split'],source_id=r['source_id'],size_class=r['size_class'],origin='previous core matrix',preparation='Unchanged',synthetic=r['family']=='edge',url=''))
 for src in json.loads((HERE/'media_sources.json').read_text()):
  if src['status']!='downloaded':continue
  p=HERE/'media_sources'/src['name'];data=p.read_bytes();split=src['split'];group=src['group'];origin=p.relative_to(ROOT).as_posix();url=src['url']
  if src['kind']=='video':
   first=data.index(b'\n')+1;w=176;h=144;frame_size=w*h*3//2;pos=first;frames=[]
   while pos+6+frame_size<=len(data):
    if data[pos:pos+6]!=b'FRAME\n':raise ValueError('Unexpected source video framing')
    frames.append(data[pos+6:pos+6+frame_size]);pos+=6+frame_size
   assert len(frames)>=10
   add(src['name'],data[:first]+b''.join(b'FRAME\n'+f for f in frames[:2]),'video',split,group,origin,'Source header and first 2 complete QCIF frames; source download was a prefix',url=url)
   crop=[]
   for frame in frames[:10]:
    planes=[frame[:w*h],frame[w*h:w*h+w*h//4],frame[w*h+w*h//4:]];sizes=[(176,144,64),(88,72,32),(88,72,32)]
    cropped=b''.join(b''.join(plane[y*iw:y*iw+side] for y in range(side)) for plane,(iw,ih,side) in zip(planes,sizes));crop.append(b'FRAME\n'+cropped)
   cropped=b'YUV4MPEG2 W64 H64 F25:1 Ip A1:1 C420jpeg\n'+b''.join(crop)
   add('crop_'+src['name'],cropped,'video',split,group,origin,'Top-left 64x64 crop of each of first 10 frames; chroma cropped to 32x32; new explicit Y4M header',url=url)
   pgm=b'P5\n176 144\n255\n'+frames[0][:w*h]
   add(src['name']+'.pgm',pgm,'image',split,group,origin,'First-frame luma only, raw PGM; same source group as video',url=url)
  elif src['kind']=='audio':
   region=wav_region(data)
   if not region:continue
   start,n,unit,ch=region
   if len(data)<=1048576:add(src['name'],data,'audio',split,group,origin,'Original complete WAV',url=url)
   if n>65000:
    amount=(65000//(unit*ch))*(unit*ch);body=data[start:start+amount];rate=int.from_bytes(data[24:28],'little')
    samples=[int.from_bytes(body[i:i+unit],'little') for i in range(0,len(body),unit)]
    add('excerpt_'+src['name'],wav(samples,unit*8,ch,rate),'audio',split,group,origin,'First PCM frames, <=65000 body bytes; canonical new RIFF/WAV header',url=url)
  elif len(data)<=1048576:add(src['name'],data,src['kind'],split,group,origin,'Original complete file; compressed formats are opaque controls',url=url)
 rng=random.Random(20261217)
 for bits in [8,16,24,32]:
  for ch in [1,2]:
   count=32000//(bits//8)//ch;scale=(1<<(bits-2));samples=[]
   for i in range(count):
    left=int(scale*(.7*math.sin(i*.07)+.2*math.sin(i*.113)));right=int(.9*left+.1*scale*math.sin(i*.031))
    samples.extend([left] if ch==1 else [left,right])
   add(f'tone_{bits}_{ch}.wav',wav(samples,bits,ch),'audio','dev','synthetic/tone', 'deterministic formula','Correlated multi-tone PCM; structural test, not a real recording',True)
 for name,kind in [('graphics','flat'),('text_grid','grid'),('noise','noise')]:
  w=h=128
  body=bytes(((i//3//w//16)*31+(i//3%w//16)*17+(i%3)*23)%256 if kind=='flat' else (0 if i//3%w%11<2 or i//3//w%13<2 else 255) if kind=='grid' else rng.randrange(256) for i in range(w*h*3))
  add(name+'.ppm',b'P6\n128 128\n255\n'+body,'image','dev','synthetic/'+name,'deterministic generator',kind,True)
 # Synthetic video makes exact motion and scene-cut controls explicit.
 for label in ['static','pan','cut']:
  frames=[];w=h=64
  for t in range(10):
   body=bytes(((x+(t if label!='static' else 0))//8*31+y//8*17)%256 if label!='cut' or t<5 else (x*13+y*29)%256 for y in range(h) for x in range(w));frames.append(b'FRAME\n'+body)
  add(label+'.y4m',b'YUV4MPEG2 W64 H64 F25:1 Ip A1:1 Cmono\n'+b''.join(frames),'video','dev','synthetic/video_'+label,'deterministic generator',label,True)
 # Source independence applies to the genuinely new split, not reused old validation.
 groups={}
 for r in rows:
  if r['split'] in ('dev','validation'):groups.setdefault(r['source_id'],set()).add(r['split'])
 assert not any(len(s)>1 for s in groups.values())
 with (HERE/'datasets.csv').open('w',newline='') as f:
  writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
 (HERE/'dataset_checks.json').write_text(json.dumps({'count':len(rows),'families':{k:sum(r['family']==k for r in rows) for k in sorted({r['family'] for r in rows})},'new_source_groups_disjoint':True,'all_inputs_at_most_1mib':True},indent=2)+'\n')
 print('Prepared',len(rows),'inputs')
if __name__=='__main__':main()
