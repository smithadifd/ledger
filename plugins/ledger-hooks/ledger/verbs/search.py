"""Search the derived index; refresh it first when it is missing, stale or behind."""
from __future__ import annotations

from ledger.card import _one_line
from ledger.schema import ITEM_STATUSES
from ledger.search import (
    DOC_TYPES,
    MAX_LIMIT,
    Mention,
    SearchError,
    UnknownItem,
    item_mentions,
    mentions,
    parse_when,
    search,
)
from ledger.verbs import (
    EMPTY_RESULT_HELP,
    EXIT_NOT_FOUND,
    EXIT_REFUSED,
    CliError,
    Context,
    Result,
    UsageError,
    Verb,
)

DEFAULT_SEARCH_LIMIT = 10
TITLE_CAP = 100
TITLE_ELLIPSIS = "…"
MENTION_TEXT_CHARS = 80
MORE_HINT = "(raise --limit or narrow with --type/--item)"
SINCE_HELP = (
    "YYYY-MM-DD or YYYY-MM-DDTHH:MM[:SS][Z|+HH:MM], inclusive, UTC unless it has an offset; compares "
    "an event's recorded time, an item's newest event, a file's mtime"
)
UNTIL_HELP = "ISO date or date-time, inclusive (a bare date keeps the whole day)"


def add_arguments(parser) -> None:
    parser.epilog = EMPTY_RESULT_HELP
    parser.add_argument(
        "query",
        nargs="*",
        metavar="WORD",
        help="free text, quoted or as separate words; each word is matched, ranked by bm25 "
        "(required unless --mentions is given)",
    )
    parser.add_argument(
        "--mentions",
        metavar="ID",
        help="instead of words: the documents on other items whose text names this item id "
        "as a whole token, decision documents first; an id that names no item is refused",
    )
    parser.add_argument(
        "--limit",
        type=int,
        help=f"max cards, 1 to {MAX_LIMIT} (default {DEFAULT_SEARCH_LIMIT})",
    )
    parser.add_argument("--type", dest="doc_type", choices=DOC_TYPES)
    parser.add_argument(
        "--status",
        choices=ITEM_STATUSES,
        help="only documents of items in this current status",
    )
    parser.add_argument(
        "--item",
        metavar="ID",
        help="only this item's documents: the item, its decisions, spec, stop points "
        "and utterances",
    )
    parser.add_argument(
        "--initiative",
        metavar="ID",
        help="only documents of items linked to this initiative (link --rel item)",
    )
    parser.add_argument("--since", metavar="DATE", help=SINCE_HELP)
    parser.add_argument("--until", metavar="DATE", help=UNTIL_HELP)


def _limit(value: int | None) -> int:
    if value is None:
        return DEFAULT_SEARCH_LIMIT
    if not 1 <= value <= MAX_LIMIT:
        raise UsageError(f"--limit must be an integer from 1 to {MAX_LIMIT}")
    return value


def when_option(value: str | None, flag: str, *, end_of_day: bool):
    """A ``--since``/``--until`` value as an aware UTC datetime, or a usage error.

    ``query`` shares this with ``search`` so the two refuse the same forms.
    """
    if value is None:
        return None
    try:
        return parse_when(value, end_of_day=end_of_day)
    except (ValueError, OverflowError):
        raise UsageError(
            f"{flag} is not YYYY-MM-DD or an ISO date-time "
            f"(YYYY-MM-DDTHH:MM[:SS][Z|+HH:MM]) in range: {value!r}"
        ) from None


def _capped_title(title: str) -> str:
    """At most ``TITLE_CAP`` characters, ending with an ellipsis when longer.

    Cap is applied after ``_one_line``, so the printed title is never more
    than ``TITLE_CAP`` characters. JSON keeps the stored title.
    """
    shown = _one_line(title)
    if len(shown) <= TITLE_CAP:
        return shown
    return shown[: TITLE_CAP - len(TITLE_ELLIPSIS)] + TITLE_ELLIPSIS


def _more_line(truncated: bool) -> str | None:
    """The cut line, or ``None`` when results were not cut by ``--limit``.

    The search fetches one extra row to set ``truncated``, so the count
    past the limit is unknown. Fail-closed: print ``+more`` rather than
    inventing N or omitting the line.
    """
    if not truncated:
        return None
    return f"+more {MORE_HINT}"


def _mention_line(mention: Mention) -> str:
    """``mentioned in: <item> event=<N> <first 80 characters of the text>``,
    escaped like every other stored text."""
    return (
        f"mentioned in: {_one_line(mention.item_id)} event={mention.event} "
        f"{_one_line(mention.text[:MENTION_TEXT_CHARS])}"
    )


def _text(
    cards: list[dict],
    *,
    truncated: bool,
    mentioned: dict[str, list[Mention]] | None = None,
) -> str:
    lines = []
    for card in cards:
        # Stored titles and snippets are escaped, so neither a control
        # sequence nor a TAB or line break in them reaches the terminal.
        lines.append(
            f"{card['score']:.3f}\t{_one_line(card['doc_type'])}\t"
            f"{_one_line(card['id'])}\t{_capped_title(card['title'])}"
        )
        if card["snippet"]:
            lines.append(f"\t{_one_line(card['snippet'])}")
        if "caveat" in card:
            lines.append(f"\t({_one_line(card['caveat'])})")
        for mention in (mentioned or {}).get(card["id"], ()):
            lines.append(f"\t{_mention_line(mention)}")
    more = _more_line(truncated)
    if more is not None:
        lines.append(more)
    return "\n".join(lines)


def _run_mentions(args, ctx: Context, *, limit: int, since, until) -> Result:
    try:
        data = mentions(
            ctx.db,
            args.mentions,
            limit=limit,
            doc_type=args.doc_type,
            status=args.status,
            item=args.item,
            initiative=args.initiative,
            since=since,
            until=until,
            fallback_root=ctx.search_fallback_root,
        )
    except UnknownItem as exc:
        raise UsageError(f"--mentions: {exc}") from exc
    except SearchError as exc:
        raise CliError(str(exc), code="search", exit_code=EXIT_REFUSED) from exc
    if not data["cards"]:
        raise CliError(
            f"no documents on other items name {_one_line(args.mentions)}",
            code="empty",
            exit_code=EXIT_NOT_FOUND,
        )
    return Result(data=data, text=_text(data["cards"], truncated=data["truncated"]))


def run(args, ctx: Context) -> Result:
    limit = _limit(args.limit)
    words = args.query or []
    query = words if isinstance(words, str) else " ".join(words)
    since = when_option(args.since, "--since", end_of_day=False)
    until = when_option(args.until, "--until", end_of_day=True)
    if since is not None and until is not None and since > until:
        raise UsageError("--since is after --until")
    if args.mentions is not None:
        if query:
            raise UsageError("--mentions takes an item id and no search words")
        return _run_mentions(args, ctx, limit=limit, since=since, until=until)
    if not query:
        raise UsageError("give search words, or --mentions ID")
    try:
        data = search(
            ctx.db,
            query,
            limit=limit,
            doc_type=args.doc_type,
            status=args.status,
            item=args.item,
            initiative=args.initiative,
            since=since,
            until=until,
            fallback_root=ctx.search_fallback_root,
        )
    except SearchError as exc:
        raise CliError(str(exc), code="search", exit_code=EXIT_REFUSED) from exc
    if not data["cards"]:
        raise CliError("no matching documents", code="empty", exit_code=EXIT_NOT_FOUND)
    mentioned: dict[str, list[Mention]] = {}
    if not ctx.json_mode:
        # Text mode only: JSON is the search result, byte for byte.
        item_ids = [card["id"] for card in data["cards"] if card["doc_type"] == "item"]
        try:
            mentioned = item_mentions(
                ctx.db, item_ids, fallback_root=ctx.search_fallback_root
            )
        except SearchError as exc:
            raise CliError(str(exc), code="search", exit_code=EXIT_REFUSED) from exc
    return Result(
        data=data,
        text=_text(data["cards"], truncated=data["truncated"], mentioned=mentioned),
    )


VERB = Verb(
    name="search",
    help="full-text search over items, decisions, standards and ADRs",
    add_arguments=add_arguments,
    run=run,
    late_positional="query",
)
