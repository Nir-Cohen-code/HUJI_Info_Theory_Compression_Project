"""Correctness, reference identity and independent primitive checks before timing."""
import itertools
import json
import random
import time
from pathlib import Path
from compression_lab.common import ROOT, digest, write_json
from . import codec
from .options import MAGIC, OPTION_BYTES
from schemes import cm
from lib import textprep


def main():
    start=time.monotonic()
    inventory=json.loads((Path(__file__).parent/'inventory.json').read_text())
    rng=random.Random(20261218)
    fixtures=[b'',rng.randbytes(257),b'The Example and the Example. <page>Words</page>\n'*12,b'abcd'*256]
    pairs=0
    for index,variant in enumerate(inventory['configurations']):
        for data in fixtures:
            result=codec.encode(data,disable=variant['switches'])
            assert codec.decode(result.returned)==data,(variant['id'],len(data))
            assert result.returned==result.native
            d=result.details
            assert len(result.returned)==d['experiment_header_bytes']+d['model_header_bytes']+d['entropy_payload_bytes']
            if 'no_arithmetic' in variant['switches']:
                assert d['entropy_payload_bytes']==d['transformed_bytes']
            pairs+=1
        if (index+1)%10==0:print(json.dumps({'profiles_verified':index+1,'roundtrips':pairs}),flush=True)
    # Reference configurations and individual text feature flags remain exactly
    # equal to the untouched original once the constant envelope is removed.
    reference_checks=0
    samples=fixtures+[(ROOT/'data/Sample files for publish'/f'Samp{i}.bin').read_bytes() for i in range(1,5)]
    for data in samples:
        for bits in itertools.product((False,True),repeat=3):
            text,prep,prime=bits
            switches=[name for name,enabled in [('no_text_contexts',text),('no_text_transform',prep),('no_priming',prime)] if not enabled]
            got=codec.encode(data,disable=switches).returned[12:]
            expected=cm.encode(data,text_ctx=text,prep=prep,prime=prime)
            assert got==expected,('reference',len(data),bits)
            reference_checks+=1
    primitive_checks=0
    # Binary coder tests use externally supplied, varied probabilities rather
    # than the context model, covering endpoints and both finalization methods.
    for cls,decoder in ((codec.BinEncoder,codec.BinDecoder),(codec.ExactEncoder,codec.ExactDecoder)):
        for length in (0,1,7,8,31,257,4096):
            probs=[rng.choice((1,16,1024,2048,3072,4080,4095)) for _ in range(length)]
            bits=[rng.randrange(2) for _ in range(length)]
            e=cls()
            for bit,p in zip(bits,probs):e.encode(bit,p)
            four=bytes(e.out)+e.x1.to_bytes(4,'big')
            one=e.finish()
            for blob in (one,four):
                d=decoder(blob,0)
                assert [d.decode(p) for p in probs]==bits
                primitive_checks+=1
    for data in (bytes(range(256)),b'The XML <page>HELLO World</page> '*200,bytes(65536)):
        t=textprep.choose(data)
        assert textprep.inverse(t,textprep.forward(t,data))==data
        assert codec.choose(data,set(),textprep.is_text(data))==t
        primitive_checks+=2
    # Essential format fields: unknown flags and missing frame are rejected.
    rejected=0
    for blob in (b'',b'CMI',MAGIC+(1<<63).to_bytes(OPTION_BYTES,'little')):
        try:codec.decode(blob)
        except (ValueError,IndexError):rejected+=1
        else:raise AssertionError('Invalid frame accepted')
    # Coder termination is independently tested above; a decoder is not an
    # integrity/authentication check for arbitrary corrupted arithmetic streams.
    report=dict(status='passed',profiles=len(inventory['configurations']),roundtrips=pairs,
                exact_reference_stream_checks=reference_checks,independent_primitive_checks=primitive_checks,
                malformed_frame_rejections=rejected,elapsed_seconds=time.monotonic()-start,
                source_sha256={str(p.relative_to(ROOT)):digest(p.read_bytes()) for p in sorted(Path(__file__).parent.glob('*.py'))},
                scope='Correctness preparation, not benchmark timing; reference checks include all four course files and all eight original text/prep/prime combinations')
    write_json(Path(__file__).parent/'correctness.json',report)
    print(json.dumps({k:v for k,v in report.items() if k!='source_sha256'}),flush=True)


if __name__=='__main__':main()
