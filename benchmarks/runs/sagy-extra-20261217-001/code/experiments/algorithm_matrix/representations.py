"""Eight lossless representations with fixed, documented resource limits.

LZ77 parsers share the same longest-match candidate at each position (32 probes,
32KiB window, 258 maximum length). The DP can choose any prefix of that match;
it minimizes a frozen reference Huffman cost on this restricted graph, NOT the
actual final payload or all possible LZ parses. Dictionaries/grammar use varint
byte serialization, so results concern these complete implementations.
"""
from array import array
from collections import Counter,defaultdict
import heapq
from experiments.competition.vendor.entropy import encode_uvarint as uv,decode_uvarint as read_uv,build_lengths
from experiments.competition import blocksort
LIMIT=1<<20
METHODS=('identity','lz_greedy','lz_lazy','lz_cost','lz78','lzw','bwt','repair')

def matches(data):
    n=len(data);heads={};previous=array('i',[-1])*n;lengths=array('H',[0])*n;distances=array('H',[0])*n
    for i in range(n-2):
        key=data[i:i+3];j=heads.get(key,-1);previous[i]=j;heads[key]=i
        maximum=min(258,n-i);best=2;distance=0;probes=0
        while j>=max(0,i-32768) and probes<32:
            probes+=1
            if data[j+best]==data[i+best]:
                if data[j:j+maximum]==data[i:i+maximum]:length=maximum
                else:
                    lo=3;hi=maximum
                    while lo<hi:
                        mid=(lo+hi+1)//2
                        if data[j:j+mid]==data[i:i+mid]:lo=mid
                        else:hi=mid-1
                    length=lo
                if length>best:best=length;distance=i-j
                if best==maximum:break
            j=previous[j]
        if distance:lengths[i]=best;distances[i]=distance
    return lengths,distances

def simple_parse(data,L,D,lazy):
    out=[];i=0;n=len(data)
    while i<n:
        length=L[i]
        if length and not (lazy and i+1<n and L[i+1]>length+1):out.append((length,D[i]));i+=length
        else:out.append(data[i]);i+=1
    return out

def cost_parse(data,L,D):
    ref=simple_parse(data,L,D,True);lit=[1]*256;tok=[1]*257;dst=[1]*16
    for t in ref:
        if isinstance(t,int):lit[t]+=1;tok[0]+=1
        else:tok[t[0]-2]+=1;dst[t[1].bit_length()-1]+=1
    lc=build_lengths(lit);tc=build_lengths(tok);dc=build_lengths(dst)
    n=len(data);cost=array('I',[0])*(n+1);choice=array('H',[0])*n
    for i in range(n-1,-1,-1):
        best=lc[data[i]]+tc[0]+cost[i+1];length=0
        if L[i]:
            slot=D[i].bit_length()-1;overhead=dc[slot]+slot
            for k in range(3,L[i]+1):
                value=overhead+tc[k-2]+cost[i+k]
                if value<best:best=value;length=k
        cost[i]=best;choice[i]=length
    out=[];i=0
    while i<n:
        k=choice[i]
        if k:out.append((k,D[i]));i+=k
        else:out.append(data[i]);i+=1
    return out,{'reference_estimated_bits':cost[0],'reference_parse':'lazy, counts+1, static Huffman code lengths','optimality':'Exact on longest-match-prefix graph with frozen surrogate costs only'}

def pack_lz(tokens):
    out=bytearray()
    for t in tokens:
        if isinstance(t,int):out.extend((0,t))
        else:
            length,distance=t;out.extend((1,length-3,distance&255,distance>>8))
    return bytes(out)
def unpack_lz(payload,n):
    out=bytearray();p=0
    while p<len(payload):
        if p+2>len(payload):raise ValueError('LZ token')
        kind,value=payload[p:p+2];p+=2
        if kind==0:
            if len(out)>=n:raise ValueError('LZ length')
            out.append(value)
        elif kind==1:
            if p+2>len(payload):raise ValueError('LZ distance')
            d=payload[p]+256*payload[p+1];p+=2;k=value+3
            if not 1<=d<=min(len(out),32768) or len(out)+k>n:raise ValueError('LZ bounds')
            for _ in range(k):out.append(out[-d])
        else:raise ValueError('LZ kind')
    return bytes(out)

def lz78_encode(data):
    dictionary={};next_id=1;prefix=0;out=bytearray()
    for b in data:
        key=(prefix,b)
        if key in dictionary:prefix=dictionary[key]
        else:
            out+=uv(prefix)+uv(b+1);dictionary[key]=next_id;next_id+=1;prefix=0
    if prefix:out+=uv(prefix)+b'\0'
    return bytes(out),len(dictionary)
def lz78_decode(data,n):
    dictionary=[b''];out=bytearray();p=0
    while p<len(data):
        prefix,p=read_uv(data,p);value,p=read_uv(data,p)
        if prefix>=len(dictionary) or value>256:raise ValueError('LZ78 symbol')
        word=dictionary[prefix]+(bytes([value-1]) if value else b'')
        if not word or len(out)+len(word)>n:raise ValueError('LZ78 expansion')
        out+=word
        if value:dictionary.append(word)
        elif p!=len(data):raise ValueError('LZ78 terminal')
    return bytes(out)
def lzw_encode(data):
    if not data:return b'',0
    dictionary={};next_id=256;prefix=data[0];out=bytearray()
    for b in data[1:]:
        key=(prefix,b)
        if key in dictionary:prefix=dictionary[key]
        else:out+=uv(prefix);dictionary[key]=next_id;next_id+=1;prefix=b
    out+=uv(prefix);return bytes(out),next_id-256
def lzw_decode(data,n):
    if not data:return b''
    dictionary=[bytes([i]) for i in range(256)];first,p=read_uv(data,0)
    if first>=256:raise ValueError('LZW first code')
    previous=dictionary[first];out=bytearray(previous)
    while p<len(data):
        code,p=read_uv(data,p)
        if code<len(dictionary):word=dictionary[code]
        elif code==len(dictionary):word=previous+previous[:1]
        else:raise ValueError('LZW reference')
        if len(out)+len(word)>n:raise ValueError('LZW expansion')
        out+=word;dictionary.append(previous+word[:1]);previous=word
    return bytes(out)

def repair_encode(data):
    n=len(data);symbols=list(data);prev=list(range(-1,n-1));nxt=list(range(1,n))+[-1] if n else []
    positions=defaultdict(set)
    for i in range(n-1):positions[(symbols[i],symbols[i+1])].add(i)
    version=defaultdict(int);heap=[];rules=[]
    for pair,occ in positions.items():
        if len(occ)>=2:heapq.heappush(heap,(-len(occ),pair,0,pair[0]!=pair[1]))
    def disjoint(pair):
        result=[];blocked=-1
        for i in sorted(positions[pair]):
            if i!=blocked:result.append(i);blocked=nxt[i]
        return result
    while heap and len(rules)<65536:
        negative,pair,v,exact=heapq.heappop(heap)
        if version[pair]!=v:continue
        if not exact:
            count=len(disjoint(pair))
            if count>=2:heapq.heappush(heap,(-count,pair,v,True))
            continue
        if -negative<2:break
        starts=disjoint(pair);new=256+len(rules);rules.append(pair);touched=set()
        def remove(i):
            if i>=0 and nxt[i]>=0:
                p=(symbols[i],symbols[nxt[i]]);positions[p].discard(i);touched.add(p)
        def add(i):
            if i>=0 and nxt[i]>=0:
                p=(symbols[i],symbols[nxt[i]]);positions[p].add(i);touched.add(p)
        for i in starts:
            j=nxt[i];left=prev[i];right=nxt[j]
            remove(left);remove(i);remove(j)
            symbols[i]=new;nxt[i]=right
            if right>=0:prev[right]=i
            nxt[j]=-2;prev[j]=-2
            add(left);add(i)
        for p in touched:
            version[p]+=1;c=len(positions[p])
            if c>=2:heapq.heappush(heap,(-c,p,version[p],p[0]!=p[1]))
    seq=[];i=0 if n else -1
    while i>=0:seq.append(symbols[i]);i=nxt[i]
    out=bytearray(uv(len(rules)))
    for a,b in rules:out+=uv(a)+uv(b)
    out+=uv(len(seq))
    for code in seq:out+=uv(code)
    return bytes(out),{'grammar_rules':len(rules),'grammar_bytes':len(uv(len(rules)))+sum(len(uv(a))+len(uv(b)) for a,b in rules),'sequence_symbols':len(seq),'rule_cap':65536}
def repair_decode(data,n):
    count,p=read_uv(data,0)
    if count>65536:raise ValueError('Grammar rule cap')
    rules=[];lengths=[1]*256
    for i in range(count):
        a,p=read_uv(data,p);b,p=read_uv(data,p)
        if a>=256+i or b>=256+i or lengths[a]+lengths[b]>max(n,1):raise ValueError('Grammar DAG')
        rules.append((a,b));lengths.append(lengths[a]+lengths[b])
    size,p=read_uv(data,p)
    if size>n:raise ValueError('Grammar sequence')
    out=bytearray()
    for _ in range(size):
        code,p=read_uv(data,p)
        if code>=len(lengths) or len(out)+lengths[code]>n:raise ValueError('Grammar expansion')
        stack=[code]
        while stack:
            c=stack.pop()
            if c<256:out.append(c)
            else:
                a,b=rules[c-256];stack.extend((b,a))
    if p!=len(data):raise ValueError('Grammar trailing')
    return bytes(out)

def forward(data,method):
    if type(data)!=bytes or len(data)>LIMIT:raise ValueError('Representation input')
    stats={}
    if method=='identity':out=data
    elif method.startswith('lz_'):
        L,D=matches(data)
        if method=='lz_cost':tokens,stats=cost_parse(data,L,D)
        else:tokens=simple_parse(data,L,D,method=='lz_lazy')
        out=pack_lz(tokens);stats.update(tokens=len(tokens),matches=sum(not isinstance(t,int) for t in tokens))
    elif method=='lz78':out,count=lz78_encode(data);stats['dictionary_entries']=count
    elif method=='lzw':out,count=lzw_encode(data);stats['dictionary_entries']=count
    elif method.startswith('bwt'):out=blocksort.encode(data,65536,method!='bwt_no_mtf_runs',method=='bwt')
    elif method=='repair':out,stats=repair_encode(data)
    else:raise ValueError('Representation')
    return out,stats
def reverse(payload,n,method):
    if method=='identity':out=payload
    elif method.startswith('lz_'):out=unpack_lz(payload,n)
    elif method=='lz78':out=lz78_decode(payload,n)
    elif method=='lzw':out=lzw_decode(payload,n)
    elif method.startswith('bwt'):out=blocksort.decode(payload,n,65536,method!='bwt_no_mtf_runs',method=='bwt')
    elif method=='repair':out=repair_decode(payload,n)
    else:raise ValueError('Representation')
    if len(out)!=n:raise ValueError('Reconstructed size')
    return out
