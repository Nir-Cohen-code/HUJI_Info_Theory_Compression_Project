"""Handwritten FGK and Vitter Algorithm A with explicit tree nodes.

Both retain a zero-weight NYT escape leaf and send a new byte in eight bits.
This wire convention is shared; no tree is transmitted. Vitter maintains
separate leaf/internal weight blocks and slides a node through the next block.
Reference: Vitter, Design and Analysis of Dynamic Huffman Codes, JACM 1987,
section 4. Explicit pointers implement its update rule; not the floating-tree
constant-time data structure. That implementation cost is measured honestly.
"""
from experiments.competition.vendor.entropy import BitWriter,BitReader,build_lengths

class Node:
    __slots__=('weight','order','parent','left','right','symbol')
    def __init__(self,order,symbol=None,parent=None):
        self.weight=0;self.order=order;self.parent=parent
        self.left=self.right=None;self.symbol=symbol
    def leaf(self):return self.left is None

class Tree:
    def __init__(self,method):
        if method not in ('fgk','vitter'):raise ValueError('Adaptive Huffman method')
        self.method=method;self.root=Node(512);self.nyt=self.root;self.leaves={}
        self.nodes=[self.root];self.blocks={};self.add(self.root)
    def key(self,node):return (node.weight,node.leaf()) if self.method=='vitter' else node.weight
    def add(self,node):self.blocks.setdefault(self.key(node),set()).add(node)
    def remove(self,node):
        key=self.key(node);s=self.blocks[key];s.remove(node)
        if not s:del self.blocks[key]
    def increment(self,node):self.remove(node);node.weight+=1;self.add(node)
    def swap(self,a,b):
        if a is b:return
        ap,bp=a.parent,b.parent
        if ap is b or bp is a or ap is None or bp is None:raise ValueError('Illegal tree interchange')
        al=ap.left is a;bl=bp.left is b
        if al:ap.left=b
        else:ap.right=b
        if bl:bp.left=a
        else:bp.right=a
        a.parent,b.parent=bp,ap;a.order,b.order=b.order,a.order
    def expand(self,symbol):
        q=self.nyt;self.remove(q)
        q.left=Node(q.order-2,parent=q);q.right=Node(q.order-1,symbol,q)
        self.nyt=q.left;self.leaves[symbol]=q.right;self.nodes.extend((q.left,q.right))
        self.add(q);self.add(q.left);self.add(q.right)
        return q.right
    def update(self,symbol):
        if self.method=='fgk':
            q=self.leaves.get(symbol)
            if q is None:q=self.expand(symbol)
            while q is not None:
                leader=max(self.blocks[q.weight],key=lambda x:x.order)
                if leader is not q and leader is not q.parent:self.swap(q,leader)
                self.increment(q);q=q.parent
            return
        pending=None;q=self.leaves.get(symbol)
        if q is None:
            pending=self.expand(symbol);q=pending.parent
        else:
            leader=max(self.blocks[self.key(q)],key=lambda x:x.order);self.swap(q,leader)
            if q.parent is self.nyt.parent:pending=q;q=q.parent
        while q is not self.root:q=self.slide(q)
        self.increment(self.root)
        if pending is not None:self.slide(pending)
    def slide(self,q):
        was_leaf=q.leaf();old_parent=q.parent
        target=(q.weight,False) if was_leaf else (q.weight+1,True)
        following=sorted((x for x in self.blocks.get(target,()) if x.order>q.order),key=lambda x:x.order)
        for x in following:self.swap(q,x)
        self.increment(q)
        return q.parent if was_leaf else old_parent
    def code(self,node):
        bits=0;length=0
        while node.parent:
            if node.parent.right is node:bits|=1<<length
            length+=1;node=node.parent
        return bits,length
    def check(self,counts):
        ordered=sorted(self.nodes,key=lambda x:x.order)
        assert len({x.order for x in ordered})==len(ordered)
        assert self.root.weight==sum(counts)
        assert [x.weight for x in ordered]==sorted(x.weight for x in ordered)
        for x in ordered:
            assert x in self.blocks[self.key(x)]
            if not x.leaf():
                assert x.left.parent is x and x.right.parent is x
                assert x.weight==x.left.weight+x.right.weight
                assert x.left.order+1==x.right.order and x.order>x.right.order
        if self.method=='vitter':
            assert [(x.weight,not x.leaf()) for x in ordered]==sorted((x.weight,not x.leaf()) for x in ordered)
        # The weighted path length must be optimal for seen symbols + zero NYT.
        weights=[x.weight for x in ordered if x.leaf()]
        import heapq
        heapq.heapify(weights);opt=0
        while len(weights)>1:
            w=heapq.heappop(weights)+heapq.heappop(weights);opt+=w;heapq.heappush(weights,w)
        assert sum(x.weight*self.code(x)[1] for x in ordered if x.leaf())==opt

def encode(data,method='fgk',audit=False):
    tree=Tree(method);w=BitWriter();counts=[0]*256
    for value in data:
        node=tree.leaves.get(value);w.write(*tree.code(node if node is not None else tree.nyt))
        if node is None:w.write(value,8)
        tree.update(value)
        if audit:counts[value]+=1;tree.check(counts)
    return w.finish()
def decode(data,n,method='fgk'):
    tree=Tree(method);r=BitReader(data);out=bytearray()
    for _ in range(n):
        node=tree.root
        while not node.leaf():node=node.right if r.read(1) else node.left
        value=r.read(8) if node is tree.nyt else node.symbol
        if node is tree.nyt and value in tree.leaves:raise ValueError('Noncanonical escape')
        out.append(value);tree.update(value)
    r.finish();return bytes(out)
