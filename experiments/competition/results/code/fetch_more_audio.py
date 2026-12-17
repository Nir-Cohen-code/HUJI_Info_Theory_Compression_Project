import json,concurrent.futures
from .fetch_media import fetch,OUT,HERE
sources=[]
for i,speaker in enumerate(['jackson','nicolas','theo','yweweler']):
 name='0_'+speaker+'_0.wav'
 sources.append(dict(name=name,url='https://raw.githubusercontent.com/Jakobovski/free-spoken-digit-dataset/master/recordings/'+name,limit=1048577,kind='audio',split='dev' if i<2 else 'validation',group='fsdd/'+speaker,terms='https://github.com/Jakobovski/free-spoken-digit-dataset/blob/master/README.md'))
for seconds in [3,6]:
 sources.append(dict(name=f'music_{seconds}s.wav',url=f'https://download.samplelib.com/wav/sample-{seconds}s.wav',limit=2100000,kind='audio',split='dev',group='samplelib/music',terms='https://samplelib.com/sample-wav.html'))
if __name__=='__main__':
 with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(fetch,sources))
 p=HERE/'media_sources.json';prior=json.loads(p.read_text());names={r['name'] for r in rows};prior=[r for r in prior if r['name'] not in names];p.write_text(json.dumps(prior+rows,indent=2)+'\n')
