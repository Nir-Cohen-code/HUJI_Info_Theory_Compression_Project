"""Reversible text transforms: static token table + capital conversion.

Both transforms need byte values that never occur in the input
("free" bytes). Each token, and the capital flag, gets one free byte as
its code, so decoding is unambiguous:

* Tokens. ``s.replace(tok, c)`` with c absent from s is undone by
  ``s.replace(c, tok)``. Applying the tokens one after another and
  undoing them in reverse order is therefore a bijection.
* Capitals. An upper-case letter followed by a lower-case one becomes
  CAP + its lower-case form, so "The" and "the" share statistics.
  Decoding maps CAP x back to upper(x).

The header written by ``write`` lists the codes, so ``inverse`` needs
nothing else. Input that does not look like text passes through as is.
"""
from __future__ import annotations

from typing import NamedTuple

# MediaWiki XML markup and frequent English words, longest first so a
# long token is replaced before any shorter token inside it.
TOKENS = sorted([
    b'<text xml:space="preserve">', b"</contributor>", b"<contributor>",
    b"<timestamp>", b"</timestamp>", b"</revision>", b"<revision>",
    b"<username>", b"</username>", b"</comment>", b"<comment>",
    b"<minor />", b"</title>", b"<title>", b"</text>", b"</page>",
    b"<page>", b"<id>", b"</id>", b"<ip>", b"</ip>",
    b"[[Category:", b"&quot;", b"&amp;", b"&lt;", b"&gt;", b"http://",
    b"'''", b"[[", b"]]", b"{{", b"}}", b"==", b"''",
    b" the ", b" of ", b" and ", b" in ", b" to ", b" was ", b" is ",
    b" for ", b" that ", b" with ", b" as ", b" by ", b" on ",
    b" from ", b" which ", b" his ", b" are ", b" were ", b" also ",
    b"tion", b"ing ", b"ed ", b"The ",
], key=lambda t: (-len(t), t))
MIN_COUNT = 4  # a token must occur this often to earn a code


class Table(NamedTuple):
    """Codes chosen for one input: (token index, code) pairs + CAP."""

    tokens: list[tuple[int, int]]
    cap: int  # -1 when capital conversion is off


IDENTITY = Table([], -1)


def is_text(data: bytes) -> bool:
    """Whether at least 95% of the bytes are printable ASCII or space."""
    if not data:
        return False
    printable = sum(
        1 for b in data if 32 <= b < 127 or b in (9, 10, 13)
    )
    return printable >= 0.95 * len(data)


def choose(data: bytes) -> Table:
    """Pick codes for the tokens worth replacing, and for CAP."""
    if not is_text(data):
        return IDENTITY
    used = set(data)
    # high bytes first, then control bytes; never printable ASCII
    free = [b for b in list(range(255, 127, -1)) + list(range(1, 32))
            if b not in used and b not in (9, 10, 13)]
    if not free:
        return IDENTITY
    cap = free.pop()
    tokens: list[tuple[int, int]] = []
    cur = data
    for i, tok in enumerate(TOKENS):
        if not free:
            break
        if cur.count(tok) >= MIN_COUNT:
            code = free.pop(0)
            cur = cur.replace(tok, bytes([code]))
            tokens.append((i, code))
    return Table(tokens, cap)


def forward(t: Table, data: bytes) -> bytes:
    """Apply the token codes, then capital conversion."""
    for i, code in t.tokens:
        data = data.replace(TOKENS[i], bytes([code]))
    if t.cap < 0:
        return data
    out = bytearray()
    n = len(data)
    for j, b in enumerate(data):
        if 65 <= b <= 90 and j + 1 < n and 97 <= data[j + 1] <= 122:
            out.append(t.cap)
            out.append(b + 32)
        else:
            out.append(b)
    return bytes(out)


def inverse(t: Table, data: bytes) -> bytes:
    """Undo forward: capitals first, then tokens in reverse order."""
    if t.cap >= 0:
        out = bytearray()
        up = False
        for b in data:
            if up:
                out.append(b - 32)
                up = False
            elif b == t.cap:
                up = True
            else:
                out.append(b)
        data = bytes(out)
    for i, code in reversed(t.tokens):
        data = data.replace(bytes([code]), TOKENS[i])
    return data


def write(t: Table) -> bytes:
    """Serialize: ntok, cap (0 = off), then (index, code) per token."""
    out = bytearray([len(t.tokens), max(t.cap, 0)])
    for i, code in t.tokens:
        out += bytes([i, code])
    return bytes(out)


def read(blob: bytes, pos: int) -> tuple[Table, int]:
    """Parse write's output at pos; return (table, position after)."""
    n, cap = blob[pos], blob[pos + 1] or -1
    pos += 2
    tokens = [(blob[pos + 2 * k], blob[pos + 2 * k + 1]) for k in range(n)]
    return Table(tokens, cap), pos + 2 * n
