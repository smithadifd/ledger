"""Find known credential shapes in a document's bytes.

One scanner for every place a document's bytes are checked: ``doc add``
(before anything is written), restore and replay (before anything is
inserted), and ``ledger export`` (before any event file is written). It
reads bytes, not text, so a binary document is scanned too. A hit names the
shape and the byte offset where it starts, never the bytes that matched, so
no refusal built from it can print a credential.

The scan is a tripwire for a few common shapes, not a secret detector: a
credential in any other shape passes it.

The shapes:

- ``private-key``: five hyphens, ``BEGIN ``, zero or more words of uppercase
  letters each followed by one space, then ``PRIVATE KEY`` and five hyphens
  (RSA, EC, DSA, OpenSSH, encrypted and plain PKCS 8 headers).
- ``github-token``: ``ghp_``, ``gho_``, ``ghu_``, ``ghs_`` or ``ghr_`` and at
  least 36 ASCII letters or digits; or ``github_pat_`` and at least 22 ASCII
  letters, digits or underscores.
- ``aws-access-key``: ``AKIA`` or ``ASIA`` and exactly 16 uppercase ASCII
  letters or digits, with no further letter or digit after them.
- ``openai-key``: ``sk-`` and at least 20 ASCII letters, digits, hyphens or
  underscores.
- ``slack-token``: ``xox``, one of ``a``, ``b``, ``p``, ``r`` or ``s``, a
  hyphen, and at least 10 ASCII letters, digits or hyphens.

Every shape but ``private-key`` is a token shape: it matches only at the
start of the bytes or after a byte that is not an ASCII letter, digit or
underscore, so a word such as ``risk-`` or ``task-`` followed by letters is
not read as the start of an ``sk-`` key.

One kind of match is not reported: a placeholder listed in ``PLACEHOLDERS``,
a known test value that is not a credential. The one entry is ``sk-``
followed by twenty ``a``. A match is excused only when its shape is a token
shape, its bytes are exactly a listed entry, and the byte before it and the
byte after it are each absent or not an ASCII letter, digit, hyphen or
underscore; later matches of the same shape are still looked at. The list is
a constant in this module, and nothing outside it adds an entry. So an empty
result no longer means that no pattern matched: text that passes the scan,
such as a kind or item id that an export refusal prints, can show the
placeholder.
"""
from __future__ import annotations

import re
import string
from dataclasses import dataclass

# A token shape starts at the beginning of the bytes or after a byte that is
# not an ASCII letter, digit or underscore.
_TOKEN_START = rb"(?<![A-Za-z0-9_])"

SHAPES: tuple[tuple[str, re.Pattern[bytes]], ...] = (
    ("private-key", re.compile(rb"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----")),
    (
        "github-token",
        re.compile(
            _TOKEN_START + rb"(?:gh[pousr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{22})"
        ),
    ),
    (
        "aws-access-key",
        re.compile(_TOKEN_START + rb"(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Za-z0-9])"),
    ),
    ("openai-key", re.compile(_TOKEN_START + rb"sk-[A-Za-z0-9_-]{20}")),
    ("slack-token", re.compile(_TOKEN_START + rb"xox[abprs]-[A-Za-z0-9-]{10}")),
)
SHAPE_NAMES = tuple(name for name, _pattern in SHAPES)

# Tokens that match a token shape and are known not to be credentials, excused
# by their exact bytes (``admits`` states what may be listed). Written in
# pieces, so this file holds no complete token.
PLACEHOLDERS: frozenset[bytes] = frozenset({b"s" + b"k-" + b"a" * 20})

# The bytes a token runs on through. A listed placeholder with one of these
# directly before or after it is part of a longer run, and is reported.
_RUN_BYTES = frozenset((string.ascii_letters + string.digits + "_-").encode("ascii"))

# The literal prefix of each token shape, for ``admits``: a compiled pattern
# does not give it up. ``private-key`` is not a token shape and has none. The
# Slack prefixes are written in pieces, as ``PLACEHOLDERS`` is, so a secret
# scan that matches a bare Slack prefix does not read this table as a token.
_PREFIXES: dict[str, tuple[bytes, ...]] = {
    "github-token": (b"ghp_", b"gho_", b"ghu_", b"ghs_", b"ghr_", b"github_pat_"),
    "aws-access-key": (b"AKIA", b"ASIA"),
    "openai-key": (b"sk-",),
    "slack-token": (
        b"xo" + b"xa-", b"xo" + b"xb-", b"xo" + b"xp-", b"xo" + b"xr-", b"xo" + b"xs-",
    ),
}


def admits(entry: bytes) -> bool:
    """Whether ``entry`` may be listed in ``PLACEHOLDERS``. All must hold:
    every byte is an ASCII letter, digit, hyphen or underscore; exactly one
    pattern in ``SHAPES`` matches the whole of it, and that shape is not
    ``private-key``; and the bytes after the shape's prefix are one byte
    repeated. The tests hold every entry to this; nothing checks it at
    import."""
    if not _RUN_BYTES.issuperset(entry):
        return False
    matched = [name for name, pattern in SHAPES if pattern.fullmatch(entry)]
    if len(matched) != 1:
        return False
    if "private-key" in matched:
        return False
    # No prefix starts another, so the one that starts ``entry`` is the
    # matched shape's.
    return any(
        len(set(entry[len(prefix):])) == 1
        for prefixes in _PREFIXES.values()
        for prefix in prefixes
        if entry.startswith(prefix)
    )


@dataclass(frozen=True)
class Hit:
    """One shape found: its name and the byte offset of its first match that
    is not an excused placeholder."""

    shape: str
    offset: int


def _excused(shape: str, data: bytes, match: re.Match[bytes]) -> bool:
    """Whether ``match`` is not reported: a token shape's match whose bytes
    are a listed placeholder, with no run byte directly before or after it.
    It reads those two neighbours only, however long the run around it."""
    if shape == "private-key" or match.group() not in PLACEHOLDERS:
        return False
    start, end = match.span()
    # The start of the bytes is tested first: ``data[-1]`` is the last byte.
    if start != 0 and data[start - 1] in _RUN_BYTES:
        return False
    return end == len(data) or data[end] not in _RUN_BYTES


def scan(data: bytes) -> tuple[Hit, ...]:
    """Every listed shape found in ``data``, each once, at the offset of its
    first match that is not an excused placeholder, ordered by offset. Empty
    when there is no match, or every match is excused."""
    hits = []
    for name, pattern in SHAPES:
        for match in pattern.finditer(data):
            if not _excused(name, data, match):
                hits.append(Hit(name, match.start()))
                break
    return tuple(sorted(hits, key=lambda hit: (hit.offset, hit.shape)))


def describe(hits: tuple[Hit, ...]) -> str:
    """``hits`` as text: each shape name and its byte offset, never the
    matched bytes."""
    return ", ".join(f"{hit.shape} at byte {hit.offset}" for hit in hits)


def shape_names(hits: tuple[Hit, ...]) -> str:
    """The shape names in ``hits``, comma-separated."""
    return ", ".join(hit.shape for hit in hits)
