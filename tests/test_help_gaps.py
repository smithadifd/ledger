"""Help and the short contract say how append-many reads its input, what an
empty result looks like, and which types, stop keys and phases are allowed.

Keys, types and phases are read from the code, and each example is run, so
the text cannot drift from what the verbs do.
"""
from __future__ import annotations

import io
import json
import re
import sys
from pathlib import Path

import pytest

from ledger.cli import main
from ledger.schema import ITEM_TYPES, PHASES, SCHEMAS
from ledger.verbs import EXIT_NOT_FOUND
from ledger.verbs.append_many import OPTIONAL_FIELDS, REQUIRED_FIELDS
from ledger.verbs.resume import SHORT_FORM

ROOT = Path(__file__).resolve().parents[1]
CLI_DOC = (ROOT / "docs" / "cli.md").read_text(encoding="utf-8")
PAGE = (ROOT / "docs" / "agent-contract.md").read_text(encoding="utf-8")

# Each verb with a read that matches nothing on a ledger whose one item is closed.
EMPTY_READS = {
    "search": ["search", "zzzunmatched"],
    "query": ["query", "--status", "open"],
    "ready": ["ready"],
    "events": ["events", "--until", "2000-01-01"],
    "decisions": ["decisions"],
    "links": ["links", "it-1"],
    "questions": ["questions"],
}


def squash(text: str) -> str:
    return " ".join(text.split())


def verb_help(capsys, verb: str) -> str:
    assert main([verb, "--help"]) == 0
    return capsys.readouterr().out


@pytest.fixture
def db(tmp_path, monkeypatch, capsys) -> str:
    monkeypatch.setenv("LEDGER_HARNESS", "pytest")
    path = str(tmp_path / "ledger.db")
    assert main(["--db", path, "new", "--id", "it-1", "--type", "ticket", "--title", "t"]) == 0
    capsys.readouterr()
    return path


def append_many_text(capsys, where: str) -> str:
    if where == "help":
        return verb_help(capsys, "append-many")
    if where == "cli.md":
        return CLI_DOC.split("**`append-many ITEM", 1)[1].split("\n## ", 1)[0]
    return PAGE.split("To write several events on one item", 1)[1].split("\n## ", 1)[0]


@pytest.mark.parametrize("where", ["help", "cli.md", "contract page"])
def test_append_many_input_is_stated(capsys, where: str) -> None:
    text = append_many_text(capsys, where)
    assert "standard input" in squash(text)
    assert "JSON array" in squash(text)
    # Outside the example, so a key the example happens to use still counts
    # only when the text names it.
    prose = re.sub(r"echo '.*?'", "", text, flags=re.S)
    for key in REQUIRED_FIELDS + OPTIONAL_FIELDS:
        pattern = rf"^  {key} " if where == "help" else rf"`{key}`"
        assert re.search(pattern, prose, re.M), f"{where} does not name the key {key}"


@pytest.mark.parametrize("where", ["help", "cli.md", "contract page"])
def test_append_many_example_runs(capsys, monkeypatch, db: str, where: str) -> None:
    text = append_many_text(capsys, where)
    match = re.search(r"echo '(\[.*?\])' \|\s+ledger append-many \S+", text, re.S)
    assert match, f"{where} has no example"
    batch = json.loads(match.group(1))
    monkeypatch.setattr(sys, "stdin", io.StringIO(match.group(1)))
    assert main(["--json", "--db", db, "append-many", "it-1"]) == 0
    events = json.loads(capsys.readouterr().out)["data"]["events"]
    assert [e["kind"] for e in events] == [e["kind"] for e in batch]


@pytest.mark.parametrize("verb", EMPTY_READS)
def test_an_empty_result_is_what_the_help_says(capsys, db: str, verb: str) -> None:
    text = squash(verb_help(capsys, verb))
    assert "When nothing matches, the exit code is 1" in text
    assert "ok false with error.code empty" in text

    assert main(["--db", db, "state", "it-1", "--status", "closed"]) == 0
    capsys.readouterr()
    assert main(["--json", "--db", db, *EMPTY_READS[verb]]) == EXIT_NOT_FOUND
    body = json.loads(capsys.readouterr().out)
    assert (body["ok"], body["data"], body["error"]["code"]) == (False, None, "empty")


def test_the_empty_result_convention_is_in_the_cli_reference() -> None:
    section = squash(CLI_DOC.split("**An empty result.**", 1)[1].split("\n## ", 1)[0])
    for verb in EMPTY_READS:
        assert f"`{verb}`" in section, verb
    assert "exit 1" in section and "`ok: false` with `error.code` `empty`" in section


def test_the_short_form_names_the_types_beside_new() -> None:
    lines = SHORT_FORM.splitlines()
    [at] = [i for i, line in enumerate(lines) if line.startswith("- item opened:")]
    assert "ledger new --type TYPE" in lines[at]
    listed = re.search(r"TYPE: ([a-z, ]+);", lines[at + 1])
    assert listed, lines[at + 1]
    assert tuple(listed.group(1).split(", ")) == ITEM_TYPES


def test_the_short_form_names_the_stop_keys_and_phases() -> None:
    schema = SCHEMAS[("item.stopped", 1)]
    keys = re.search(
        r"item\.stopped payload keys: ([a-z, ]+) \(required\); ([a-z, ]+) \(optional\)",
        SHORT_FORM,
    )
    assert keys, "the short form does not list the item.stopped keys"
    required, optional = (set(re.split(r", | and ", part)) for part in keys.groups())
    assert required == set(schema["required"])
    assert optional == set(schema["optional"])
    assert f"phase is one of {', '.join(PHASES)}." in SHORT_FORM


def test_the_short_form_says_append_takes_the_item_as_a_flag() -> None:
    assert "ledger append, which takes the item as --item ITEM" in squash(SHORT_FORM)
