"""`query` and `ready` show each item's spec version and filter on it.

Every ledger here is a temp DB built through the CLI.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from ledger import lease, store

from test_cli import invoke, seed

VERBS = ("query", "ready")
WITH_SPEC = {"it-1", "it-3"}
WITHOUT_SPEC = {"it-2", "it-4"}


def set_spec(monkeypatch, db, item_id, body):
    code, _out, err = invoke(
        monkeypatch,
        ["--db", db, "spec", "set", item_id, "--title", f"spec of {item_id}", "--body", body],
    )
    assert code == 0, err


@pytest.fixture
def db(tmp_path, monkeypatch) -> str:
    """Four open items; it-1 has spec v2, it-3 spec v1, it-2 and it-4 none."""
    path = str(tmp_path / "ledger.db")
    for item_id in ("it-1", "it-2", "it-3", "it-4"):
        seed(monkeypatch, path, item_id, title=f"title of {item_id}")
    set_spec(monkeypatch, path, "it-1", "first body")
    set_spec(monkeypatch, path, "it-1", "second body")
    set_spec(monkeypatch, path, "it-3", "only body")
    return path


def read(monkeypatch, db, *argv):
    code, out, err = invoke(monkeypatch, ["--json", "--db", db, *argv])
    assert code == 0, out + err
    return json.loads(out)["data"]


def ids(data) -> set[str]:
    return {item["item_id"] for item in data["items"]}


@pytest.mark.parametrize("verb", VERBS)
def test_json_rows_carry_the_current_spec_version_or_null(db, monkeypatch, verb) -> None:
    data = read(monkeypatch, db, verb)
    assert {item["item_id"]: item["spec_version"] for item in data["items"]} == {
        "it-1": 2,
        "it-2": None,
        "it-3": 1,
        "it-4": None,
    }


@pytest.mark.parametrize("verb", VERBS)
def test_the_filters_split_the_items(db, monkeypatch, verb) -> None:
    kept = read(monkeypatch, db, verb, "--has-spec")
    assert ids(kept) == WITH_SPEC
    assert {item["item_id"]: item["spec_version"] for item in kept["items"]} == {
        "it-1": 2,
        "it-3": 1,
    }
    kept = read(monkeypatch, db, verb, "--missing-spec")
    assert ids(kept) == WITHOUT_SPEC
    assert [item["spec_version"] for item in kept["items"]] == [None, None]


@pytest.mark.parametrize("verb", VERBS)
def test_the_limit_counts_matching_rows(db, monkeypatch, verb) -> None:
    # Whatever row comes first, it matches only one of the two filters, so a
    # filter applied after the cap loses a row for the other one.
    for flag, matching in (("--has-spec", WITH_SPEC), ("--missing-spec", WITHOUT_SPEC)):
        data = read(monkeypatch, db, verb, flag, "--limit", "1")
        assert len(data["items"]) == 1 and ids(data) < matching, flag
        assert data["truncated"] is True, flag
        data = read(monkeypatch, db, verb, flag, "--limit", "2")
        assert ids(data) == matching, flag
        assert data["truncated"] is False, flag


@pytest.mark.parametrize("verb", VERBS)
@pytest.mark.parametrize(
    "flags", (("--has-spec", "--missing-spec"), ("--missing-spec", "--has-spec"))
)
def test_the_filters_refuse_each_other(db, monkeypatch, verb, flags) -> None:
    code, out, _err = invoke(monkeypatch, ["--json", "--db", db, verb, *flags])
    assert code == 2
    error = json.loads(out)["error"]
    assert error["code"] == "usage"
    assert "--has-spec" in error["message"] and "--missing-spec" in error["message"]


@pytest.mark.parametrize("verb", VERBS)
def test_a_filter_that_matches_nothing_is_an_empty_result(tmp_path, monkeypatch, verb) -> None:
    """The help's empty-result rule holds when a filter drops every row."""
    path = str(tmp_path / "ledger.db")
    seed(monkeypatch, path, "it-1")
    assert ids(read(monkeypatch, path, verb)) == {"it-1"}
    code, out, _err = invoke(monkeypatch, ["--json", "--db", path, verb, "--has-spec"])
    body = json.loads(out)
    assert (code, body["ok"], body["data"]) == (1, False, None)
    assert body["error"]["code"] == "empty"


@pytest.mark.parametrize("verb", VERBS)
def test_text_output_shows_no_spec_version(db, monkeypatch, verb) -> None:
    code, out, err = invoke(monkeypatch, ["--db", db, verb])
    assert code == 0, err
    assert sorted(out.splitlines()) == [
        "it-1\tticket\topen\tspec of it-1",
        "it-2\tticket\topen\ttitle of it-2",
        "it-3\tticket\topen\tspec of it-3",
        "it-4\tticket\topen\ttitle of it-4",
    ]


def test_a_filter_combines_with_the_other_query_filters(db, monkeypatch) -> None:
    code, _out, err = invoke(monkeypatch, ["--db", db, "state", "it-2", "--status", "closed"])
    assert code == 0, err
    assert ids(read(monkeypatch, db, "query", "--missing-spec", "--open", "--all")) == {"it-4"}
    assert ids(read(monkeypatch, db, "query", "--missing-spec", "--all")) == WITHOUT_SPEC


def test_ready_keeps_its_meaning_under_a_filter(db, monkeypatch) -> None:
    """Blocked and live-claimed items stay out; an expired claim stays in."""
    seed(monkeypatch, db, "it-5")
    set_spec(monkeypatch, db, "it-5", "body")
    code, _out, err = invoke(
        monkeypatch, ["--db", db, "link", "it-4", "--rel", "blocks", "--target", "it-3"]
    )
    assert code == 0, err
    code, _out, err = invoke(monkeypatch, ["--db", db, "claim", "it-5"])
    assert code == 0, err
    with monkeypatch.context() as patch:
        real = lease.now
        past = lambda: real() - timedelta(hours=5)  # noqa: E731  (default lease: 4 hours)
        patch.setattr(lease, "now", past)
        patch.setattr(store, "_now", lambda: lease.stamp(past()))
        code, _out, err = invoke(monkeypatch, ["--db", db, "claim", "it-1"])
        assert code == 0, err

    assert ids(read(monkeypatch, db, "ready")) == {"it-1", "it-2", "it-4"}
    kept = read(monkeypatch, db, "ready", "--has-spec")["items"]
    assert [(i["item_id"], i["status"], i["recorded_status"]) for i in kept] == [
        ("it-1", "open", "claimed")
    ]
    assert ids(read(monkeypatch, db, "ready", "--missing-spec")) == WITHOUT_SPEC


@pytest.mark.parametrize("flag", ["--has-spec", "--missing-spec"])
def test_query_item_with_a_spec_filter_reads_one_item(db, monkeypatch, flag) -> None:
    """query --item with --has-spec or --missing-spec keeps the one-item read:
    the asked item's row comes back when it matches the filter, nothing when it
    does not, and the item read is still narrowed to that item in SQL."""
    from ledger import verbs as verbs_pkg

    statements: list[str] = []
    real_open = verbs_pkg.open_ledger

    def traced_open(*args, **kwargs):
        lg = real_open(*args, **kwargs)
        lg._conn.set_trace_callback(statements.append)
        return lg

    monkeypatch.setattr(verbs_pkg, "open_ledger", traced_open)
    matching = WITH_SPEC if flag == "--has-spec" else WITHOUT_SPEC
    for item_id in sorted(WITH_SPEC | WITHOUT_SPEC):
        statements.clear()
        code, out, err = invoke(
            monkeypatch, ["--json", "--db", db, "query", "--item", item_id, flag]
        )
        assert "Traceback" not in err, err
        if item_id in matching:
            assert code == 0, out + err
            assert ids(json.loads(out)["data"]) == {item_id}, (flag, item_id)
        else:
            assert code == 1, (flag, item_id, out, err)
            assert json.loads(out)["error"]["code"] == "empty", (flag, item_id, out)
        reads = [s for s in statements if "FROM v_items v" in s]
        assert reads, f"query --item {item_id} {flag} read no item"
        for sql in reads:
            assert f"v.item_id = '{item_id}'" in sql, f"read every item: {sql}"
            assert "spec_version IS" in sql, f"dropped {flag}: {sql}"
