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

import hashlib
import json
from datetime import timedelta
from pathlib import Path

import pytest

from ledger import lease, loop, store
from ledger import verbs as verbs_pkg
from ledger.store import Ledger, open_ledger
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
    # Links, children and blockers (one open, one closed), so links and card
    # have rows to show.
    for item_id, rel, target in (
        ("it-live", "url", "https://example.invalid/pr/1"),
        ("it-claim-00", "child-of", "it-live"),
        ("it-claim-01", "child-of", "it-live"),
        ("it-closed", "blocks", "it-live"),
        ("it-blocked", "blocks", "it-live"),
    ):
        _run(monkeypatch, db, "ops", "link", item_id, "--rel", rel, "--target", target)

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


# --- One item's row, not every item's -------------------------------------
#
# query --item, card, links and every verb that checks an item exists read
# v_items for the asked item only (v_items WHERE item_id = ?). card still reads
# every item once, for its children and its closed blockers.


def _item_reads(statements: list[str]) -> list[str]:
    return [s for s in statements if "FROM v_items" in s]


def _unfiltered(reads: list[str]) -> list[str]:
    return [s for s in reads if "item_id = '" not in s.split("FROM v_items", 1)[1]]


def test_query_item_filters_items_and_specs_in_sql(mixed, monkeypatch, frozen) -> None:
    db, items = mixed
    statements = _traced(monkeypatch)
    for item_id in ("it-live", "it-open", "it-closed", "it-claim-03"):
        statements.clear()
        [row] = _run(monkeypatch, db, "ops", "query", "--item", item_id)["data"]["items"]
        assert row["item_id"] == item_id
        reads = _item_reads(statements)
        assert reads, f"query --item {item_id} read no item"
        assert not _unfiltered(reads), (
            f"query --item {item_id} read every item: {_unfiltered(reads)}"
        )
        for sql in reads:
            assert f"WHERE v.item_id = '{item_id}'" in sql, sql
        spec_reads = [s for s in statements if "'item.spec'" in s]
        assert spec_reads, f"query --item {item_id} read no spec"
        for sql in spec_reads:
            assert f"item_id = '{item_id}'" in sql, (
                f"query --item {item_id} read every item's specs: {sql}"
            )


@pytest.mark.parametrize(
    ("argv", "every_item_reads"),
    [
        (["card", "it-live"], 1),  # children and closed blockers need every item
        (["links", "it-live"], 1),  # titles of every link target
        (["note", "it-live", "--text", "a note"], 0),
    ],
)
def test_require_item_reads_one_item(mixed, monkeypatch, frozen, argv, every_item_reads) -> None:
    db, _items = mixed
    statements = _traced(monkeypatch)
    _run(monkeypatch, db, "ops", *argv)
    reads = _item_reads(statements)
    one = [s for s in reads if "WHERE item_id = 'it-live'" in s]
    assert one, f"{argv[0]} read no single item row: {reads}"
    assert len(_unfiltered(reads)) == every_item_reads, (
        f"{argv[0]} read every item {len(_unfiltered(reads))} times: {_unfiltered(reads)}"
    )


def test_missing_item_is_still_not_found(mixed, monkeypatch, frozen) -> None:
    db, _items = mixed
    for argv in (["query", "--item", "it-nope"], ["card", "it-nope"], ["links", "it-nope"]):
        code, out, err = invoke(
            monkeypatch, ["--json", "--db", db, *argv], env={"LEDGER_AGENT": "ops"}
        )
        assert "Traceback" not in err
        assert code == verbs_pkg.EXIT_NOT_FOUND, (argv, code, out, err)


def _old_item(self, item_id):
    """The read before this change: scan every item and keep one."""
    for row in self.items():
        if row["item_id"] == item_id:
            return row
    return None


def _old_items_with_revision(self, *, item_id=None, has_spec=None):
    """The read before this change: every item, filtered after the read."""
    rows = [
        dict(row)
        for row in self._conn.execute(
            "SELECT v.*, (SELECT MAX(e.id) FROM events e "
            "WHERE e.item_id = v.item_id) AS revision FROM v_items v"
        )
    ]
    return [
        row
        for row in rows
        if (item_id is None or row["item_id"] == item_id)
        and (has_spec is None or (row["spec_version"] is not None) == has_spec)
    ]


def test_single_item_output_equals_the_every_item_read(mixed, monkeypatch, frozen) -> None:
    """query --item, card (bounded and --full) and links print, for every item
    of a mixed ledger, exactly what the every-item read printed."""
    db, items = mixed
    verbs = [["query", "--item"], ["card"], ["card", "--full"], ["links"]]

    def outputs(item_id):
        shown = {}
        for verb in verbs:
            for flag in ([], ["--json"]):
                argv = [*flag, "--db", db, verb[0], item_id, *verb[1:]]
                if verb[0] == "query":
                    argv = [*flag, "--db", db, "query", "--item", item_id]
                code, out, err = invoke(monkeypatch, argv, env={"LEDGER_AGENT": "ops"})
                assert "Traceback" not in err, (argv, err)
                # links exits not-found for an item no link names.
                assert code == 0 or verb[0] == "links", (argv, code, err)
                shown[(" ".join(verb), bool(flag))] = (code, out, err)
        return shown

    for item_id in items:
        new = outputs(item_id)
        with monkeypatch.context() as old:
            old.setattr(Ledger, "item", _old_item)
            old.setattr(Ledger, "items_with_revision", _old_items_with_revision)
            old.setattr(query_verb, "lease_rows", lambda lg, **_kw: lease_rows(lg))
            before = outputs(item_id)
        assert new == before, item_id


# --- No migration changed ---------------------------------------------------
#
# This fix is read-path code only. An applied migration must never change: a
# database that ran it would disagree with one that runs the edited file.

MIGRATIONS = Path(store.__file__).parent / "migrations"
MIGRATION_SHA256 = {
    "0001_initial.sql": "6d26d9a2ef8e71312020129f625b78cf2b7a17c88d6b74430fc065160c33a50d",
    "0002_open_decisions_ask_link.sql": "4dc319bbdf853a52258e380da9ed6aa80bb5e64082f6b36b0c191cf4145e9693",
    "0003_loop_writer_identity.sql": "7a375684567c0f8d104189d7000b6866b630867dc7c0ad7429f1dc571d3f5884",
    "0004_open_decisions_held.sql": "f0b33b2b2ca3fe4fec1ac0854646806c05f5865f108875dc15c71ce04ec70156",
    "0005_decision_records.sql": "c04c3baf1f543303779a19aa64ce2a5555712a84027a88c7b5c94e714bc8bc61",
    "0006_claim_lease.sql": "0caa60ad795a8450f21d2e04dbe31e7dfa7b81124685e36c073466f4e013ecd3",
    "0007_actor_operator.sql": "873596e94e7e01cdd675395b5340091367eb35d5572b2c0fc39f02430ff9349a",
    "0008_item_spec_version.sql": "66e9302fde935c118988fe67c449bc8b4980c8fcb3c257cdcc2fa47c712fb796",
    "0009_entities.sql": "ce637e1924380c0d8e7e3354153f074ecd64fb9bb1a0eb3c7498fc1e4024c87a",
    "0010_child_of.sql": "c2c9f51bb676c5fcb4f5e2fdf12d51bf41d6b1c448f73451301404f408a8f523",
}


def test_applied_migrations_are_unchanged() -> None:
    present = {path.name for path in MIGRATIONS.glob("*.sql")}
    assert set(MIGRATION_SHA256) <= present, sorted(set(MIGRATION_SHA256) - present)
    for name, digest in MIGRATION_SHA256.items():
        got = hashlib.sha256((MIGRATIONS / name).read_bytes()).hexdigest()
        assert got == digest, f"migration {name} changed"
