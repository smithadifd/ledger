"""Set, amend, show or diff an item's spec: its content as immutable versions.

A spec is one ``item.spec`` event per version. ``spec set`` appends version
N+1 only when the content hash or the source differs from the current
spec's; the same content with the same source again writes nothing and
reports ``unchanged``. The content hash covers exactly the content fields
(``SPEC_CONTENT_FIELDS``: title, body_md, acceptance, size, merge_class), so
setting the same content from a newer commit (another ``--source-rev``) is a
no-op. The version is computed inside
the write transaction. The latest ``item.spec`` event is the current spec;
``v_items.spec_version`` names its version.

``set_spec`` and ``amend_spec`` are the only writers of ``item.spec``, and
both write through one function (``_write_version``): the store reserves the
kind, so ``ledger append`` and ``append-many`` refuse it and no version can
skip the N+1 and content-hash rules. A merge class is one of MC-0 to MC-4.

``spec set`` and ``spec amend`` are the verb's writes and need
``LEDGER_HARNESS``; ``show`` and ``diff`` are reads and do not, so the verb is
not ``writes`` and each write action checks for itself, as ``doc add`` does.

``spec set --expect-revision ID`` is the compare-and-set ``append``,
``state``, ``note`` and ``append-many`` take, parsed by the same code: inside
the write transaction, after the not-found check and before the unchanged
compare, the item's newest event id must still be ID. Otherwise
``StaleRevision`` (exit 5, ``stale_revision``) is raised and nothing is
written, even when the content and source are unchanged. ``none`` never
matches, since every item has its creation event.

``spec amend`` writes the next complete version from only the fields it
names: a given flag replaces its field, an omitted flag carries the current
version's value, and an empty value clears an optional field (acceptance,
size, merge class, source, source rev). Title and body cannot be cleared.
``--expect-revision`` is required and checked as ``set`` checks it. The
current spec is read, merged and written inside one write transaction, by the
writer ``set`` uses, so the content hash, the unchanged no-op and the
item-text rule are the same; the source compares exactly, so clearing it is a
change. There is no delta event: ``spec diff`` shows what moved. An item with
no spec is refused ``no_spec_use_set``, which points at ``set``.
"""
from __future__ import annotations

import difflib
import hashlib
import re
from pathlib import Path
from typing import Any, Mapping

from ledger.card import _multi_line, _one_line
from ledger.schema import (
    SPEC_CONTENT_FIELDS,
    SPEC_KIND,
    SPEC_MERGE_CLASSES,
    SPEC_SIZES,
    ValidationError,
)
from ledger.store import Event, Ledger, _check_expected_revision, canonical_dumps
from ledger.verbs import (
    EXIT_NOT_FOUND,
    EXIT_REFUSED,
    CliError,
    Context,
    Result,
    UsageError,
    Verb,
    actor_kwargs,
    add_expect_revision_argument,
    event_dict,
    expect_revision_value,
    open_db,
)

ACTIONS = ("set", "amend", "show", "diff")
PROVENANCE_FIELDS = ("source", "source_rev")
# The fields amend carries or replaces, and the ones it may not clear.
AMEND_FIELDS = SPEC_CONTENT_FIELDS + PROVENANCE_FIELDS
REQUIRED_SPEC_FIELDS = ("title", "body_md")
_SET_ONLY = (
    "title",
    "body",
    "body_file",
    "acceptance",
    "size",
    "merge_class",
    "source",
    "source_rev",
    "expect_revision",
)
_VERSION = re.compile(r"v?([1-9][0-9]{0,8})")
# The store appends item.spec only for a caller holding this
# (_write_version, which set_spec and amend_spec share).
_SPEC_WRITER_CAPABILITY = object()


def content_hash(content: Mapping[str, Any]) -> str:
    """sha256 over the canonical JSON (sorted keys, no whitespace) of the
    content fields only; an absent field hashes as null."""
    body = {name: content.get(name) for name in SPEC_CONTENT_FIELDS}
    return hashlib.sha256(canonical_dumps(body).encode("utf-8")).hexdigest()


def spec_events(lg: Ledger, item_id: str) -> list[Event]:
    """The item's ``item.spec`` events, oldest first."""
    return lg.events(item_id=item_id, kind=SPEC_KIND)


def current_spec(lg: Ledger, item_id: str) -> Event | None:
    """The item's latest ``item.spec`` event, or ``None``."""
    specs = spec_events(lg, item_id)
    return specs[-1] if specs else None


def set_spec(
    lg: Ledger,
    item_id: str,
    content: Mapping[str, Any],
    *,
    source: str | None = None,
    source_rev: str | None = None,
    actor: str | None = None,
    harness: str | None = None,
    model: str | None = None,
    session: str | None = None,
    expect_revision: int | str | None = None,
) -> tuple[Event, bool]:
    """Append the item's next spec version when its content or source changed.

    Returns ``(event, created)``: the new event and True, or the current
    spec's event and False when the content hash is unchanged and ``source``
    is absent or equal to the current spec's (nothing is written). A different
    ``source`` over the same content writes the next version with that
    content and the new source. A call with no ``source`` compares content
    only and writes no source, as before. The current spec, the compares and
    the version are all read inside the write transaction.

    ``expect_revision`` is a compare-and-set on the item: an event id, or
    ``"none"`` (which never matches, since every item has its creation
    event). It is checked inside the write transaction, after the not-found
    check and before the unchanged compare, so a stale value raises
    ``StaleRevision`` and writes nothing even when the content and source are
    unchanged. A value of another type is refused as ``append`` refuses it.
    ``None`` skips the check.
    """
    _check_expect_type(expect_revision)
    with lg.transaction():
        current = _current_for_write(lg, item_id, expect_revision)
        return _write_version(
            lg,
            item_id,
            current,
            content,
            source=source,
            source_rev=source_rev,
            exact_source=False,
            actor=actor,
            harness=harness,
            model=model,
            session=session,
        )


def amend_spec(
    lg: Ledger,
    item_id: str,
    changes: Mapping[str, Any],
    *,
    expect_revision: int | str | None,
    actor: str | None = None,
    harness: str | None = None,
    model: str | None = None,
    session: str | None = None,
) -> tuple[Event, bool]:
    """Write the item's next spec version from only the fields ``changes`` names.

    ``changes`` maps a field of ``AMEND_FIELDS`` (the content fields, then
    ``source`` and ``source_rev``) to its new value. A field it leaves out
    carries the current version's value; None or ``""`` clears an optional
    field. ``title`` and ``body_md`` cannot be cleared
    (``spec-amend-clears-required:<field>``); a field outside
    ``AMEND_FIELDS`` is ``unknown-field:<field>``.

    ``expect_revision`` is required (``missing-key:expect_revision``) and is
    checked as ``set_spec`` checks it, inside the write transaction. The
    current spec, the merge and the write all run in that one transaction,
    through the writer ``set_spec`` uses, so the version is a full
    ``item.spec`` with the same content hash, the same unchanged no-op and
    the same item-text rule. The source compares exactly (None included), so
    clearing it writes a version; ``source_rev`` is not compared, as in
    ``set_spec``. An item with no spec is refused ``no_spec_use_set``.
    Returns ``(event, created)`` as ``set_spec`` does.
    """
    unknown = sorted(set(changes) - set(AMEND_FIELDS))
    if unknown:
        raise ValidationError(f"unknown-field:{unknown[0]}")
    for name in REQUIRED_SPEC_FIELDS:
        if name in changes and changes[name] in (None, ""):
            raise ValidationError(f"spec-amend-clears-required:{name}")
    if expect_revision is None:
        raise ValidationError("missing-key:expect_revision")
    _check_expect_type(expect_revision)
    with lg.transaction():
        current = _current_for_write(lg, item_id, expect_revision)
        if current is None:
            raise _amend_needs_set(item_id)
        # Carry every field from the current version, then apply the named ones.
        fields = {name: current.payload.get(name) for name in AMEND_FIELDS}
        for name, value in changes.items():
            fields[name] = None if value in (None, "") else value
        content = {name: fields.get(name) for name in SPEC_CONTENT_FIELDS}
        return _write_version(
            lg,
            item_id,
            current,
            content,
            source=fields.get("source"),
            source_rev=fields.get("source_rev"),
            exact_source=True,
            actor=actor,
            harness=harness,
            model=model,
            session=session,
        )


def _check_expect_type(expect_revision: int | str | None) -> None:
    if expect_revision is not None and expect_revision != "none" and (
        type(expect_revision) is not int or expect_revision < 1
    ):
        raise ValidationError("bad-type:expect_revision")


def _current_for_write(
    lg: Ledger, item_id: str, expect_revision: int | str | None
) -> Event | None:
    """Inside the write transaction: the not-found check, then the revision
    check, then the item's current spec (or None)."""
    if lg.item(item_id) is None:
        raise CliError(
            f"item not found: {item_id}", code="not_found", exit_code=EXIT_NOT_FOUND
        )
    if expect_revision is not None:
        # Before the unchanged compare: a stale revision never reads as
        # an unchanged no-op.
        _check_expected_revision(lg._conn, item_id, expect_revision)
    return current_spec(lg, item_id)


def _amend_needs_set(item_id: str) -> CliError:
    return CliError(
        f"item {item_id} has no spec to amend; write its first version with "
        f"ledger spec set {item_id} --title TITLE --body BODY",
        code="no_spec_use_set",
        exit_code=EXIT_NOT_FOUND,
    )


def _write_version(
    lg: Ledger,
    item_id: str,
    current: Event | None,
    content: Mapping[str, Any],
    *,
    source: str | None,
    source_rev: str | None,
    exact_source: bool,
    actor: str | None,
    harness: str | None,
    model: str | None,
    session: str | None,
) -> tuple[Event, bool]:
    """The one writer of ``item.spec``, called inside the write transaction.

    Unchanged (nothing written, ``(current, False)``) when the content hash
    equals the current spec's and the source does too. With
    ``exact_source`` False a None source compares content only (``set``);
    with it True a None source must match an absent one (``amend``, where
    None means the source was cleared).
    """
    digest = content_hash(content)
    if (
        current is not None
        and current.payload.get("content_hash") == digest
        and (
            current.payload.get("source") == source
            or (source is None and not exact_source)
        )
    ):
        return current, False
    version = 1 if current is None else int(current.payload["version"]) + 1
    payload: dict[str, Any] = {"version": version, "content_hash": digest}
    for name in SPEC_CONTENT_FIELDS:
        if content.get(name) is not None:
            payload[name] = content[name]
    if source is not None:
        payload["source"] = source
    if source_rev is not None:
        payload["source_rev"] = source_rev
    event = lg._append_spec_event(
        _SPEC_WRITER_CAPABILITY,
        kind=SPEC_KIND,
        payload=payload,
        item_id=item_id,
        idempotency_key=f"spec:{item_id}:v{version}",
        actor=actor,
        harness=harness,
        model=model,
        session=session,
    )
    return event, True


def add_arguments(parser) -> None:
    parser.add_argument("action", choices=ACTIONS)
    parser.add_argument("item")
    parser.add_argument(
        "versions",
        nargs="*",
        metavar="VERSION",
        help="diff only: FROM [TO] (default: the previous version to the current)",
    )
    # set and amend take the same field flags. amend replaces a given field,
    # carries an omitted one, and clears an optional one given as "", so
    # --size and --merge-class accept "" too; set refuses it.
    parser.add_argument("--title", help="set, amend: the spec title")
    parser.add_argument("--body", help="set, amend: the spec body (markdown)")
    parser.add_argument(
        "--body-file", help="set, amend: read the spec body from this file"
    )
    parser.add_argument(
        "--acceptance", help="set, amend: the acceptance criteria (amend: \"\" clears)"
    )
    parser.add_argument(
        "--size",
        choices=SPEC_SIZES + ("",),
        metavar="{" + ",".join(SPEC_SIZES) + "}",
        help="set, amend: S, M or L (amend: \"\" clears)",
    )
    parser.add_argument(
        "--merge-class",
        choices=SPEC_MERGE_CLASSES + ("",),
        metavar="{" + ",".join(SPEC_MERGE_CLASSES) + "}",
        help="set, amend: the merge class, MC-0 to MC-4 (amend: \"\" clears)",
    )
    parser.add_argument(
        "--source", help="set, amend: where the content came from (not hashed)"
    )
    parser.add_argument(
        "--source-rev", help="set, amend: the commit it was read at (not hashed)"
    )
    add_expect_revision_argument(parser)
    parser.add_argument("--version", help="show: this version instead of the current one")


def _parse_version(raw: str, name: str) -> int:
    match = _VERSION.fullmatch(raw)
    if match is None:
        raise UsageError(f"{name} must be a spec version such as 2 or v2, got {raw!r}")
    return int(match.group(1))


def _refuse_flags(args, names: tuple[str, ...], action: str) -> None:
    given = [name for name in names if getattr(args, name) is not None]
    if given:
        flags = ", ".join("--" + name.replace("_", "-") for name in given)
        raise UsageError(f"spec {action} does not take {flags}")


def _no_spec(item_id: str) -> CliError:
    return CliError(f"item {item_id} has no spec", code="no_spec", exit_code=EXIT_NOT_FOUND)


def _by_version(specs: list[Event], item_id: str, version: int) -> Event:
    matches = [event for event in specs if event.payload.get("version") == version]
    if not matches:
        current = specs[-1].payload.get("version")
        raise CliError(
            f"item {item_id} has no spec v{version} (current is v{current})",
            code="unknown_version",
            exit_code=EXIT_NOT_FOUND,
        )
    return matches[-1]


def _spec_data(item_id: str, event: Event) -> dict[str, Any]:
    payload = event.payload
    data: dict[str, Any] = {
        "item_id": item_id,
        "version": payload["version"],
        "event_id": event.id,
        "recorded_at": event.recorded_at,
        "content_hash": payload["content_hash"],
    }
    for name in SPEC_CONTENT_FIELDS + PROVENANCE_FIELDS:
        data[name] = payload.get(name)
    return data


def _show_text(data: Mapping[str, Any]) -> str:
    # Stored text is printed through the escapers, so no control sequence it
    # holds reaches the terminal: one-line fields through _one_line, the
    # body and acceptance through _multi_line (their lines and tabs kept).
    lines = [
        f"spec v{data['version']}\t{_one_line(data['item_id'])}\tevent={data['event_id']}",
        f"title: {_one_line(data['title'])}",
    ]
    for name in ("size", "merge_class") + PROVENANCE_FIELDS:
        if data.get(name) is not None:
            lines.append(f"{name}: {_one_line(data[name])}")
    lines.append(f"content_hash: {data['content_hash']}")
    if data.get("acceptance") is not None:
        lines.extend(["", "## Acceptance", _multi_line(data["acceptance"])])
    lines.extend(["", "## Body", _multi_line(data["body_md"])])
    return "\n".join(lines)


# How the printed diff escapes each diff line of a content field. The diff
# is computed on the stored lines first, so two different stored values never
# print as "no change".
_DIFF_ESCAPERS = {
    "title": _one_line,
    "body_md": _multi_line,
    "acceptance": _multi_line,
    "size": _one_line,
    "merge_class": _one_line,
}


def _lines(value: Any) -> list[str]:
    """The value's lines, split on LF only, so U+2028, U+2029, NEL and the
    other characters ``str.splitlines`` also breaks on stay inside their
    line. A final LF ends the last line and adds no empty one."""
    if value is None:
        return []
    lines = str(value).split("\n")
    if lines[-1] == "":
        lines.pop()
    return lines


def diff_fields(
    old: Mapping[str, Any], new: Mapping[str, Any], *, escape: bool = False
) -> list[dict[str, Any]]:
    """One entry per content field whose value differs, in field order.

    Which fields changed, and the diff lines, are computed on the stored
    values split on LF. With ``escape`` each emitted diff line (headers
    included) is then escaped (``_DIFF_ESCAPERS``), for the printed diff;
    without it the lines keep the stored code points, for ``--json``. An
    absent field (None) has no lines.
    """
    changed = []
    for name in SPEC_CONTENT_FIELDS:
        before, after = old.get(name), new.get(name)
        if before == after:
            continue
        diff = list(difflib.unified_diff(
            _lines(before), _lines(after),
            fromfile=f"v{old['version']}", tofile=f"v{new['version']}",
            lineterm="",
        ))
        if escape:
            diff = [_DIFF_ESCAPERS[name](line) for line in diff]
        changed.append({"field": name, "from": before, "to": after, "diff": diff})
    return changed


def _require_harness(ctx: Context) -> None:
    # set and amend are the verb's writes: they need the writer identity,
    # refused exactly as the CLI refuses a write verb without it. show and
    # diff are reads, so the verb is not ``writes`` and each write checks.
    if not ctx.harness:
        raise CliError(
            "LEDGER_HARNESS is required for writes; set it, e.g. "
            "LEDGER_HARNESS=claude-code",
            code="missing_harness",
            exit_code=EXIT_REFUSED,
        )


def _read_body(args) -> str | None:
    """``--body``, or the text of ``--body-file``, or None when neither."""
    if args.body_file is None:
        return args.body
    try:
        return Path(args.body_file).read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise UsageError(f"--body-file: cannot read {args.body_file}: {exc}") from exc


def _write_result(item_id: str, event: Event, created: bool) -> Result:
    version = event.payload["version"]
    return Result(
        data={
            "item_id": item_id,
            "version": version,
            "unchanged": not created,
            "event": event_dict(event),
        },
        text=f"spec\t{item_id}\tv{version}\t"
        + (f"event={event.id}" if created else "unchanged"),
    )


def _run_set(args, ctx: Context) -> Result:
    _require_harness(ctx)
    _refuse_flags(args, ("version",), "set")
    if args.versions:
        raise UsageError("spec set takes no versions")
    if not args.title:
        raise UsageError("spec set needs --title")
    if (args.body is None) == (args.body_file is None):
        raise UsageError("spec set needs exactly one of --body or --body-file")
    for name in ("size", "merge_class"):
        if getattr(args, name) == "":
            flag = "--" + name.replace("_", "-")
            raise UsageError(
                f"spec set does not take an empty {flag}; leave it out, or clear "
                "a field of the current spec with spec amend"
            )
    body = _read_body(args)
    if not body:
        raise UsageError("spec set needs a non-empty body")
    expect = expect_revision_value(args)
    content = {
        "title": args.title,
        "body_md": body,
        "acceptance": args.acceptance,
        "size": args.size,
        "merge_class": args.merge_class,
    }
    lg = open_db(ctx, write=True)
    try:
        event, created = set_spec(
            lg,
            args.item,
            content,
            source=args.source,
            source_rev=args.source_rev,
            expect_revision=expect,
            **actor_kwargs(ctx),
        )
    finally:
        lg.close()
    return _write_result(args.item, event, created)


def _run_amend(args, ctx: Context) -> Result:
    _require_harness(ctx)
    _refuse_flags(args, ("version",), "amend")
    if args.versions:
        raise UsageError("spec amend takes no versions")
    if args.body is not None and args.body_file is not None:
        raise UsageError("spec amend takes at most one of --body or --body-file")
    if args.expect_revision is None:
        raise UsageError(
            "spec amend needs --expect-revision: the item's newest event id, "
            "the revision ledger query --item ITEM prints"
        )
    expect = expect_revision_value(args)
    given = (
        ("title", args.title),
        ("body_md", _read_body(args)),
        ("acceptance", args.acceptance),
        ("size", args.size),
        ("merge_class", args.merge_class),
        ("source", args.source),
        ("source_rev", args.source_rev),
    )
    changes = {name: value for name, value in given if value is not None}
    if changes.get("title") == "":
        raise UsageError("spec amend cannot clear --title: a spec needs a title")
    if changes.get("body_md") == "":
        raise UsageError("spec amend cannot clear the body: a spec needs a non-empty body")
    lg = open_db(ctx, write=True)
    try:
        event, created = amend_spec(
            lg, args.item, changes, expect_revision=expect, **actor_kwargs(ctx)
        )
    finally:
        lg.close()
    return _write_result(args.item, event, created)


def _read_specs(ctx: Context, item_id: str) -> list[Event]:
    lg = open_db(ctx, write=False)
    try:
        if lg.item(item_id) is None:
            raise CliError(
                f"item not found: {item_id}", code="not_found", exit_code=EXIT_NOT_FOUND
            )
        specs = spec_events(lg, item_id)
    finally:
        lg.close()
    if not specs:
        raise _no_spec(item_id)
    return specs


def _run_show(args, ctx: Context) -> Result:
    _refuse_flags(args, _SET_ONLY, "show")
    if args.versions:
        raise UsageError("spec show takes --version, not positional versions")
    specs = _read_specs(ctx, args.item)
    event = specs[-1]
    if args.version is not None:
        event = _by_version(specs, args.item, _parse_version(args.version, "--version"))
    data = _spec_data(args.item, event)
    return Result(data=data, text=_show_text(data))


def _run_diff(args, ctx: Context) -> Result:
    _refuse_flags(args, _SET_ONLY + ("version",), "diff")
    if len(args.versions) > 2:
        raise UsageError("spec diff takes at most two versions: FROM [TO]")
    specs = _read_specs(ctx, args.item)
    current = specs[-1]
    if len(args.versions) == 2:
        old = _by_version(specs, args.item, _parse_version(args.versions[0], "FROM"))
        new = _by_version(specs, args.item, _parse_version(args.versions[1], "TO"))
    elif len(args.versions) == 1:
        old = _by_version(specs, args.item, _parse_version(args.versions[0], "FROM"))
        new = current
    else:
        new = current
        previous = int(current.payload["version"]) - 1
        if previous < 1:
            raise CliError(
                f"item {args.item} has only spec v{current.payload['version']}: "
                "no earlier version to diff against",
                code="unknown_version",
                exit_code=EXIT_NOT_FOUND,
            )
        old = _by_version(specs, args.item, previous)
    changed = diff_fields(old.payload, new.payload)
    shown = diff_fields(old.payload, new.payload, escape=True)
    head = (
        f"spec diff {_one_line(args.item)} "
        f"v{old.payload['version']} → v{new.payload['version']}"
    )
    lines = [head]
    if not shown:
        lines.append("no content change")
    for entry in shown:
        lines.extend(["", f"## {entry['field']}", *entry["diff"]])
    return Result(
        data={
            "item_id": args.item,
            "from": old.payload["version"],
            "to": new.payload["version"],
            "changed": [entry["field"] for entry in changed],
            "fields": changed,
        },
        text="\n".join(lines),
    )


def run(args, ctx: Context) -> Result:
    if args.action == "set":
        return _run_set(args, ctx)
    if args.action == "amend":
        return _run_amend(args, ctx)
    if args.action == "show":
        return _run_show(args, ctx)
    return _run_diff(args, ctx)


VERB = Verb(
    name="spec",
    help="set, amend, show or diff an item's spec (versioned ticket content)",
    add_arguments=add_arguments,
    run=run,
    writes=False,
)
