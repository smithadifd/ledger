"""List decision records with their current standing.

Writes go through ``ledger append`` (kinds ``decision.recorded``,
``decision.standing``, ``decision.result``); the standing guard runs in the
store for every writer.
"""
from __future__ import annotations

from ledger.search import in_window
from ledger.verbs import (
    EMPTY_RESULT_HELP,
    EXIT_NOT_FOUND,
    CliError,
    Context,
    Result,
    UsageError,
    Verb,
    open_db,
    resolve_limit,
)
from ledger.verbs.events import _recorded_micros
from ledger.verbs.search import UNTIL_HELP, when_option


def add_arguments(parser) -> None:
    parser.epilog = EMPTY_RESULT_HELP
    parser.add_argument("--item", help="decisions recorded on this item")
    parser.add_argument("--tag", help="decisions carrying TYPE:ID, from any item")
    parser.add_argument("--standing", choices=("lean", "settled", "superseded"))
    parser.add_argument("--limit", type=int)
    parser.add_argument(
        "--since",
        metavar="DATE",
        help=(
            "YYYY-MM-DD or YYYY-MM-DDTHH:MM[:SS][Z|+HH:MM], inclusive, UTC unless it has an "
            "offset; compares an event's recorded_at (the same grammar as query --since)"
        ),
    )
    parser.add_argument("--until", metavar="DATE", help=UNTIL_HELP)
    parser.add_argument(
        "--all",
        action="store_true",
        help="no row cap: every matching decision (not with --limit)",
    )
    parser.add_argument(
        "--newest-first", action="store_true", help="reverse the default oldest-first order",
    )


def _tag(raw: str | None) -> tuple[str, str] | None:
    if raw is None:
        return None
    kind, sep, ident = raw.partition(":")
    if not sep or not kind or not ident:
        raise UsageError("--tag must be TYPE:ID")
    return kind, ident


def _line(row) -> str:
    tags = ",".join(f"{tag['type']}:{tag['id']}" for tag in row["tags"])
    return (
        f"{row['decision_event_id']}\t{row['item_id']}\t{row['standing']}\t"
        f"{row['phase']}\t{row['who']}\t{tags}\t{row['verbatim']}"
    )


def run(args, ctx: Context) -> Result:
    if args.all and args.limit is not None:
        raise UsageError("--all and --limit cannot be used together")
    limit = None if args.all else resolve_limit(args.limit)
    since = when_option(args.since, "--since", end_of_day=False)
    until = when_option(args.until, "--until", end_of_day=True)
    if since is not None and until is not None and since > until:
        raise UsageError("--since is after --until")
    tag = _tag(args.tag)
    lg = open_db(ctx, write=False)
    try:
        rows = lg.decision_records(item_id=args.item, tag=tag)
    finally:
        lg.close()
    if args.standing:
        rows = [row for row in rows if row["standing"] == args.standing]
    if since is not None or until is not None:
        rows = [
            row for row in rows
            if in_window(_recorded_micros(row["recorded_at"]), since, until)
        ]
    if not rows:
        raise CliError("no matching decisions", code="empty", exit_code=EXIT_NOT_FOUND)
    if args.newest_first:
        rows.reverse()
    capped = rows if limit is None else rows[:limit]
    truncated = limit is not None and len(rows) > limit
    text = "\n".join(_line(row) for row in capped)
    if truncated:
        text += f"\nTruncated at {limit} decisions; use --limit N or --all to show more."
    return Result(
        data={"decisions": capped, "limit": limit, "truncated": truncated},
        text=text,
    )


VERB = Verb(
    name="decisions",
    help="list decision records with their current standing",
    add_arguments=add_arguments,
    run=run,
)
