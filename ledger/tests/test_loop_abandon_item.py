"""Closing an abandoned loop-managed item: ``ledger.loop.abandon_item``.

A loop-managed item closes only through ``loop.closed``, and ``close_item``
takes only a finished merge, so work that will never merge had no way to
close. ``abandon_item`` (and the ``ledger abandon-item`` verb) closes it on
an explicit, attributed declaration with one line of evidence, writing a
``loop.closed`` of payload version 2 that names no merge. Such a close never
settles a decision. Every refusal here also checks that the whole event
chain is unchanged.
"""
from __future__ import annotations

import io
import json
import os
import threading
from contextlib import redirect_stderr, redirect_stdout
from datetime import timedelta
from pathlib import Path

import pytest

from ledger import decisions, lease, loop, schema, store
from ledger.cli import main
from ledger.export import export_events, verify_export
from ledger.loop import (
    abandon_item,
    claim_operation,
    close_item,
    finish_operation,
    manage_item,
    take_item,
)
from ledger.restore import restore_export
from ledger.schema import ValidationError
from ledger.store import Event, IdempotencyConflict, LedgerError, open_ledger

ITEM = "item-1"
OTHER_ITEM = "item-2"
PRED = "seat-a@s1"
SUCC = "seat-b@s2"
OPERATOR = "operator-1"
EVIDENCE = "superseded by item-9; its branch will never merge"
DAY = 24 * 60 * 60


# --- Helpers ------------------------------------------------------------------


def invoke(monkeypatch, db: str, *args: str, env=None) -> tuple[int, str, str]:
    monkeypatch.setenv("LEDGER_HARNESS", "pytest")
    for name, value in (env or {}).items():
        monkeypatch.setenv(name, value)
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(["--db", db, *args])
    for name in env or {}:
        monkeypatch.delenv(name)
    return code, out.getvalue(), err.getvalue()


def ok(monkeypatch, db: str, *args: str, env=None) -> str:
    code, out, err = invoke(monkeypatch, db, *args, env=env)
    assert code == 0, err
    return out


def file_item(monkeypatch, db: str, item_id: str = ITEM) -> None:
    ok(monkeypatch, db, "new", "--id", item_id, "--type", "ticket", "--title", "Loop item")


def all_events(db: str) -> list[Event]:
    with open_ledger(db, create=False) as ledger:
        return ledger.events()


def take(db: str, holder: str = PRED, item_id: str = ITEM, n: int = 1) -> Event:
    with open_ledger(db, create=False) as ledger:
        return take_item(
            ledger, item_id, holder, idempotency_key=f"manage:{item_id}",
            claim_key=f"take:{item_id}:{n}",
        )


def request(**overrides) -> dict:
    values = {
        "declare_abandoned": True,
        "declared_by": OPERATOR,
        "evidence": EVIDENCE,
        "holder": PRED,
    }
    values.update(overrides)
    return {key: value for key, value in values.items() if value is not None}


def abandon(db: str, item_id: str = ITEM, **fields) -> loop.ItemAbandon:
    with open_ledger(db, create=False) as ledger:
        return abandon_item(ledger, item_id, **fields)


def assert_refused(db: str, name: str, *, item_id: str = ITEM, error=ValidationError, **fields) -> BaseException:
    """The abandonment is refused with ``name`` and the event chain is unchanged."""
    before = all_events(db)
    with open_ledger(db, create=False) as ledger:
        with pytest.raises(error) as caught:
            abandon_item(ledger, item_id, **fields)
    if error is ValidationError:
        assert caught.value.reason.split(";")[0] == name, caught.value.reason
    assert all_events(db) == before, "a refused abandonment must write nothing"
    return caught.value


def status(db: str, item_id: str = ITEM) -> str:
    with open_ledger(db, create=False) as ledger:
        return ledger.item(item_id)["status"]


def real_merge(db: str, item_id: str = ITEM, operation_id: str = "merge-1") -> Event:
    with open_ledger(db, create=False) as ledger:
        claim_operation(ledger, item_id, "merge", operation_id, holder=PRED)
        return finish_operation(ledger, item_id, "merge", operation_id, outcome="merged")


@pytest.fixture(autouse=True)
def _no_inherited_stamps(monkeypatch) -> None:
    """The CLI cases stamp only what each test sets."""
    for name in [name for name in os.environ if name.startswith("LEDGER_")]:
        monkeypatch.delenv(name)


@pytest.fixture
def clock(monkeypatch):
    """Move ``lease.now`` and the store's ``recorded_at`` clock together."""
    real = lease.now

    class Clock:
        def at(self, seconds_from_now: int) -> None:
            moved = lambda: real() + timedelta(seconds=seconds_from_now)  # noqa: E731
            monkeypatch.setattr(lease, "now", moved)
            monkeypatch.setattr(store, "_now", lambda: lease.stamp(moved()))

    return Clock()


@pytest.fixture
def db(tmp_path: Path, monkeypatch) -> str:
    """ITEM taken by PRED with a live lease, no operation yet."""
    path = str(tmp_path / "ledger.db")
    file_item(monkeypatch, path)
    take(path)
    return path


# --- A: what an abandonment writes ---------------------------------------------


def test_a1_abandonment_writes_loop_closed_version_2_with_no_merge_id(db: str) -> None:
    before = all_events(db)
    result = abandon(db, **request(), actor="andrew", harness="pytest", session="s-1")
    assert result.created is True
    event = result.event
    assert (event.kind, event.payload_version, event.item_id) == ("loop.closed", 2, ITEM)
    assert event.payload == {"outcome": "abandoned", "declared_by": OPERATOR, "evidence": EVIDENCE}
    assert "merge_done_event_id" not in event.payload
    assert event.idempotency_key == f"loop:{ITEM}:abandon"
    assert (event.actor, event.harness, event.session) == ("andrew", "pytest", "s-1")
    assert all_events(db) == [*before, event], "exactly one event is written"
    assert status(db) == "closed"


def test_a2_an_unclaimed_managed_item_is_abandoned_without_a_holder(tmp_path: Path, monkeypatch) -> None:
    path = str(tmp_path / "ledger.db")
    file_item(monkeypatch, path)
    with open_ledger(path, create=False) as ledger:
        manage_item(ledger, ITEM, idempotency_key="manage")
    assert abandon(path, **request(holder=None)).created is True
    assert status(path) == "closed"


def test_a3_another_holders_expired_claim_does_not_block(tmp_path: Path, monkeypatch, clock) -> None:
    path = str(tmp_path / "ledger.db")
    clock.at(-8 * DAY)
    file_item(monkeypatch, path)
    take(path)
    clock.at(0)
    assert abandon(path, **request(holder=SUCC)).created is True


def test_a4_a_blocked_item_is_abandoned(db: str, monkeypatch) -> None:
    ok(monkeypatch, db, "state", ITEM, "--status", "blocked", "--blocked-by", "abandoned")
    assert status(db) == "blocked"
    assert abandon(db, **request()).created is True
    assert status(db) == "closed"


def test_a5_a_seat_lost_merge_done_is_not_a_finished_merge(db: str) -> None:
    with open_ledger(db, create=False) as ledger:
        claim_operation(ledger, ITEM, "merge", "merge-1", holder=PRED)
        finish_operation(ledger, ITEM, "merge", "merge-1", outcome="seat-lost")
    assert abandon(db, **request()).created is True


def test_a6_query_open_no_longer_lists_the_abandoned_item(db: str, monkeypatch) -> None:
    file_item(monkeypatch, db, OTHER_ITEM)
    listed = json.loads(ok(monkeypatch, db, "--json", "query", "--open"))["data"]["items"]
    assert ITEM in [row["item_id"] for row in listed]
    abandon(db, **request())
    listed = json.loads(ok(monkeypatch, db, "--json", "query", "--open"))["data"]["items"]
    assert [row["item_id"] for row in listed] == [OTHER_ITEM]
    card = json.loads(ok(monkeypatch, db, "--json", "card", ITEM))["data"]
    assert card["status"] == "closed"


# --- G: the grammar, before anything is read -----------------------------------

GRAMMAR = [
    ({"declare_abandoned": False}, "loop-abandon-declaration-required"),
    ({"declare_abandoned": 1}, "loop-abandon-declaration-required"),
    ({"declared_by": None}, "missing-key:declared_by"),
    ({"evidence": None}, "missing-key:evidence"),
    ({"evidence": ""}, "bad-type:evidence"),
    ({"evidence": 7}, "bad-type:evidence"),
    ({"evidence": "line one\nline two"}, "not-single-line:evidence"),
    ({"declared_by": "a\rb"}, "not-single-line:declared_by"),
    ({"evidence": "x" * 301}, "too-long:evidence"),
    ({"holder": ""}, "bad-type:holder"),
    ({"holder": 5}, "bad-type:holder"),
]


@pytest.mark.parametrize(("overrides", "name"), GRAMMAR)
def test_g1_a_request_off_the_grammar_is_refused_by_name(db: str, overrides: dict, name: str) -> None:
    fields = request()
    fields.update(overrides)
    fields = {key: value for key, value in fields.items() if value is not None}
    assert_refused(db, name, **fields)
    assert status(db) == "claimed"


def test_g2_evidence_of_exactly_300_characters_is_accepted(db: str) -> None:
    assert abandon(db, **request(evidence="x" * 300)).event.payload["evidence"] == "x" * 300


def test_g3_the_version_2_payload_takes_no_merge_id_and_no_other_outcome() -> None:
    good = {"outcome": "abandoned", "declared_by": OPERATOR, "evidence": EVIDENCE}
    assert schema.validate_payload("loop.closed", dict(good), 2) == good
    with pytest.raises(ValidationError, match="^unknown-key:merge_done_event_id"):
        schema.validate_payload("loop.closed", {**good, "merge_done_event_id": 4}, 2)
    with pytest.raises(ValidationError, match="^bad-type:outcome"):
        schema.validate_payload("loop.closed", {**good, "outcome": "merged"}, 2)


# --- R: the guard, inside the transaction ----------------------------------------


def test_r1_a_missing_item(db: str) -> None:
    assert_refused(db, "missing-item:nowhere", item_id="nowhere", **request())


def test_r2_an_item_that_is_not_loop_managed(tmp_path: Path, monkeypatch) -> None:
    path = str(tmp_path / "ledger.db")
    file_item(monkeypatch, path)
    assert_refused(path, f"loop-item-not-managed:{ITEM}", **request(holder=None))
    assert status(path) == "open"


def test_r3_an_item_closed_by_a_merge(db: str) -> None:
    done = real_merge(db)
    with open_ledger(db, create=False) as ledger:
        close_item(ledger, ITEM, done.id, idempotency_key="close-merged")
    assert_refused(db, "loop-abandon-item-closed", **request())


def test_r3_a_generic_close_before_management_is_not_a_loop_close(tmp_path: Path, monkeypatch) -> None:
    # The item views read only loop.closed as the close of a loop-managed
    # item, so this item reads open once managed, and the writer closes it.
    path = str(tmp_path / "ledger.db")
    file_item(monkeypatch, path)
    ok(monkeypatch, path, "state", ITEM, "--status", "closed")
    with open_ledger(path, create=False) as ledger:
        manage_item(ledger, ITEM, idempotency_key="manage")
    assert status(path) == "open"
    assert abandon(path, **request(holder=None)).created is True
    assert status(path) == "closed"


def test_r4_an_item_with_a_finished_merge(db: str) -> None:
    done = real_merge(db)
    assert_refused(db, f"loop-abandon-merged:{done.id}", **request())
    assert status(db) == "claimed"


@pytest.mark.parametrize("operation", ["build", "review", "merge"])
def test_r5_an_item_with_an_unfinished_operation(db: str, operation: str) -> None:
    with open_ledger(db, create=False) as ledger:
        intent = claim_operation(ledger, ITEM, operation, "op-1", holder=PRED).event
    assert_refused(db, f"loop-abandon-operation-open:{intent.id}", **request())


def test_r5_a_finished_operation_does_not_block(db: str) -> None:
    with open_ledger(db, create=False) as ledger:
        claim_operation(ledger, ITEM, "build", "op-1", holder=PRED)
        finish_operation(ledger, ITEM, "build", "op-1", holder=PRED, outcome="built")
    assert abandon(db, **request()).created is True


def test_r6_another_holders_live_claim(db: str) -> None:
    assert_refused(db, "loop-abandon-claim-live", **request(holder=SUCC))
    assert_refused(db, "loop-abandon-claim-live", **request(holder=None))
    assert status(db) == "claimed"


def test_r6_another_holders_unstamped_claim_never_runs_out(db: str, monkeypatch, clock) -> None:
    with open_ledger(db, create=False) as ledger:
        ledger.append(
            kind="item.state", payload={"status": "claimed", "claim": SUCC},
            item_id=ITEM, idempotency_key="unstamped",
        )
    clock.at(365 * DAY)
    assert_refused(db, "loop-abandon-claim-live", **request(holder=PRED))
    assert abandon(db, **request(holder=SUCC)).created is True


def test_r6_a_bare_open_state_does_not_release_the_claim(db: str, monkeypatch) -> None:
    ok(monkeypatch, db, "state", ITEM, "--status", "open")
    assert_refused(db, "loop-abandon-claim-live", **request(holder=SUCC))


def test_r7_an_unreadable_lease_stamp_refuses(db: str, monkeypatch) -> None:
    monkeypatch.setattr(
        loop, "_latest_claim",
        lambda conn, item_id: {"claim_event_id": 2, "holder": SUCC, "expires_at": "not-a-stamp"},
    )
    assert_refused(db, "loop-abandon-claim-unreadable", **request(holder=PRED))


def test_r8_a_read_that_fails_inside_the_guard_writes_nothing(db: str, monkeypatch) -> None:
    def broken(conn, item_id):
        raise ValueError("unreadable claim")

    monkeypatch.setattr(loop, "_latest_claim", broken)
    before = all_events(db)
    with pytest.raises(ValueError, match="unreadable claim"):
        abandon(db, **request())
    assert all_events(db) == before
    monkeypatch.undo()
    assert abandon(db, **request()).created is True


# --- S: the generic writers stay refused -----------------------------------------


def test_s1_state_closed_stays_refused_before_and_after(db: str, monkeypatch) -> None:
    code, _out, err = invoke(monkeypatch, db, "state", ITEM, "--status", "closed")
    assert (code, err.strip()) == (3, "reserved-transition:loop-close")
    abandon(db, **request())
    for wanted in ("closed", "open"):
        code, _out, err = invoke(monkeypatch, db, "state", ITEM, "--status", wanted)
        assert (code, err.strip()) == (3, "reserved-transition:loop-close")


def test_s2_generic_append_cannot_write_an_abandoned_close(db: str, monkeypatch) -> None:
    before = all_events(db)
    payload = {"outcome": "abandoned", "declared_by": OPERATOR, "evidence": EVIDENCE}
    code, _out, err = invoke(
        monkeypatch, db, "append", "--kind", "loop.closed", "--item", ITEM,
        "--payload", json.dumps(payload),
    )
    assert (code, err.strip()) == (3, "reserved-kind:loop.closed")
    with open_ledger(db, create=False) as ledger:
        with pytest.raises(ValidationError, match="^reserved-kind:loop.closed$"):
            ledger.append(kind="loop.closed", payload=payload, payload_version=2,
                          item_id=ITEM, idempotency_key="forged")
    assert all_events(db) == before


def test_s3_close_item_still_takes_only_a_finished_merge(db: str) -> None:
    with open_ledger(db, create=False) as ledger:
        intent = claim_operation(ledger, ITEM, "build", "op-1", holder=PRED).event
        done = finish_operation(ledger, ITEM, "build", "op-1", holder=PRED)
        with pytest.raises(ValidationError, match="^loop-merge-done-required$"):
            close_item(ledger, ITEM, done.id, idempotency_key="close", outcome="abandoned")
        with pytest.raises(ValidationError, match="^loop-merge-done-required$"):
            close_item(ledger, ITEM, intent.id, idempotency_key="close")


# --- D: an abandoned close never settles a decision -------------------------------


def _settle(db: str, source_event_id: int, ticket: str, key: str) -> Event:
    with open_ledger(db, create=False) as ledger:
        return ledger.append(
            kind="decision.recorded",
            payload={
                "who": "the owner", "who_kind": "person", "standing": "settled",
                "effect": "drop it", "tags": [{"type": "ticket", "id": ticket}],
                "verbatim": "drop it", "phase": "close", "source_event_id": source_event_id,
            },
            item_id=OTHER_ITEM,
            idempotency_key=key,
        )


def test_d1_an_abandoned_close_settles_no_decision(db: str, monkeypatch) -> None:
    file_item(monkeypatch, db, OTHER_ITEM)
    closed = abandon(db, **request()).event
    before = all_events(db)
    with pytest.raises(ValidationError, match="^source-event-cannot-settle:loop.closed$"):
        _settle(db, closed.id, ITEM, "settle-abandoned")
    assert all_events(db) == before


def test_d2_a_merged_close_still_settles_one(tmp_path: Path, monkeypatch) -> None:
    path = str(tmp_path / "ledger.db")
    file_item(monkeypatch, path)
    file_item(monkeypatch, path, OTHER_ITEM)
    take(path)
    done = real_merge(path)
    with open_ledger(path, create=False) as ledger:
        closed = close_item(ledger, ITEM, done.id, idempotency_key="close", outcome="abandoned")
    assert _settle(path, closed.id, ITEM, "settle-merged").payload["source_event_id"] == closed.id


def test_d3_is_settling_reads_the_merge_id_not_the_outcome() -> None:
    def row(payload: dict) -> dict:
        return {"kind": "loop.closed", "provenance_class": None, "payload": json.dumps(payload)}

    cases = [
        {"merge_done_event_id": 4},
        {"merge_done_event_id": 4, "outcome": "abandoned"},
        {"outcome": "abandoned", "declared_by": OPERATOR, "evidence": EVIDENCE},
        {},
    ]
    assert [decisions.is_settling(row(case)) for case in cases] == [True, True, False, False]


# --- T: retries, races and the failure path ---------------------------------------


def test_t1_an_exact_retry_returns_the_stored_close_and_writes_nothing(db: str) -> None:
    first = abandon(db, **request())
    after = all_events(db)
    again = abandon(db, **request(), actor="someone-else")
    assert (again.created, again.event) == (False, first.event)
    assert all_events(db) == after


@pytest.mark.parametrize("change", [{"evidence": "another reason"}, {"declared_by": "operator-2"}])
def test_t2_a_changed_retry_conflicts_and_writes_nothing(db: str, change: dict) -> None:
    abandon(db, **request())
    after = all_events(db)
    with pytest.raises(IdempotencyConflict):
        abandon(db, **request(**change))
    assert all_events(db) == after


def _race(db: str, calls: list) -> list:
    barrier = threading.Barrier(len(calls))
    results: list = [None] * len(calls)

    def run(index: int, call) -> None:
        with open_ledger(db, create=False) as ledger:
            barrier.wait()
            try:
                results[index] = call(ledger)
            except BaseException as exc:  # noqa: BLE001 - the race's outcome
                results[index] = exc

    threads = [threading.Thread(target=run, args=(i, call)) for i, call in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    return results


def test_t3_two_writers_racing_different_evidence_leave_one_close(db: str) -> None:
    results = _race(db, [
        lambda lg: abandon_item(lg, ITEM, **request(evidence="first reason")),
        lambda lg: abandon_item(lg, ITEM, **request(evidence="second reason")),
    ])
    won = [r for r in results if isinstance(r, loop.ItemAbandon)]
    lost = [r for r in results if isinstance(r, IdempotencyConflict)]
    assert (len(won), len(lost)) == (1, 1), results
    closes = [e for e in all_events(db) if e.kind == "loop.closed"]
    assert closes == [won[0].event]


def test_t4_an_abandonment_racing_a_new_operation_leaves_a_consistent_item(db: str) -> None:
    results = _race(db, [
        lambda lg: abandon_item(lg, ITEM, **request()),
        lambda lg: claim_operation(lg, ITEM, "build", "op-race", holder=PRED),
    ])
    events = all_events(db)
    closes = [e for e in events if e.kind == "loop.closed"]
    intents = [e for e in events if e.kind == "loop.intent"]
    assert len(closes) + len(intents) == 1, results
    if closes:
        assert isinstance(results[1], lease.ClaimRefused), results
    else:
        assert isinstance(results[0], ValidationError), results
        assert results[0].reason == f"loop-abandon-operation-open:{intents[0].id}"


# --- V: verify, export and restore; a ledger from before the change ---------------


def test_v1_verify_export_and_restore_keep_the_close_and_need_the_flag(db: str, tmp_path: Path, monkeypatch) -> None:
    first = abandon(db, **request())
    ok(monkeypatch, db, "verify")
    export_dir = tmp_path / "export"
    with open_ledger(db, create=False) as ledger:
        export_events(ledger, export_dir)
        original = ledger.events()
    refused = tmp_path / "refused.db"
    with pytest.raises(LedgerError, match="--accept-loop-events"):
        restore_export(export_dir, refused, system="home")
    assert not refused.exists()
    dest = str(tmp_path / "restored.db")
    restore_export(export_dir, dest, system="home", accept_loop_events=True)
    with open_ledger(dest, create=False) as restored:
        restored.verify()
        assert restored.events()[: len(original)] == original
    assert status(dest) == "closed"
    again = abandon(dest, **request())
    assert (again.created, again.event.id) == (False, first.event.id)


def test_v2_a_ledger_from_before_the_change_stops_with_unknown_version(db: str, tmp_path: Path, monkeypatch) -> None:
    abandon(db, **request())
    export_dir = tmp_path / "export"
    with open_ledger(db, create=False) as ledger:
        export_events(ledger, export_dir)
    # A ledger from before the change has no schema for loop.closed version 2.
    monkeypatch.delitem(schema.SCHEMAS, ("loop.closed", 2))
    unknown = "^unknown-version:loop.closed:2$"
    with open_ledger(db, create=False) as ledger:
        with pytest.raises(ValidationError, match=unknown):
            ledger.verify()
    with pytest.raises(ValidationError, match=unknown):
        verify_export(export_dir)
    with pytest.raises(ValidationError, match=unknown):
        restore_export(export_dir, tmp_path / "old.db", system="home", accept_loop_events=True)


# --- C: the verb -----------------------------------------------------------------


def cli_args(*, declare: bool = True, holder: str | None = PRED) -> list[str]:
    args = ["abandon-item", ITEM, "--declared-by", OPERATOR, "--evidence", EVIDENCE]
    if holder is not None:
        args += ["--holder", holder]
    return args + (["--declare-abandoned"] if declare else [])


def test_c1_the_verb_abandons_against_a_real_database(db: str, monkeypatch) -> None:
    out = ok(monkeypatch, db, "--json", *cli_args(),
             env={"LEDGER_OPERATOR": "andrew", "LEDGER_SESSION": "s-9"})
    data = json.loads(out)["data"]
    assert (data["item_id"], data["created"]) == (ITEM, True)
    closed = data["closed"]
    assert closed["kind"] == "loop.closed"
    assert closed["payload"] == {"outcome": "abandoned", "declared_by": OPERATOR, "evidence": EVIDENCE}
    assert (closed["actor"], closed["harness"], closed["session"]) == ("andrew", "pytest", "s-9")
    assert status(db) == "closed"
    again = ok(monkeypatch, db, *cli_args())
    assert again == f"already abandoned\t{ITEM}\tevent={closed['id']}\n"


def test_c2_the_verb_refuses_without_the_declaration_and_writes_nothing(db: str, tmp_path: Path, monkeypatch) -> None:
    before = all_events(db)
    code, out, _err = invoke(monkeypatch, db, "--json", *cli_args(declare=False))
    assert code == 3
    error = json.loads(out)["error"]
    assert (error["code"], error["message"]) == ("validation", "loop-abandon-declaration-required")
    code, _out, err = invoke(monkeypatch, db, *cli_args(holder=SUCC))
    assert (code, err.strip()) == (3, "loop-abandon-claim-live")
    code, _out, err = invoke(monkeypatch, db, *[a for a in cli_args() if a not in ("--evidence", EVIDENCE)])
    assert (code, err.strip()) == (3, "missing-key:evidence")
    code, _out, err = invoke(monkeypatch, db, *cli_args(), env={"LEDGER_HARNESS": ""})
    assert code == 3 and "LEDGER_HARNESS" in err
    assert all_events(db) == before
    missing = tmp_path / "nowhere.db"
    code, _out, _err = invoke(monkeypatch, str(missing), *cli_args())
    assert code == 1 and not missing.exists()
