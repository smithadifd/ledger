"""List unblocked open items."""
from __future__ import annotations

from ledger import lease
from ledger.card import _read_snapshot, spec_by_item
from ledger.verbs import (
    DEFAULT_LIMIT,
    EMPTY_RESULT_HELP,
    EXIT_NOT_FOUND,
    CliError,
    Context,
    Result,
    Verb,
    add_spec_filter_arguments,
    format_items,
    item_dict,
    lease_rows,
    open_db,
    read_item,
    resolve_limit,
)


def add_arguments(parser) -> None:
    parser.epilog = EMPTY_RESULT_HELP
    add_spec_filter_arguments(parser)
    parser.add_argument(
        "--limit",
        type=int,
        help=f"max rows (default {DEFAULT_LIMIT})",
    )


def run(args, ctx: Context) -> Result:
    limit = resolve_limit(args.limit)
    lg = open_db(ctx, write=False)
    try:
        moment = lease.now()
        with _read_snapshot(lg):
            rows = lg.ready(has_spec=args.has_spec)
            leases = lease_rows(lg)
            specs = spec_by_item(lg.events(kind="item.spec"))
        # An expired claim is ready and reads open (lease.read_status).
        matched = [
            read_item(item_dict(row, specs), leases.get(row["item_id"]), at=moment)
            for row in rows
        ]
    finally:
        lg.close()
    capped = matched[:limit]
    truncated = len(matched) > limit
    if not capped:
        raise CliError("no matching rows", code="empty", exit_code=EXIT_NOT_FOUND)
    return Result(
        data={"items": capped, "limit": limit, "truncated": truncated},
        text=format_items(capped),
    )


VERB = Verb(
    name="ready",
    help="list unblocked open items",
    add_arguments=add_arguments,
    run=run,
)
