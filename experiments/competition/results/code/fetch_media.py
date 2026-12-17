"""Fetch benchmark bytes only; never invoke media/compression codecs."""
import concurrent.futures,hashlib,json,urllib.request
from pathlib import Path
HERE=Path(__file__).resolve().parent
OUT=HERE/'media_sources'
SOURCES=[]
for i,name in enumerate(['akiyo','foreman','claire','coastguard']):
 SOURCES.append(dict(name=name+'.y4m',url=f'https://media.xiph.org/video/derf/y4m/{name}_qcif.y4m',limit=800000,kind='video',split='dev' if i<2 else 'validation',group='xiph/'+name,terms='https://media.xiph.org/video/derf/'))
for i,name in enumerate(['msmn1','mssp1','msmn2','mssp2']):
 SOURCES.append(dict(name=name+'.wav',url=f'https://www.ee.columbia.edu/~dpwe/sounds/musp/{name}.wav',limit=1048577,kind='audio',split='dev' if i<2 else 'validation',group='columbia/'+name,terms='https://www.ee.columbia.edu/~dpwe/sounds/musp/'))
for ext in ['ppm','png','jpg','webp']:
 SOURCES.append(dict(name='hopper.'+ext,url='https://raw.githubusercontent.com/python-pillow/Pillow/main/Tests/images/hopper.'+ext,limit=1048577,kind='image' if ext=='ppm' else 'compressed',split='dev',group='pillow/hopper',terms='https://github.com/python-pillow/Pillow'))
SOURCES.append(dict(name='mov_bbb.mp4',url='https://www.w3schools.com/html/mov_bbb.mp4',limit=1048577,kind='compressed',split='validation',group='big_buck_bunny',terms='https://peach.blender.org/about/'))
def fetch(s):
 p=OUT/s['name'];r=dict(s)
 try:
  if p.exists():data=p.read_bytes()
  else:
   req=urllib.request.Request(s['url'],headers={'User-Agent':'CompressionCourseResearch/1.0'})
   with urllib.request.urlopen(req,timeout=40) as response:
    data=response.read(s['limit']);r['upstream_content_length']=response.headers.get('Content-Length')
   p.write_bytes(data)
  r.update(status='downloaded',bytes=len(data),sha256=hashlib.sha256(data).hexdigest(),prefix_only=s['kind']=='video')
 except Exception as e:r.update(status='failed',error=str(e))
 print(s['name'],r['status'],r.get('bytes',r.get('error')),flush=True)
 return r
if __name__=='__main__':
 OUT.mkdir(exist_ok=True)
 with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(fetch,SOURCES))
 (HERE/'media_sources.json').write_text(json.dumps(rows,indent=2)+'\n')
