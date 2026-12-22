"""The credential-shape scanner (ledger/credscan.py).

Each sample is assembled from pieces at run time, so no complete credential
shape appears in this file's source. Every sample is synthetic.
"""
from __future__ import annotations

import inspect
import re

import pytest

from ledger import credscan

# One synthetic sample per shape, keyed by the shape's name.
SAMPLES: dict[str, bytes] = {
    "private-key": b"-----BEGIN " + b"RSA " + b"PRIVATE KEY-----",
    "github-token": b"gh" + b"p_" + b"A1b2C3d4" * 4 + b"E5f6",
    "aws-access-key": b"AK" + b"IA" + b"QWERTYUIOP234567",
    "openai-key": b"s" + b"k-" + b"proj_Abc-123_" + b"x" * 10,
    "slack-token": b"xo" + b"xb-" + b"1234567890-abcdef",
}

# The listed placeholder, assembled here independently of the scanner's list,
# so a change to the list is seen.
PLACEHOLDER = b"s" + b"k-" + b"a" * 20

# Bytes that look close to a shape and must not match it.
NEAR_MISSES: dict[str, bytes] = {
    # a word ending in "sk", a hyphen and 20 or more letters: only the
    # left-boundary rule keeps it from reading as an "sk-" key
    "risk-word": b"ri" + b"sk-" + b"abcdefghijklmnopqrstuvwxyz",
    "aws-15": b"AK" + b"IA" + b"QWERTYUIOP23456",
    "github-35": b"gh" + b"p_" + b"A1b2C3d4" * 4 + b"E5f",
    "public-key": b"-----BEGIN " + b"PUBLIC KEY-----",
    # one short of each documented minimum length
    "openai-19": b"s" + b"k-" + b"A" * 19,
    "slack-9": b"xo" + b"xb-" + b"123456789",
    "github-pat-21": b"git" + b"hub_pat_" + b"A_b" * 7,
    # a letter outside each documented prefix set, at full length
    "slack-xoxc": b"xo" + b"xc-" + b"0123456789",
    "github-ghx": b"gh" + b"x_" + b"A1b2C3d4" * 4 + b"E5f6",
}


def wrap(sample: bytes) -> bytes:
    """``sample`` inside a document, away from its start."""
    return b"# Notes\n\nsee: " + sample + b"\n\nend\n"


@pytest.mark.parametrize("shape", sorted(SAMPLES))
def test_each_shape_is_found_by_name_at_its_offset(shape):
    data = wrap(SAMPLES[shape])
    assert credscan.scan(data) == (credscan.Hit(shape, data.index(SAMPLES[shape])),)


def test_the_shape_list_is_the_five_named_shapes():
    assert credscan.SHAPE_NAMES == (
        "private-key", "github-token", "aws-access-key", "openai-key", "slack-token",
    )
    assert set(SAMPLES) == set(credscan.SHAPE_NAMES)


@pytest.mark.parametrize("name", sorted(NEAR_MISSES))
def test_near_misses_are_not_found(name):
    assert credscan.scan(wrap(NEAR_MISSES[name])) == ()


@pytest.mark.parametrize(
    "header",
    [
        b"RSA PRIVATE KEY",
        b"EC PRIVATE KEY",
        b"DSA PRIVATE KEY",
        b"OPENSSH PRIVATE KEY",
        b"ENCRYPTED PRIVATE KEY",
        b"PRIVATE KEY",
        # two words: the rule is zero or more words, not zero or one
        b"FOO BAR PRIVATE KEY",
    ],
)
def test_every_private_key_header_is_found(header):
    data = b"-----BEGIN " + header + b"-----\n"
    assert credscan.scan(data) == (credscan.Hit("private-key", 0),)


@pytest.mark.parametrize(
    "token",
    [
        b"gh" + b"o_" + b"z" * 36,
        b"gh" + b"u_" + b"9" * 36,
        b"gh" + b"s_" + b"Q" * 40,
        b"gh" + b"r_" + b"a1" * 18,
        b"git" + b"hub_pat_" + b"A_b" * 8,
    ],
)
def test_every_github_prefix_is_found(token):
    assert credscan.scan(token) == (credscan.Hit("github-token", 0),)


@pytest.mark.parametrize(
    "token",
    [b"xo" + b"x" + letter + b"-" + b"0123456789" for letter in (b"a", b"b", b"p", b"r", b"s")],
)
def test_every_slack_letter_is_found(token):
    assert credscan.scan(token) == (credscan.Hit("slack-token", 0),)


def test_an_aws_key_needs_exactly_sixteen_and_no_letter_or_digit_after():
    key = b"AS" + b"IA" + b"ABCDEFGHIJKLMNOP"
    assert credscan.scan(key) == (credscan.Hit("aws-access-key", 0),)
    assert credscan.scan(key + b".") == (credscan.Hit("aws-access-key", 0),)
    for tail in (b"Q", b"q", b"7"):
        assert credscan.scan(key + tail) == (), tail
    # lowercase inside the sixteen is not the shape
    assert credscan.scan(b"AK" + b"IA" + b"abcdefghijklmnop") == ()


@pytest.mark.parametrize("before", [b"a", b"Z", b"0", b"_"])
def test_a_token_after_a_letter_digit_or_underscore_is_not_found(before):
    for shape in ("github-token", "aws-access-key", "openai-key", "slack-token"):
        assert credscan.scan(before + SAMPLES[shape]) == (), (shape, before)


@pytest.mark.parametrize("before", [b"", b" ", b"-", b"=", b"\x00", b"\xff", b"\n"])
def test_a_token_at_the_start_or_after_another_byte_is_found(before):
    for shape in ("github-token", "aws-access-key", "openai-key", "slack-token"):
        assert credscan.scan(before + SAMPLES[shape]) == (
            credscan.Hit(shape, len(before)),
        ), (shape, before)


def test_binary_bytes_are_scanned_and_hits_are_ordered_by_offset():
    data = (
        b"\x00\xff\xfe" + SAMPLES["slack-token"] + b"\x00"
        + SAMPLES["private-key"] + b"\xff" + SAMPLES["slack-token"]
    )
    hits = credscan.scan(data)
    assert hits == (
        credscan.Hit("slack-token", 3),
        credscan.Hit("private-key", data.index(SAMPLES["private-key"])),
    )


def test_describe_names_shapes_and_offsets_and_never_the_bytes():
    data = wrap(SAMPLES["openai-key"]) + SAMPLES["aws-access-key"]
    hits = credscan.scan(data)
    text = credscan.describe(hits)
    assert text == (
        f"openai-key at byte {data.index(SAMPLES['openai-key'])}, "
        f"aws-access-key at byte {data.index(SAMPLES['aws-access-key'])}"
    )
    for sample in SAMPLES.values():
        assert sample.decode() not in text
    assert credscan.shape_names(hits) == "openai-key, aws-access-key"


def test_clean_bytes_have_no_hit():
    assert credscan.scan(b"") == ()
    assert credscan.scan(b"# Brief\n\nTask-1: a risk-free plan, sk- alone.\n") == ()


# ---- the listed placeholder ---------------------------------------------------


@pytest.mark.parametrize(
    "data",
    [
        PLACEHOLDER,
        b"E       assert b'" + PLACEHOLDER + b"' == b''",
        b"key |" + PLACEHOLDER + b'" end',
        b"\x00" + PLACEHOLDER + b"\xff",
        b"\xff" + PLACEHOLDER + b"\x00",
        "é".encode() + PLACEHOLDER + "é".encode(),
    ],
    ids=[
        "alone",
        "quoted-in-a-runner-line",
        "pipe-before-quote-after",
        "nul-before-0xff-after",
        "0xff-before-nul-after",
        "between-multibyte-characters",
    ],
)
def test_the_listed_placeholder_standing_alone_is_not_found(data):
    hits = credscan.scan(data)
    assert hits == ()


@pytest.mark.parametrize(
    "lead",
    [PLACEHOLDER + b" ", PLACEHOLDER + b"\n" + PLACEHOLDER + b"\n"],
    ids=["after-one", "after-two"],
)
def test_a_match_after_an_excused_placeholder_is_still_found(lead):
    hits = credscan.scan(lead + SAMPLES["openai-key"])
    offset = len(lead)
    assert hits == (credscan.Hit("openai-key", offset),)


def test_hits_after_an_excused_placeholder_are_ordered_by_offset():
    lead = PLACEHOLDER + b" "
    data = lead + SAMPLES["slack-token"] + b" " + SAMPLES["openai-key"]
    hits = credscan.scan(data)
    expected = (
        credscan.Hit("slack-token", len(lead)),
        credscan.Hit("openai-key", data.index(SAMPLES["openai-key"])),
    )
    assert hits == expected


@pytest.mark.parametrize(
    "tail",
    [b"a", b"7", b"_", b"-x", b"-"],
    ids=["letter", "digit", "underscore", "hyphen-and-letter", "lone-hyphen"],
)
def test_the_placeholder_followed_by_a_run_byte_is_found(tail):
    hits = credscan.scan(PLACEHOLDER + tail)
    assert hits == (credscan.Hit("openai-key", 0),)


def test_the_placeholder_after_a_word_and_a_hyphen_is_found():
    lead = b"task-"
    hits = credscan.scan(lead + PLACEHOLDER)
    assert hits == (credscan.Hit("openai-key", len(lead)),)


@pytest.mark.parametrize(
    "body",
    [b"A" * 20, b"b" * 20, b"a" * 19 + b"b"],
    ids=["upper-case", "another-letter", "last-byte-differs"],
)
def test_a_token_that_is_not_byte_equal_to_the_listed_one_is_found(body):
    hits = credscan.scan(b"s" + b"k-" + body)
    assert hits == (credscan.Hit("openai-key", 0),)


def test_another_shape_with_a_repeated_byte_body_is_found():
    hits = credscan.scan(b"gh" + b"p_" + b"a" * 36)
    assert hits == (credscan.Hit("github-token", 0),)


def test_every_listed_placeholder_is_admitted_and_the_list_is_the_one_entry():
    verdicts = [credscan.admits(entry) for entry in credscan.PLACEHOLDERS]
    assert verdicts == [True]
    is_the_one_entry = credscan.PLACEHOLDERS == frozenset({PLACEHOLDER})
    assert is_the_one_entry


def test_no_shape_matches_inside_a_listed_placeholder():
    inner = [
        name
        for entry in credscan.PLACEHOLDERS
        for name, pattern in credscan.SHAPES
        if pattern.search(entry, 1)
    ]
    assert inner == []


@pytest.mark.parametrize(
    "entry",
    [
        b"s" + b"k-" + b"a" * 10 + b"b" * 10,
        b"s" + b"k-" + b"a" * 19,
        SAMPLES["private-key"],
    ],
    ids=["mixed-body", "matches-no-shape", "private-key-header"],
)
def test_an_entry_the_rules_do_not_allow_is_not_admitted(entry):
    admitted = credscan.admits(entry)
    assert admitted is False


def test_an_entry_with_a_byte_outside_the_token_run_is_not_admitted(monkeypatch):
    # No token shape matches such a byte today, so a stand-in pattern does:
    # only the token-run rule is left to refuse the entry.
    dotted = b"s" + b"k-" + b"." * 20
    stand_in = (("openai-key", re.compile(re.escape(dotted))),)
    monkeypatch.setattr(credscan, "SHAPES", stand_in)
    admitted = credscan.admits(dotted)
    assert admitted is False


def test_an_entry_of_the_private_key_shape_is_not_admitted(monkeypatch):
    # A real header also holds spaces, which the token-run rule refuses; a
    # stand-in pattern under the same name leaves only this rule.
    stand_in = (("private-key", re.compile(re.escape(PLACEHOLDER))),)
    monkeypatch.setattr(credscan, "SHAPES", stand_in)
    admitted = credscan.admits(PLACEHOLDER)
    assert admitted is False


def test_a_listed_private_key_header_is_still_found(monkeypatch):
    header = SAMPLES["private-key"]
    monkeypatch.setattr(credscan, "PLACEHOLDERS", credscan.PLACEHOLDERS | {header})
    hits = credscan.scan(header)
    assert hits == (credscan.Hit("private-key", 0),)


def test_scan_takes_the_bytes_and_nothing_else():
    parameters = list(inspect.signature(credscan.scan).parameters)
    assert parameters == ["data"]


# The five Slack prefixes, assembled here in pieces and independently of the
# scanner's table, so a change to the table is seen.
SLACK_PREFIXES = tuple(
    b"xo" + b"x" + letter + b"-" for letter in (b"a", b"b", b"p", b"r", b"s")
)


@pytest.mark.parametrize(
    "token",
    [
        b"xo" + b"xb-" + b"2345678901" + b"-" + b"3456789012" + b"-" + b"AbCdEfGhIjKlMnOpQrStUvWx",
        b"xo" + b"xp-" + b"2345678901" + b"-" + b"3456789012" + b"-" + b"4567890123"
        + b"-" + b"0a1b2c3d4e5f60718293a4b5c6d7e8f9",
    ],
    ids=["bot", "user"],
)
def test_real_shaped_slack_bot_and_user_tokens_are_found(token):
    data = wrap(token)
    assert credscan.scan(data) == (credscan.Hit("slack-token", data.index(token)),)


@pytest.mark.parametrize("prefix", SLACK_PREFIXES, ids=lambda p: p.decode())
def test_a_repeated_byte_run_after_each_slack_prefix_is_admitted(prefix):
    admitted = credscan.admits(prefix + b"a" * 10)
    assert admitted is True


@pytest.mark.parametrize("prefix", SLACK_PREFIXES, ids=lambda p: p.decode())
def test_a_run_after_a_slack_prefix_removed_from_the_table_is_not_admitted(
    prefix, monkeypatch
):
    kept = tuple(p for p in credscan._PREFIXES["slack-token"] if p != prefix)
    monkeypatch.setitem(credscan._PREFIXES, "slack-token", kept)
    admitted = credscan.admits(prefix + b"a" * 10)
    assert admitted is False


def test_the_prefix_table_holds_the_same_prefixes():
    assert credscan._PREFIXES == {
        "github-token": (
            b"gh" + b"p_", b"gh" + b"o_", b"gh" + b"u_", b"gh" + b"s_", b"gh" + b"r_",
            b"git" + b"hub_pat_",
        ),
        "aws-access-key": (b"AK" + b"IA", b"AS" + b"IA"),
        "openai-key": (b"s" + b"k-",),
        "slack-token": SLACK_PREFIXES,
    }
