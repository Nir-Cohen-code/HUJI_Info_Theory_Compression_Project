# Worked example: every token, code, and header byte

This uses the **illustrative `lz_huff` baseline**, not the hour run's selected
configuration. The input is deliberately tiny so the entire chain is visible.
All sizes and bit strings below are computed by [worked_example.py](worked_example.py)
and checked against the native encoder and decoder. No source corpus is used.

Input: `b'abcabcabc '` — **10 bytes**, including the final space.

## 1. Parse literals and a backward match

The tokens are `97, 98, 99, (length=6, distance=3), 32`.

| Input offset | Token | Bytes consumed |
| ---: | --- | ---: |
| 0 | literal 97 ('a') | 1 |
| 1 | literal 98 ('b') | 1 |
| 2 | literal 99 ('c') | 1 |
| 3 | copy length 6, distance 3 | 6 |
| 9 | literal 32 (' ') | 1 |

The output first becomes `abc`. The match then appends `abcabc`:

| Copy step | Read output index | Append at index | Byte | Reads a byte produced by this match? |
| ---: | ---: | ---: | --- | --- |
| 0 | 0 | 3 | 'a' | no |
| 1 | 1 | 4 | 'b' | no |
| 2 | 2 | 5 | 'c' | no |
| 3 | 3 | 6 | 'a' | yes |
| 4 | 4 | 7 | 'b' | yes |
| 5 | 5 | 8 | 'c' | yes |

After the final literal space, the reconstructed input is exact.

## 2. Count symbols and construct canonical codes

Only used symbols are shown. Unused symbols have code length zero.
Token symbol 0 means literal; token symbol 4 means match length 6.
Distance 3 is slot 1 plus the one-bit remainder 1.

| Book | Symbol / meaning | Count | Code length | Canonical bits |
| --- | --- | ---: | ---: | --- |
| token | 0: literal | 4 | 1 | `0` |
| token | 4: match length 6 | 1 | 1 | `1` |
| literal | 32: ' ' | 1 | 2 | `00` |
| literal | 97: 'a' | 1 | 2 | `01` |
| literal | 98: 'b' | 1 | 2 | `10` |
| literal | 99: 'c' | 1 | 2 | `11` |
| distance | 1: distance slot 1 | 1 | 1 | `0` |

## 3. Write the token bits and complete framing

| Input offset | Fields in order | Concatenated bits |
| ---: | --- | --- |
| 0 | token: literal: `0`; literal byte: `01` | `001` |
| 1 | token: literal: `0`; literal byte: `10` | `010` |
| 2 | token: literal: `0`; literal byte: `11` | `011` |
| 3 | token: match length: `1`; distance slot: `0`; distance low bits: `1` | `101` |
| 9 | token: literal: `0`; literal byte: `00` | `000` |

The body has **15 data bits** and **1 zero padding bits**:
`001010011101000` → hexadecimal `29d0`.

Flags are `0x17` (compressed, LZ tokens, Huffman, compact tables). The original-length varint is `0a`.
The decoder knows each alphabet size from the format, so the code-length tables need no extra size fields.

| Header component | Bytes | Hexadecimal bytes |
| --- | ---: | --- |
| Flags | 1 | `17` |
| Original length | 1 | `0a` |
| token code-length table | 7 | `0100030100fc01` |
| distance code-length table | 5 | `0001010012` |
| literal code-length table | 11 | `0020020040020202009c01` |
| **Complete native header** | **25** | `170a0100030100fc0100010100120020020040020202009c01` |

The decoder reads these tables, reconstructs canonical codes, decodes the fields
shown above, and copies earlier output bytes. The original-length field stops
decoding after the final space; only zero padding remains.

## 4. Count complete outputs before choosing

| Representation | Header bytes | Body bytes, including padding | Total bytes |
| --- | ---: | ---: | ---: |
| Native LZ + Huffman | 25 | 2 | **27** |
| Native literal-only Huffman | 13 | 3 | **16** |
| Raw storage | 1 | 10 | **11** |
| Returned LZ + Huffman with raw fallback | 1 | 10 | **11** |

Every representation was decoded and compared byte-for-byte with the input.
Here raw storage wins. A match can reduce body bits while the transmitted models make the whole file larger.
This is why the experiment records native header/body sizes and tests raw fallback.
One tiny example explains the mechanism; the recorded matrix determines which features are useful on the actual workloads.
