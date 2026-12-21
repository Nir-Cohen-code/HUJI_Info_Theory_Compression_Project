"""Package the optimized handwritten codec and verify the actual ZIP API."""
import ast
import hashlib
import json
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

ROOT=Path(__file__).resolve().parents[2]
HERE=Path(__file__).resolve().parent
OUT=ROOT/'submission'


def sha(data):return hashlib.sha256(data).hexdigest()


def main():
    source=(ROOT/'contributions/submission_cpython_speed/cm_lean_c_fast.py').read_text()
    tree=ast.parse(source)
    lines=source.splitlines(keepends=True)
    removed=set()
    for node in tree.body:
        if isinstance(node,ast.FunctionDef) and node.name=='main' or isinstance(node,ast.If) and '__name__' in ast.unparse(node.test):
            removed.update(range(node.lineno-1,node.end_lineno))
        if isinstance(node,ast.Import) and any(a.name=='sys' for a in node.names):
            removed.update(range(node.lineno-1,node.end_lineno))
    core=''.join(line for i,line in enumerate(lines) if i not in removed)
    decode_node=next(n for n in ast.parse(core).body if isinstance(n,ast.FunctionDef) and n.name=='decode')
    block=ast.get_source_segment(core,decode_node)
    core=core.replace(block,re.sub(r'\bblob\b','encoded',block))
    # Keep complete independent implementations so decoder.py has no encoder
    # dependency. Tiny aliases satisfy the PDF's exact module names as well.
    files={
        'encoder.py':('# Submission encoder API: encode(data: bytes) -> bytes.\n'+core).encode(),
        'decoder.py':('# Submission decoder API: decode(encoded: bytes) -> bytes.\n'+core).encode(),
        'encode.py':b'"""Official project entry point."""\nfrom encoder import encode\n',
        'decode.py':b'"""Official project entry point."""\nfrom decoder import decode\n',
    }
    for name,data in files.items():
        for node in ast.walk(ast.parse(data)):
            names=[a.name for a in node.names] if isinstance(node,ast.Import) else [node.module] if isinstance(node,ast.ImportFrom) else []
            assert all(n in {'__future__','array','encoder','decoder'} for n in names),(name,names)
    OUT.mkdir(exist_ok=True)
    for name,data in files.items():(OUT/name).write_bytes(data)
    rows=[];lengths=[]
    with tempfile.TemporaryDirectory(prefix='project-package-') as tmp:
        enc=Path(tmp)/'enc';dec=Path(tmp)/'dec';enc.mkdir();dec.mkdir()
        for folder in (enc,dec):
            for name,data in files.items():(folder/name).write_bytes(data)
        # Decoder directory receives only decoder files and the encoded stdin.
        (dec/'encoder.py').unlink();(dec/'encode.py').unlink()
        def call(folder,module,function,data):
            script='import sys;sys.path.insert(0,'+repr(str(folder))+');from '+module+' import '+function+';result='+function+'('+('data' if function=='encode' else 'encoded')+'=sys.stdin.buffer.read());assert isinstance(result,bytes);sys.stdout.buffer.write(result)'
            start=time.perf_counter()
            p=subprocess.run([sys.executable,'-I','-c',script],cwd=folder,input=data,capture_output=True,timeout=240)
            elapsed=time.perf_counter()-start
            assert p.returncode==0,p.stderr.decode(errors='replace')
            return p.stdout,elapsed
        targets=[(f'Samp{i}.bin',(ROOT/f'data/Sample files for publish/Samp{i}.bin').read_bytes()) for i in range(1,5)]
        fixtures=[('empty',b''),('one',b'\xff'),('all_bytes',bytes(range(256))),('odd_random',random.Random(29).randbytes(1025)),('unicode',('שלום 🌍\n'*20).encode()),('max_1m',bytes(range(256))*4096)]
        for name,data in targets+fixtures:
            encoded,enc_time=call(enc,'encode','encode',data)
            decoded,dec_time=call(dec,'decode','decode',encoded)
            assert decoded==data,name
            if name.startswith('Samp'):
                golden=(ROOT/'contributions/submission_cpython_speed/reference_streams'/(name+'.encoded')).read_bytes()
                assert encoded==golden,name
                lengths.append(len(encoded))
                # Requested module names resolve to exactly the same API.
                alias_script='import sys;sys.path.insert(0,'+repr(str(enc))+');from encoder import encode as a;from encode import encode as b;assert a is b'
                subprocess.run([sys.executable,'-I','-c',alias_script],check=True,cwd=enc)
            row={'case':name,'input_bytes':len(data),'encoded_bytes':len(encoded),'encoded_sha256':sha(encoded),'roundtrip':True,'fresh_decoder_without_encoder_module':True,'encode_process_seconds':enc_time,'decode_process_seconds':dec_time}
            rows.append(row);print(json.dumps(row),flush=True)
        files['lengths.txt']=(','.join(map(str,lengths))+'\n').encode()
        (OUT/'lengths.txt').write_bytes(files['lengths.txt'])
    archive=OUT/'project.zip'
    with zipfile.ZipFile(archive,'w',compression=zipfile.ZIP_STORED) as z:
        for name,data in sorted(files.items()):
            info=zipfile.ZipInfo(name,date_time=(2026,12,21,0,0,0));info.compress_type=zipfile.ZIP_STORED;info.external_attr=0o644<<16
            z.writestr(info,data)
    with zipfile.ZipFile(archive) as z:
        assert set(z.namelist())==set(files)
        for name,data in files.items():assert z.read(name)==data
    report={'status':'passed','source_sha256':sha(source.encode()),'guidelines_sha256':sha((ROOT/'compression_project_guidelines.pdf').read_bytes()),'interpreter':sys.version,'members':list(files),'sample_lengths':lengths,'archive_sha256':sha(archive.read_bytes()),'member_sha256':{n:sha(d) for n,d in files.items()},'archive_storage':'ZIP_STORED; no library compression','checks':rows,'scope':'Packaging/API correctness; API tests use exact member bytes subsequently verified against ZIP. Four course files plus six edge cases including exactly 2**20 bytes. The already-recorded three-repeat runtime matrix remains the main timing evidence.'}
    (HERE/'verification.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps({'status':'passed','lengths':lengths,'archive':str(archive),'checks':len(rows)}),flush=True)


if __name__=='__main__':main()
