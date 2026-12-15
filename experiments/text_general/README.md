# Textual/general compression: measured decisions

**Use `candidate.encode` for the text path: raw fallback + Brotli quality 11.**
It compresses the complete input once, compares that stream with stored bytes,
and returns the shorter one. One byte identifies the decoding method. No delta
filter, file-type detector, MAT-header stripping, or other preprocessing is used.

`candidate.encode_general` optionally also tries raw LZMA2 with a 1 MiB
dictionary. That branch saved **0 bytes on the held-out text cohort** and
**2,727 bytes (1.65%) on held-out general controls**. Keep it as a general-case
option; it does not earn its complexity in the textual path.

These are measured **library-based candidates**, using C-backed implementations.
They are not handwritten implementations of Brotli/LZMA2. The course's requirement
to understand the entire algorithm still applies. [ALGORITHMS.md](ALGORITHMS.md)
explains the reversible stages, exact parameters, stream tags, and underlying
algorithms, with primary references. It also distinguishes the components inside
an established codec from the additional stages tested here.

## The comparison that matters

This table uses the fixed **held-out non-stress cohort**: 16 text files totaling
996,615 bytes and 8 general files totaling 481,600 bytes. Entries are complete
encoded byte counts, including the method tag. Lower is better. Stress inputs,
edge cases, and course targets are reported separately so they do not dominate
the text/general comparison.

| Method | Text bytes | Text size / original | General bytes | General size / original |
| --- | ---: | ---: | ---: | ---: |
| DEFLATE 6 | 307,744 | 30.88% | 204,618 | 42.49% |
| bzip2 9 | 269,162 | 27.01% | 168,286 | 34.94% |
| LZMA2 preset 3, 1 MiB | 299,998 | 30.10% | 176,093 | 36.56% |
| LZMA2 preset 6, 1 MiB | 284,166 | 28.51% | 162,870 | 33.82% |
| Brotli 5 | 299,278 | 30.03% | 197,948 | 41.10% |
| Brotli 9 | 294,933 | 29.59% | 195,996 | 40.70% |
| **Text path: Brotli 11 + raw fallback** | **262,175** | **26.31%** | 164,968 | 34.25% |
| Optional general selector: Brotli 11 + LZMA2 + raw | **262,175** | **26.31%** | **162,241** | **33.69%** |

The text path saves **73.69%** of the held-out text bytes. The general selector
chooses between complete encodings; it does not compress one codec's output with
another. Both attempted encoders count toward its runtime.

![Held-out compression and timing comparison](results/holdout_comparison.png)

## Course targets, kept out of selection

Every original course file is **65,728 bytes**. Diagnostics identify a 192-byte
MAT-file prefix and a 65,536-byte stored uint8 payload. Samp1 contains English
and Wikipedia-style markup. No payload-only preprocessing was performed: all
numbers below include the original MAT framing and the output method tag.

| Input | Text path bytes | Optional general bytes | General selector chooses |
| --- | ---: | ---: | --- |
| **Samp1.bin** | **16,921** | **16,921** | Brotli 11 |
| Samp2.bin | 25,112 | 24,007 | LZMA2 |
| Samp3.bin | 59,380 | 59,380 | Brotli 11 |
| Samp4.bin | 38,886 | 38,886 | Brotli 11 |

**Samp1 shrinks by 74.26%.** For reference, raw LZMA2 gave 19,304 bytes and
DEFLATE 6 gave 21,257 bytes on that same complete file. The course targets did
not determine any quality setting or filter. Delta-4 happens to give 59,120
bytes on Samp3, but that isolated result is not used to add a sample-specific
branch to the text/general candidate.

## Recorded ablations: what earned a place

Percent changes below compare **encoded sizes**, not original input sizes.
A positive change means the experimental addition made compression worse.
The full per-cohort table includes case wins, losses, and ties in
[ablations.csv](results/ablations.csv).

| Controlled change | Held-out text effect | Held-out general effect | Decision and reason |
| --- | ---: | ---: | --- |
| DEFLATE 6 → 9 | −0.44% | −0.50% | No material gain under the 1% gate; both remain comparison baselines. |
| LZMA2 fast → preset 6, same dictionary | −5.28% | −7.51% | Use preset 6 if the optional LZMA2 branch is retained. |
| LZMA2 dictionary 1 → 8 MiB | 0 bytes | 0 bytes | Remove the oversized dictionary. Inputs cannot use history beyond 1 MiB. |
| Raw LZMA2 → XZ, identical filters | +926 bytes | +458 bytes | Remove XZ framing for this byte-count task; raw decoding uses fixed known parameters. |
| Brotli quality 5 → 9 | −1.45% | −0.99% | Intermediate speed/size reference; superseded by quality 11 within the timing budget. |
| Brotli quality 9 → 11 | **−11.11%** | **−15.83%** | Keep quality 11; the size improvement is substantial. |
| Delta distance 1 → LZMA2, versus LZMA2 alone | **+23.05%** | **+29.63%** | Remove: subtraction destroys useful byte patterns on these cohorts. |
| Delta distance 4 → LZMA2, versus LZMA2 alone | **+83.57%** | **+26.32%** | Remove from the generic path. It wins one general case, but worsens the aggregate. |
| Add LZMA2 choice to text path | **0 bytes** | **−2,727 bytes / −1.65%** | Remove from text; optional for general files if the extra algorithm is worth learning. |
| Add raw fallback to Brotli 11 | Same main-cohort sizes | Same main-cohort sizes | Keep for tiny/incompressible inputs: a simple comparison bounds expansion to one byte. |

Raw fallback has concrete edge-case value: one input byte becomes 2 bytes instead
of 6; the 65,728-byte uniform-like input becomes 65,729 instead of 65,734; the
1 MiB uniform-like input becomes 1,048,577 instead of 1,048,585. Empty input
encodes as the single store tag. No rule assumes all files must compress.

XZ is a container around LZMA2, not an independent compression model. Its
checksums and framing have practical uses, but the assignment only requires
decoding the encoder's output exactly and charges every output byte. The raw
format here relies on the fixed tag-to-parameter agreement in the decoder.

**LLM compression was not measured.** It requires a specific reproducible model,
tokenizer, deterministic probability computation, and entropy coder on both
sides. This experiment does not establish that LLM compression has a worse ratio;
it leaves that substantially larger implementation/understanding task out of scope.

## Correctness and measured time

The four completed runs contain **990 file/method cases**, **2,970 timed
byte-for-byte round trips**, and **990 fresh-process decoder checks**, all passing.
Each case was encoded and decoded three times; every repetition produced the
same encoded bytes. The fresh decoder runs in an empty working directory and
receives only encoded stdin, with no original-file path or encoder state.

The standalone candidate additionally passed **76 boundary/property inputs on
both paths**, all **66 matrix inputs on both paths**, **284 fresh-process checks**,
and four API rejection checks. Every matrix output matched the recorded encoded
size **and SHA-256**, and every output respected the `input bytes + 1` expansion
bound. The candidate source hash matches the implementation timed in `text_only`.
These finite checks do not exhaust every possible input of length up to 1 MiB.

Measured on an **Intel Core Ultra 7 155H**, WSL2 Linux, Python 3.12.3,
Brotli 1.1.0, and zlib runtime 1.3. Per-run metadata records the full environment.
CLI XZ/bzip2 version strings are recorded as CLI versions, not as proof of which
library binaries Python loaded.

| Complete path | Samp1 median encode | Samp1 median decode | Worst observed encode + decode across 43 sample-sized inputs | Worst across 11 one-MiB stress inputs |
| --- | ---: | ---: | ---: | ---: |
| Text: Brotli 11 + raw | **62.89 ms** | **0.255 ms** | **142.82 ms** | 2,219.55 ms |
| Optional general selector (reference implementation) | 74.22 ms | 0.232 ms | 199.52 ms | 3,617.36 ms |

Both paths are well within the course's five-second sample-sized budget on this
machine. The general row measures the full reference selector including both
compression attempts. `candidate.encode_general` is separately checked for exact
agreement with those recorded streams. File I/O is excluded; fresh-process
startup plus decoding is separately recorded in the raw measurements. These
sequential runs were not CPU-isolated, so small timing differences are noisy;
compressed byte counts are exact.

## How the decision was made

The [protocol](protocol.json) and [dataset matrix](datasets.csv) were written
before compression measurements. There are 66 inputs: 33 development, 29 held-out,
and 4 course targets. They cover prose, markup, code, structured text, and general
binary controls. There are 43 inputs of 65,728 bytes, 12 smaller inputs, and 11
exact-1-MiB stress inputs. Empty, one-byte, all-byte-values, constant, periodic,
and uniform-like cases check boundaries and expansion.

Known source groups and identical hashes do not cross development/holdout splits.
`enwik8` and `text8` share one source group; duplicate fax files are not counted
as separate held-out sources. The matrix is curated, not a random population
sample; a 1% threshold here is a complexity policy, not statistical significance.

The primary score was the equal-weight average of text and general aggregate
size ratios on development non-stress inputs. An extra compressor had to improve
that score by at least 1%, while satisfying a conservative 5-second combined
encode/decode gate. At most two compressed branches were allowed. The selected
general portfolio was frozen in [selection.json](selection.json) before any
held-out/course compression measurement. Its **1.1635% development score gain**
must not be confused with a pooled-byte saving.

The later text-only run is an explicitly recorded **component-removal ablation**,
not a new independent holdout selection study. Removing LZMA2 costs only 400
development-text bytes (0.288%) and no held-out-text bytes. Its rationale and
configuration are recorded in [text_selection.json](text_selection.json); the
original frozen general experiment remains intact.

## Reading the evidence

| Artifact | What it answers |
| --- | --- |
| [matrix_bytes.csv](results/matrix_bytes.csv) | What did every method produce for each exact input? Filter by split, family, and size. |
| [cohorts.csv](results/cohorts.csv) | How do aggregate sizes and measured median/maximum times compare? |
| [ablations.csv](results/ablations.csv) | How much did a single controlled change help or hurt, and on how many files? |
| [datasets.csv](datasets.csv) | Which files were selected, why, at what sizes, with which source groups and hashes? |
| [input_diagnostics.csv](input_diagnostics.csv) | What are the byte distributions and verified course-file layouts? |
| `results/{development,validation,recommended,text_only}/` | Every trial, per-file measurement, environment, parameters, hashes, and exact code snapshots. |
| [candidate_checks.json](results/candidate_checks.json) | Boundary/property tests, fresh-process checks, and agreement of the small candidate with recorded streams. |
| [candidate.py](candidate.py) | The small candidate with only the retained text path and optional general branch. |
| [ALGORITHMS.md](ALGORITHMS.md) | What each algorithm actually does and what you must be able to explain. |

The historical CSV method name `recommended` means the **optional general
selector**. `text_only` is the simpler text candidate. `store` includes its one-byte
tag. Ratios are encoded/original bytes; smaller is better. Zero-length files have
no individual ratio. Timing summaries labeled "median of case medians" are not
throughput estimates or the latency of one average-sized file.

## Reproduce

Use Python 3.9+ and the packages in [requirements.txt](requirements.txt).
The run directories and frozen selection are intentionally immutable: reuse fails
rather than silently overwriting evidence. Use an isolated experiment copy to
rerun the full sequence without mixing old and new measurements. The setup below
copies code/configuration and shares the large input data read-only by convention;
none of the experiment scripts changes those corpus files.

```bash
# Run these setup commands from the original repository root.
experiment_copy=$(mktemp -d /tmp/huji-text-general-XXXXXX)
mkdir -p "$experiment_copy/experiments/text_general"
cp experiments/text_general/*.py experiments/text_general/protocol.json \
  experiments/text_general/datasets.csv experiments/text_general/text_selection.json \
  "$experiment_copy/experiments/text_general/"
ln -s "$(pwd)/data" "$experiment_copy/data"
cd "$experiment_copy"

python3 experiments/text_general/build_matrix.py
python3 experiments/text_general/inspect_inputs.py
python3 experiments/text_general/run_matrix.py --splits dev --run development
python3 experiments/text_general/freeze_selection.py
python3 experiments/text_general/run_matrix.py --splits holdout,course --run validation
python3 experiments/text_general/run_matrix.py --portfolio selection.json --run recommended
python3 experiments/text_general/run_matrix.py --portfolio text_selection.json \
  --portfolio-name text_only --implementation candidate_text --run text_only
python3 experiments/text_general/check_candidate.py
MPLCONFIGDIR="$experiment_copy/.mpl-cache" python3 experiments/text_general/summarize.py
```

Input downloads and chunk reproduction are documented in
[the benchmark README](../../data/benchmarks/README.md). The experiment records
single-machine behavior, not a guarantee on every laptop or on untested files.
Timings describe the installed C-backed libraries, not a future pure-Python
reimplementation. Brotli is an external dependency; the guidelines do not specify
that it will be installed in the grading environment. LZMA2 is a measured stdlib
algorithm alternative, but using it without Brotli would require a separate
stdlib-only wrapper: the current experiment and candidate modules import Brotli.
