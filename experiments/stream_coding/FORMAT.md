# Separate-stream codec: exact format and byte accounting

This specifies the frozen [stream_codec.py](stream_codec.py) implementation
used by the new matrix. It extends the prior handwritten codec with separate
field streams, alternative entropy coders, and controlled model/header options.
It calls no external compression library. The earlier experiment and its
runtime files remain unchanged.

## Encoder and decoder

```mermaid
flowchart LR
    I[Original bytes] --> P[Unchanged selected LZ77 parser]
    P --> L[Reversible field layout]
    L --> B[Optional low-bit position planes]
    B --> E[Encode each stream and record its method/model/count]
    E --> H[Build internal header]
    H --> C[Optional Huffman coding of the complete internal header]
    C --> F[Outer frame plus ordered payloads]
    E --> F
    I --> R[Raw tag plus original bytes]
    F --> S[Choose shorter complete output]
    R --> S
    S --> D[Read frame and reconstruct internal header]
    D --> X[Decode each stream using its explicit method]
    X --> J[Merge planes and reconstruct tokens]
    J --> O[Copy literals and LZ references to recover input]
```

The fixed parser uses a 32 KiB window, at most 32 hash-chain probes, lazy
lookahead, and match lengths 3–258. Every layout starts from that same parse.
Search settings are encoder decisions; they are not decoder parameters.
The [layout specification](LAYOUTS.md) gives all symbol mappings, stream order,
count relationships, and flat/position-bit reconstruction rules.

## Raw and native frames

Inputs are byte strings with length from zero through 1,048,576. Raw storage is
exactly `0x00 || original_bytes`. The encoder always constructs the native
candidate, then returns raw when native size is greater than or equal to
`original_size + 1`. Thus the raw tag counts, ties choose raw, and full encoding
latency includes producing the candidate even when it loses.

The new native frame is:

| Field | Encoding |
| --- | --- |
| Frame tag | One byte: `0x80` for a plain internal header; `0x81` for a Huffman-coded internal header. |
| Original byte count | Unsigned varint. |
| Internal header **wire** byte count | Unsigned varint. |
| Internal header on the wire | Exactly the preceding number of bytes. |
| Stream payloads | Concatenated in the layout's fixed descriptor order. Their lengths are in the internal header. |

All varints use unsigned base 128, low seven-bit groups first. The high bit
means another group follows. Values fit 64 bits; decoding rejects truncated,
oversized, or noncanonical encodings. Bit-coded payloads use most-significant
bit first within each byte, except rANS's explicitly little-endian state.

There are no filenames, training artifacts, external dictionaries, or result
files needed by the decoder. The decoder also accepts the previous format by
passing tags other than `0x80`/`0x81` to its unchanged decoder; unknown old flags
are rejected there. The matrix's `legacy_selected` control uses that original
format and selected parser/Huffman settings.

## Plain internal header

Its first byte packs the following fields:

| Bits | Meaning |
| --- | --- |
| 0–1 | Layout: 0=`combined`, 1=`split`, 2=`sequence`; 3 is invalid. |
| 2 | Low-bit layout: 0=flat, 1=significance planes. |
| 3 | Model-vector representation: 0=`rle`, 1=`gamma`. |
| 4–7 | Must be zero. |

For **every** stream in the known layout order, append:

1. one method-ID byte;
2. decoded symbol count as a varint;
3. model byte count as a varint;
4. payload byte count as a varint;
5. exactly that many model bytes.

All descriptors and models occur in the header; all payloads occur after the
header. The layout determines stream names and alphabet sizes, so they are not
stored as strings. Empty streams still have descriptors. Whether an empty
stream also costs model/state bytes depends on its selected coder; these costs
are measured rather than silently skipped.

The symbol count is required for entropy decoding. Layout consistency checks
then verify, for example, that the sequence layout has exactly one more literal
run than matches, that slot widths consume all remainder bits, and that all
literal/match fields are used. A coder's terminal state does not replace those
count and framing checks.

## Stream coding methods

| Wire ID | Method | Serialized model | Payload rules |
| ---: | --- | --- | --- |
| 0 | `raw` | None; model length must be zero. | Fixed `ceil(log2(alphabet))` bits per symbol, then at most seven zero padding bits. |
| 1 | `huffman` | One canonical code length per alphabet symbol, using the chosen vector representation. | MSB-first canonical codes, then at most seven zero padding bits. |
| 2 | `arithmetic` | Integer frequencies, total 4096 for a nonempty model. | Static 32-bit integer arithmetic coding with explicit finalization/guard bits. |
| 3 | `rans` | The same normalized-frequency family as arithmetic. | Four-byte little-endian state followed by byte-renormalization data. |
| 4 | `adaptive0` | None; model length must be zero. | Arithmetic coding with a synchronized implicit global model. |
| 5 | `adaptive16` | None; model length must be zero. | Arithmetic coding with a synchronized global/previous-symbol-context model. |

For raw streams, alphabets of size 2, 20/21, 256, and 257 require respectively
1, 5, 8, and 9 bits per symbol. Values outside the alphabet are rejected when
the fields are reconstructed. A raw low-bit stream therefore costs one bit
per symbol plus alignment; it does not mean the entire file was stored raw.

Huffman construction and canonical assignment reuse the previously verified
handwritten implementation. Unused symbols have length zero, one used symbol
has a one-bit code, and an empty model is all zero. All-zero length vectors
are still represented in the header when Huffman is the explicit stream method.
Raw and Huffman empty payloads contain zero bytes.

### Static arithmetic and rANS models

Both static coders receive the same deterministic normalized frequencies from
[probability.py](probability.py). Reserve one unit for each observed symbol;
distribute the remaining `4096 − used_symbols` proportionally to its original
count; allocate remaining units by descending integer remainder, breaking ties
by lower symbol index. Unobserved symbols stay zero. An entirely empty model
stays all zero. The transmitted frequency vector and fixed alphabet order
determine the cumulative table without an additional serialized CDF.

Static arithmetic uses an inclusive 32-bit interval and E1/E2/E3
renormalization. A nonempty stream includes the final interval choice, pending
complement bits, 30 actual zero guard bits, and final zero alignment. Its
decoder reads only supplied bits, checks the final canonical interval point,
and rejects unused whole bytes. Empty input has an empty arithmetic payload;
a nonempty singleton stream still costs four payload bytes. Details and the
reconstruction argument are in [ARITHMETIC.md](ARITHMETIC.md).

The rANS coder processes symbols backwards while emitting renormalization
bytes, then stores its final state first and reverses the emitted-byte order
for forward decoding. With total 4096 and lower normalization bound `2^23`,
decoding must consume the exact payload and return to state `2^23`. Every rANS
stream, **including an empty stream**, contains its four-byte state. There is
no bit padding. Details and equations are in [RANS.md](RANS.md).

### Two fixed adaptive literal controls

These are two explicit initial experiments, not members of the default
per-stream automatic menu. Both keep the other combined-layout streams on
their original configured coders and replace literal coding only.

`adaptive0` starts global observation counts at zero and codes with frequency
`G[s]+1`. `adaptive16` additionally selects one of 16 buckets using the previous
**symbol in that literal stream**, initially zero:
`context = min(15, previous*16//alphabet)`. For a 256-byte alphabet this is the
previous literal's high nibble. It is not the immediately previous reconstructed
byte across an LZ match. Its frequency is `4*L[context][s] + G[s] + 1`.

Before each symbol, if the selected total exceeds 32768, halve every raw global
and local count by integer division, repeating until the total fits. Code the
symbol, then update counts and the previous-symbol state. Encoder and decoder
perform identical updates, so no learned frequency vector is transmitted.
Fenwick trees speed cumulative queries without changing the model. Payload
finalization follows the same explicit arithmetic convention. The complete
definition and independent model checks are in [ADAPTIVE.md](ADAPTIVE.md).

## Two representations of a model vector

Huffman lengths and static normalized frequencies share
[model_headers.py](model_headers.py). The alphabet length is already known.
Every positive value is represented individually; maximal runs of zeros use
an explicit run representation.

- **RLE/varint:** a positive value is an unsigned varint. A zero run is a
  zero varint followed by a positive varint run length.
- **RLE/gamma:** emit a one-bit marker. Marker one is followed by a positive
  value's gamma code; marker zero is followed by a positive zero-run length's
  gamma code. For integer `v>=1`, gamma coding writes `bit_length(v)−1` zeros
  followed by the complete binary value. Each whole model vector is padded to
  a byte with zeros.

The decoder expands exactly the known alphabet size and rejects unused model
bytes, bad zero runs, oversized values, and nonzero/excess padding. Changing
these representations leaves the integer model and its stream payload
unchanged; it changes model bytes and possibly enclosing length-varint sizes.
Adaptive and raw streams bypass vector serialization entirely.

## Optional Huffman coding of the whole header

For tag `0x81`, construct the plain internal header first, then Huffman-code
its **bytes** under one additional 256-symbol static model. The header's wire
representation is:

```
varint(uncompressed_header_byte_count)
varint(header_code_length_table_byte_count)
compact_header_code_length_table
Huffman_coded_header_bytes_and_zero_padding
```

The code-length table here always uses the old compact zero-run representation,
regardless of the internal model-vector style flag. This is one specified
additional layer, not recursive compression until a result improves. The outer
frame's header-wire byte count delimits the whole representation. Decoding
recovers the exact internal header before interpreting any stream descriptors.
Both compressed and recovered internal header sizes are bounded by 65,536.

This option can exploit repetition across stream descriptors and model vectors,
but its own byte-frequency table, size fields, and padding must also be counted.
Only a measured with/without comparison can establish a net gain.

## Optional per-stream coder selection

The encoder's default automatic menu is exactly `raw`, `huffman`, `arithmetic`,
and `rans`. For each stream it constructs every permitted candidate and minimizes:

```
model bytes + raw descriptor bytes + payload bytes
```

Ties prefer the lower wire method ID. The chosen method ID is already part of
the descriptor, so the decoder does not need the attempted menu. Overrides
can explicitly fix individual stream methods for comparisons. The experiment
records every attempted local cost, not just the winning payload.

Every attempted encode counts toward measured encoding time. This is a local
size heuristic: if the entire internal header is subsequently compressed, a
locally smaller raw model/descriptor can change global header statistics. The
rule does **not** promise the globally shortest complete frame. Menu-removal
ablations test whether an additional coder is worth its implementation and
runtime cost at the selected settings.

## Exact accounting in the experiment

For a new native frame, let `P` be its outer prefix, `Hraw` its plain internal
header, `Hwire` the transmitted internal header, and `Bi` each stream payload.

```
native_header_bytes = len(P) + len(Hwire)
native_body_bytes   = sum(len(Bi))
native_bytes        = native_header_bytes + native_body_bytes

header_raw_bytes             = len(Hraw)
model_raw_bytes              = sum(raw packed model bytes)
header_structure_raw_bytes   = 1 + sum(raw stream descriptor bytes)
header_raw_bytes             = model_raw_bytes + header_structure_raw_bytes
```

The extra one is the internal layout/style flags byte. Each raw descriptor
contains method ID, symbol count, model length, and payload length. The outer
prefix is accounted for separately as `outer_framing_bytes`.

**When the whole header is compressed, per-stream raw model and framing sizes
are not individually attributable wire sizes.** The reporter leaves their
individual wire-cost fields blank and reports the actual complete header cost.
Do not add the raw model total to that transmitted header: it would count the
same information twice. A raw-header inventory remains useful for explaining
why the header changes.

Per-component `payload_bytes` already includes arithmetic finalization/guard
bits or the four-byte rANS state. Raw/Huffman `exact_data_bits` excludes final
byte padding, allowing that padding to be calculated exactly. For arithmetic,
rANS, and adaptive methods this field is absent; the report does not invent a
separate exact data-bit count. Gamma-model padding and the optional outer
header's own model/padding are included in their byte lengths.

When raw fallback wins, returned header/body sizes are one byte and the
original byte count. Native statistics continue to describe the attempted
compressed frame. The legacy control's `header_raw_bytes` includes its original
tag and length; it has no separate new-format outer prefix or component rows.
The report marks this distinction explicitly.

## Checks and limits

The decoder bounds the original size, header extents, stream counts, model
values, and coder states; it rejects unused header/payload bytes. It reconstructs
low-bit fields from the slots, joins fields with exact consumption, verifies
legal backward references, and requires the final reconstructed length to equal
the transmitted original byte count. Worker checks compare the actual bytes,
including native frames that lose to raw fallback; first successful pairs also
use a fresh decoder process receiving only encoded stdin.

These checks and the coder arguments explain losslessness and test finite
implementation cases. They are not a checksum, an exhaustive test of every
possible input, or a speed guarantee on every computer. Some changed bytes can
describe another valid frame. Comparative evidence must come from the recorded
complete-output, timing, and paired-ablation tables, not from the format alone.
