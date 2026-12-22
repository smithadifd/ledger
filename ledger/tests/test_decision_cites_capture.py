"""A settled decision record may cite the harness's capture of the person's
typed prompt directly, and only that capture: an ``utterance.captured`` with no
item on ``hook:prompt``, its body stored, holding the record's ``verbatim``.
A picker capture is refused: its text holds the agent's question."""
from __future__ import annotations

import io
import json
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from ledger import LedgerError, open_ledger
from ledger.cli import main
from ledger.export import export_events, hash_body, write_event_files, write_watermark
from ledger.restore import restore_export
from ledger.schema import ValidationError
from ledger.store import GENESIS_HASH, Event, event_digest
from ledger.verbs.capture import PROMPT_CAP_BYTES, picker_capture, write_capture

ITEM = "TK-300"
PROMPT = "use backoff for the sync job"
QUESTION = "Should we use backoff for the sync job?"


@pytest.fixture
def ledger(tmp_path: Path):
    lg = open_ledger(tmp_path / "ledger.db")
    lg.append(kind="item.created", payload={"type": "ticket", "title": "Retry policy"},
              item_id=ITEM, idempotency_key=f"create:{ITEM}")
    yield lg
    lg.close()


def _capture(lg, prompt: str = PROMPT, prompt_id: str = "q1") -> int:
    hook = {"hook_event_name": "UserPromptSubmit", "session_id": "s1",
            "prompt_id": prompt_id, "prompt": prompt}
    return write_capture(lg, "prompt", hook).id


def _picker_hook(answer: str | None, tool_use_id: str = "tu1") -> dict[str, Any]:
    """An AskUserQuestion PostToolUse input: ``answer`` None leaves it unanswered."""
    return {"hook_event_name": "PostToolUse", "tool_name": "AskUserQuestion",
            "tool_use_id": tool_use_id, "session_id": "s1",
            "tool_input": {"questions": [{"question": QUESTION,
                                          "options": [{"label": "Use backoff"},
                                                      {"label": "No"}]}]},
            "tool_response": {"answers": {} if answer is None else {QUESTION: answer}}}


def _picker(lg, answer: str | None) -> int:
    return write_capture(lg, "picker", _picker_hook(answer)).id


# The agent's question words with the answer No, the same words unanswered, and
# the chosen option itself: each is in the picker capture's text, and each is
# refused, because the capture is not the person's typed prompt.
PICKER_CASES = [("No", "use backoff"), (None, "use backoff"), ("Use backoff", "Use backoff")]
PICKER_IDS = ["question-words-answered-no", "question-words-unanswered", "chosen-option"]


def _record_payload(source: int, verbatim: str = "use backoff",
                    standing: str = "settled") -> dict[str, Any]:
    return {"who": "person", "who_kind": "person", "standing": standing,
            "effect": "use backoff", "tags": [{"type": "ticket", "id": ITEM}],
            "verbatim": verbatim, "phase": "build", "source_event_id": source}


def _record(lg, source: int, key: str = "record", **kwargs):
    return lg.append(kind="decision.recorded", payload=_record_payload(source, **kwargs),
                     item_id=ITEM, idempotency_key=key)


def _standing(lg, decision_id: int) -> str:
    rows = [row for row in lg.decision_records() if row["decision_event_id"] == decision_id]
    return rows[0]["standing"]


# --- the accepted form ----------------------------------------------------------


def test_settled_record_cites_a_prompt_capture(ledger) -> None:
    capture = _capture(ledger)
    decision = _record(ledger, capture).id
    rows = [row for row in ledger.decision_records() if row["decision_event_id"] == decision]
    assert (rows[0]["standing"], rows[0]["source_event_id"]) == ("settled", capture)


def test_whole_prompt_as_verbatim_is_accepted(ledger) -> None:
    capture = _capture(ledger)
    decision = _record(ledger, capture, verbatim=PROMPT).id
    assert _standing(ledger, decision) == "settled"


def test_prompt_capture_of_the_question_words_settles(ledger) -> None:
    # The same words a picker capture is refused on are accepted when the
    # person typed them.
    capture = _capture(ledger, prompt=QUESTION)
    decision = _record(ledger, capture).id
    assert _standing(ledger, decision) == "settled"


def test_cli_append_of_the_reported_record_is_accepted(ledger, monkeypatch) -> None:
    # The report's reproduction, through `ledger append`: exit 0 now.
    capture = _capture(ledger)
    monkeypatch.setenv("LEDGER_HARNESS", "pytest")
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(["--db", str(ledger.path), "append", "--item", ITEM,
                     "--kind", "decision.recorded",
                     "--payload", json.dumps(_record_payload(capture))])
    assert code == 0, err.getvalue()
    assert "appended\tdecision.recorded" in out.getvalue()


# --- every near miss stays refused with the existing reason ------------------------


def test_hand_appended_utterance_with_no_item_is_refused(ledger) -> None:
    by_hand = ledger.append(kind="utterance.captured", payload={"text": PROMPT},
                            idempotency_key="by-hand",
                            provenance_class="submitted-prompt").id
    before = len(ledger.events())
    with pytest.raises(ValidationError, match=f"source-event-other-item:{by_hand}"):
        _record(ledger, by_hand)
    assert len(ledger.events()) == before


def test_hand_appended_utterance_on_another_channel_is_refused(ledger) -> None:
    by_hand = ledger.append(kind="utterance.captured", payload={"text": PROMPT},
                            idempotency_key="by-hand-chat", channel="chat",
                            provenance_class="submitted-prompt").id
    with pytest.raises(ValidationError, match=f"source-event-other-item:{by_hand}"):
        _record(ledger, by_hand)


def test_no_hand_writer_can_use_a_capture_channel(ledger) -> None:
    # The accepted form rests on this: only the capture writer writes hook:.
    with pytest.raises(ValidationError, match="reserved-capture-channel"):
        ledger.append(kind="utterance.captured", payload={"text": PROMPT},
                      idempotency_key="forged", channel="hook:prompt",
                      provenance_class="submitted-prompt")


@pytest.mark.parametrize("answer, verbatim", PICKER_CASES, ids=PICKER_IDS)
def test_picker_capture_holding_the_verbatim_is_refused(ledger, answer, verbatim) -> None:
    capture = _picker(ledger, answer)
    row = ledger._conn.execute(
        "SELECT channel, payload FROM events WHERE id = ?", (capture,)).fetchone()
    assert row["channel"] == "hook:picker"
    assert verbatim in json.loads(row["payload"])["text"]  # the substring rule would pass
    before = len(ledger.events())
    with pytest.raises(ValidationError, match=f"source-event-other-item:{capture}"):
        _record(ledger, capture, verbatim=verbatim)
    assert len(ledger.events()) == before


def test_capture_with_omitted_body_is_refused(ledger) -> None:
    pointer = _capture(ledger, prompt="x" * (PROMPT_CAP_BYTES + 1), prompt_id="big")
    text = json.loads(ledger._conn.execute(
        "SELECT payload FROM events WHERE id = ?", (pointer,)).fetchone()["payload"])["text"]
    assert text.startswith("[omitted: prompt of ")
    with pytest.raises(ValidationError, match=f"source-event-other-item:{pointer}"):
        _record(ledger, pointer, verbatim="[omitted: prompt of")


@pytest.mark.parametrize(
    "verbatim",
    ["use Backoff", "use  backoff", "use backoff!", "- use backoff", "`use backoff`",
     "use backoff for the sync job.", " ", "\t"],
    ids=["case", "extra-space", "extra-char", "bullet", "fence", "past-the-end",
         "blank", "tab"],
)
def test_verbatim_not_in_the_capture_is_refused(ledger, verbatim) -> None:
    capture = _capture(ledger)
    with pytest.raises(ValidationError, match=f"source-event-other-item:{capture}"):
        _record(ledger, capture, verbatim=verbatim)


def test_standing_cannot_settle_from_a_capture(ledger) -> None:
    capture = _capture(ledger)
    decision = _record(ledger, capture, standing="lean", key="lean").id
    with pytest.raises(ValidationError, match=f"source-event-other-item:{capture}"):
        ledger.append(kind="decision.standing",
                      payload={"decision_event_id": decision, "standing": "settled",
                               "source_event_id": capture},
                      item_id=ITEM, idempotency_key="settle-from-capture")
    assert _standing(ledger, decision) == "lean"


# --- restore runs the same guard -----------------------------------------------------


def test_restore_accepts_an_export_with_a_record_citing_a_capture(ledger, tmp_path) -> None:
    capture = _capture(ledger)
    _record(ledger, capture)
    export_dir = tmp_path / "export"
    export_events(ledger, export_dir)
    result = restore_export(export_dir, tmp_path / "restored" / "ledger.db", system="home")
    assert result.events == len(ledger.events()) + 1  # plus the claim for home


def _hand_built_export(export_dir: Path, utterance: dict[str, Any], channel: str | None,
                       verbatim: str, provenance: str = "submitted-prompt") -> None:
    """A hash-chained export written by hand, past the append guard."""
    specs = [
        ("item.created", {"type": "ticket", "title": "Hand-built"}, ITEM, None, None),
        ("utterance.captured", utterance, None, channel, provenance),
        ("decision.recorded", _record_payload(2, verbatim=verbatim), ITEM, None, None),
    ]
    events: list[Event] = []
    prev = GENESIS_HASH
    for index, (kind, payload, item, chan, provenance) in enumerate(specs, start=1):
        draft = Event(id=index, kind=kind, payload_version=1, payload=payload, item_id=item,
                      idempotency_key=f"hand-{index}", actor=None, harness="pytest",
                      model=None, session=None, channel=chan, provenance_class=provenance,
                      recorded_at="2026-01-01T00:00:00.000Z", prev_hash=prev, hash="")
        event = replace(draft, hash=event_digest(hash_body(draft)))
        events.append(event)
        prev = event.hash
    write_event_files(export_dir, events)
    write_watermark(export_dir, events[-1].id)


def test_restore_accepts_a_hand_built_capture_record(tmp_path) -> None:
    export_dir = tmp_path / "export"
    _hand_built_export(export_dir, {"text": PROMPT}, "hook:prompt", "use backoff")
    result = restore_export(export_dir, tmp_path / "restored" / "ledger.db", system="home")
    assert result.events == 4


@pytest.mark.parametrize(
    "utterance, channel, verbatim",
    [
        ({"text": PROMPT}, None, "use backoff"),
        ({"text": PROMPT}, "chat", "use backoff"),
        ({"text": "[omitted: prompt of 70000 bytes, sha256 " + "0" * 64 + "]",
          "omitted_bytes": 70000, "omitted_sha256": "0" * 64},
         "hook:prompt", "[omitted: prompt of"),
        ({"text": PROMPT}, "hook:prompt", "use Backoff"),
    ],
    ids=["no-channel", "other-channel", "omitted-body", "not-a-substring"],
)
def test_restore_refuses_every_near_miss(tmp_path, utterance, channel, verbatim) -> None:
    export_dir = tmp_path / "export"
    _hand_built_export(export_dir, utterance, channel, verbatim)
    dest = tmp_path / "restored" / "ledger.db"
    with pytest.raises(LedgerError,
                       match=r"restore refuses event 3 \(decision.recorded\): "
                             r"source-event-other-item:2"):
        restore_export(export_dir, dest, system="home")
    assert not any(dest.parent.glob("ledger.db*")), "a refused restore left files behind"


@pytest.mark.parametrize("answer, verbatim", PICKER_CASES, ids=PICKER_IDS)
def test_restore_refuses_a_record_citing_a_picker_capture(tmp_path, answer, verbatim) -> None:
    utterance = picker_capture(_picker_hook(answer))
    assert verbatim in utterance["text"]
    export_dir = tmp_path / "export"
    _hand_built_export(export_dir, utterance, "hook:picker", verbatim, provenance="tool-answer")
    dest = tmp_path / "restored" / "ledger.db"
    with pytest.raises(LedgerError,
                       match=r"restore refuses event 3 \(decision.recorded\): "
                             r"source-event-other-item:2"):
        restore_export(export_dir, dest, system="home")
    assert not any(dest.parent.glob("ledger.db*")), "a refused restore left files behind"
