# Held-out test set (2026-12-17)

46 inputs from sources that no earlier experiment of either team used,
built by `scripts/build_holdout.py` and listed with hashes, URLs and
preparation in `benchmarks/datasets/holdout-20261217.csv` (split
`holdout_fresh`). The builder refuses any source ID, URL or input hash
that already appears in a committed dataset manifest.

**Rules.** The sources, the codec list and
`benchmarks/plans/holdout-20261217.json` were committed before any codec
ran on these inputs. Run the plan once. Do not tune, add or reselect
codecs after looking at the results and still call this set held-out;
build a new one instead.

| Set | Files | Source | Prepared as |
|---|---:|---|---|
| `wiki` | 8 | English Wikipedia `Special:Export` of 8 articles (CC BY-SA) | bytes 16384–81919 of the XML, `.mat` wrapper (like Samp1) |
| `sensor16` | 6 | Digitized Sky Survey 15′ cutouts of 6 fields, STScI | central 64 KiB of the big-endian int16 pixels, `.mat` (like Samp2) |
| `geotiff` | 6 | Recent OpenAerialMap uploads (CC-BY 4.0) with Samp3's layout: tiled 512×512 JPEG/YCbCr, 3 bands | first 64 KiB, `.mat` (like Samp3) |
| `gray` | 6 | Kodak test images 3, 7, 11, 15, 19, 23 (r0k.us) | luma, little-endian TIFF with pixels before the IFD, `.mat` (like Samp4) |
| `text` | 12 | 6 Project Gutenberg books, 6 source files (OpenSSL, Vim, FFmpeg, Node.js, React, tmux) | raw 64 KiB slices |
| `audio` | 4 | Open Speech Repository, American English 8 kHz | first 64 KiB, WAV sizes rewritten |
| `video` | 4 | Xiph derf `news`, `mobile`, `hall_monitor`, `mother_daughter` | 64×64 centre crop of 6 luma frames, mono Y4M |

How close they are to the course files: `geotiff` matches Samp3's layout,
and `wiki` is the same markup as Samp1 but current articles, not the 2006
dump. `sensor16` is real 16-bit sensor data, but photographic plate scans
(values about 3,000–27,000), not Samp2's small gain-quantized counts.
`gray` matches Samp4's format, but the photos are brighter.

Wikipedia and OpenAerialMap change over time: rerunning the builder may
select different revisions or images. The committed files and hashes are
the held-out set.
