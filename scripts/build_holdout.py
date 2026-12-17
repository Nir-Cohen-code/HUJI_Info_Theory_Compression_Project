#!/usr/bin/env python3
"""Build the held-out test set from sources neither team has used.

Every source below was chosen before any codec ran on it. The script
refuses a source whose URL or source ID already appears in a dataset
manifest in the repository, and any input whose bytes match an existing
input. It writes data/holdout/<group>/<name>.bin and the hash-recorded
manifest benchmarks/datasets/holdout-20261217.csv.

Course-analog groups (wiki, sensor16, geotiff, gray) are wrapped in the
course MATLAB v5 .mat container (variable Delta, 65,536-byte payload),
like Samp1-4. The other groups are raw files, prepared the way the
algorithm-matrix study prepared its inputs.

Usage: python3 -I scripts/build_holdout.py  (Python 3.9+)
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import struct
import subprocess
import sys
import urllib.parse
import urllib.request
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "holdout"
MANIFEST = ROOT / "benchmarks" / "datasets" / "holdout-20261217.csv"
SAMPLE = ROOT / "data" / "Sample files for publish" / "Samp1.bin"
PAYLOAD = 65536
UA = {"User-Agent": "compression-course-benchmark/1.0"}
SPLIT = "holdout_fresh"

# Fixed before measuring anything. Alternates are used only when a
# source fails a format check or is too short, and the CSV says which.
WIKI = ["Mount_Everest", "Johann_Sebastian_Bach", "Ottoman_Empire", "DNA",
        "Association_football", "Linux", "Tokyo", "Isaac_Newton",
        "Amazon_River", "Marie_Curie"]
DSS = [("m51", 202.4696, 47.1952, "poss2ukstu_red"),
       ("m101", 210.8023, 54.3490, "poss2ukstu_blue"),
       ("m13", 250.4235, 36.4613, "poss2ukstu_ir"),
       ("ngc253", 11.8881, -25.2883, "poss2ukstu_red"),
       ("m42", 83.8221, -5.3911, "poss2ukstu_blue"),
       ("m33", 23.4621, 30.6599, "poss2ukstu_ir")]
KODAK = ["kodim03", "kodim07", "kodim11", "kodim15", "kodim19", "kodim23"]
GUTENBERG = ["98", "1400", "158", "205", "2554", "6130"]
CODE = [("openssl/openssl", "master", "ssl/ssl_lib.c"),
        ("vim/vim", "master", "src/eval.c"),
        ("FFmpeg/FFmpeg", "master", "libavformat/mov.c"),
        ("nodejs/node", "main", "lib/fs.js"),
        ("facebook/react", "main",
         "packages/react-reconciler/src/ReactFiberWorkLoop.js"),
        ("tmux/tmux", "master", "window-copy.c")]
OSR = ["0010", "0011", "0012", "0013", "0014", "0015", "0030", "0031"]
XIPH = ["news", "mobile", "hall_monitor", "mother_daughter"]
OAM_WANTED = 6
OAM_USED = ("bricenio", "santiago", "tapias", "johnson valley",
            "puente rio chico")


def fetch(url: str, end: int | None = None) -> tuple[bytes, str]:
    """GET url (bytes 0..end-1 if end); return data and size/ETag info."""
    if urllib.parse.urlsplit(url).scheme != "https":
        raise ValueError(f"HTTPS only: {url}")
    headers = dict(UA)
    if end is not None:
        headers["Range"] = f"bytes=0-{end - 1}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=120) as r:
        data = r.read() if end is None else r.read(end)
        info = (r.headers.get("Content-Range")
                or r.headers.get("Content-Length") or "")
        etag = r.headers.get("ETag") or ""
    return data, f"{info} {etag}".strip()


def mat(payload: bytes) -> bytes:
    """Wrap a 65,536-byte payload like the course samples."""
    assert len(payload) == PAYLOAD
    head = SAMPLE.read_bytes()[:192]
    stamp = re.search(rb"Created on: [^ ].{23}", head)
    assert stamp is not None
    new = b"Created on: Thu Dec 17 00:00:00 2026"
    return head.replace(stamp.group(0), new) + payload


def png_gray(blob: bytes) -> tuple[int, int, bytes]:
    """Decode an 8-bit RGB/RGBA/gray, non-interlaced PNG to luma."""
    assert blob[:8] == b"\x89PNG\r\n\x1a\n"
    pos, idat = 8, b""
    width = height = channels = 0
    while pos < len(blob):
        n, kind = struct.unpack(">I4s", blob[pos:pos + 8])
        body = blob[pos + 8:pos + 8 + n]
        if kind == b"IHDR":
            width, height, depth, color, _, _, lace = struct.unpack(
                ">IIBBBBB", body)
            assert depth == 8 and lace == 0, "unsupported PNG"
            channels = {0: 1, 2: 3, 6: 4}[color]
        elif kind == b"IDAT":
            idat += body
        pos += n + 12
    raw = zlib.decompress(idat)
    stride = width * channels
    rows: list[bytearray] = []
    prev = bytearray(stride)
    for y in range(height):
        f = raw[y * (stride + 1)]
        line = bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for i in range(stride):
            a = line[i - channels] if i >= channels else 0
            b, c = prev[i], prev[i - channels] if i >= channels else 0
            if f == 1:
                line[i] = (line[i] + a) & 255
            elif f == 2:
                line[i] = (line[i] + b) & 255
            elif f == 3:
                line[i] = (line[i] + (a + b) // 2) & 255
            elif f == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if pa <= pb and pa <= pc else b if pb <= pc else c
                line[i] = (line[i] + pr) & 255
        rows.append(line)
        prev = line
    gray = bytearray()
    for line in rows:
        if channels == 1:
            gray += line
            continue
        for x in range(width):
            r, g, b = line[x * channels:x * channels + 3]
            gray.append((299 * r + 587 * g + 114 * b + 500) // 1000)
    return width, height, bytes(gray)


def fits_data(blob: bytes) -> tuple[bytes, dict[str, str]]:
    """Return the primary data unit and header cards of a FITS file."""
    cards: dict[str, str] = {}
    pos = 0
    while True:
        card = blob[pos:pos + 80].decode("ascii")
        pos += 80
        key = card[:8].strip()
        if key == "END":
            break
        if card[8:10] == "= ":
            cards[key] = card[10:].split("/")[0].strip()
    start = -(-pos // 2880) * 2880
    n = abs(int(cards["BITPIX"])) // 8
    for i in range(1, int(cards["NAXIS"]) + 1):
        n *= int(cards[f"NAXIS{i}"])
    return blob[start:start + n], cards


def tiff_tags(blob: bytes) -> dict[int, int]:
    """First-IFD tags with single values (little-endian TIFF only)."""
    if blob[:4] != b"II*\x00":
        return {}
    off = struct.unpack("<I", blob[4:8])[0]
    if off + 2 > len(blob):
        return {}
    tags = {}
    for i in range(struct.unpack("<H", blob[off:off + 2])[0]):
        tag, typ, cnt, val = struct.unpack(
            "<HHII", blob[off + 2 + 12 * i:off + 14 + 12 * i])
        tags[tag] = val & 0xFFFF if typ == 3 and cnt == 1 else val
    return tags


def used_sources() -> tuple[set[str], set[str], set[str]]:
    """Source IDs, URLs and input hashes in every committed manifest."""
    names = subprocess.run(["git", "ls-files", "*.csv", "*.json"],
                           cwd=ROOT, capture_output=True, text=True,
                           check=True).stdout.split()
    ids: set[str] = set()
    urls: set[str] = set()
    hashes: set[str] = set()
    for name in names:
        if "/runs/" in name or name == str(MANIFEST.relative_to(ROOT)):
            continue
        text = (ROOT / name).read_text(errors="ignore")
        urls |= set(re.findall(r"https?://[^\s\"',]+", text))
        if name.endswith(".csv") and "source_id" in text.split("\n")[0]:
            for row in csv.DictReader(text.splitlines()):
                ids.add(row.get("source_id") or "")
                hashes.add(row.get("sha256") or "")
    return ids, urls, hashes


def main() -> None:
    """Fetch, prepare and record every held-out input."""
    ids, urls, hashes = used_sources()
    rows: list[dict[str, object]] = []
    notes: list[str] = []

    def add(group: str, name: str, family: str, analog: str, source: str,
            url: str, prep: str, fetched: str, blob: bytes) -> None:
        """Check freshness, write the input and record its row."""
        if source in ids or url in urls:
            raise ValueError(f"source already used: {source} {url}")
        digest = hashlib.sha256(blob).hexdigest()
        if digest in hashes:
            raise ValueError(f"bytes already used: {group}/{name}")
        path = OUT / group / f"{name}.bin"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(blob)
        rows.append({
            "id": f"holdout/{group}/{name}",
            "path": str(path.relative_to(ROOT)), "bytes": len(blob),
            "sha256": digest, "family": family, "split": SPLIT,
            "source_id": source, "course_analog": analog, "set": group,
            "url": url, "preparation": prep, "fetched": fetched,
            "acquired": "2026-12-17", "synthetic": "False",
            "origin": "scripts/build_holdout.py"})
        print(f"{group:9} {name:28} {len(blob):6} {digest[:12]}")

    wiki_n = 0
    for title in WIKI:
        if wiki_n == 8:
            break
        url = f"https://en.wikipedia.org/wiki/Special:Export/{title}"
        blob, info = fetch(url)
        rev = re.search(rb"<revision>\s*<id>(\d+)</id>", blob)
        start = 16384
        if len(blob) < start + PAYLOAD:
            notes.append(f"wiki {title}: too short ({len(blob)} B)")
            continue
        add("wiki", title.lower(), "text", "Samp1",
            f"wikipedia/{title}", url,
            f"Current revision {rev.group(1).decode() if rev else '?'} "
            f"export ({len(blob)} B), bytes {start}:{start + PAYLOAD}; "
            ".mat wrapper", info, mat(blob[start:start + PAYLOAD]))
        wiki_n += 1

    for name, ra, dec, survey in DSS:
        url = (f"https://archive.stsci.edu/cgi-bin/dss_search?v={survey}"
               f"&r={ra}&d={dec}&e=J2000&h=15&w=15&f=fits")
        blob, info = fetch(url)
        data, cards = fits_data(blob)
        assert cards["BITPIX"] == "16", (name, cards["BITPIX"])
        mid = (len(data) - PAYLOAD) // 4 * 2
        add("sensor16", f"dss-{name}", "sensor16", "Samp2",
            f"stsci-dss/{name}", url,
            f"DSS {survey} 15'x15' cutout, {cards['NAXIS1']}x"
            f"{cards['NAXIS2']} big-endian int16, FITS header removed, "
            f"central bytes {mid}:{mid + PAYLOAD} of the pixel data; "
            ".mat wrapper", info, mat(data[mid:mid + PAYLOAD]))

    api = ("https://api.openaerialmap.org/meta?limit=100"
           "&order_by=acquisition_end&sort=desc")
    listing = json.loads(fetch(api)[0])["results"]
    centers: list[tuple[float, float]] = []
    oam_n = 0
    for meta in listing:
        if oam_n == OAM_WANTED:
            break
        title = (meta.get("title") or "").strip()
        lic = meta.get("properties", {}).get("license") or ""
        url = meta.get("uuid") or ""
        x0, y0, x1, y1 = meta.get("bbox") or (0, 0, 0, 0)
        center = ((x0 + x1) / 2, (y0 + y1) / 2)
        # Images within ~10 km of an accepted one count as the same
        # source (the listing has several uploads of one survey).
        near = any(abs(center[0] - c[0]) < 0.1 and abs(center[1] - c[1])
                   < 0.1 for c in centers)
        if (lic != "CC-BY 4.0" or not title or near
                or any(u in title.lower() for u in OAM_USED)):
            continue
        try:
            blob, info = fetch(url, PAYLOAD)
        except Exception as e:  # noqa: BLE001 - skip unreachable images
            notes.append(f"geotiff {title}: {e}")
            continue
        t = tiff_tags(blob)
        if (len(blob) < PAYLOAD or t.get(259) != 7 or t.get(262) != 6
                or t.get(322) != 512 or t.get(277) != 3):
            notes.append(f"geotiff {title}: layout differs from Samp3")
            continue
        centers.append(center)
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40]
        add("geotiff", f"oam-{slug}", "geotiff", "Samp3",
            f"openaerialmap/{url.rsplit('/', 1)[-1][:-4]}", url,
            f"OpenAerialMap '{title}' (CC-BY 4.0), {t[256]}x{t[257]} "
            "tiled JPEG/YCbCr GeoTIFF, first 65,536 bytes; .mat wrapper",
            info, mat(blob))
        oam_n += 1

    for name in KODAK:
        url = f"https://r0k.us/graphics/kodak/kodak/{name}.png"
        blob, info = fetch(url)
        w, h, gray = png_gray(blob)
        tif = (b"II*\x00" + struct.pack("<I", 8 + w * h)
               + gray)[:PAYLOAD]
        add("gray", f"kodak-{name}", "image", "Samp4",
            f"kodak/{name}", url,
            f"Kodak {name} {w}x{h} RGB to 8-bit luma (BT.601), "
            "little-endian TIFF with pixels before the IFD (as Samp4), "
            "first 65,536 bytes; .mat wrapper", info, mat(tif))

    for book in GUTENBERG:
        url = f"https://www.gutenberg.org/cache/epub/{book}/pg{book}.txt"
        blob, info = fetch(url, 2 * PAYLOAD)
        add("text", f"gutenberg-{book}", "text", "",
            f"gutenberg/{book}", url,
            "Book; bytes 65536:131072 (after the licence header)", info,
            blob[PAYLOAD:2 * PAYLOAD])

    for repo, branch, path in CODE:
        url = (f"https://raw.githubusercontent.com/{repo}/{branch}/"
               f"{path}")
        blob, info = fetch(url, 32768 + PAYLOAD)
        if len(blob) < 32768 + PAYLOAD:
            notes.append(f"code {repo}: too short ({len(blob)} B)")
            continue
        add("text", f"code-{repo.split('/')[1].lower()}", "text", "",
            f"github/{repo}", url,
            f"Source file {path}; bytes 32768:98304", info,
            blob[32768:32768 + PAYLOAD])

    osr_n = 0
    for n in OSR:
        if osr_n == 4:
            break
        url = ("https://www.voiptroubleshooter.com/open_speech/american/"
               f"OSR_us_000_{n}_8k.wav")
        try:
            blob, info = fetch(url, PAYLOAD)
        except Exception as e:  # noqa: BLE001 - try the next recording
            notes.append(f"audio {n}: {e}")
            continue
        if blob[:4] != b"RIFF" or blob[36:40] != b"data":
            notes.append(f"audio {n}: not a 44-byte-header PCM WAV")
            continue
        wav = (blob[:4] + struct.pack("<I", PAYLOAD - 8) + blob[8:40]
               + struct.pack("<I", PAYLOAD - 44) + blob[44:])
        add("audio", f"osr-us-{n}", "audio", "", f"osr/us_000_{n}", url,
            "First 65,536 bytes of 8 kHz 16-bit mono PCM WAV; RIFF and "
            "data sizes rewritten to the cut length", info, wav)
        osr_n += 1

    for clip in XIPH:
        url = f"https://media.xiph.org/video/derf/y4m/{clip}_qcif.y4m"
        blob, info = fetch(url, 250000)
        head_end = blob.index(b"\n") + 1
        w = int(re.search(rb" W(\d+)", blob[:head_end]).group(1))
        h = int(re.search(rb" H(\d+)", blob[:head_end]).group(1))
        frame = 6 + w * h * 3 // 2
        x0, y0 = (w - 64) // 2, (h - 64) // 2
        out = b"YUV4MPEG2 W64 H64 F25:1 Ip A1:1 Cmono\n"
        for f in range(6):
            luma = head_end + f * frame + 6
            out += b"FRAME\n" + b"".join(
                blob[luma + (y0 + y) * w + x0:luma + (y0 + y) * w + x0 + 64]
                for y in range(64))
        add("video", f"xiph-{clip}", "video", "", f"xiph/{clip}", url,
            "First six luma frames, central 64x64 crop, canonical mono "
            "Y4M (as the algorithm-matrix validation videos)", info, out)

    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    with MANIFEST.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(f"\n{len(rows)} inputs -> {MANIFEST.relative_to(ROOT)}")
    for note in notes:
        print("skipped:", note)
    if len({r['source_id'] for r in rows}) != len(rows):
        sys.exit("duplicate source IDs")


if __name__ == "__main__":
    main()
