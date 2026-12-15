# Compression benchmark data

Public benchmark files collected on **2026-12-14** for the HUJI lossless
compression project. Start with `project/` for inputs within the assignment's
size limit, or `sample_size/` for inputs matching the supplied samples' size.

The collection contains **54 original files** (582,286,121 bytes), **590 project
inputs**, and **120 sample-sized inputs**. Original and derived files deliberately
overlap; these are 54 downloaded files plus 710 local test inputs, not 764
independent downloaded benchmarks.

Total local storage is approximately **1.36 GB**, including retained download
archives and the derived inputs.

| Directory | Contents |
| --- | --- |
| `originals/` | Unmodified files extracted from the upstream archives; many exceed the assignment's limit. |
| `project/` | All original bytes, split where necessary into inputs of at most 1,048,576 bytes. |
| `sample_size/` | 65,728-byte slices from the beginning, middle, and end of eligible originals. |
| `archives/` | Original ZIP/GZIP downloads, retained for offline reproduction. |
| `sources.json` | Download URLs, source pages, archive SHA-256 pins, expected names/sizes, and published MD5 values where available. |
| `manifest.csv` | Every original and derivative, with size, SHA-256, source file, byte offset, and source URLs. |

## Included collections

| Folder | Original files | Original bytes | Data types |
| --- | ---: | ---: | --- |
| `canterbury` | 11 | 2,810,784 | Literature, code, HTML, spreadsheet, fax, executable |
| `calgary` | 18 | 3,251,493 | Text, code, object files, geophysical data, fax |
| `artificial` | 4 | 300,001 | One-byte input, repeated symbol/alphabet, random text |
| `large` | 3 | 11,159,482 | E. coli DNA, Bible, world factbook |
| `misc` | 1 | 1,000,000 | Digits of pi |
| `silesia` | 12 | 211,938,580 | Text, binaries, databases, medical images, PDF, XML |
| `enwik8` | 1 | 100,000,000 | Wikipedia XML |
| `text8` | 1 | 100,000,000 | Normalized Wikipedia text |
| `pizzachili_pitches` | 1 | 52,428,800 | MIDI pitch bytes |
| `pizzachili_proteins` | 1 | 52,428,800 | Protein sequences |
| `pizzachili_world_leaders` | 1 | 46,968,181 | Repetitive historical documents |

Sources: [Canterbury and Calgary](https://corpus.canterbury.ac.nz/descriptions/),
[Silesia](https://sun.aei.polsl.pl/~sdeor/index.php?page=silesia),
[enwik8 and text8](https://www.mattmahoney.net/dc/textdata.html),
Pizza & Chili [pitches](https://pizzachili.dcc.uchile.cl/texts/music/),
[proteins](https://pizzachili.dcc.uchile.cl/texts/protein/), and
[repetitive collections](https://pizzachili.dcc.uchile.cl/real-stats.html).

The downloaded Calgary ZIP includes `paper3`, `paper4`, `paper5`, and `paper6`.
Exclude these four when reporting the standard 14-file Calgary benchmark.
`calgary/pic` and `canterbury/ptt5` contain identical bytes; preserve their corpus
names, but do not treat them as independent examples when making a combined score.

## How the project inputs were made

Original files of at most 1 MiB are copied unchanged into `project/`. Larger files
are split into consecutive 1 MiB blocks, with any shorter tail preserved. For
example, `project/enwik8/enwik8.part0000.bin` contains bytes 0 through 1,048,575.
Concatenating a source's project blocks in order reproduces the complete original.

For each original of length `N >= 65_728`, `sample_size/` contains exactly
65,728 bytes starting at offsets `0`, `(N - 65_728) // 2`, and `N - 65_728`.
Repeated offsets are emitted only once. Filenames and the manifest record those
offsets. Slices may overlap and repetitive sources can yield identical contents.
These are raw byte slices: no decoding, line-ending conversion, or padding occurs.

Derived chunks and slices are local test workloads. Their compressed lengths are
not directly comparable to published results for whole benchmark files. Report
per-file results or identify your precise subset. In particular, the Canterbury
Artificial, Large, and Miscellaneous collections should not be given an
unqualified overall benchmark average.

## Relation to the assignment

[The guidelines](../../compression_project_guidelines.pdf) require exact lossless
reconstruction for every input from 0 through **2^20 bytes**, and encoding and
decoding of a roughly 66 KB file within **5 seconds** on a modern laptop. The
four existing course samples are each **65,728 bytes** and remain in
`../Sample files for publish/`.

Use these extra files for development; the submission still reports the compressed
byte lengths of `Samp1.bin` through `Samp4.bin` in that order. Verify byte-for-byte
round trips and include all decoder-required metadata in the encoded bytes.
The decoder must work in a fresh Python process using only those encoded bytes.
Downloaded corpora do not cover every possible input: also check empty inputs and
other boundary cases when implementing the codec.

## Reproduce and verify

Run from the repository root with Python 3.9+ (standard library only):

```bash
# Re-download missing archives and extract originals, checking pinned hashes.
python3 scripts/fetch_benchmarks.py

# Or extract and verify using the archives already on disk, without network.
python3 scripts/fetch_benchmarks.py --offline

# Create the project inputs, sample-sized slices, and manifest.
python3 scripts/prepare_benchmarks.py

# Verify hashes, sizes, provenance, slice bytes, and complete input coverage.
python3 scripts/prepare_benchmarks.py --verify
```

Scripts accept identical existing files and refuse to overwrite conflicting ones.
The downloaded archives, original files and derived inputs are versioned on the
`benchmarks/downloaded-datasets` branch, together with the catalog, manifest and
reproduction scripts. `.gitattributes` preserves corpus bytes without line-ending
conversion. The `experiments/text-general-tests` branch builds on that dataset
branch and adds the experiment code, recorded results and presentation. No downloaded executable is
run; binary files are compression input data.

The source collections have differing original-source rights; the landing pages
do not state a single common license for all files. Public download availability
does not make them public domain. Retain source attribution and applicable terms
when redistributing, including for Wikipedia-derived data.
