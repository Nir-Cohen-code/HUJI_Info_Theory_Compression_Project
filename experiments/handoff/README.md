# Compression experiment handoff: 27 slides

Start with [the 27-slide PDF](compression_test_matrix_handoff.pdf). It uses
the supplied presentation's white 4:3 slide format, blue titles, and more spacious
tables. The focus is tested settings, matched feature comparisons, measured
results, and keep/remove decisions.

| Slides | Contents |
| --- | --- |
| 1–2 | Reading guide and simplified experiment flowchart. |
| 3–7 | Library terms before each matrix, all 15 profiles and matched controls. |
| 8–14 | Homegrown terms before each matrix, all 19 profiles, removals, greedy controls and hour coverage. |
| 15–22 | Stream terms before each matrix, all 29 profiles, header costs, pilot and paired controls. |
| 23–24 | Frozen selection, text/general tradeoffs, course results and corpus coverage. |
| 25–26 | Timing, execution recovery and verification ledger. |
| 27 | Conclusions, limits, reproduction and evidence navigation. |

Seven terms slides introduce the algorithm names, short explanations and tested
parameter values immediately before the corresponding full matrices. Their text
is maintained in `terms_slides.json`.

The presentation includes every configuration and its aggregate results.
Thousands of individual input/trial measurements remain in the linked CSVs
and workbooks. These files provide the complete supporting detail:

| File | Use |
| --- | --- |
| [test_inventory.csv](test_inventory.csv) | Search all configurations, exact settings, observed counts, status, and source paths. |
| [tested_inputs.csv](tested_inputs.csv) | All 180 tested corpus/course paths across the main studies and pilots, with hashes, source offsets/URLs, actual variant/repeat counts, and evidence paths. |
| [input_coverage.json](input_coverage.json) | Reconciles 9,704 successful main trials, the separate pilots, and the unfinished homegrown deadline attempt. |
| [handoff_inventory.json](handoff_inventory.json) | Machine-readable inventory, snapshot time, source hashes, and journal-prefix identity. |
| [source_index.md](source_index.md) | Follow local links to the protocols, complete matrices, raw evidence, and algorithm explanations. |
| `page_01_*.svg` through `page_27_*.svg` beside this file | Edit individual vector slides with selectable text. Matching PNGs provide previews. |
| [portable evidence ZIP](compression_team_handoff.zip) | Share the diagrams together with all three studies' evidence, code, and benchmark acquisition manifests. |

Percentage effects refer to complete encoded size and the stated matched
parent. A positive size change is worse. Byte totals count each input once;
repeats measure time and determinism. Pilot, main matrix, and implementation
verification are separate. The 1% simplicity allowance is an engineering
selection policy, not a statistical test. Validation inputs were reused across
the studies.

The downloaded benchmark payloads are not inside the portable ZIP. Their URLs,
hashes, and preparation are recorded in the included manifests and scripts.
Course samples must be supplied from the course materials.

Regenerate the input index and slides from existing records, without rerunning compression:

```sh
python3 experiments/handoff/build_input_inventory.py
MPLCONFIGDIR=/tmp/huji-handoff-mpl python3 experiments/handoff/build_handoff.py
```

After the stream run and final reports are complete, rebuild and verify the
portable archive:

```sh
MPLCONFIGDIR=/tmp/huji-handoff-mpl python3 experiments/handoff/verify_handoff.py
python3 experiments/handoff/package_handoff.py
```

`package_checks.json` records the archive hash and successful verification of
every ZIP member; `PACKAGE_MANIFEST.json` inside the archive records individual
file hashes.
