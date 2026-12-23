"""PR number admission and receipt repository segment boundaries."""
from __future__ import annotations

import json

import pytest

from ledger.export import export_events, verify_export
from ledger.loop import link_pull_request, take_item
from ledger.receipts import (
    _RECEIPT_WRITER_CAPABILITY,
    pr_item,
    write_grant_cite,
    write_merge_done,
    write_merge_intent,
    write_receipt,
)
from ledger.restore import restore_export
from ledger.schema import ValidationError, validate_payload
from ledger.store import open_ledger
from ledger.verbs import EXIT_REFUSED

from receipt_helpers import (
    DOC, HEAD, cite_payload, fields, link, new_item, receipt_payload, refused,
)
from test_cli import invoke, seed


@pytest.mark.parametrize("stored", ["o/r#{n}", "https://github.com/o/r/pull/{n}"])
@pytest.mark.parametrize("number", [str(2**63), "9" * 4301], ids=["over-cap", "4301-digits"])
def test_invalid_stored_pr_number_does_not_block_other_writes(tmp_path, stored, number):
    with open_ledger(tmp_path / "ledger.db") as lg:
        new_item(lg, "it-bad")
        new_item(lg, "it-good")
        link(lg, "it-bad", stored.format(n=number))
        url = "https://github.com/o/r/pull/12"
        refused(lg, "pr_item_missing", f"no item links pull request {url} (rel pr)",
                pr_item, lg, url)
        refused(lg, "bad_pr_target",
                "a pull request is named by https://github.com/OWNER/REPO/pull/N",
                pr_item, lg, f"https://github.com/o/r/pull/{number}")
        link(lg, "it-good", "o/r#12")
        assert pr_item(lg, url) == "it-good"
        receipt = write_receipt(lg, "it-good", fields(), DOC)
        assert (receipt.kind, receipt.item_id) == ("review.receipt", "it-good")
        merge = {"key": f"merge:o/r#12:{HEAD}", "pr": url, "head": HEAD}
        assert write_merge_intent(lg, "it-good", merge).state == "started"
        assert write_merge_done(lg, "it-good", merge).state == "finished"
        # The loop's duplicate check uses the same stored-link reader.
        new_item(lg, "it-loop")
        take_item(lg, "it-loop", "holder", idempotency_key="managed", claim_key="take")
        assert link_pull_request(lg, "it-loop", "holder", "o/r", 13).created
        lg.verify()


@pytest.mark.parametrize("target", ["#{n}", "o/r#{n}", "https://github.com/o/r/pull/{n}"])
@pytest.mark.parametrize("number", [str(2**63), "9" * 4301], ids=["over-cap", "4301-digits"])
def test_generic_pr_link_refuses_out_of_range_number(tmp_path, monkeypatch, target, number):
    db = str(tmp_path / "ledger.db")
    seed(monkeypatch, db)
    with open_ledger(db) as lg:
        before = lg.events()
    code, out, err = invoke(monkeypatch, [
        "--json", "--db", db, "link", "it-1", "--rel", "pr", "--target", target.format(n=number),
    ])
    assert code == EXIT_REFUSED, (out, err)
    assert json.loads(out)["error"]["code"] == "bad_pr_target"
    with open_ledger(db) as lg:
        assert lg.events() == before, "an invalid PR number must write nothing"


@pytest.mark.parametrize("target", ["#{n}", "o/r#{n}", "https://github.com/o/r/pull/{n}"])
@pytest.mark.parametrize("number", [1, 2**63 - 1])
def test_generic_pr_link_accepts_receipt_number_boundaries(tmp_path, monkeypatch, target, number):
    db = str(tmp_path / "ledger.db")
    seed(monkeypatch, db)
    code, out, err = invoke(monkeypatch, [
        "--json", "--db", db, "link", "it-1", "--rel", "pr", "--target", target.format(n=number),
    ])
    assert code == 0, (out, err)
    assert json.loads(out)["data"]["event"]["payload"]["target"] == target.format(n=number)
    if not target.startswith("#"):
        with open_ledger(db) as lg:
            assert pr_item(lg, f"https://github.com/o/r/pull/{number}") == "it-1"


@pytest.mark.parametrize("repo", [
    "./r", "../r", ".../r", "o/.", "o/..", "o/...", "../..",
])
@pytest.mark.parametrize("consumer", ["review.receipt", "review.grant-cite", "loop"])
def test_dot_only_repo_segments_refuse_where_written(tmp_path, repo, consumer):
    with open_ledger(tmp_path / "ledger.db") as lg:
        new_item(lg, "it-loop")
        take_item(lg, "it-loop", "holder", idempotency_key="managed", claim_key="take")
        before = lg.events()
        with pytest.raises(ValidationError, match="^bad-type:repo$"):
            if consumer == "loop":
                link_pull_request(lg, "it-loop", "holder", repo, 12)
            elif consumer == "review.receipt":
                write_receipt(lg, "it-loop", fields(repo=repo), DOC)
            else:
                write_grant_cite(lg, "it-loop", repo=repo, pr=12, round=4, scope="round 4")
        assert lg.events() == before, "an invalid repository must write nothing"


@pytest.mark.parametrize("repo", ["a.b/c.d", "o/my.repo", ".a/b.", "_/--"])
def test_names_containing_non_dot_characters_remain_valid(tmp_path, repo):
    with open_ledger(tmp_path / "ledger.db") as lg:
        new_item(lg, "it-loop")
        take_item(lg, "it-loop", "holder", idempotency_key="managed", claim_key="take")
        assert link_pull_request(lg, "it-loop", "holder", repo, 12).created
        receipt = write_receipt(lg, "it-loop", fields(repo=repo), DOC)
        assert receipt.payload["repo"] == repo
        payload = cite_payload(repo=repo)
        assert validate_payload("review.grant-cite", payload) == payload


def _export_and_restore(tmp_path, lg):
    """Export ``lg``, verify the export, restore it, and return the restored path."""
    export_dir = tmp_path / "export"
    export_events(lg, export_dir)
    verify_export(export_dir)
    dest = tmp_path / "restored.db"
    restore_export(export_dir, dest, system="home", accept_loop_events=True)
    return dest


@pytest.mark.parametrize("repo", ["../r", "o/."])
def test_stored_dot_only_repo_still_reads_and_a_new_one_is_refused(tmp_path, repo):
    # A receipt and a grant cite stored before the dot rule: the schema the
    # readers use still admits them.
    stored = {"review.receipt": receipt_payload(repo=repo),
              "review.grant-cite": cite_payload(repo=repo)}
    with open_ledger(tmp_path / "ledger.db") as lg:
        new_item(lg, "it-old")
        for kind, payload in stored.items():
            assert validate_payload(kind, payload) == payload
            lg._append_receipt_event(
                _RECEIPT_WRITER_CAPABILITY, kind=kind, payload=payload,
                item_id="it-old", idempotency_key=f"stored:{kind}",
            )
        lg.verify()
        dest = _export_and_restore(tmp_path, lg)
    with open_ledger(dest) as restored:
        restored.verify()
        kept = {e.kind: e.payload for e in restored.events() if e.kind in stored}
        assert kept == stored
        before = restored.events()
        with pytest.raises(ValidationError, match="^bad-type:repo$"):
            write_receipt(restored, "it-old", fields(repo=repo), DOC)
        with pytest.raises(ValidationError, match="^bad-type:repo$"):
            write_grant_cite(restored, "it-old", repo=repo, pr=12, round=4, scope="round 4")
        assert restored.events() == before, "a refused new repository must write nothing"


@pytest.mark.parametrize("stored", ["o/r#{n}", "https://github.com/o/r/pull/{n}"])
@pytest.mark.parametrize("number", [str(2**63), "9" * 4301], ids=["over-cap", "4301-digits"])
def test_stored_overlong_pr_number_verifies_exports_and_restores(tmp_path, stored, number):
    target = stored.format(n=number)
    with open_ledger(tmp_path / "ledger.db") as lg:
        new_item(lg, "it-bad")
        new_item(lg, "it-good")
        link(lg, "it-bad", target)
        link(lg, "it-good", "o/r#12")
        lg.verify()
        dest = _export_and_restore(tmp_path, lg)
    with open_ledger(dest) as restored:
        restored.verify()
        targets = [e.payload["target"] for e in restored.events(kind="item.linked")]
        assert targets == [target, "o/r#12"]
        assert pr_item(restored, "https://github.com/o/r/pull/12") == "it-good"
