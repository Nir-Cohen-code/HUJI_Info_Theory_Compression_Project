# Extra benchmark sets

Each file is a MATLAB v5 `.mat` with one 1xN uint8 variable `Delta`,
in the same format as `data/samples/` (the wrapper reproduces the
four course samples byte for byte). The payload is 64 KiB (65,536 B)
cut from a real public file at the offset given below, or the whole
file if it is smaller. Downloaded 2026-12-14.

| Set | Like | Files | Source, slice |
|---|---|---|---|
| `wiki` | Samp1 | `enwik8-{10,35,60,85}M` | enwik8 (2006 Wikipedia XML), mattmahoney.net/dc/textdata.html, at byte 10M/35M/60M/85M |
| | | `wiki2026-{200,700}k` | en.wikipedia.org `Special:Export` of 10 current articles (Lossless compression, Huffman coding, Arithmetic coding, Claude Shannon, General relativity, Byzantine Empire, Jazz, Photosynthesis, Kentucky, Volcano), at byte 200k/700k |
| `sensor16` | Samp2 | `euve-*` | EUVE NGC 4151 photon-count image + 3 spectra (big-endian int16), fits.gsfc.nasa.gov/fits_samples.html, raw pixel data only (no FITS header) |
| | | `uit-fuv` | Astro-1 UIT far-UV image (big-endian int16), same page, pixel data only |
| `geotiff` | Samp3 | `oam-*` | File starts of tiled GeoTIFFs (512x512 JPEG/YCbCr tiles) from OpenAerialMap (api.openaerialmap.org, CC-BY 4.0): Puente Rio Chico, Johnson Valley, Tapias, Bricenio, Santiago de Chiquitos |
| `gray` | Samp4 | `sipi-*` | File starts of uncompressed 512x512 8-bit gray TIFFs from the USC-SIPI database, misc volume (sipi.usc.edu/database). Big-endian (`MM`) TIFF; Samp4 is little-endian |
| `corpora` | any input | `cantrbry-*` | Canterbury corpus, all 11 files, prefixes |
| | | `calgary-*` | Calgary corpus: bib, geo, news, obj2, trans (the rest overlap Canterbury), prefixes |
| | | `silesia-*` | Silesia corpus, all 12 files, prefixes |

How close they are: `geotiff` matches Samp3's layout exactly (the same
encoder settings). `wiki` enwik8 slices come from the same 2006 dump
family as Samp1 (Samp1 itself lies outside enwik8). `sensor16` is real
photon-count data, but raw counts (mean 0.5-1.5) with no ~48x gain or
read noise as in Samp2. `gray` matches the format, but the images are
classic test photos, brighter and cleaner than Samp4.

Licences: USC-SIPI images carry mixed copyrights (research use);
OpenAerialMap imagery is CC-BY 4.0; NASA and Wikipedia (CC-BY-SA)
content is public; the corpora are free for research benchmarking.
