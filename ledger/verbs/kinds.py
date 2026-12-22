"""Print what an event kind's payload takes, read from the validator's tables.

``ledger kinds`` lists every event kind the schema knows, one per line, and
marks each kind the generic writers (``append``, ``append-many`` and the
library's ``append``) refuse as reserved. ``ledger kinds KIND`` prints, for
each payload version of KIND: whether ``--item`` is required, optional or
refused; each payload key, required or optional, with its type, its allowed
values, its limits and the string rules its spec turns on; the key groups;
the rules across fields; and one example payload that validates.

Everything printed is read from ``ledger.schema.SCHEMAS`` and, for the
reserved mark, ``ledger.store.generic_append_refuses``: the tables and the
predicate ``validate_payload`` and the store's append path read. Nothing here
restates a rule. Two things are not plain data, and are printed as follows:

- The rules across fields that a kind's ``check`` callable holds are code.
  They are printed as that function's docstring, the one place they are
  written in words; a ``check`` with no docstring is an error here, never
  printed as nothing.
- An example value cannot be derived from a regular expression. A field
  whose pattern the generic word does not match declares its own
  ``example`` beside the pattern, and a kind whose ``check`` ties fields
  together declares a whole-payload ``example``. Neither is read by the
  validator; a test runs every printed example through it.

A field spec key or a schema key this module does not know is an error,
never skipped, so a rule added to the validator cannot go unprinted.

The verb never opens the database and needs no ``--db`` or ``LEDGER_DB``.
"""
from __future__ import annotations

import inspect
import json
from typing import Any, Mapping

from ledger.schema import SCHEMAS, ValidationError, known_kinds
from ledger.store import generic_append_refuses
from ledger.verbs import EXIT_REFUSED, CliError, Context, Result, Verb

# The value a string field's example takes when its spec declares none.
EXAMPLE_WORD = "example"

# The boolean string rules a field spec can turn on, each with the words this
# verb prints for it and the refusal name ``_check_field`` gives.
STRING_RULES = {
    "single_line": "one line (not-single-line)",
    "no_nul": "no NUL character (nul-character)",
    "no_control": "no control character (ask_control_character)",
    "display_text": "shown as stored: no control, format or invisible character (not-display-text)",
    "doc_path": "a relative stored path, no '.' or '..' component (bad-doc-path)",
    "calendar_stamp": "a real date and time, UTC, to the millisecond (bad-type)",
}

# The field spec keys read as data below; any other key is refused.
_FIELD_KEYS = frozenset({
    "type", "enum", "min_len", "max_len", "min", "max", "min_keys", "pattern",
    "items", "required", "optional", "only_true", "show_allowed",
    "allowed_text", "example", *STRING_RULES,
})
# The schema keys read as data below; any other key is refused.
_SCHEMA_KEYS = frozenset({
    "item_id", "required", "optional", "together", "exactly_one_of", "check", "example",
})
_ITEM_MODES = {
    "required": "required",
    "optional": "optional",
    "absent": "refused (the kind takes no item)",
}


class UnprintableRule(CliError):
    """A spec or schema holds a key this verb cannot read as data. The
    verb refuses (exit 3) rather than print the kind without that rule."""

    def __init__(self, message: str):
        super().__init__(message, code="unprintable_rule", exit_code=EXIT_REFUSED)


def _describe_value(spec: Mapping[str, Any], where: str) -> dict[str, Any]:
    """The printable description of one value spec: its type and every rule
    the spec states, read key by key."""
    unknown = sorted(set(spec) - _FIELD_KEYS)
    if unknown:
        raise UnprintableRule(f"{where}: spec key {unknown[0]!r} has no printed form")
    if "enum" in spec:
        # _check_field reads only the allowed values of an enum.
        return {"type": "enum", "allowed": list(spec["enum"])}
    out: dict[str, Any] = {"type": spec["type"]}
    for name in ("min_len", "max_len", "min", "max", "min_keys", "pattern"):
        if name in spec:
            out[name] = spec[name]
    if "allowed_text" in spec:
        out["allowed_text"] = spec["allowed_text"]
    rules = [words for name, words in STRING_RULES.items() if spec.get(name)]
    if spec.get("only_true"):
        rules.append("only true")
    if rules:
        out["rules"] = rules
    if spec["type"] == "array":
        out["items"] = _describe_value(spec["items"], f"{where}[]")
    if spec["type"] == "object":
        out["fields"] = _describe_fields(
            spec.get("required", {}), spec.get("optional", {}), where
        )
    if "example" in spec:
        out["example"] = spec["example"]
    return out


def _describe_fields(
    required: Mapping[str, Any], optional: Mapping[str, Any], where: str
) -> list[dict[str, Any]]:
    fields = []
    for is_required, table in ((True, required), (False, optional)):
        for key, spec in table.items():
            path = f"{where}.{key}" if where else key
            fields.append({"key": key, "required": is_required, **_describe_value(spec, path)})
    return fields


def _example_string(desc: Mapping[str, Any]) -> str:
    word = EXAMPLE_WORD
    low = desc.get("min_len", 0)
    if len(word) < low:
        word += "x" * (low - len(word))
    high = desc.get("max_len")
    return word if high is None else word[:high]


def example_value(desc: Mapping[str, Any]) -> Any:
    """One value that the printed description ``desc`` allows."""
    if "example" in desc:
        return desc["example"]
    kind = desc["type"]
    if kind == "enum":
        return desc["allowed"][0]
    if kind == "string":
        return _example_string(desc)
    if kind == "integer":
        return desc.get("min", 1)
    if kind == "boolean":
        return True
    if kind == "json_object":
        return {}
    if kind == "array":
        count = max(desc.get("min_len", 0), 1)
        if desc.get("max_len") is not None:
            count = min(count, desc["max_len"])
        return [example_value(desc["items"]) for _ in range(count)]
    if kind == "object":
        return example_object(desc["fields"], desc.get("min_keys", 0))
    raise UnprintableRule(f"no example for type {kind!r}")


def example_object(fields: list[Mapping[str, Any]], min_keys: int = 0) -> dict[str, Any]:
    """Every printed required field with its example, then optional fields
    in printed order until the object holds ``min_keys`` keys."""
    out = {field["key"]: example_value(field) for field in fields if field["required"]}
    for field in fields:
        if len(out) >= min_keys:
            break
        if field["key"] not in out:
            out[field["key"]] = example_value(field)
    return out


def _version_block(kind: str, version: int, schema: Mapping[str, Any]) -> dict[str, Any]:
    where = f"{kind} v{version}"
    unknown = sorted(set(schema) - _SCHEMA_KEYS)
    if unknown:
        raise UnprintableRule(f"{where}: schema key {unknown[0]!r} has no printed form")
    fields = _describe_fields(schema["required"], schema["optional"], "")
    together = [list(group) for group in schema.get("together", ())]
    exactly_one_of = [list(group) for group in schema.get("exactly_one_of", ())]
    check = schema.get("check")
    cross_field = None
    if check is not None:
        cross_field = inspect.getdoc(check)
        if not cross_field:
            raise UnprintableRule(f"{where}: its check {check.__name__} has no docstring")
    if "example" in schema:
        example = dict(schema["example"])
    else:
        example = example_object(fields)
        by_key = {field["key"]: field for field in fields}
        for group in exactly_one_of:
            if not any(key in example for key in group):
                example[group[0]] = example_value(by_key[group[0]])
    return {
        "payload_version": version,
        "item": schema["item_id"],
        "fields": fields,
        "together": together,
        "exactly_one_of": exactly_one_of,
        "cross_field_rules": cross_field,
        "example": example,
    }


def payload_versions(kind: str) -> list[int]:
    return sorted(version for name, version in SCHEMAS if name == kind)


def describe(kind: str) -> dict[str, Any]:
    """What ``kind``'s payload takes, for every payload version, read from
    ``SCHEMAS``. A name the schema does not list exactly is refused with the
    validator's own ``unknown-kind:<name>``."""
    if kind not in known_kinds():
        raise ValidationError(f"unknown-kind:{kind}", hint="run ledger kinds for the list")
    return {
        "kind": kind,
        "append": not generic_append_refuses(kind),
        "versions": [
            _version_block(kind, version, SCHEMAS[(kind, version)])
            for version in payload_versions(kind)
        ],
    }


def list_kinds() -> list[dict[str, Any]]:
    return [
        {
            "kind": kind,
            "append": not generic_append_refuses(kind),
            "payload_versions": payload_versions(kind),
        }
        for kind in known_kinds()
    ]


# ---- text ---------------------------------------------------------------------

RESERVED_MARK = "reserved: not writable through append"


def _value_text(desc: Mapping[str, Any]) -> str:
    kind = desc["type"]
    if kind == "enum":
        return "one of " + ", ".join(desc["allowed"])
    parts = [{"json_object": "any JSON object"}.get(kind, kind)]
    if kind == "string":
        low, high = desc.get("min_len", 0), desc.get("max_len")
        if low and high is not None:
            parts.append(f"{low} to {high} characters")
        elif high is not None:
            parts.append(f"at most {high} characters")
        elif low:
            parts.append(f"at least {low} character{'s' if low != 1 else ''}")
        if "allowed_text" in desc:
            parts.append(f"allowed: {desc['allowed_text']}")
        elif "pattern" in desc:
            parts.append(f"whole value matches {desc['pattern']}")
    elif kind == "integer":
        if "min" in desc:
            parts.append(f"at least {desc['min']}")
        if "max" in desc:
            parts.append(f"at most {desc['max']}")
    elif kind == "array":
        if desc.get("min_len"):
            parts.append(f"at least {desc['min_len']} item{'s' if desc['min_len'] != 1 else ''}")
        if "max_len" in desc:
            parts.append(f"at most {desc['max_len']} items")
    elif kind == "object" and desc.get("min_keys"):
        parts.append(f"at least {desc['min_keys']} key{'s' if desc['min_keys'] != 1 else ''}")
    parts.extend(desc.get("rules", ()))
    if kind == "array":
        parts.append("each: " + _value_text(desc["items"]))
    return "; ".join(parts)


def _nested_fields(desc: Mapping[str, Any]) -> list[Mapping[str, Any]] | None:
    if desc["type"] == "object":
        return desc["fields"]
    if desc["type"] == "array" and desc["items"]["type"] == "object":
        return desc["items"]["fields"]
    return None


def _fields_text(fields: list[Mapping[str, Any]], indent: str) -> list[str]:
    lines: list[str] = []
    for is_required, heading in ((True, "required keys:"), (False, "optional keys:")):
        chosen = [field for field in fields if field["required"] is is_required]
        if not chosen:
            lines.append(f"{indent}{heading} none")
            continue
        lines.append(f"{indent}{heading}")
        for field in chosen:
            lines.append(f"{indent}  {field['key']}: {_value_text(field)}")
            nested = _nested_fields(field)
            if nested is not None:
                lines.extend(_fields_text(nested, indent + "    "))
    return lines


def describe_text(data: Mapping[str, Any]) -> str:
    kind = data["kind"]
    lines = [kind]
    if data["append"]:
        lines.append("append: yes")
    else:
        lines.append(f"append: no ({RESERVED_MARK}; append refuses it with reserved-kind:{kind})")
    for block in data["versions"]:
        version = block["payload_version"]
        lines.append("")
        lines.append(f"payload version {version} (--payload-version {version})")
        lines.append(f"--item: {_ITEM_MODES[block['item']]}")
        lines.extend(_fields_text(block["fields"], ""))
        for group in block["together"]:
            lines.append(f"together: {', '.join(group)} (all or none)")
        for group in block["exactly_one_of"]:
            lines.append(f"exactly one of: {', '.join(group)}")
        if block["cross_field_rules"]:
            lines.append("rules across keys:")
            lines.extend(f"  {line}" if line else "" for line in block["cross_field_rules"].splitlines())
        lines.append("example payload:")
        lines.append("  " + json.dumps(block["example"], sort_keys=True, ensure_ascii=False))
    return "\n".join(lines)


def list_text(kinds: list[Mapping[str, Any]]) -> str:
    return "\n".join(
        entry["kind"] if entry["append"] else f"{entry['kind']}\t{RESERVED_MARK}"
        for entry in kinds
    )


# ---- the verb -----------------------------------------------------------------


def add_arguments(parser) -> None:
    parser.add_argument(
        "kind",
        nargs="?",
        metavar="KIND",
        help="one event kind, exactly as the list names it; omit to list the kinds",
    )


def run(args, ctx: Context) -> Result:
    if args.kind is None:
        kinds = list_kinds()
        return Result(data={"kinds": kinds}, text=list_text(kinds))
    data = describe(args.kind)
    return Result(data=data, text=describe_text(data))


VERB = Verb(
    name="kinds",
    help=(
        "list the event kinds, or print one kind's payload keys, allowed values, "
        "limits and an example; never opens the database"
    ),
    add_arguments=add_arguments,
    run=run,
    needs_db=False,
)
