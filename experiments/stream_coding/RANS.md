# Static byte-rANS

`rans.py` exposes `encode(symbols, freqs) -> bytes` and
`decode(payload, freqs, count) -> list[int]`. It implements the entropy coder
itself in Python; no compression library is called. Models are supplied by the
enclosing codec. This module neither learns a model nor serializes one.

The frequency array uses symbol index order, nonnegative integers, and total
4096. Missing symbols retain zero frequency and cannot be encoded. Empty or
all-zero models are accepted only for empty streams. This matches
`probability.normalize_counts`; cumulative starts are computed locally to keep
the coder independently testable.

## Algorithm and framing

Let `M = 4096`, `L = 1 << 23`, `f` be the symbol frequency, and `c` its
cumulative start. Initialize state `x = L`. Process symbols in reverse order.
Before each symbol, while `x >= ((L >> 12) << 8) * f`, emit its low byte and
shift right by eight. Then update `x = (x // f) * M + x % f + c`.
The decoder finds the symbol interval containing `x % M`, updates
`x = f * (x // M) + x % M - c`, and reads bytes until `x >= L`.
These equations and the byte normalization threshold were checked against
[Fabian Giesen’s public-domain reference implementation](https://github.com/rygorous/ryg_rans/blob/master/rans_byte.h).
The normalized state lies in `[L, 256L)`; the divisibility of `L` by `M`
allows encoder and decoder normalization to invert each other.
[Giesen’s derivation](https://fgiesen.wordpress.com/2014/02/02/rans-notes/)
explains that invariant.

The exact payload is:

| Field | Size and order |
| --- | --- |
| Final encoder state | 4 bytes, little endian |
| Renormalization bytes | Encoder emissions in reverse order |

The decoder consumes the payload forward. After the requested number of
symbols, it requires **all bytes consumed and state exactly `L`**. A short
header, invalid state interval, missing byte, unused byte, or wrong terminal
state raises `ValueError`. There is no padding and no implicit end symbol.
Empty input produces hexadecimal `00008000`. A one-symbol alphabet also needs
only those four bytes; its repetition count must come from the enclosing
format. Consequently, a wrong count in that special case cannot be detected by
this entropy stream. These termination checks do not replace a checksum.

## Why these steps exist

| Step | Compression or correctness purpose |
| --- | --- |
| Static frequencies totaling 4096 | Represents fractional-bit probabilities with a bounded model precision shared with the arithmetic comparison. |
| Reverse symbol processing | Allows forward decoding of the original sequence. |
| Byte renormalization | Keeps arithmetic bounded while storing the displaced information. |
| Four-byte state | Makes the last encoder state available to the decoder; always counted in payload size. |
| 4096-entry decoder lookup | Speeds symbol lookup; changes neither model nor compressed bytes. |
| Exact termination checks | Detect malformed framing; add no stored bytes. |

No interleaving, reciprocal multiplication, context adaptation, model search,
or stream splitting occurs inside this coder. Those would be separate features
requiring separate measurements. The enclosing experiment must include model
bytes, symbol counts, stream lengths, and every four-byte state when comparing
complete file sizes. Payload-only sizes are not complete compression ratios.

For `n` symbols and alphabet length `a`, encoding takes `O(n + a)` time and
`O(n + a)` memory including its reversed symbol sequence and output. Decoding
takes `O(n + a + 4096)` time and `O(n + a + 4096)` memory including its output.
At this precision each symbol emits at most two renormalization bytes. Python
integer arithmetic is used directly; the normalized state still fits 31 bits.

## Verification

The adjacent `rans_tests.json` records deterministic correctness cases, code
hash, models, input/output hashes, and malformed-input checks. Correctness
checks are separate from comparative performance experiments. Sparse models,
frequency-one symbols, skewed and uniform streams, singleton/empty streams,
and streams of at least 65,536 symbols are included.

Recorded result: **41 round trips, 41 deterministic encodes, 41 independent
encoder-oracle comparisons, 41 independent decoder-oracle comparisons,
4 hand-calculated vectors, and 40 malformed-input rejections passed**.
The suite processed 562,105 symbols; its largest stream had 70,001 symbols.
The encoder oracle tests whether the proposed next state fits the interval
instead of using the optimized threshold. The decoder oracle searches prefix
sums with binary search instead of using the direct table. These are separate
Python checks, not a claim of differential execution against an external C
binary. The reference source was inspected for equations and wire order.

The JSON embeds the exact test runner for reproducibility. From the repository
root, rerun it with:

```sh
python3 -c 'import json; exec(compile(json.load(open("experiments/stream_coding/rans_tests.json"))["test_runner_source"], "<recorded-rans-checks>", "exec"))'
```

This regenerates the JSON record; its elapsed time is a correctness-suite
duration, not a codec speed measurement.
