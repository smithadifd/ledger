"""``spec amend``: the next full spec version from only the fields that change.

A given flag replaces its field, an omitted one carries the current version's
value, and an empty value clears an optional field; title and body cannot be
cleared. ``--expect-revision`` is required and checked inside the write
transaction that reads the current spec. The result is a full ``item.spec``
from the writer ``set`` uses: the same content hash, the same unchanged no-op
and the same item-text rule. An item with no spec is refused
``no_spec_use_set``, which points at ``set``.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

import pytest

from ledger import ValidationError
from ledger.store import StaleRevision, open_ledger
from ledger.verbs import EXIT_NOT_FOUND, EXIT_STALE, EXIT_USAGE
from ledger.verbs.resume import SHORT_FORM
from ledger.verbs.spec import amend_spec, content_hash

from test_cli import invoke, seed

ROOT = Path(__file__).resolve().parents[2]
ITEM = "it-1"
FULL = {
    "title": "Spec title",
    "body_md": "Build the thing.\n",
    "acceptance": "- it runs\n- it is checked",
    "size": "M",
    "merge_class": "MC-2",
    "source": "roadmap.md:12",
    "source_rev": "3f2a9c1",
}
NEW = {
    "title": "Another title",
    "body_md": "Build the other thing.\n",
    "acceptance": "- it ships",
    "size": "L",
    "merge_class": "MC-3",
    "source": "roadmap.md:40",
    "source_rev": "9c1f2a3",
}
FLAGS = {
    "title": "--title",
    "body_md": "--body",
    "acceptance": "--acceptance",
    "size": "--size",
    "merge_class": "--merge-class",
    "source": "--source",
    "source_rev": "--source-rev",
}


@pytest.fixture
def db(tmp_path: Path, monkeypatch) -> str:
    path = str(tmp_path / "ledger.db")
    seed(monkeypatch, path, ITEM)
    return path


def cli_json(monkeypatch, db: str, *argv: str, env=None):
    code, out, err = invoke(monkeypatch, ["--json", "--db", db, *argv], env=env)
    return code, (json.loads(out) if out.strip() else None), err


def argv_for(content: dict) -> list[str]:
    argv: list[str] = []
    for name, value in content.items():
        argv += [FLAGS[name], value]
    return argv


def set_full(monkeypatch, db: str) -> dict:
    code, body, err = cli_json(monkeypatch, db, "spec", "set", ITEM, *argv_for(FULL))
    assert code == 0, err
    assert body["data"]["version"] == 1, body
    return body


def revision(monkeypatch, db: str) -> int:
    code, body, err = cli_json(monkeypatch, db, "query", "--item", ITEM)
    assert code == 0, err
    return body["data"]["items"][0]["revision"]


def amend(monkeypatch, db: str, *argv: str, expect=None, env=None, item: str = ITEM):
    seen = revision(monkeypatch, db) if expect is None else expect
    return cli_json(
        monkeypatch, db, "spec", "amend", item, "--expect-revision", str(seen), *argv,
        env=env,
    )


def shown(monkeypatch, db: str, version: int | None = None) -> dict:
    argv = ["spec", "show", ITEM]
    if version is not None:
        argv += ["--version", str(version)]
    code, body, err = cli_json(monkeypatch, db, *argv)
    assert code == 0, err
    return body["data"]


def fields(data: dict) -> dict:
    return {name: data.get(name) for name in FULL}


def event_count(db: str) -> int:
    conn = sqlite3.connect(db)
    try:
        return conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    finally:
        conn.close()


def spec_payloads(db: str) -> list[dict]:
    with open_ledger(db, create=False) as lg:
        return [e.payload for e in lg.events(item_id=ITEM, kind="item.spec")]


def note(monkeypatch, db: str, text: str) -> None:
    code, _out, err = invoke(monkeypatch, ["--db", db, "note", ITEM, "--text", text])
    assert code == 0, err


# ---- carry ------------------------------------------------------------------


def test_amending_only_the_body_reads_back_the_other_fields_unchanged(
    db, monkeypatch
) -> None:
    set_full(monkeypatch, db)
    code, body, err = amend(monkeypatch, db, "--body", NEW["body_md"])
    assert code == 0, err
    assert body["data"]["unchanged"] is False and body["data"]["version"] == 2, body
    after = shown(monkeypatch, db)
    assert after["version"] == 2
    for name in FULL:
        if name != "body_md":
            assert after[name] == FULL[name], (name, after[name])
    assert after["body_md"] == NEW["body_md"]
    code, diff, err = cli_json(monkeypatch, db, "spec", "diff", ITEM)
    assert code == 0, err
    assert diff["data"]["changed"] == ["body_md"]


@pytest.mark.parametrize(
    "field", ["title", "body_md", "acceptance", "size", "merge_class", "source"]
)
def test_amending_one_field_carries_every_other(db, monkeypatch, field) -> None:
    set_full(monkeypatch, db)
    code, body, err = amend(monkeypatch, db, FLAGS[field], NEW[field])
    assert code == 0, err
    assert body["data"]["unchanged"] is False and body["data"]["version"] == 2, body
    assert fields(shown(monkeypatch, db)) == {**FULL, field: NEW[field]}
    assert fields(shown(monkeypatch, db, 1)) == FULL


def test_body_file_replaces_the_body_and_carries_the_rest(
    db, monkeypatch, tmp_path
) -> None:
    set_full(monkeypatch, db)
    body_file = tmp_path / "body.md"
    body_file.write_bytes(NEW["body_md"].encode("utf-8"))
    code, _body, err = amend(monkeypatch, db, "--body-file", str(body_file))
    assert code == 0, err
    assert fields(shown(monkeypatch, db)) == {**FULL, "body_md": NEW["body_md"]}


def test_several_fields_in_one_amend(db, monkeypatch) -> None:
    set_full(monkeypatch, db)
    code, _body, err = amend(
        monkeypatch, db, "--size", NEW["size"], "--title", NEW["title"]
    )
    assert code == 0, err
    assert fields(shown(monkeypatch, db)) == {
        **FULL, "size": NEW["size"], "title": NEW["title"],
    }


# ---- clearing -----------------------------------------------------------------


@pytest.mark.parametrize("field", ["acceptance", "size", "merge_class", "source"])
def test_an_empty_value_clears_an_optional_field(db, monkeypatch, field) -> None:
    set_full(monkeypatch, db)
    code, body, err = amend(monkeypatch, db, FLAGS[field], "")
    assert code == 0, err
    assert body["data"]["unchanged"] is False and body["data"]["version"] == 2, body
    assert fields(shown(monkeypatch, db)) == {**FULL, field: None}
    assert field not in spec_payloads(db)[-1]


def test_clearing_source_rev_lands_with_a_content_change(db, monkeypatch) -> None:
    set_full(monkeypatch, db)
    code, _body, err = amend(
        monkeypatch, db, "--body", NEW["body_md"], "--source-rev", ""
    )
    assert code == 0, err
    assert fields(shown(monkeypatch, db)) == {
        **FULL, "body_md": NEW["body_md"], "source_rev": None,
    }


def test_a_source_rev_alone_is_not_compared_as_in_set(db, monkeypatch) -> None:
    set_full(monkeypatch, db)
    before = event_count(db)
    code, body, err = amend(monkeypatch, db, "--source-rev", NEW["source_rev"])
    assert code == 0, err
    assert body["data"]["unchanged"] is True and body["data"]["version"] == 1, body
    assert event_count(db) == before


@pytest.mark.parametrize(
    "flag,message",
    [
        ("--title", "spec amend cannot clear --title"),
        ("--body", "spec amend cannot clear the body"),
    ],
)
def test_a_required_field_cannot_be_cleared(db, monkeypatch, flag, message) -> None:
    set_full(monkeypatch, db)
    before = event_count(db)
    code, body, _err = amend(monkeypatch, db, flag, "")
    assert code == EXIT_USAGE, body
    assert body["error"]["code"] == "usage"
    assert message in body["error"]["message"], body["error"]
    assert event_count(db) == before


def test_an_empty_body_file_cannot_clear_the_body(db, monkeypatch, tmp_path) -> None:
    set_full(monkeypatch, db)
    empty = tmp_path / "empty.md"
    empty.write_bytes(b"")
    before = event_count(db)
    code, body, _err = amend(monkeypatch, db, "--body-file", str(empty))
    assert code == EXIT_USAGE, body
    assert "spec amend cannot clear the body" in body["error"]["message"]
    assert event_count(db) == before


@pytest.mark.parametrize("flag", ["--size", "--merge-class"])
def test_set_refuses_an_empty_size_or_merge_class(db, monkeypatch, flag) -> None:
    before = event_count(db)
    code, body, _err = cli_json(
        monkeypatch, db, "spec", "set", ITEM, "--title", "T", "--body", "b", flag, ""
    )
    assert code == EXIT_USAGE, body
    assert f"spec set does not take an empty {flag}" in body["error"]["message"]
    assert event_count(db) == before


# ---- the revision check -------------------------------------------------------


@pytest.mark.parametrize(
    "argv", [("--body", NEW["body_md"]), ("--size", FULL["size"])], ids=["change", "same"]
)
def test_a_stale_expect_revision_is_refused_and_writes_nothing(
    db, monkeypatch, argv
) -> None:
    set_full(monkeypatch, db)
    seen = revision(monkeypatch, db)
    note(monkeypatch, db, "the item moved")
    before = event_count(db)
    code, body, _err = amend(monkeypatch, db, *argv, expect=seen)
    assert code == EXIT_STALE, body
    assert body["error"]["code"] == "stale_revision"
    assert event_count(db) == before
    assert [p["version"] for p in spec_payloads(db)] == [1]
    assert fields(shown(monkeypatch, db)) == FULL


def test_expect_revision_is_required(db, monkeypatch) -> None:
    set_full(monkeypatch, db)
    before = event_count(db)
    code, body, _err = cli_json(
        monkeypatch, db, "spec", "amend", ITEM, "--body", NEW["body_md"]
    )
    assert code == EXIT_USAGE, body
    assert "spec amend needs --expect-revision" in body["error"]["message"]
    assert event_count(db) == before


def test_a_write_before_the_transaction_opens_is_caught(db, monkeypatch) -> None:
    set_full(monkeypatch, db)
    with open_ledger(db, create=False) as lg:
        seen = lg.events(item_id=ITEM)[-1].id
        real_transaction = lg.transaction

        @contextmanager
        def racing_transaction():
            with open_ledger(db, create=False) as other:
                other.append(
                    kind="item.state",
                    payload={"status": "closed"},
                    item_id=ITEM,
                    idempotency_key="race-close",
                )
            with real_transaction():
                yield

        monkeypatch.setattr(lg, "transaction", racing_transaction)
        with pytest.raises(StaleRevision):
            amend_spec(lg, ITEM, {"size": "L"}, expect_revision=seen, harness="pytest")
    assert [p["version"] for p in spec_payloads(db)] == [1]


# ---- unchanged ----------------------------------------------------------------


@pytest.mark.parametrize(
    "argv",
    [
        (),
        ("--size", FULL["size"]),
        ("--title", FULL["title"], "--acceptance", FULL["acceptance"]),
        ("--source", FULL["source"]),
    ],
    ids=["no-flags", "same-size", "same-title-and-acceptance", "same-source"],
)
def test_an_amend_that_changes_nothing_reports_unchanged(db, monkeypatch, argv) -> None:
    v1 = set_full(monkeypatch, db)
    before = event_count(db)
    code, body, err = amend(monkeypatch, db, *argv)
    assert code == 0, err
    assert body["data"]["unchanged"] is True and body["data"]["version"] == 1, body
    assert body["data"]["event"]["id"] == v1["data"]["event"]["id"]
    assert event_count(db) == before


def test_the_unchanged_text_line_is_sets(db, monkeypatch) -> None:
    set_full(monkeypatch, db)
    seen = revision(monkeypatch, db)
    code, out, err = invoke(
        monkeypatch,
        ["--db", db, "spec", "amend", ITEM, "--expect-revision", str(seen),
         "--size", FULL["size"]],
    )
    assert code == 0, err
    assert out == f"spec\t{ITEM}\tv1\tunchanged\n"


# ---- no spec, no item -----------------------------------------------------------


def test_an_item_with_no_spec_is_refused_toward_set(db, monkeypatch) -> None:
    before = event_count(db)
    code, body, _err = amend(monkeypatch, db, "--body", NEW["body_md"])
    assert code == EXIT_NOT_FOUND, body
    assert body["error"]["code"] == "no_spec_use_set"
    assert f"ledger spec set {ITEM}" in body["error"]["message"]
    assert event_count(db) == before
    assert spec_payloads(db) == []


def test_a_missing_item_keeps_its_not_found_refusal(db, monkeypatch) -> None:
    before = event_count(db)
    code, body, _err = amend(
        monkeypatch, db, "--body", "x", expect=1, item="it-missing"
    )
    assert code == EXIT_NOT_FOUND, body
    assert body["error"]["code"] == "not_found"
    assert event_count(db) == before


# ---- the same writer as set ---------------------------------------------------


def test_the_amended_version_is_a_full_spec_from_sets_writer(db, monkeypatch) -> None:
    set_full(monkeypatch, db)
    code, _body, err = amend(monkeypatch, db, "--size", NEW["size"])
    assert code == 0, err
    expected = {**FULL, "size": NEW["size"]}
    with open_ledger(db, create=False) as lg:
        v2 = lg.events(item_id=ITEM, kind="item.spec")[-1]
    assert v2.payload["version"] == 2
    assert v2.idempotency_key == f"spec:{ITEM}:v2"
    assert {name: v2.payload.get(name) for name in FULL} == expected
    assert v2.payload["content_hash"] == content_hash(expected)
    # set with the same full content now reports unchanged: same hash, same source.
    code, again, err = cli_json(monkeypatch, db, "spec", "set", ITEM, *argv_for(expected))
    assert code == 0, err
    assert again["data"]["unchanged"] is True and again["data"]["version"] == 2


def test_amend_keeps_the_item_text_rule(db, monkeypatch) -> None:
    set_full(monkeypatch, db)
    before = event_count(db)
    code, body, _err = amend(monkeypatch, db, "--title", "a\x1bb")
    assert code == 3, body
    assert body["error"]["code"] == "validation"
    assert "display_control_character:item.spec.title" in body["error"]["message"]
    assert event_count(db) == before


def test_amend_needs_the_harness(db, monkeypatch) -> None:
    set_full(monkeypatch, db)
    before = event_count(db)
    code, body, _err = amend(
        monkeypatch, db, "--body", NEW["body_md"], env={"LEDGER_HARNESS": None}
    )
    assert code == 3, body
    assert body["error"]["code"] == "missing_harness"
    assert event_count(db) == before


def test_amend_refuses_version_positionals_and_two_bodies(db, monkeypatch, tmp_path) -> None:
    set_full(monkeypatch, db)
    before = event_count(db)
    code, body, _err = amend(monkeypatch, db, "--version", "1")
    assert code == EXIT_USAGE and body["error"]["message"] == (
        "spec amend does not take --version"
    ), body
    seen = revision(monkeypatch, db)
    code, body, _err = cli_json(
        monkeypatch, db, "spec", "amend", ITEM, "1", "--expect-revision", str(seen)
    )
    assert code == EXIT_USAGE and body["error"]["message"] == "spec amend takes no versions"
    body_file = tmp_path / "b.md"
    body_file.write_bytes(b"x\n")
    code, body, _err = amend(
        monkeypatch, db, "--body", "x", "--body-file", str(body_file)
    )
    assert code == EXIT_USAGE, body
    assert "at most one of --body or --body-file" in body["error"]["message"]
    assert event_count(db) == before


# ---- the library call -----------------------------------------------------------


@pytest.mark.parametrize(
    "changes,reason",
    [
        ({"title": ""}, "spec-amend-clears-required:title"),
        ({"body_md": None}, "spec-amend-clears-required:body_md"),
        ({"owner": "x"}, "unknown-field:owner"),
    ],
)
def test_library_refusals_write_nothing(db, monkeypatch, changes, reason) -> None:
    set_full(monkeypatch, db)
    before = event_count(db)
    with open_ledger(db, create=False) as lg:
        seen = lg.events(item_id=ITEM)[-1].id
        with pytest.raises(ValidationError, match=reason):
            amend_spec(lg, ITEM, changes, expect_revision=seen, harness="pytest")
    assert event_count(db) == before


def test_library_needs_expect_revision(db, monkeypatch) -> None:
    set_full(monkeypatch, db)
    before = event_count(db)
    with open_ledger(db, create=False) as lg:
        with pytest.raises(ValidationError, match="missing-key:expect_revision"):
            amend_spec(lg, ITEM, {"size": "L"}, expect_revision=None, harness="pytest")
    assert event_count(db) == before


# ---- docs ---------------------------------------------------------------------


def test_the_docs_and_the_short_form_name_the_verb() -> None:
    assert "ledger spec amend ITEM --expect-revision ID" in SHORT_FORM
    cli = (ROOT / "docs" / "cli.md").read_text(encoding="utf-8")
    assert "**`spec set|amend|show|diff ITEM ...`**" in cli
    assert "`amend ITEM --expect-revision ID [flags]`" in cli
