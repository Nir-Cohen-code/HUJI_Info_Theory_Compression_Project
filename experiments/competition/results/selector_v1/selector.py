"""Bounded content-based candidate selection; all attempted encoders count.
The final parameter menu is frozen in selection.json after recorded comparisons.
No input names, hashes, reference originals, or results files are consulted.
"""
from collections import Counter
import math
from .codec import encode_variant,decode as base_decode
from . import transforms,binary_context,context_discount
BINARY = (16, 2)
DISCOUNT_ORDERS = (1, 3)

GENERAL={
 'lz':{'family':'lz'},
 'bwt':{'family': 'bwt', 'coder': 'huff'},
 'context1':{'family':'context','coder':'ppm1'},
 'context3':{'family':'context','coder':'ppm3'},
 'context5':{'family':'context','coder':'ppm5'},
}
AUDIO={'P01': {'family': 'bitplanes', 'coder': 'ppm1'}, 'A04': {'family': 'pcm', 'order': 4, 'coder': 'huff'}}
IMAGE={'I20': {'family': 'image', 'predictor': 3, 'coder': 'ppm1'}, 'I11': {'family': 'image', 'predictor': 3, 'color': 1, 'coder': 'huff'}}
VIDEO={'V03': {'family': 'video', 'mode': 3, 'coder': 'huff'}, 'V01': {'family': 'video', 'mode': 1, 'coder': 'huff'}, 'W01': {'family': 'bwt', 'coder': 'ppm1'}}

def identify(data):
 for name,parse in [('audio',transforms.wav_region),('image',transforms.image_region),('video',transforms.y4m_regions)]:
  try:
   if parse(data):return name
  except (ValueError,IndexError,OverflowError):pass
 return 'general'

def encode_with_details(data,disabled=(),entropy_gate=True,format_gate=True):
 if type(data)!=bytes or len(data)>1048576:raise ValueError('Input must be bytes up to 1 MiB')
 disabled=set(disabled);kind=identify(data);counts=Counter(data)
 entropy=-sum((c/len(data))*math.log2(c/len(data)) for c in counts.values()) if data else 0
 specs={k:v for k,v in GENERAL.items() if k not in disabled}
 if (entropy_gate and entropy>7.5) or (format_gate and kind!='general'):
  specs={k:v for k,v in specs.items() if not k.startswith('context')}
 extra={'audio':AUDIO,'image':IMAGE,'video':VIDEO}.get(kind,{})
 if kind not in disabled:specs.update({k:v for k,v in extra.items() if k not in disabled})
 winner=b'\x00'+data;chosen='raw';attempts=[]
 for name,spec in specs.items():
  candidate=context_discount.encode(data,int(spec['coder'][3])) if name.startswith('context') and int(spec['coder'][3]) in DISCOUNT_ORDERS and 'discount_model' not in disabled else encode_variant(data,spec)
  attempts.append({'name':name,'bytes':len(candidate)})
  if len(candidate)<len(winner):winner=candidate;chosen=name
 if BINARY is not None and 'binary' not in disabled and (kind=='general' or not format_gate):
  candidate=binary_context.encode(data,*BINARY);attempts.append({'name':'binary','bytes':len(candidate)})
  if len(candidate)<len(winner):winner=candidate;chosen='binary'
 return winner,{'chosen':chosen,'kind':kind,'empirical_byte_entropy':entropy,'attempts':attempts}

def encode(data):return encode_with_details(data)[0]
def decode(data):
 if data and data[0]==129:return binary_context.decode(data)
 if data and data[0]==130:return context_discount.decode(data)
 return base_decode(data)
