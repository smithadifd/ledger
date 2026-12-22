"""``ledger kinds`` prints what each event kind's payload takes.

The guard against the print drifting from the validator: for every kind and
payload version, the printed example passes ``validate_payload``, and each
printed required key, removed from it, is refused with ``missing-key``. The
printed keys, allowed values and limits are also compared with ``SCHEMAS``
itself, and the reserved mark with what the store's append really refuses.
The verb opens no database and needs no ``LEDGER_DB``.
"""
from __future__ import annotations

import inspect
import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import pytest

from ledger import schema
from ledger.cli import main
from ledger.schema import SCHEMAS, ValidationError, known_kinds, validate_item_id, validate_payload
from ledger.store import open_ledger
from ledger.verbs import EXIT_OK, EXIT_REFUSED, EXIT_USAGE
from ledger.verbs import kinds as kinds_verb

VERSIONS = sorted(SCHEMAS)


def invoke(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


def block_for(kind: str, version: int) -> dict:
    data = kinds_verb.describe(kind)
    [block] = [b for b in data["versions"] if b["payload_version"] == version]
    return block


def item_for(block: dict) -> str | None:
    return None if block["item"] == "absent" else "it-1"


def walk(fields, path=""):
    """Every printed field, nested ones included, with its dotted path."""
    for field in fields:
        here = f"{path}.{field['key']}" if path else field["key"]
        yield here, field
        nested = kinds_verb._nested_fields(field)
        if nested is not None:
            yield from walk(nested, here)


# ---- the guard: printed example validates, each printed required key is needed


@pytest.mark.parametrize("kind,version", VERSIONS)
def test_the_printed_example_validates(kind: str, version: int) -> None:
    block = block_for(kind, version)
    example = block["example"]
    assert validate_payload(kind, json.loads(json.dumps(example)), version) == example
    validate_item_id(kind, item_for(block), version)


@pytest.mark.parametrize("kind,version", VERSIONS)
def test_each_printed_required_key_is_refused_when_removed(kind: str, version: int) -> None:
    block = block_for(kind, version)
    required = [field["key"] for field in block["fields"] if field["required"]]
    for key in required:
        payload = dict(block["example"])
        assert key in payload, f"{kind} v{version}: the example lacks required {key!r}"
        del payload[key]
        with pytest.raises(ValidationError) as info:
            validate_payload(kind, payload, version)
        assert info.value.reason.split(";")[0] == f"missing-key:{key}", info.value.reason


@pytest.mark.parametrize("kind,version", VERSIONS)
def test_the_example_holds_only_printed_keys(kind: str, version: int) -> None:
    # A kind that declares its whole example still has it checked against the
    # printed table: a key the print drops shows up here.
    block = block_for(kind, version)
    printed = {field["key"] for field in block["fields"]}
    assert set(block["example"]) <= printed, sorted(set(block["example"]) - printed)


@pytest.mark.parametrize("kind,version", VERSIONS)
def test_the_printed_keys_and_limits_are_the_validators(kind: str, version: int) -> None:
    table = SCHEMAS[(kind, version)]
    block = block_for(kind, version)
    printed = {field["key"]: field for field in block["fields"]}
    assert [k for k, f in printed.items() if f["required"]] == list(table["required"])
    assert [k for k, f in printed.items() if not f["required"]] == list(table["optional"])
    assert block["item"] == table["item_id"]
    assert block["together"] == [list(g) for g in table.get("together", ())]
    assert block["exactly_one_of"] == [list(g) for g in table.get("exactly_one_of", ())]
    for key, field in printed.items():
        spec = {**table["required"], **table["optional"]}[key]
        if "enum" in spec:
            assert field["allowed"] == list(spec["enum"]), key
            continue
        assert field["type"] == spec["type"], key
        for limit in ("min_len", "max_len", "min", "max", "min_keys", "pattern"):
            assert field.get(limit) == spec.get(limit), (key, limit)


@pytest.mark.parametrize("kind,version", VERSIONS)
def test_every_field_example_passes_its_own_rule(kind: str, version: int) -> None:
    table = SCHEMAS[(kind, version)]
    specs = {**table["required"], **table["optional"]}
    for key, field in printed_top_level(kind, version):
        schema._check_field(kinds_verb.example_value(field), specs[key], key)


def printed_top_level(kind: str, version: int):
    return [(f["key"], f) for f in block_for(kind, version)["fields"]]


def test_a_kind_with_a_rule_across_keys_prints_that_rule_as_prose() -> None:
    block = block_for("review.receipt", 1)
    assert block["cross_field_rules"] == inspect.getdoc(schema._check_receipt)
    assert "prior_receipt" in block["cross_field_rules"]
    merge = block_for("review.merge-intent", 1)
    assert merge["cross_field_rules"]
    assert block_for("item.note", 1)["cross_field_rules"] is None


# ---- fail closed: a rule the verb cannot print is an error, never skipped


def test_an_unknown_field_spec_key_is_refused_by_name(monkeypatch) -> None:
    monkeypatch.setitem(SCHEMAS[("item.note", 1)]["required"]["text"], "frobnicate", True)
    with pytest.raises(kinds_verb.UnprintableRule, match="'frobnicate'"):
        kinds_verb.describe("item.note")


def test_an_unknown_schema_key_is_refused_by_name(monkeypatch) -> None:
    monkeypatch.setitem(SCHEMAS[("item.note", 1)], "frobnicate", ())
    with pytest.raises(kinds_verb.UnprintableRule, match="'frobnicate'"):
        kinds_verb.describe("item.note")


def test_a_check_with_no_docstring_is_refused(monkeypatch) -> None:
    def undocumented(payload):
        return None

    monkeypatch.setitem(SCHEMAS[("review.merge-done", 1)], "check", undocumented)
    with pytest.raises(kinds_verb.UnprintableRule, match="undocumented has no docstring"):
        kinds_verb.describe("review.merge-done")


# ---- the reserved mark is what the store's append really does


@pytest.mark.parametrize("kind", known_kinds())
def test_the_reserved_mark_is_what_the_library_append_refuses(tmp_path: Path, kind: str) -> None:
    entry = {e["kind"]: e for e in kinds_verb.list_kinds()}[kind]
    data = kinds_verb.describe(kind)
    block = data["versions"][0]
    with open_ledger(str(tmp_path / "ledger.db")) as lg:
        lg.append(kind="item.created", payload={"type": "ticket", "title": "t"},
                  item_id="it-1", idempotency_key="seed")
        try:
            lg.append(kind=kind, payload=block["example"], item_id=item_for(block),
                      payload_version=block["payload_version"], idempotency_key="probe")
            refused = None
        except Exception as exc:  # any later rule may refuse; only the reservation matters
            refused = getattr(exc, "reason", None) or str(exc)
    if entry["append"]:
        assert refused is None or not refused.startswith("reserved-kind:"), refused
    else:
        assert refused == f"reserved-kind:{kind}"
    assert entry["append"] is data["append"]


def test_the_known_reserved_kinds_are_marked() -> None:
    marks = {entry["kind"]: entry["append"] for entry in kinds_verb.list_kinds()}
    for kind in ("item.spec", "doc.attached", "ledger.system", "entity.state",
                 "loop.intent", "loop.closed", "review.receipt"):
        assert marks[kind] is False, kind
    for kind in ("item.note", "item.stopped", "decision.asked", "review.recorded"):
        assert marks[kind] is True, kind


# ---- the CLI: no database, plain and JSON, the grammar


@pytest.fixture
def no_db(monkeypatch, tmp_path: Path) -> Path:
    monkeypatch.delenv("LEDGER_DB", raising=False)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_the_list_needs_no_database_and_marks_reserved_kinds(no_db: Path) -> None:
    code, out, err = invoke(["kinds"])
    assert (code, err) == (EXIT_OK, "")
    lines = out.splitlines()
    assert [line.split("\t")[0] for line in lines] == list(known_kinds())
    assert "item.note" in lines
    assert f"item.spec\t{kinds_verb.RESERVED_MARK}" in lines
    assert f"loop.intent\t{kinds_verb.RESERVED_MARK}" in lines
    assert list(no_db.iterdir()) == []


def test_the_list_as_json(no_db: Path) -> None:
    code, out, err = invoke(["kinds", "--json"])
    assert code == EXIT_OK, err
    envelope = json.loads(out)
    assert envelope == {"data": {"kinds": kinds_verb.list_kinds()}, "error": None, "ok": True}
    versions = {e["kind"]: e["payload_versions"] for e in envelope["data"]["kinds"]}
    assert versions["loop.intent"] == [1, 2] and versions["item.note"] == [1]


def test_one_kind_prints_keys_allowed_values_limits_and_an_example(no_db: Path) -> None:
    code, out, err = invoke(["kinds", "item.stopped"])
    assert (code, err) == (EXIT_OK, "")
    assert out.startswith("item.stopped\nappend: yes\n")
    assert "--item: required" in out
    assert "  point: string; 1 to 600 characters" in out
    assert "  phase: one of orient, plan, build, review, close" in out
    assert "  refs: array; at most 20 items;" in out
    example_line = out.splitlines()[out.splitlines().index("example payload:") + 1]
    example = json.loads(example_line)
    assert example == block_for("item.stopped", 1)["example"]
    validate_payload("item.stopped", example)
    assert list(no_db.iterdir()) == []


def test_one_kind_as_json_is_the_description(no_db: Path) -> None:
    code, out, err = invoke(["--json", "kinds", "decision.recorded"])
    assert code == EXIT_OK, err
    assert json.loads(out) == {
        "data": json.loads(json.dumps(kinds_verb.describe("decision.recorded"))),
        "error": None,
        "ok": True,
    }


def test_a_reserved_kind_prints_every_payload_version(no_db: Path) -> None:
    code, out, err = invoke(["kinds", "loop.closed"])
    assert code == EXIT_OK, err
    assert "append: no (reserved: not writable through append; " in out
    assert "reserved-kind:loop.closed" in out
    assert "payload version 1 (--payload-version 1)" in out
    assert "payload version 2 (--payload-version 2)" in out


def test_a_db_flag_is_accepted_and_the_database_is_never_opened(tmp_path: Path) -> None:
    db = tmp_path / "never" / "ledger.db"
    code, _out, err = invoke(["--db", str(db), "kinds", "item.note"])
    assert (code, err) == (EXIT_OK, "")
    assert not db.parent.exists()


@pytest.mark.parametrize("name", [
    "Item.note",          # other case
    "item.note ",         # a trailing space
    " item.note",         # a leading space
    "item",               # a part
    "item.note.",         # an extra dot
    "item_note",          # another separator
    "item.note,item.stopped",  # two names in one
    "`item.note`",        # a fence
    "- item.note",        # a bullet
    "",                   # nothing
])
def test_a_name_not_exactly_in_the_schema_is_refused_by_name(no_db: Path, name: str) -> None:
    code, out, err = invoke(["kinds", name])
    assert code == EXIT_REFUSED
    assert out == ""
    assert err.startswith(f"unknown-kind:{name}: "), err
    assert "example" not in err
    code, out, _err = invoke(["--json", "kinds", name])
    envelope = json.loads(out)
    assert code == EXIT_REFUSED
    assert envelope["ok"] is False and envelope["data"] is None
    assert envelope["error"]["code"] == "validation"
    assert envelope["error"]["message"].startswith(f"unknown-kind:{name}")


def test_two_kinds_are_a_usage_error(no_db: Path) -> None:
    code, out, _err = invoke(["kinds", "item.note", "item.stopped"])
    assert code == EXIT_USAGE and out == ""


def test_kinds_is_a_read_verb_that_needs_no_database() -> None:
    assert kinds_verb.VERB.writes is False
    assert kinds_verb.VERB.needs_db is False


def test_every_other_verb_still_needs_a_database(no_db: Path) -> None:
    code, _out, err = invoke(["contract"])
    assert code == EXIT_USAGE
    assert "pass --db or set LEDGER_DB" in err
