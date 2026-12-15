#!/usr/bin/env python3
"""Download and safely extract the compression corpora listed in sources.json."""

import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import stat
import sys
import tempfile
import urllib.parse
import urllib.request
import zipfile


ROOT = Path(__file__).resolve().parents[1] / "data" / "benchmarks"
BLOCK = 1024 * 1024


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(BLOCK), b""):
            value.update(chunk)
    return value.hexdigest()


def safe_path(relative):
    """Keep catalog paths inside the benchmark directory without symlink traversal."""
    parts = PurePosixPath(relative)
    if parts.is_absolute() or not parts.parts or ".." in parts.parts or "\\" in relative:
        raise ValueError(f"Unsafe path: {relative!r}")
    path = ROOT
    if path.is_symlink():
        raise ValueError(f"Refusing symlink: {path}")
    for part in parts.parts:
        path = path / part
        if path.is_symlink():
            raise ValueError(f"Refusing symlink: {path}")
    return path


def install(temp, destination):
    """Install atomically without replacing an existing file."""
    try:
        os.link(temp, destination)
    except FileExistsError:
        if (destination.is_symlink() or not destination.is_file()
                or destination.stat().st_size != temp.stat().st_size
                or digest(destination) != digest(temp)):
            raise ValueError(f"Existing file conflicts with benchmark: {destination}")


class HTTPSRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        if urllib.parse.urlsplit(new_url).scheme != "https":
            raise ValueError(f"Refusing redirect away from HTTPS: {new_url}")
        return super().redirect_request(request, response, code, message, headers, new_url)


def get_archive(corpus, offline):
    archive = safe_path(corpus["archive"])
    expected = corpus["archive_sha256"].lower()
    if archive.exists():
        if not archive.is_file() or digest(archive) != expected:
            raise ValueError(f"Archive checksum conflict; file left untouched: {archive}")
        return archive
    if offline:
        raise ValueError(f"Missing archive in offline mode: {archive}")
    url = corpus["download_url"]
    if urllib.parse.urlsplit(url).scheme != "https":
        raise ValueError(f"Download URL must use HTTPS: {url}")
    archive.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=archive.name + ".", suffix=".part", dir=archive.parent)
    temp = Path(name)
    try:
        checksum = hashlib.sha256()
        with os.fdopen(fd, "wb") as output:
            opener = urllib.request.build_opener(HTTPSRedirects())
            request = urllib.request.Request(url, headers={"User-Agent": "CompressionBenchmarkFetcher/1.0"})
            with opener.open(request, timeout=60) as response:
                for chunk in iter(lambda: response.read(BLOCK), b""):
                    checksum.update(chunk)
                    output.write(chunk)
        if checksum.hexdigest() != expected:
            raise ValueError(f"Downloaded archive failed SHA-256 verification: {url}")
        install(temp, archive)
    finally:
        temp.unlink(missing_ok=True)
    return archive


def extract_file(stream, destination, entry):
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=destination.name + ".", suffix=".part", dir=destination.parent)
    temp = Path(name)
    try:
        size = 0
        checksum = hashlib.md5(usedforsecurity=False)
        with os.fdopen(fd, "wb") as output:
            for chunk in iter(lambda: stream.read(BLOCK), b""):
                size += len(chunk)
                if size > entry["bytes"]:
                    raise ValueError(f"Extracted data exceeds catalog size: {destination}")
                checksum.update(chunk)
                output.write(chunk)
        if size != entry["bytes"]:
            raise ValueError(f"Wrong extracted size for {destination}: {size}")
        if entry.get("md5") and checksum.hexdigest() != entry["md5"].lower():
            raise ValueError(f"Canonical MD5 mismatch: {destination}")
        install(temp, destination)
    finally:
        temp.unlink(missing_ok=True)


def extract(corpus, archive):
    entries = corpus["files"]
    expected = {entry["path"]: entry for entry in entries}
    if (len(entries) != corpus["expected_files"] or len(expected) != len(entries)
            or sum(entry["bytes"] for entry in entries) != corpus["expected_total_bytes"]):
        raise ValueError(f"Inconsistent catalog counts: {corpus['id']}")
    corpus_id = corpus["id"]
    if not corpus_id or PurePosixPath(corpus_id).name != corpus_id or "\\" in corpus_id:
        raise ValueError(f"Unsafe corpus identifier: {corpus_id!r}")
    destinations = {}
    for name, entry in expected.items():
        if not name or PurePosixPath(name).name != name or "\\" in name or entry["bytes"] < 0:
            raise ValueError(f"Invalid catalog file: {name!r}")
        destinations[name] = safe_path(f"originals/{corpus_id}/{name}")
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as source:
            members = source.infolist()
            if len(members) != len(expected) or {item.filename for item in members} != set(expected):
                raise ValueError(f"ZIP entries differ from catalog: {archive}")
            for item in members:
                mode = stat.S_IFMT(item.external_attr >> 16)
                if item.is_dir() or mode not in (0, stat.S_IFREG):
                    raise ValueError(f"ZIP member is not a regular file: {item.filename}")
                if item.file_size != expected[item.filename]["bytes"]:
                    raise ValueError(f"Wrong ZIP member size: {item.filename}")
            for item in members:
                with source.open(item) as stream:
                    extract_file(stream, destinations[item.filename], expected[item.filename])
    elif archive.suffix == ".gz" and len(entries) == 1:
        entry = entries[0]
        with gzip.open(archive, "rb") as stream:
            extract_file(stream, destinations[entry["path"]], entry)
    else:
        raise ValueError(f"Unsupported archive format: {archive}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="Require existing archives; never access the network")
    args = parser.parse_args()
    catalog = json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))
    for corpus in catalog["corpora"]:
        archive = get_archive(corpus, args.offline)
        extract(corpus, archive)
        print(f"Verified {corpus['id']}: {corpus['expected_files']} files, {corpus['expected_total_bytes']:,} bytes")
    print("Next: python3 scripts/prepare_benchmarks.py")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile) as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)
