"""Course files only, normal Python, unchanged streams, isolated CLI processes."""
import ast
import hashlib
import json
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import time

HERE=Path(__file__).resolve().parent
REPO=HERE.parents[1]


def digest(b):return hashlib.sha256(b).hexdigest()


def main():
    assert platform.python_implementation()=='CPython'
    source={'original':HERE/'original.py','optimized':REPO/'submission/cm_lean_c_fast.py'}
    raw={name:path.read_bytes() for name,path in source.items()}
    assert raw['original']==(HERE/'original.py').read_bytes()
    assert raw['optimized']==(HERE/'cm_lean_c_fast.py').read_bytes()
    for name,data in raw.items():
        for node in ast.walk(ast.parse(data)):
            names=[a.name for a in node.names] if isinstance(node,ast.Import) else [node.module] if isinstance(node,ast.ImportFrom) else []
            assert all(n.split('.')[0] in {'__future__','array','sys'} for n in names),(name,names)
    manifest={'baseline_commit':'bfac410229ef08b8c35f854f88fbbb4f0d10664e','python':sys.version,'interpreter':sys.executable,'implementation':platform.python_implementation(),'sources':{name:{'path':str(path),'sha256':digest(raw[name])} for name,path in source.items()},'repeats':3,'scope':'Four course files only; fresh isolated encoder and decoder processes; wall time includes startup, initialization, file I/O; peak RSS via GNU time; alternate variant order by repeat; all optimized bytes must equal original reference streams'}
    assert not (HERE/'trials.jsonl').exists(),'Do not overwrite recorded trials'
    (HERE/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    completed=0
    with tempfile.TemporaryDirectory(prefix='cm-lean-c-cpython-') as tmp:
        enc=Path(tmp)/'encoder';dec=Path(tmp)/'decoder';enc.mkdir();dec.mkdir()
        for i in range(1,5):
            path=REPO/f'data/Sample files for publish/Samp{i}.bin';data=path.read_bytes()
            expected=(HERE/'reference_streams'/(path.name+'.encoded')).read_bytes()
            for repeat in range(1,4):
                for name in (('original','optimized') if repeat%2 else ('optimized','original')):
                    for folder in (enc,dec):(folder/'submission.py').write_bytes(raw[name])
                    (enc/'input').write_bytes(data)
                    record={'file':path.name,'repeat':repeat,'variant':name,'input_bytes':len(data),'input_sha256':digest(data),'source_sha256':digest(raw[name]),'status':'error'}
                    try:
                        for operation,folder,args in [('encode',enc,['compress','input','encoded']),('decode',dec,['decompress','encoded','decoded'])]:
                            if operation=='decode':
                                shutil.copyfile(enc/'encoded',dec/'encoded');(dec/'decoded').unlink(missing_ok=True)
                            start=time.perf_counter()
                            p=subprocess.run(['/usr/bin/time','-f','%M','-o','rss.txt',sys.executable,'-I','submission.py',*args],cwd=folder,capture_output=True,timeout=90)
                            record[operation+'_seconds']=time.perf_counter()-start
                            record[operation+'_rss_kib']=int((folder/'rss.txt').read_text().splitlines()[-1])
                            assert p.returncode==0,p.stderr.decode(errors='replace')
                        blob=(enc/'encoded').read_bytes()
                        assert blob==expected,'Encoded bytes changed'
                        assert (dec/'decoded').read_bytes()==data,'Round trip failed'
                        record.update(status='ok',encoded_bytes=len(blob),encoded_sha256=digest(blob),bit_exact=True,fresh_process_roundtrip=True)
                    except Exception as e:record['error']=repr(e)
                    with (HERE/'trials.jsonl').open('a') as f:f.write(json.dumps(record,sort_keys=True)+'\n')
                    completed+=1
                    (HERE/'progress.json').write_text(json.dumps({'status':'running','completed':completed,'planned':24},indent=2)+'\n')
                    print(json.dumps(record),flush=True)
    (HERE/'progress.json').write_text(json.dumps({'status':'completed','completed':completed,'planned':24},indent=2)+'\n')


if __name__=='__main__':main()
