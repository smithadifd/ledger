"""A read about one item reads that item's lease only.

``query --item`` and ``card`` show one item. A ``v_leases`` row costs a
correlated scan of the item's progress events, so reading every claim to show
one item made each call pay for the whole ledger. These tests pin that a
single-item read asks ``v_leases`` for the asked item alone, and that what it
shows for every item of a mixed ledger is what the all-claims read shows.

Every database is a temporary ledger; the clock seam is ``ledger.lease.now``
(and ``store._now`` for recorded_at), as in ``test_claim_lease.py``.
"""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest

from ledger import lease, loop, store
from ledger import verbs as verbs_pkg
from ledger.store import open_ledger
from ledger.verbs import lease_rows
from ledger.verbs import query as query_verb

from test_cli import invoke, seed

HOUR = 3600
DAY = 24 * HOUR
FILLER_CLAIMS = 24


def _at(monkeypatch, seconds_from_now: int, real_now, real_stamp) -> None:
    moved = lambda: real_now() + timedelta(seconds=seconds_from_now)  # noqa: E731
    monkeypatch.setattr(lease, "now", moved)
    monkeypatch.setattr(store, "_now", lambda: lease.stamp(moved()))


def _run(monkeypatch, db, agent, *argv):
    code, out, err = invoke(
        monkeypatch, ["--json", "--db", db, *argv], env={"LEDGER_AGENT": agent}
    )
    assert "Traceback" not in err
    assert code == 0, err
    return json.loads(out)


@pytest.fixture
def mixed(tmp_path: Path, monkeypatch) -> tuple[str, list[str]]:
    """A ledger with every lease shape plus many other items' claims."""
    db = str(tmp_path / "ledger.db")
    real_now, real_stamp = lease.now, store._now
    named = [
        "it-open", "it-live", "it-expired", "it-extended", "it-stale",
        "it-unstamped", "it-closed", "it-blocked", "it-reopened",
    ]
    fillers = [f"it-claim-{n:02d}" for n in range(FILLER_CLAIMS)]
    for item_id in named + fillers:
        seed(monkeypatch, db, item_id)

    _run(monkeypatch, db, "alice", "claim", "it-live")
    for n, item_id in enumerate(fillers):
        # Half live, half expired, each with progress events of its own.
        if n % 2:
            _at(monkeypatch, -5 * HOUR, real_now, real_stamp)
        _run(monkeypatch, db, f"agent-{n:02d}", "claim", item_id)
        monkeypatch.setattr(lease, "now", real_now)
        monkeypatch.setattr(store, "_now", real_stamp)
    _at(monkeypatch, -5 * HOUR, real_now, real_stamp)  # the default lease is 4 hours
    _run(monkeypatch, db, "bob", "claim", "it-expired")
    _run(monkeypatch, db, "carol", "claim", "it-extended")
    _run(monkeypatch, db, "dave", "claim", "it-reopened")
    _at(monkeypatch, -8 * DAY, real_now, real_stamp)
    _run(monkeypatch, db, "ops", "state", "it-stale", "--status", "claimed", "--owner", "erin")
    _at(monkeypatch, -1 * HOUR, real_now, real_stamp)
    _run(monkeypatch, db, "ops", "state", "it-unstamped", "--status", "claimed", "--owner", "finn")
    monkeypatch.setattr(lease, "now", real_now)
    monkeypatch.setattr(store, "_now", real_stamp)
    _run(monkeypatch, db, "ops", "state", "it-closed", "--status", "closed")
    _run(monkeypatch, db, "ops", "state", "it-blocked", "--status", "blocked")
    _run(monkeypatch, db, "ops", "state", "it-reopened", "--status", "open")

    lg = open_ledger(db)
    try:
        loop.record_progress(lg, "it-extended", "still going", idempotency_key="p-x", actor="carol")
        for n, item_id in enumerate(fillers):
            loop.record_progress(
                lg, item_id, "beat", idempotency_key=f"p-{n:02d}", actor=f"agent-{n:02d}"
            )
    finally:
        lg.close()
    return db, named + fillers


@pytest.fixture
def frozen(monkeypatch):
    """One reading moment for every read in a test, so ages and expiry agree."""
    moment = lease.now()
    monkeypatch.setattr(lease, "now", lambda: moment)
    return moment


def _all_claims(db) -> dict[str, dict]:
    with open_ledger(db, create=False) as lg:
        return lease_rows(lg)


def test_lease_rows_for_one_item_is_that_items_all_claims_row(mixed) -> None:
    db, items = mixed
    every = _all_claims(db)
    assert len(every) >= FILLER_CLAIMS  # many other claims are on the ledger
    with open_ledger(db, create=False) as lg:
        for item_id in items:
            expected = {item_id: every[item_id]} if item_id in every else {}
            assert lease_rows(lg, item_id=item_id) == expected, item_id


def test_query_item_reads_only_the_asked_items_lease(mixed, monkeypatch, frozen) -> None:
    db, items = mixed
    every = _all_claims(db)
    real = query_verb.lease_rows
    returned: list[set[str]] = []

    def spy(lg, **kwargs):
        rows = real(lg, **kwargs)
        returned.append(set(rows))
        return rows

    monkeypatch.setattr(query_verb, "lease_rows", spy)
    for item_id in items:
        returned.clear()
        _run(monkeypatch, db, "ops", "query", "--item", item_id)
        assert len(returned) == 1, item_id
        assert returned[0] == ({item_id} if item_id in every else set()), (
            f"query --item {item_id} read other items' leases: {sorted(returned[0])}"
        )


def _traced(monkeypatch) -> list[str]:
    """Every SQL statement the verbs run, through the connection open_db makes."""
    statements: list[str] = []
    real_open = verbs_pkg.open_ledger

    def traced_open(*args, **kwargs):
        lg = real_open(*args, **kwargs)
        lg._conn.set_trace_callback(statements.append)
        return lg

    monkeypatch.setattr(verbs_pkg, "open_ledger", traced_open)
    return statements


@pytest.mark.parametrize("verb", ["query", "card"])
def test_single_item_reads_filter_v_leases_by_item(mixed, monkeypatch, frozen, verb) -> None:
    db, items = mixed
    statements = _traced(monkeypatch)
    for item_id in ("it-live", "it-expired", "it-extended", "it-stale", "it-claim-03"):
        statements.clear()
        argv = ["query", "--item", item_id] if verb == "query" else ["card", item_id]
        _run(monkeypatch, db, "ops", *argv)
        lease_reads = [s for s in statements if "v_leases" in s]
        assert lease_reads, f"{verb} {item_id} read no lease"
        for sql in lease_reads:
            assert "WHERE item_id = " in sql, f"{verb} {item_id} read every claim: {sql}"


def test_query_and_card_match_the_all_claims_read_for_every_item(
    mixed, monkeypatch, frozen
) -> None:
    db, items = mixed
    # The all-claims read: query with no --item reads every claim's lease.
    everything = _run(monkeypatch, db, "ops", "query", "--all")["data"]["items"]
    shown = {item["item_id"]: item for item in everything}
    assert sorted(shown) == sorted(items)
    statuses = {item["status"] for item in everything}
    assert {"open", "claimed", "closed", "blocked"} <= statuses
    assert any(item["expired_holder"] for item in everything)
    assert any(item["stale_claim"] for item in everything)

    # The read before this change: every claim's lease whatever was asked.
    def all_claims(lg, **_kwargs):
        return lease_rows(lg)

    for item_id in items:
        [one] = _run(monkeypatch, db, "ops", "query", "--item", item_id)["data"]["items"]
        assert one == shown[item_id], item_id
        with monkeypatch.context() as old:
            old.setattr(query_verb, "lease_rows", all_claims)
            [before] = _run(monkeypatch, db, "ops", "query", "--item", item_id)["data"]["items"]
        assert one == before, item_id

        card = _run(monkeypatch, db, "ops", "card", item_id)["data"]
        assert (
            card["status"], card["recorded_status"], card["expired_holder"], card["expires_at"]
        ) == (
            one["status"], one["recorded_status"], one["expired_holder"], one["expires_at"]
        ), item_id
