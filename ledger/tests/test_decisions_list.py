"""Decision list windows, ordering and explicit row caps through the CLI."""
from __future__ import annotations

import json

import pytest

from ledger import open_ledger
from ledger.tests.test_decisions import invoke
from ledger.verbs import DEFAULT_LIMIT


@pytest.fixture
def records(tmp_path):
    db = tmp_path / "ledger.db"
    ids = []
    with open_ledger(db) as lg:
        lg.append(
            kind="item.created", item_id="TK-1", idempotency_key="item",
            recorded_at="2026-01-01T00:00:00Z",
            payload={"type": "ticket", "title": "Window fixture"},
        )
        for index, stamp in enumerate((
            "2026-01-10T09:00:00Z",
            "2026-02-15T23:59:59.999999Z",
            "2026-03-10T09:00:00Z",
        )):
            ids.append(lg.append(
                kind="decision.recorded", item_id="TK-1",
                idempotency_key=f"decision-{index}", recorded_at=stamp,
                payload={
                    "who": "owner", "who_kind": "person", "standing": "lean",
                    "effect": f"Effect {index}", "phase": "plan",
                    "tags": [{"type": "ticket", "id": "TK-1"}],
                    "verbatim": f"Decision {index}",
                },
            ).id)
        # Later activity must not move any decision into or out of a window.
        lg.append(
            kind="item.note", item_id="TK-1", idempotency_key="later-note",
            recorded_at="2026-04-01T00:00:00Z", payload={"text": "Later activity"},
        )
    return db, ids


def listing(monkeypatch, db, *flags):
    code, out, err = invoke(monkeypatch, ["--json", "--db", str(db), "decisions", *flags])
    assert code == 0, err or out
    return json.loads(out)["data"]


def decision_ids(data):
    return [row["decision_event_id"] for row in data["decisions"]]


def test_window_uses_decision_recorded_time(records, monkeypatch):
    db, ids = records
    data = listing(monkeypatch, db, "--since", "2026-02-01", "--until", "2026-02-28")
    assert decision_ids(data) == [ids[1]], "window must use each decision's recorded_at"
    assert data["truncated"] is False


@pytest.mark.parametrize(("flags", "positions"), [
    (("--since", "2026-02-15T23:59:59.999999Z"), [1, 2]),
    (("--since", "2026-02-16T01:59:59.999999+02:00"), [1, 2]),
    (("--since", "2026-02-15T23:59"), [1, 2]),
    (("--until", "2026-02-15"), [0, 1]),
    (("--until", "2026-02-15T23:59:59.999999Z"), [0, 1]),
    (("--until", "2026-02-15T23:59:59Z"), [0]),
])
def test_date_grammar_and_inclusive_bounds(records, monkeypatch, flags, positions):
    db, ids = records
    data = listing(monkeypatch, db, *flags)
    assert decision_ids(data) == [ids[index] for index in positions]


@pytest.mark.parametrize(("flags", "message"), [
    (("--since", "yesterday"), "--since is not YYYY-MM-DD"),
    (("--until", "2026-02-30"), "--until is not YYYY-MM-DD"),
    (("--since", "2026-03-01", "--until", "2026-02-01"), "--since is after --until"),
    (("--all", "--limit", "2"), "--all and --limit cannot be used together"),
])
def test_invalid_options_refused_before_open(tmp_path, monkeypatch, flags, message):
    db = tmp_path / "absent.db"
    code, out, err = invoke(monkeypatch, ["--json", "--db", str(db), "decisions", *flags])
    assert code == 2, err or out
    assert message in json.loads(out)["error"]["message"]
    assert not db.exists()


def test_all_removes_default_cap(records, monkeypatch):
    db, ids = records
    with open_ledger(db) as lg:
        payload = lg.decision_records()[0]
        for index in range(DEFAULT_LIMIT):
            ids.append(lg.append(
                kind="decision.recorded", item_id="TK-1",
                idempotency_key=f"extra-{index}",
                payload={key: payload[key] for key in (
                    "who", "who_kind", "standing", "effect", "phase", "tags", "verbatim",
                )},
            ).id)
    default = listing(monkeypatch, db)
    assert decision_ids(default) == ids[:DEFAULT_LIMIT]
    assert default["limit"] == DEFAULT_LIMIT
    assert default["truncated"] is True
    unlimited = listing(monkeypatch, db, "--all")
    assert decision_ids(unlimited) == ids, "--all must return every matching decision"
    assert unlimited["limit"] is None
    assert unlimited["truncated"] is False


def test_default_order_and_newest_first_before_limit(records, monkeypatch):
    db, ids = records
    assert decision_ids(listing(monkeypatch, db)) == ids
    assert decision_ids(listing(monkeypatch, db, "--newest-first", "--all")) == ids[::-1]
    newest = listing(monkeypatch, db, "--newest-first", "--limit", "2")
    assert decision_ids(newest) == ids[::-1][:2], "order must be reversed before capping"
    assert newest["limit"] == 2
    assert newest["truncated"] is True


def test_text_cut_line_only_when_truncated(records, monkeypatch):
    db, ids = records
    argv = ["--db", str(db), "decisions"]
    code, out, err = invoke(monkeypatch, [*argv, "--limit", "2"])
    assert code == 0, err
    lines = out.splitlines()
    assert len(lines) == 3, "truncated text must add exactly one closing line"
    assert [int(line.split("\t")[0]) for line in lines[:-1]] == ids[:2]
    assert "2" in lines[-1] and "--limit" in lines[-1] and "--all" in lines[-1]
    for flags in (("--limit", "3"), ("--all",)):
        code, out, err = invoke(monkeypatch, [*argv, *flags])
        assert code == 0, err
        assert [int(line.split("\t")[0]) for line in out.splitlines()] == ids


def test_window_combines_with_existing_filters_before_cap(records, monkeypatch):
    db, ids = records
    data = listing(
        monkeypatch, db, "--item", "TK-1", "--tag", "ticket:TK-1", "--standing", "lean",
        "--since", "2026-02-01", "--until", "2026-02-28", "--limit", "1", "--newest-first",
    )
    assert decision_ids(data) == [ids[1]]
    assert data["truncated"] is False
    code, out, err = invoke(monkeypatch, [
        "--json", "--db", str(db), "decisions", "--since", "2026-05-01",
    ])
    assert code == 1, err or out
    assert json.loads(out)["error"]["message"] == "no matching decisions"
