"""Named, paired experiments. Register additions before measuring them."""
VARIANTS={}
def add(id,parent,question,**spec):VARIANTS[id]={'parent':parent,'question':question,'spec':spec}
add('B00',None,'Frozen lazy LZ + Huffman baseline',family='lz')
add('L01','B00','Deeper search with lazy parsing',family='lz',chain=128)
add('L02','B00','Larger history with lazy parsing',family='lz',window=131072)
add('L03','L01','Larger history with deeper lazy search',family='lz',chain=128,window=131072)
for order in range(5):add('C0'+str(order),'C0'+str(order-1) if order else 'B00','Increment byte context order, with escape and exclusion',family='context',coder='ppm'+str(order))
for i,stride in enumerate([1,2,4,256]):
 for order in [1,2]:add(f'D{i}{order}','C02','Byte predictor before identical order-2 context coding',family='delta',stride=stride,order=order,coder='ppm2')
for unit in [2,4]:add(f'U0{unit}','C02','Group byte lanes before identical context coding',family='shuffle',unit=unit,coder='ppm2')
for order in range(5):add(f'A0{order}','A00' if order else 'B00','PCM finite-difference order with fixed Huffman residual coder',family='pcm',order=order,coder='huff')
for stereo in [1,2]:add(f'A1{stereo}','A02','Stereo decorrelation at predictor order 2',family='pcm',order=2,stereo=stereo,coder='huff')
for coder,id in [('rice','A20'),('ppm1','A21')]:add(id,'A02','Residual coding at same PCM order 2',family='pcm',order=2,coder=coder)
for pred in range(4):add(f'I0{pred}','I00' if pred else 'B00','Spatial predictor with identical residual coding',family='image',predictor=pred,coder='huff')
for color in [1,2]:add(f'I1{color}','I03','Reversible color change at same spatial predictor',family='image',predictor=3,color=color,coder='huff')
add('I20','I03','Adaptive context coding of same spatial residuals',family='image',predictor=3,coder='ppm1')
for mode in range(5):add(f'V0{mode}','V00' if mode==1 else 'V01' if mode in (2,3) else 'V03' if mode==4 else 'B00','Spatial/temporal choice, bounded motion, or frame reset; same residual coder',family='video',mode=mode,coder='huff')
# Explicit removals from known baseline; new selected-feature removals registered later.
for name,kw in [('K_lazy',{'lazy':False}),('K_search',{'chain':8}),('K_history',{'window':8192}),('K_header',{'compact':False}),('K_entropy',{'entropy':False}),('K_matches',{'lz':False})]:add(name,'B00','Remove a retained baseline feature',family='lz',**kw)

# Added after initial pilot: order 4 improved text, so test further context
# and isolate escape-probability estimation. Register before measuring.
add('C05','C04','Longer byte context, order 5',family='context',coder='ppm5')
add('C06','C05','Longer byte context, order 6',family='context',coder='ppm6')
add('C14','C04','Escape frequency one versus distinct-symbol count',family='context',coder='ppm4e')
add('C16','C06','Escape frequency one at order 6',family='context',coder='ppm6e')

add('P01','C01','Bit-plane grouping before same order-1 coder',family='bitplanes',coder='ppm1')
add('P00','K_matches','Bit-plane grouping before same Huffman coder',family='bitplanes',coder='huff')
add('W00','K_matches','Block sorting + MTF + zero runs before Huffman',family='bwt',coder='huff')
add('W01','W00','Context coding of identical block-sorted symbols',family='bwt',coder='ppm1')
add('W02','W01','Remove zero-run representation',family='bwt',coder='ppm1',rle=False)
add('W03','W02','Remove move-to-front representation',family='bwt',coder='ppm1',rle=False,mtf=False)
add('W04','W01','Half-size block',family='bwt',coder='ppm1',block=32768)
