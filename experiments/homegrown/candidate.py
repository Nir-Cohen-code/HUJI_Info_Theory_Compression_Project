"""Frozen homegrown candidate: LZ77 + lazy parsing + canonical Huffman.

The encoder tries this one codec and retains raw bytes when they are no larger.
The fixed search settings below were selected using development inputs only.
Search window, chain depth, minimum match, and lazy lookahead affect encoding;
the decoder needs only the flags, original length, codebooks, and payload already
stored in the encoded bytes. No result files or original filenames are consulted.

CLI: encoded stdin/stdout by default; --decode reconstructs encoded stdin.
The codec and its standard-library helpers are handwritten Python modules.
"""

import argparse
import sys
from pathlib import Path


# Python -I omits the script directory; explicitly allow only our code directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from codec import decode as _decode
from codec import encode as _encode
from configs import Config


SELECTED_CONFIG = Config(
    store=False, lz=True, entropy=True, context=False, lazy=True, compact=True,
    window=32768, chain_limit=32, min_match=3, max_match=258,
)


def encode(data: bytes) -> bytes:
    """Encode at most 1 MiB, including all framing and the raw fallback."""
    return _encode(data, SELECTED_CONFIG)


def decode(encoded: bytes) -> bytes:
    """Decode only the supplied stream; no encoder settings are supplied."""
    return _decode(encoded)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--decode", action="store_true", help="Decode encoded stdin instead of encoding raw stdin")
    args = parser.parse_args()
    try:
        output = (decode if args.decode else encode)(sys.stdin.buffer.read())
    except (ValueError, TypeError) as error:
        parser.exit(1, f"Error: {error}\n")
    sys.stdout.buffer.write(output)


if __name__ == "__main__":
    main()
