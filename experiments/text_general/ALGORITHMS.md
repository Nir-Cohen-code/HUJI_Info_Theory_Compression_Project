# What the text/general experiments actually do

These experiments compare existing compression implementations and a small,
explicit selection rule. They do not claim that we implemented DEFLATE, bzip2,
LZMA2, or Brotli. Measured decisions belong in the results report; this document
explains the mechanisms, fixed settings, and reasons for each comparison.

The [course guidelines](../../compression_project_guidelines.pdf) require knowing
every algorithmic detail, including why it is used. The explanations below are a
study map, not proof that reading a summary satisfies that requirement. Before
choosing a final algorithm, trace its encoder and decoder on examples and study
the relevant format specification and implementation. The PDF does not explicitly
ban compression libraries, but using a library does not remove this responsibility.

## One output contract for every method

For input bytes `X`, each experimental method returns:

```text
Y = one-byte method tag || complete method payload
```

The tag identifies a fixed decoder and its parameters. It is part of the measured
compressed length. Tags are internal experiment format identifiers, not standard
file signatures. An encoder quality level can affect the output without being
needed by the decoder; raw LZMA2's dictionary/filter settings do need an agreed
mapping. All choices that vary by file must be represented by its tag or payload.
The decoder receives neither the source filename nor the original bytes.

The exact settings and decoder dispatch are in [methods.py](methods.py):

- `0`: Store; `1`: DEFLATE 6; `2`: DEFLATE 9; `3`: bzip2 level 9.
- `4`: raw LZMA2 preset 3/1 MiB; `5`: raw LZMA2 preset 6/1 MiB.
- `6`: raw LZMA2 preset 6/8 MiB; `7`: XZ LZMA2 preset 6/1 MiB/CRC64.
- `8`, `9`, `10`: Brotli qualities 5, 9, 11, respectively, generic mode, `lgwin=20`.
- `11`, `12`: delta distance 1 or 4, respectively, then preset-6/1 MiB LZMA2.

For a nonempty input of `N` bytes and payload of `P` bytes:

```text
encoded_bytes = 1 + P
compressed_ratio = (1 + P) / N        # smaller is better
saving_fraction = 1 - compressed_ratio
bits_per_input_byte = 8 * compressed_ratio
tag_cost_in_ratio = 1 / N
```

Empty inputs have a byte length but no meaningful compression ratio. A one-byte
tag is approximately 0.00152% of a 65,728-byte input; it is 100% of a one-byte
input. Tiny cases must therefore remain visible rather than disappearing inside
a large-file average. Losslessness means `decode(encode(X)) == X`, including empty
inputs, arbitrary byte values, and the exact 1 MiB upper limit.

## Store: the necessary control

Store emits its tag followed by `X` unchanged. It establishes the true cost of
declining compression and gives a selection encoder the bound `len(Y) <= N + 1`.
The decoder removes the tag. No assumption about text encoding is needed.
This is useful on tiny, already compressed, or effectively random input; it is not
evidence that such data can never be compressed by any algorithm.

## Raw DEFLATE, levels 6 and 9

DEFLATE replaces repeated substrings with `(length, backward distance)` references
into already decoded bytes. Its history window is at most 32 KiB. Remaining bytes
are literals. Huffman codes represent literals/lengths and distances; blocks can
use fixed tables, transmitted dynamic tables, or stored bytes. Copy references
can overlap their destination, allowing a short reference to reconstruct a run.
The decoder reads the block description, decodes symbols, and performs these
copies in order. The [DEFLATE specification](https://www.rfc-editor.org/rfc/rfc1951.html)
defines the code alphabets, extra bits, table descriptions, and bit packing.

Both experiments use raw DEFLATE, without a zlib/gzip wrapper, with the normal
32 KiB window and default strategy. Levels 6 and 9 change the encoder's search
effort, not the decoder format. The comparison asks whether extra matching work
buys enough bytes to keep level 9. It does not add a second compression pass.
See the [zlib manual](https://zlib.net/manual.html) for level and raw-stream options.

## bzip2, block-size level 9

This is a different model of text repetition, not an extra stage before LZMA2.
The reversible pipeline inside bzip2 is:

1. **Initial run-length encoding (RLE1).** Runs of one to three equal bytes are
   copied. Runs of four through 255 become four copies plus a count byte holding
   `run_length - 4`; longer runs are split. This limits repetitive input presented
   to the block sorter. The inverse expands the count after four equal bytes.
2. **Burrows-Wheeler transform (BWT).** Conceptually sort a block's cyclic rotations
   and emit their last column, plus the original row index. Similar following
   contexts bring preceding symbols together. This is a reversible reordering,
   not compression by itself; the row index makes reconstruction possible.
3. **Move to front (MTF).** Maintain an ordered list of the block's used symbols.
   Emit each symbol's current index and move it to the front. Repeated local
   symbols become zeros. The decoder performs the same list updates.
4. **Zero-run encoding (RLE2).** Replace runs of MTF zeros with RUNA/RUNB symbols.
   With weights `1, 2, 4, ...`, RUNA contributes one weight and RUNB contributes
   twice the weight. Their sum gives the run length; this is distinct from RLE1.
5. **Huffman coding.** Encode the resulting symbols using selected code tables.
   Table descriptions, selectors, symbol maps, the BWT index, and checksums travel
   in the bzip2 stream. Decoding reverses these stages in the opposite order.

The first run transform is visible in the upstream
[bzip2 source mirror](https://github.com/libarchive/bzip2/blob/master/bzlib.c);
MTF, zero runs, and Huffman table generation are in
[compress.c](https://github.com/libarchive/bzip2/blob/master/compress.c).
Level 9 selects a nominal 900,000-byte block budget, not nine arbitrary processing
passes. The experiment uses the complete bzip2 stream and counts its framing.
See the [bzip2 manual](https://sourceware.org/bzip2/manual/manual.html).

## Raw LZMA2: parsing, dictionary, and framing are separate questions

LZMA models input as literals and matches into a sliding dictionary. Recent match
distances have special representations. Context/state-dependent probabilities
encode decisions with a range coder: likely decisions consume fewer bits, and
encoder and decoder update the same probability state. The decoder reconstructs
literals and copies, so no external text dictionary is needed. LZMA2 packages
LZMA-coded data into chunks with control/reset information and supports
uncompressed chunks. These are intrinsic format components, not optional local
preprocessing. The [LZMA SDK and specification](https://www.7-zip.org/sdk.html)
are the starting point for studying states, probability updates, and range coding.

The comparisons hold unrelated choices fixed:

| Comparison | Controlled change | Question |
| --- | --- | --- |
| Preset 3 vs preset 6, raw, 1 MiB dictionary | Encoder search/parsing preset | Does additional work save useful bytes? |
| Preset 6, raw, 1 MiB vs 8 MiB dictionary | Dictionary allocation/history limit | Does excess capacity help these bounded inputs? |
| Preset 6, 1 MiB dictionary, raw vs XZ | Container and integrity framing | How much of the output is framing overhead? |

The 1 MiB dictionary can cover the full permitted input. An 8 MiB dictionary
cannot reveal references beyond the beginning of that input; any output/time
difference must be measured rather than attributed to useful extra history.
Presets 7–9 are omitted: they enlarge dictionaries beyond the task's useful
history range. The [XZ manual](https://www.tukaani.org/xz/man/xz.1.html) documents
the preset dictionary sizes and warns that larger-than-input dictionaries waste
memory. This is a reasoned exclusion, not a claim that those presets were tested.

Raw LZMA2 requires the decoder's filter chain/dictionary settings to be supplied
explicitly. Here the method tag supplies the agreed mapping. XZ stores filter
metadata and adds container structures and an integrity check; its default check
is CRC64. Count the entire XZ stream plus the experimental tag. Raw format removes
those container facilities, so a smaller result is not a new compression model.
See [Python's LZMA API](https://docs.python.org/3.12/library/lzma.html).

## Delta at distances 1 and 4, followed by the same LZMA2 baseline

Interpret each input byte as an integer in `0..255`; define `x[i] = 0` for `i < 0`.
For fixed distance `d`, the forward transform and its inverse are:

```text
y[i] = (x[i] - x[i-d]) mod 256
x[i] = (y[i] + x[i-d]) mod 256       # decode from left to right
```

The first `d` bytes are unchanged. Distance 1 tests correlation between adjacent
bytes; distance 4 tests a four-byte stride. Each result is then compressed with
the same preset-6, 1 MiB LZMA2 settings. Decoder order is LZMA2 first, delta inverse
second; the tag fixes the distance. No rounding or numerical interpretation occurs.

The motivation is narrow: predictable differences can be easier to encode than
the original values. Ordinary text need not have this property, and subtraction
can damage useful literal statistics or substring matches. These are ablations
of the proposed delta idea, not mandatory stages. Retain a delta path only if its
measured contribution justifies its time and extra decoder knowledge. The
[official delta documentation](https://tukaani.org/xz/xz-javadoc/org/tukaani/xz/DeltaOptions.html)
emphasizes data-dependent distance and bitmap/PCM examples.

## Brotli qualities 5, 9, and 11

All three use generic mode and `lgwin=20`. This keeps the window parameter fixed
near the 1 MiB input bound; the standard backward-distance limit is `2^20 - 16`.
Only encoder quality changes. The decoder reads the Brotli stream, not a quality
setting provided separately.

Brotli combines LZ77 copies and literals with Huffman coding, context-dependent
selection of literal/distance models, block structure, and a standardized static
dictionary with word transformations. Dictionary references can represent words
that never occurred earlier in this particular input. This can matter on text,
but it also creates a larger body of algorithmic machinery to understand.
It is not accurate to explain Brotli only as “LZ77 plus Huffman.” Its
[format specification](https://www.rfc-editor.org/rfc/rfc7932.html) covers the
contexts, dictionary, transforms, command symbols, and decoding process.

## Trying candidates and keeping the shortest

A candidate portfolio runs a fixed, explicitly listed set of encoders, including
Store, and returns the shortest complete tagged output. Ties follow a fixed order.
This uses no filename, file extension, guessed MIME type, or special sample rule.
The decoder reads one tag and invokes only that decoder; it does not rerun the
competition or need to know which other encoders were tried.

```text
length_portfolio(X) = min_m length_m(X)
encode_time_portfolio(X) ≈ sum_m encode_time_m(X) + selection overhead
decode_time_portfolio(X) = decode_time_of_the_selected_method(X)
```

The size formula is exact; the timing formula explains the work and is not a
substitute for measuring the actual portfolio. Adding a method must be evaluated
by its incremental bytes saved over the smaller portfolio, its added encoding
time, and the additional algorithm that every team member must explain. A method
that never changes the selected output contributes no compression benefit.

## Deliberate exclusions and interpretation limits

LLM compression is **deferred, not measured**. A predictive model can drive an
arithmetic coder, but the decoder needs matching probabilities, model/tokenizer,
and deterministic computation. Online learning additionally requires matching
updates during decoding. A usable experiment would need explicit model provision,
dependency, timing, and accounting rules; a payload-only number would hide those
requirements. [Language Modeling Is Compression](https://arxiv.org/html/2309.10668v1)
distinguishes payload rates from rates that also account for the model.

No arbitrary stack of text normalization, byte shuffling, repeated compression,
or file-specific replacements is added. Any future transform needs a reversible
definition and a paired ablation against the same baseline. None of these methods
changes line endings, Unicode normalization, whitespace, or capitalization.
Results from library versions on this machine establish measured behavior here;
they do not prove a speed bound on every laptop or replace an algorithm explanation.
