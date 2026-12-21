# Put this file next to encode.py, decode.py and Samp1.bin ... Samp4.bin
# Then run:  python check.py
import time
from encode import encode
from decode import decode

lengths = []
for i in (1, 2, 3, 4):
    data = open(f"Samp{i}.bin", "rb").read()

    t0 = time.perf_counter()
    packed = encode(data)
    t1 = time.perf_counter()
    restored = decode(packed)
    t2 = time.perf_counter()

    result = "OK" if restored == data else "WRONG!"
    print(f"Samp{i}: {len(data)} -> {len(packed)} bytes   "
          f"encode {t1 - t0:.2f}s   decode {t2 - t1:.2f}s   "
          f"both {t2 - t0:.2f}s   {result}")
    lengths.append(len(packed))

print("Total:", sum(lengths), "bytes")
print("lengths.txt should say:", ",".join(map(str, lengths)))
