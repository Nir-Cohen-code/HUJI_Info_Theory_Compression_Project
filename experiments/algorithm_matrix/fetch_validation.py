"""Acquire new source groups without running any compression or selecting by size.
Downloaded prefixes are explicitly identified; source prefixes and prepared inputs
are retained and hashed. Local ELF excerpts are labeled local, not downloads.
"""
import concurrent.futures,csv,hashlib,json,os,shutil,struct,subprocess,urllib.request
from datetime import datetime,timezone
from pathlib import Path
HERE=Path(__file__).resolve().parent;ROOT=HERE.parents[1];SOURCES=HERE/'sources';INPUTS=HERE/'inputs'
BOOKS=[84,2701,1342,1661,1260,174,2600,520,1232,76,74,345,1952,4363,2000,4300]
CODE=[('python/cpython','main','Lib/ast.py'),('rust-lang/rust','master','library/core/src/option.rs'),('golang/go','master','src/encoding/json/decode.go'),('torvalds/linux','master','kernel/sched/core.c'),('git/git','master','merge-ort.c'),('sqlite/sqlite','master','src/select.c'),('curl/curl','master','lib/url.c'),('nginx/nginx','master','src/http/ngx_http_request.c'),('redis/redis','unstable','src/dict.c'),('llvm/llvm-project','main','llvm/lib/IR/Instructions.cpp'),('postgres/postgres','master','src/backend/parser/gram.y'),('numpy/numpy','main','numpy/_core/src/multiarray/arrayobject.c'),('pallets/flask','main','src/flask/app.py'),('django/django','main','django/db/models/query.py'),('kubernetes/kubernetes','master','pkg/scheduler/scheduler.go'),('apache/spark','master','core/src/main/scala/org/apache/spark/SparkContext.scala')]
VIDEOS=['bus_qcif_15fps','carphone_qcif','container_qcif','miss_am_qcif']
def digest(b):return hashlib.sha256(b).hexdigest()
def fetch(item):
 name,url,limit,group,terms,kind=item;path=SOURCES/name
 if path.exists():data=path.read_bytes();status='cached';total=None
 else:
  request=urllib.request.Request(url,headers={'User-Agent':'University-compression-benchmark/1.0','Range':f'bytes=0-{limit-1}'})
  with urllib.request.urlopen(request,timeout=60) as response:
   data=response.read(limit);total=response.headers.get('Content-Length');status=response.status
  path.write_bytes(data)
 return dict(name=name,url=url,source_id=group,terms_url=terms,kind=kind,source_prefix_bytes=len(data),source_prefix_sha256=digest(data),requested_prefix_limit=limit,response_content_length=total,http_status=status,acquired_utc=datetime.now(timezone.utc).isoformat())
def video_frames(data):
 line,end=data.split(b'\n',1)[0],data.index(b'\n')+1
 fields=line.split();w=int(next(x[1:] for x in fields if x.startswith(b'W')));h=int(next(x[1:] for x in fields if x.startswith(b'H')))
 assert b'C420' in line or not any(x.startswith(b'C') for x in fields),line
 size=w*h*3//2;frames=[];p=end
 while len(frames)<8 and p<len(data):
  q=data.find(b'\n',p)
  if q<0 or not data[p:q].startswith(b'FRAME') or q+1+size>len(data):break
  frames.append(data[q+1:q+1+w*h]);p=q+1+size
 assert len(frames)>=6
 return w,h,frames

def main():
 SOURCES.mkdir(exist_ok=True);INPUTS.mkdir(exist_ok=True);items=[]
 for book in BOOKS:items.append((f'gutenberg_{book}.txt',f'https://www.gutenberg.org/cache/epub/{book}/pg{book}.txt',262144,f'gutenberg/{book}',f'https://www.gutenberg.org/ebooks/{book}','book'))
 for repo,branch,path in CODE:items.append((repo.replace('/','_')+'.source',f'https://raw.githubusercontent.com/{repo}/{branch}/{path}',262144,'github/'+repo,f'https://github.com/{repo}','code'))
 for video in VIDEOS:items.append((video+'.y4m',f'https://media.xiph.org/video/derf/y4m/{video}.y4m',800000,'xiph/'+video.replace('_qcif_15fps','').replace('_qcif',''),'https://media.xiph.org/video/derf/','video'))
 for speaker in ['george','lucas']:items.append((f'0_{speaker}_0.wav',f'https://raw.githubusercontent.com/Jakobovski/free-spoken-digit-dataset/master/recordings/0_{speaker}_0.wav',262144,'fsdd/'+speaker,'https://github.com/Jakobovski/free-spoken-digit-dataset','audio'))
 records=[];errors=[]
 with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
  futures={pool.submit(fetch,item):item for item in items}
  for future in concurrent.futures.as_completed(futures):
   item=futures[future]
   try:r=future.result();records.append(r);print(json.dumps({'source':r['name'],'bytes':r['source_prefix_bytes']}),flush=True)
   except Exception as e:errors.append(dict(name=item[0],url=item[1],error=str(e)));print(json.dumps(errors[-1]),flush=True)
 (HERE/'sources.json').write_text(json.dumps({'records':sorted(records,key=lambda x:x['name']),'errors':errors},indent=2)+'\n')
 if errors:raise RuntimeError('Source errors recorded; retry/fix acquisition before experiments')
 rows=[]
 def add(name,data,family,group,origin,preparation,source_sha,url=''):
  dest=INPUTS/name;dest.write_bytes(data)
  rows.append(dict(path=str(dest.relative_to(ROOT)),bytes=len(data),sha256=digest(data),family=family,split='validation_fresh',source_id=group,synthetic=False,origin=origin,preparation=preparation,source_sha256=source_sha,url=url))
 for r in sorted(records,key=lambda x:x['name']):
  data=(SOURCES/r['name']).read_bytes();kind=r['kind'];group=r['source_id'];sha=r['source_prefix_sha256']
  if kind in ('book','code'):
   offset=8192 if kind=='book' and len(data)>73728 else max(0,(len(data)-65536)//2)
   add(r['name']+'.excerpt',data[offset:offset+65536],'text',group,'internet source prefix',f'{kind}; bytes {offset}:{offset+min(65536,len(data)-offset)} of saved source prefix',sha,r['url'])
  elif kind=='audio':
   assert data[:4]==b'RIFF' and data[8:12]==b'WAVE' and len(data)==int.from_bytes(data[4:8],'little')+8
   add(r['name'],data,'audio',group,'internet complete WAV','Unchanged PCM WAV',sha,r['url'])
  else:
   w,h,frames=video_frames(data);crop=b'YUV4MPEG2 W64 H64 F25:1 Ip A1:1 Cmono\n'
   x=(w-64)//2;y=(h-64)//2
   for frame in frames[:6]:crop+=b'FRAME\n'+b''.join(frame[(y+j)*w+x:(y+j)*w+x+64] for j in range(64))
   add('crop_'+r['name'],crop,'video',group,'internet raw-video prefix','First six luma frames, central64x64 crop, canonical mono Y4M; rate25 is preparation metadata',sha,r['url'])
   if r['name'].startswith(('bus_','container_')):
    pgm=f'P5\n{w} {h}\n255\n'.encode()+frames[0]
    add(r['name']+'.pgm',pgm,'image',group,'internet raw-video prefix','First luma frame in PGM; shares source group with video',sha,r['url'])
 programs=[('bash','gnu/bash'),('python3','github/python/cpython'),('grep','gnu/grep'),('sed','gnu/sed'),('find','gnu/findutils'),('awk','mawk'),('tar','gnu/tar'),('git','github/git/git')]
 local=[]
 for program,group in programs:
  executable=Path(shutil.which(program)).resolve();data=executable.read_bytes();assert data.startswith(b'\x7fELF')
  offset=max(0,(len(data)-65536)//2);sha=digest(data)
  add('elf_'+program+'.bin',data[offset:offset+65536],'general',group,'installed local executable',f'Midpoint excerpt of {executable}; offset{offset}; fullsourcebytes{len(data)}',sha)
  local.append(dict(program=program,path=str(executable),full_bytes=len(data),sha256=sha,source_id=group))
 (HERE/'local_sources.json').write_text(json.dumps(local,indent=2)+'\n')
 assert len(rows)==48
 old=list(csv.DictReader((ROOT/'experiments/competition/datasets.csv').open()))
 assert not set(r['sha256'] for r in rows)&set(r['sha256'] for r in old)
 assert not set(r['source_id'] for r in rows)&set(r['source_id'] for r in old)
 with (HERE/'validation.csv').open('w',newline='') as f:
  wr=csv.DictWriter(f,fieldnames=list(rows[0]));wr.writeheader();wr.writerows(rows)
 print(json.dumps({'validation_inputs':len(rows),'source_groups':len(set(r['source_id'] for r in rows)),'internet_sources':len(records),'local_sources':len(local)}),flush=True)
if __name__=='__main__':main()
