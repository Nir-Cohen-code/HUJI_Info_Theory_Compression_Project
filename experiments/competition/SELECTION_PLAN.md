# Frozen-menu selection and direct removals

The first matrix fixes the candidate implementations. A second phase will
measure the complete selector, including all rejected attempts, and three
repeat timings. The proposed menu is in `selector.py`; it is a candidate until
`selection.json` and `selected_checks.json` record its evaluation.

The generic menu compares the original handwritten LZ codec, BWT/MTF/zero-runs
with Huffman, and byte-context orders 1, 3 and 5. These orders are motivated by
the preliminary target results, not unknown validation. A byte-entropy gate at
7.5 bits/byte proposes omitting the sparse context models on nearly uniform
inputs. Its removal must be measured: any saved time and lost bytes are reported.
A format gate similarly routes supported uncompressed media to their explicitly
measured specialist candidates. Unrecognized or malformed format headers fall
back to the generic path. A raw candidate is always available.

Before freezing, matched BWT component removals may replace the original
generic BWT settings. Equal target totals favor fewer transforms. If those
settings change, the actual new BWT parent is measured on development media
before specialist selection. The original BWT profile may compete as a media
candidate under the same materiality rule.

The first-stage context winners also motivate a controlled probability-weight
replacement at orders 1, 3 and 5, with all other context-model choices and header
length fixed. Its twelve measurements support estimates for eight replacement
menus. The optional binary model is evaluated after those replacements. Both
additions require a 64-byte/0.25% incremental course benefit and projected full
encoding plus decoding below 4.5 seconds, followed by direct selector checks.
Media retention requires the 64-byte/0.25% gain on real development files as
well as the complete family; synthetic-only wins cannot add media candidates.

Direct selector removals: LZ; block-sort branch; each context order; the audio,
image and video specialist menus; the entropy gate; and the format gate. Each
removal uses the same original inputs as its parent. Also measure the retained
BWT pipeline with and without move-to-front and zero-run coding at the actual
selected Huffman settings. No effect from the arithmetic-coded BWT controls is
silently transferred to the Huffman-coded selection.

Keep a feature only with a measured complete-byte benefit or an explicitly
measured latency role, while preserving a margin below the five-second sample
gate. Audio/image/video features may earn their place on their own file families
even if they do not affect the four MAT-wrapped course targets. The report must
make that distinction explicit. Finite verification and machine-specific timing
remain limitations; no winning rank is claimed without competition results.

## Recorded final revision

The first full selector passed every round trip but exceeded five seconds on
two development binaries. After bit-model selection, context order 1 contributed
only one development byte, order 3 had no target benefit, and the discounted
weights worsened the joint development total. The final revision removes those
generic models and tests the complementary `(256 buckets, 1 lane)` bit model
alongside `(16 buckets, 2 lanes)`. It saves another 1,120 target bytes.

Five entropy thresholds were evaluated from recorded development costs. The
original 7.5-bit threshold remained adequate after simplification. The final
155-cell check includes every input, three target repetitions, changed general
model removals, and routing-gate removals. Unchanged media removals retain their
original paired measurements, with identical full outputs and candidate lists
verified across versions. Both selector versions and every decision are retained.
