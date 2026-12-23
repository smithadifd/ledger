"""Close a loop-managed item whose work will never merge.

``ledger abandon-item`` is one of the two CLI verbs that write loop-reserved
events (``reclaim-handoff`` is the other). It parses the request and calls
``ledger.loop.abandon_item``, which holds every check and writes the item's
``loop.closed`` (payload version 2, outcome ``abandoned``, no merge id) in
one transaction, or nothing. Nothing is declared for the caller:
``--declare-abandoned`` must be given, and ``--declared-by`` and
``--evidence`` are the caller's own, never read from the item.
"""
from __future__ import annotations

from ledger import loop
from ledger.card import _one_line
from ledger.store import open_ledger
from ledger.verbs import Context, Result, Verb, actor_kwargs, event_dict


def add_arguments(parser) -> None:
    parser.add_argument("item", help="the loop-managed item whose work will never merge")
    parser.add_argument(
        "--declare-abandoned",
        action="store_true",
        help="declare that the item's work will never merge (required)",
    )
    parser.add_argument(
        "--declared-by", metavar="NAME", help="who declares it: one line, at most 300 characters"
    )
    parser.add_argument(
        "--evidence",
        metavar="REF",
        help="one line, at most 300 characters, naming why the work will never merge",
    )
    parser.add_argument(
        "--holder",
        metavar="HOLDER",
        help="your own name on the item's claim, when you hold it; "
        "another holder's live claim refuses",
    )


def run(args, ctx: Context) -> Result:
    # Never creates a database: an abandonment names an existing item.
    lg = open_ledger(ctx.db, create=False)
    try:
        result = loop.abandon_item(
            lg,
            args.item,
            declare_abandoned=args.declare_abandoned,
            declared_by=args.declared_by,
            evidence=args.evidence,
            holder=args.holder,
            **actor_kwargs(ctx),
        )
    finally:
        lg.close()
    word = "abandoned" if result.created else "already abandoned"
    return Result(
        data={
            "item_id": args.item,
            "created": result.created,
            "closed": event_dict(result.event),
        },
        text=f"{word}\t{_one_line(args.item)}\tevent={result.event.id}",
    )


VERB = Verb(
    name="abandon-item",
    help="close a loop-managed item whose work will never merge (--declare-abandoned)",
    add_arguments=add_arguments,
    run=run,
    writes=True,
)
