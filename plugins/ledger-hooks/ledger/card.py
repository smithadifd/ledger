"""Resume card projection.

A card is a bounded, disposable view of one item. It is never authority.
The ledger events are the source of truth; a card names the ledger revision
and the event ids it was projected from so a stale copy is detectable.

Format (stable — a later reader should parse this layout, not invent one):

    # <item_id>
    revision: <event_id> <hash>
    source_event_ids: <id>, <id>, ...

    type: ...
    title: ...
    status: ...
    expired claim: ...         (card verb only, when a claim's lease expired: status reads open)
    owner: ...
    claim: ...
    spec v<N>                  (or "spec -" when the item has no spec)
    spec moved: v<N> → v<M>    (only when the claim built against an older spec)

    ## Decisions
    ## Open questions
    ## Next step
    ## Links
    ## Children    (only when the item has children; the header shows closed/total)
    ## Blockers
    ## Notes
    ## Decision records        (these eight only when they have content)
    ## Tried
    ## Progress
    ## Review rounds
    ## Stop point
    ## Next seat skills
    ## References
    ## Conversation pointers
    ## Truncated    (only when a section was dropped)

    This card is a projection; the events are the authority (ledger export-item -- <item>)

The title is the newest item.spec title when that field is a non-empty
string, else the item.created title; it is escaped like the other inline
fields.

The spec line names the item's current spec version (its latest item.spec
event, also named in source_event_ids). The moved line appears only while
the item is claimed, its claim stamped spec_version N older than the
current M, and the content hash of the current spec differs from the hash of
version N (a version written only to move the source says nothing; when
version N's event cannot be found the version numbers decide). A claim rewritten by the same holder without a stamp (the loop's
hand-off and re-stamp writes) keeps the version its run of claims stamped.
``ledger spec show`` prints the spec itself; the card names it and stays
bounded.

Links lists the item's own links, then a "duplicated-by: <item>" row for
each item linked to this one as its duplicate (the duplicate's own card lists
"duplicate-of: <this item>").

A capped Links or Blockers section names a command for each kind of row it
cut. Rows held by the item's own events (its links, the blockers its state
names) end "(+K cut; ledger export-item --json -- <item>)". Rows held by other
items' events get their own line: inbound duplicated-by rows end "(+K cut;
ledger query --duplicate-of=<item> --all)", and blockers that come only from
another item's blocks link end "(+K cut; ledger query --blocks=<item> --open
--all)"; --open keeps only the blockers that are not closed, the set the card
counts. Each query prints every item that holds such a row when it runs, so
every row the cut removed comes back. A section whose cut rows are all of one
kind has one marker. The next step's count of the blockers past
NEXT_STEP_BLOCKERS names the same commands, split by the same kinds.

The JSON form (``Card.as_dict``) keeps ``truncated`` (the names) and adds
``cuts``: one entry for each marker the text form prints, in the same order,
each {section, count, unit, command} with the count and the command exactly as
the text prints them; unit is "rows" for a "(+K cut; ...)" marker and "words"
for a "(+K words cut; ...)" one. An ask field's entry also names the event
that holds its full text (event_id). Words cut from an ask the card then
capped away get one ask entry with no event_id, after the ask's field entries,
so every name in ``truncated`` has at least one entry with a count and a
command. The order comes from rendering the text card itself. A name with no
marker of its own gets one entry naming the item's export, in its section's
place, or after the rest when the text card does not render that section.

An anchor's card has a Children section after Links: one line per child
(id, title, status, holder), a child that blocks another first, then in
creation order, under a header carrying closed/total over all children. An
item with no children has no section. The rollup stays whole when long
sections are capped. A capped Children section ends "(+K cut; ledger query
--parent=<item> --all)": the children are other items' events, so the
anchor's own export does not list them, and that query prints every child the
anchor has when it runs. The command carries no count taken from the card.

The resume sections come from decision.recorded (with its latest standing
and result), item.tried, item.progress, review.recorded and the latest
item.stopped stamp, which names the skills the next seat invokes and the
files, PRs or events to read, by path or id. Conversation pointers come from
a sidecar the caller passes in (``pointers``); with none installed the
section is absent. Ephemeral events (progress) recorded before the item's
latest close decay out of the card. Long texts in these rows are clipped to a few dozen
words, marked "… (full text in event <id>)".

Each open question lists the ask's own fields under its question line, so
a reader holding only the card can answer it:

    - event=<id>: <question>
      ask: <ask text>
      options:
        A) <label> — <description>
        B) <label>
      recommendation: ...
      default: ...
      effort: ...
      added: ...
      unblocks: ...

Absent fields are left out. When the only option is the default itself,
the options block is left out and the default shows once. When a re-ask
reuses a question_id, only the latest of the item's asks for it counts;
an older ask the open-decisions view still lists is not shown.

When the shown rows would name more event ids than the header holds, the
oldest rows are capped first (links, notes, decisions, then questions), so
the header always names every row the card shows. Owner, claim and title
are then trimmed to what the cap needs, never below FIELD_MIN_WORDS words,
each marked "(+K words cut; ledger export-item --json -- <item>)".

Links show the newest LINK_LIMIT links (by event id) and end with a count
of the rest; the count's marker names the command that prints them (see
above). Under the word limit the oldest shown link is capped next, one at a
time, before anything else.

``project_card(..., full=True)`` (``ledger card --full``) is the same shape
unbounded: every row, every word of every row and every source id, with no
cap, no clip and no cut marker; it can run past WORD_LIMIT.

Truncation caps Links, then drops Notes (ordinary notes first, then decided:
notes oldest first; a cut decided: note is counted and marked under Decisions,
not Notes, and the Truncated line names decisions for it), then shortens ask
fields (ask texts,
then option descriptions, then the other fields; each down to
ASK_MIN_WORDS words, marked "… (+K words cut; full text in event <id>; ledger
export-item <item> --json)"),
then caps older Decisions, then Blockers, then Open questions, and only
then trims a pathologically long title or next step, one word at a time,
from the end (marked "(+K words cut; ledger export-item --json -- <item>)"). Option labels, status and the
revision line are never trimmed. Each capped section keeps a
"(+K cut; ledger export-item --json -- <item>)" marker. The next step reads the full card, so capping never changes it;
names inside it (blockers, claimant, chosen option) are clipped to a few
words each, so its structure is never trimmed.

source_event_ids names the creation and state events, the shown rows,
and the events the next step reads. Past SOURCE_ID_LIMIT ids it keeps the
creation and state events, the newest open ask and the latest election,
then every shown row, then the newest of the rest, and ends with
"(+K cut; ledger export-item --json -- <item>)". The printed card is at most
WORD_LIMIT words.
"""
from __future__ import annotations

import json
import re
import shlex
import sqlite3
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import Any, Callable, Iterable, Iterator, Mapping

from . import lease
from .export import decay_boundary, decayed
from .schema import LOOP_HAND_OFF_VERSION, SPEC_KIND, validate_payload
from .search import DECIDED_PREFIX
from .store import ChainBroken, Ledger, _event_from_row

WORD_LIMIT = 400
FOOTER = "This card is a projection; the events are the authority"


def _is_decided_note(row: Mapping[str, Any]) -> bool:
    """True when note ``text``, after leading whitespace, starts with
    ``DECIDED_PREFIX`` exactly (the same grammar search uses)."""
    text = row.get("text")
    return isinstance(text, str) and text.lstrip().startswith(DECIDED_PREFIX)


def _decided_note_rows(notes: tuple[dict[str, Any], ...]) -> list[dict[str, Any]]:
    """``item.note`` rows listed under Decisions as notes, never elections."""
    return [
        {"event_id": row["event_id"], "as": "note", "text": row["text"]}
        for row in notes
        if _is_decided_note(row)
    ]


def _cut_section(section: str, row: Mapping[str, Any]) -> str:
    """The section a cut ``row`` is reported against. A decided: note is
    listed under Decisions, so its cut is counted and marked there; every
    other row is reported against the section it was cut from."""
    if section == "notes" and _is_decided_note(row):
        return "decisions"
    return section


def _election_rows(
    decisions: tuple[dict[str, Any], ...],
) -> tuple[dict[str, Any], ...]:
    """Rows a pick or election check may count: never a decided: note."""
    return tuple(
        row
        for row in decisions
        if row.get("as") != "note" and "chosen" in row
    )
# Links are capped oldest first in this stage, never dropped whole at once.
DROP_ORDER = ("links", "notes")
# A bounded card shows at most this many links, the newest, then a count.
LINK_LIMIT = 8
CAP_ORDER = ("decisions", "blockers", "open_questions")
# Rows that show an event id, capped oldest first when the header ids
# would not otherwise fit.
ID_CAP_ORDER = ("links", "notes", "decisions", "open_questions")
# Ask text, then option descriptions, then the other ask fields are shortened
# before any decision or question is capped, but none below this many words,
# so each stays recognisable.
ASK_MIN_WORDS = 10
# Ask fields shown after the options, in this order.
ASK_FIELDS = ("recommendation", "default", "effort", "added", "unblocks")

# A next step names at most this many blockers, then a count.
NEXT_STEP_BLOCKERS = 5
# Inside the next step, a blocker or claimant name keeps at most this many
# words, and the chosen option at most STEP_CHOSEN_WORDS, each then "…".
STEP_NAME_WORDS = 8
STEP_CHOSEN_WORDS = 20
# Owner and claim are trimmed like other fields, never below this many words.
FIELD_MIN_WORDS = 10
# The header names at most this many source event ids, then a count.
SOURCE_ID_LIMIT = 40

NO_ASK_RECORDED = "No open ask or election is recorded for this decision."
HELD_DECISION_STEP = (
    "Held: no open ask or election is recorded for this decision; "
    "nothing to answer until its ask is reopened."
)
UNASKED_DECISION_STEP = (
    "No open ask or election is recorded for this decision; "
    "record the ask before it can be answered."
)

# Header, then these sections in this order.
SECTIONS = (
    "decisions",
    "open_questions",
    "next_step",
    "links",
    "blockers",
    "notes",
)
# Resume sections after Notes, each shown only when it has content.
RESUME_SECTIONS = (
    "decision_records",
    "tried",
    "progress",
    "reviews",
    "stop",
    "skills",
    "refs",
    "pointers",
)
# Dropped whole before links and notes, in this order.
RESUME_DROP_ORDER = ("progress", "pointers", "tried", "reviews")
# Capped oldest first before links and notes when the header ids would not fit.
RESUME_ID_CAP_ORDER = ("progress", "tried", "reviews", "decision_records")
# A resume row's long text keeps this many words; a review shows this many
# findings; a sidecar adds at most this many pointers.
ROW_WORDS = 30
REF_WORDS = 12
REVIEW_FINDINGS = 5
POINTER_LIMIT = 10

# A sidecar returns pointers into past conversations for an item: mappings
# with "ref" (where to look) and an optional "note".
PointerSource = Callable[[str], Iterable[Mapping[str, Any]]]


# The verbs of the commands the card prints: the next step's resume command,
# the recovery command, the footer, the children query and the queries that
# list a section's rows held by other items' events.
_COMMAND_VERBS = (
    "resume --item=",
    "export-item ",
    "query --parent=",
    "query --duplicate-of=",
    "query --blocks=",
)


def _prefix_words(prefix: str) -> int:
    """How many shell words ``prefix`` holds; a quoted argument is one."""
    try:
        return max(1, len(shlex.split(prefix)))
    except ValueError:
        return max(1, len(prefix.split()))


def _stand_in(prefix: str) -> str:
    """Plain words that count exactly as ``prefix`` does, one per shell word."""
    return " ".join("command" for _ in range(_prefix_words(prefix)))


def word_count(text: str, *, command_prefix: str | None = None) -> int:
    """Count the words of printed text.

    With ``command_prefix`` the prefix counts one word per shell argument, but
    only where it starts a command the card prints (it is followed by one of
    the card's command verbs); the same text anywhere else counts as ordinary
    words. The card's own bound does not use this: it counts the commands it
    generated by rendering them (see ``_card_word_count``), so no text a
    person wrote can pass for one.
    """
    if command_prefix:
        stand_in = _stand_in(command_prefix)
        verbs = "|".join(re.escape(verb) for verb in _COMMAND_VERBS)
        pattern = re.escape(command_prefix) + f"(?= (?:{verbs}))"
        text = re.sub(pattern, lambda _match: stand_in, text)
    return len(text.split())


def _card_word_count(card: Card, source: Card | None = None) -> int:
    """Words in the printed card, a generated command prefix counting one
    word per shell argument.

    The card is rendered again with a plain stand-in for its program, so only
    the commands the card itself generates change; text a person wrote (a
    note, a title, a decision) is never searched and counts as ordinary
    words. ``source`` is the uncapped card the next step was derived from; the
    next step is derived again with the stand-in while it is still that
    derived text, and counts as plain words once it has been trimmed.
    """
    source = source or card
    stand_in = _stand_in(card.program)
    changes: dict[str, Any] = {"program": stand_in}

    def derived(program: str) -> str:
        return derive_next_step(
            status=source.status,
            blockers=source.blockers,
            open_questions=source.open_questions,
            owner=source.owner,
            claim=source.claim,
            item_type=source.type,
            chosen=_latest_choice(source.decisions),
            item_id=source.item_id,
            program=program,
            linked_blockers=source.inbound_blockers,
        )

    if card.next_step == derived(card.program):
        changes["next_step"] = derived(stand_in)
    return len(format_card(replace(card, **changes)).split())


def _clip(text: str, limit: int | None) -> str:
    """At most ``limit`` words of ``text`` (every word for None), then "…"
    when any were cut."""
    words = text.split()
    if limit is None or len(words) <= limit:
        return " ".join(words)
    return " ".join(words[:limit]) + " …"


def derive_next_step(
    *,
    status: str,
    blockers: tuple[str, ...],
    open_questions: tuple[Mapping[str, Any], ...],
    owner: str | None,
    claim: str | None,
    item_type: str = "",
    chosen: str | None = None,
    item_id: str = "",
    program: str = "ledger",
    full: bool = False,
    linked_blockers: Iterable[str] = (),
) -> str:
    """Project a next step from current status, blockers, and open questions.

    Callers pass the uncapped card's blockers and questions, so capping a
    section never changes the step. Named blockers come first (at most
    NEXT_STEP_BLOCKERS of them, then a count), then open questions; an item
    with both names both. A blocked item with an open ask and no named
    blocker is waiting on that answer. A decision item with no open ask says
    what is true instead of inviting a pickup: it names the latest
    election's ``chosen`` option, or says no ask or election is recorded.
    A claim is never hidden.

    Every name inside the step (a blocker, the claimant, the chosen option)
    is clipped to a fixed number of words, so the step stays bounded and is
    never trimmed in a way that loses its structure: the omitted-blocker
    count and "; then answer open questions" always survive.

    ``full`` (the unbounded card) names every blocker and clips no name.

    The count of blockers past NEXT_STEP_BLOCKERS names the commands that
    print them, as a capped Blockers section does: the item's own export for
    blockers its state names, and the open-blockers query for those in
    ``linked_blockers`` (named only by another item's blocks link).
    """
    name_words = None if full else STEP_NAME_WORDS
    if status == "closed":
        return "None — item is closed."
    clear = "Clear blockers."
    if blockers:
        shown = blockers if full else blockers[:NEXT_STEP_BLOCKERS]
        named = ", ".join(_clip(name, name_words) for name in shown)
        rest = blockers[len(shown):]
        if rest:
            linked = set(linked_blockers)
            cuts = _cut_commands(
                "blockers",
                len(rest),
                sum(1 for name in rest if name in linked),
                item_id,
                program,
            )
            named += " " + " ".join(_row_marker(count, command) for count, command in cuts)
        clear = f"Clear blockers: {named}."
    if open_questions:
        if blockers:
            return clear[:-1] + "; then answer open questions."
        return "Answer open questions before continuing."
    if blockers and item_type != "decision":
        return clear
    claimed = None
    if status == "claimed":
        who = _clip(claim or owner or "", name_words)
        claimed = f"Continue claimed work ({who})." if who else "Continue claimed work."
    if item_type == "decision":
        if chosen is not None:
            chosen_words = None if full else STEP_CHOSEN_WORDS
            head = f"Decided: {_clip(chosen.strip().rstrip('.'), chosen_words)}."
            if status == "blocked" or blockers:
                return f"{head} {clear}"
            return f"{head} {claimed or 'Nothing left to answer.'}"
        if blockers:
            return clear
        if status == "blocked":
            return HELD_DECISION_STEP
        if claimed:
            return f"{NO_ASK_RECORDED} {claimed}"
        return UNASKED_DECISION_STEP
    if status == "blocked":
        return "Clear blockers."
    return claimed or (
        f"Resume with: {_command(program, ['resume', f'--item={item_id}'])}".rstrip()
    )


@dataclass(frozen=True)
class Card:
    item_id: str
    type: str
    title: str
    status: str
    owner: str | None
    claim: str | None
    revision_id: int
    revision_hash: str
    source_event_ids: tuple[int, ...]
    decisions: tuple[dict[str, Any], ...]
    open_questions: tuple[dict[str, Any], ...]
    next_step: str
    links: tuple[dict[str, Any], ...]
    blockers: tuple[str, ...]
    notes: tuple[dict[str, Any], ...]
    truncated: tuple[str, ...] = ()
    omitted: tuple[tuple[str, int], ...] = ()
    # Source ids left off the header once it reaches SOURCE_ID_LIMIT.
    source_omitted: int = 0
    decision_records: tuple[dict[str, Any], ...] = ()
    tried: tuple[dict[str, Any], ...] = ()
    progress: tuple[dict[str, Any], ...] = ()
    reviews: tuple[dict[str, Any], ...] = ()
    # The latest stop stamp, as a one-row tuple, or empty.
    stop: tuple[dict[str, Any], ...] = ()
    skills: tuple[str, ...] = ()
    refs: tuple[str, ...] = ()
    pointers: tuple[dict[str, Any], ...] = ()
    # The current spec version, and the version the active claim stamped.
    spec_version: int | None = None
    spec_claim_version: int | None = None
    # The content hashes of the current spec and of the claimed version.
    spec_hash: str | None = None
    spec_claim_hash: str | None = None
    # The item's children (see children_of) and the rollup over all of them.
    children: tuple[dict[str, Any], ...] = ()
    children_closed: int = 0
    children_total: int = 0
    # Rows held by other items' events: the event ids of inbound
    # duplicated-by links, and the blockers named only by another item's
    # blocks link. A cut of these rows names a query, not export-item.
    inbound_links: tuple[int, ...] = ()
    inbound_blockers: tuple[str, ...] = ()
    # Of each section's cut rows (``omitted``), how many are held elsewhere.
    omitted_elsewhere: tuple[tuple[str, int], ...] = ()
    # Invocation prefix used only to preserve runnable commands while bounding.
    program: str = "ledger"
    # The card verb's read-side status (lease.read_status), set by
    # project_card(lease_status=True) only: ``open`` for a claim whose lease
    # expired, with the old holder and the stamp. ``status`` stays the
    # recorded status, which the next step and every guard read.
    shown_status: str | None = None
    expired_holder: str | None = None
    expires_at: str | None = None
    hand_off: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        """Structured form of the same content the text card shows."""
        out = {
            "item_id": self.item_id,
            "type": self.type,
            "title": self.title,
            "status": self.status if self.shown_status is None else self.shown_status,
            "owner": self.owner,
            "claim": self.claim,
            "revision": {"id": self.revision_id, "hash": self.revision_hash},
            "source_event_ids": list(self.source_event_ids),
            "source_event_ids_omitted": self.source_omitted,
            "decisions": [dict(row) for row in self.decisions]
            + _decided_note_rows(self.notes),
            "open_questions": [dict(row) for row in self.open_questions],
            "next_step": self.next_step,
            "links": [dict(row) for row in self.links],
            "children": [dict(row) for row in self.children],
            "children_rollup": {
                "closed": self.children_closed,
                "total": self.children_total,
            },
            "blockers": list(self.blockers),
            "notes": [dict(row) for row in self.notes],
            "decision_records": [dict(row) for row in self.decision_records],
            "tried": [dict(row) for row in self.tried],
            "progress": [dict(row) for row in self.progress],
            "reviews": [dict(row) for row in self.reviews],
            "stop": dict(self.stop[0]) if self.stop else None,
            "skills": list(self.skills),
            "refs": list(self.refs),
            "pointers": [dict(row) for row in self.pointers],
            "spec_version": self.spec_version,
            "spec_claim_version": self.spec_claim_version,
            "spec_moved": spec_moved_line(
                self.spec_claim_version,
                self.spec_version,
                self.spec_claim_hash,
                self.spec_hash,
            ),
            "truncated": list(self.truncated),
            "cuts": _cut_entries(self),
            "footer": footer_line(self.item_id, self.program),
        }
        if self.shown_status is not None:
            out["recorded_status"] = self.status
            out["expired_holder"] = self.expired_holder
            out["expires_at"] = self.expires_at
        out["hand_off"] = self.hand_off
        return out


def spec_moved_line(
    claimed: int | None,
    current: int | None,
    claimed_hash: str | None = None,
    current_hash: str | None = None,
) -> str | None:
    """``spec moved: vN → vM`` when the claim's version N is older than M.

    When both content hashes are known and equal the content the claim was
    built against is unchanged (a source-only version), so there is no line.
    A missing hash falls back to the version numbers alone.
    """
    if claimed is None or current is None or current <= claimed:
        return None
    if claimed_hash is not None and current_hash is not None and claimed_hash == current_hash:
        return None
    return f"spec moved: v{claimed} → v{current}"


def latest_spec_event(events: Iterable[Any]) -> Any | None:
    """The latest ``item.spec`` event among ``events`` (id order), or None."""
    latest = None
    for event in events:
        if event.kind == SPEC_KIND:
            latest = event
    return latest


def spec_by_item(events: Iterable[Any]) -> dict[str, Any]:
    """Newest ``item.spec`` event per item_id, in event-id order.

    The same event ``ledger spec show`` prints for that item (highest
    spec version; versions increase with event id).
    """
    latest: dict[str, Any] = {}
    for event in events:
        if event.kind == SPEC_KIND and event.item_id is not None:
            latest[event.item_id] = event
    return latest


def _usable_spec_title(spec: Any | None) -> str | None:
    """Newest spec title when it is a non-empty string; else None."""
    if spec is None:
        return None
    payload = getattr(spec, "payload", None)
    if isinstance(payload, Mapping):
        title = payload.get("title")
        if isinstance(title, str) and title:
            return title
    return None


def projected_title(created_title: Any, spec: Any | None) -> Any:
    """The title a ticket projection prints.

    Newest item.spec title when that field is a non-empty string (the
    schema's type and min_len); otherwise the item.created title. A
    missing or non-string spec title is never shown. The caller escapes
    the result the same way as other inline fields.
    """
    title = _usable_spec_title(spec)
    return created_title if title is None else title


def title_source_event_id(created_event_id: Any, spec: Any | None) -> Any:
    """The event that holds the title ``projected_title`` returns.

    Newest item.spec when that spec supplied the title; otherwise the
    item.created event.
    """
    if _usable_spec_title(spec) is not None:
        return spec.id
    return created_event_id


def claim_spec_version(events: list[Any], item: Mapping[str, Any]) -> int | None:
    """The spec version the item's active claim builds against, or None.

    ``events`` are the item's own events in id order. The active claim is
    the item's current state when it is a claim that names a holder. Walking
    back from it through the unbroken run of that holder's claims, the newest
    stamped ``spec_version`` wins: the loop's hand-off and re-stamp rewrite
    the holder's claim without one, and that rewrite is the same claim. Any
    other state, or another holder's claim, ends the run. None when no claim
    in the run stamped a version.
    """
    if item.get("status") != "claimed":
        return None
    holder = item.get("owner") or item.get("claim")
    state_id = item.get("state_event_id")
    if not holder or state_id is None:
        return None
    for event in reversed(events):
        if event.kind != "item.state" or event.id > int(state_id):
            continue
        payload = event.payload
        if payload.get("status") != "claimed":
            return None
        if (payload.get("owner") or payload.get("claim")) != holder:
            return None
        if payload.get("spec_version") is not None:
            return int(payload["spec_version"])
    return None


def spec_content_hash(events: Iterable[Any], version: int | None) -> str | None:
    """The content hash of spec ``version`` among ``events``, or None if absent."""
    if version is None:
        return None
    for event in events:
        if event.kind == SPEC_KIND and event.payload.get("version") == version:
            digest = event.payload.get("content_hash")
            return digest if isinstance(digest, str) else None
    return None


def item_spec_moved(lg: Ledger, item_id: str) -> str | None:
    """The ``spec moved`` line for one item, or None (see ``spec_moved_line``).

    The item row and its events are read in one snapshot (see _read_snapshot),
    so the line never mixes the claim of one state with the spec of another.
    """
    with _read_snapshot(lg):
        item = lg.item(item_id)
        if item is None:
            return None
        events = lg.events(item_id=item_id)
    spec = latest_spec_event(events)
    current = None if spec is None else spec.payload.get("version")
    claimed = claim_spec_version(events, item)
    return spec_moved_line(
        claimed,
        current,
        spec_content_hash(events, claimed),
        None if spec is None else spec.payload.get("content_hash"),
    )


_NAMED_ESCAPES = {"\n": "\\n", "\r": "\\r", "\t": "\\t"}
# The bidirectional embedding, override and isolate controls (U+202A-U+202E,
# U+2066-U+2069): they reorder what a terminal shows, so both escapers write
# them as visible escapes, as they do the control characters.
_BIDI_CONTROLS = frozenset(chr(code) for code in (*range(0x202A, 0x202F), *range(0x2066, 0x206A)))


def _escaped(char: str) -> bool:
    """True for a code point no printer writes raw: a control character
    (Cc), a line or paragraph separator, or a bidirectional control."""
    return unicodedata.category(char) in ("Cc", "Zl", "Zp") or char in _BIDI_CONTROLS


def _one_line(value: Any) -> str:
    """The value as text that cannot end its line or reach the terminal as a
    control sequence: LF, CR and TAB become ``\\n``, ``\\r`` and ``\\t``, and
    every other control character, the Unicode line and paragraph separators
    and the bidirectional controls become ``\\uXXXX``. No escape is
    whitespace, so escaping never adds a word."""
    out = []
    for char in str(value):
        if char in _NAMED_ESCAPES:
            out.append(_NAMED_ESCAPES[char])
        elif _escaped(char):
            out.append(f"\\u{ord(char):04x}")
        else:
            out.append(char)
    return "".join(out)


def _multi_line(value: Any) -> str:
    """Multi-line text (a spec body, acceptance, a ticket section) with its
    lines and indentation kept: LF and TAB stay, and every other code point
    ``_one_line`` escapes gets the same visible escape (CR as ``\\r``)."""
    return "".join(char if char in "\n\t" else _one_line(char) for char in str(value))


def _dash(value: str | None) -> str:
    return value if value else "-"


def _fmt_list(lines: list[str]) -> str:
    return "\n".join(lines) if lines else "(none)"


def _fmt_decisions(
    rows: tuple[dict[str, Any], ...],
    notes: tuple[dict[str, Any], ...] = (),
) -> str:
    lines = [
        (
            f"- event={row['event_id']} quote_ref={_one_line(row['quote_ref'])}: "
            f"{_one_line(row['question'])} -> {_one_line(row['chosen'])}"
        )
        for row in rows
    ]
    for note in _decided_note_rows(notes):
        lines.append(
            f"- event={note['event_id']} note: {_one_line(note['text'])}"
        )
    return _fmt_list(lines)


# Markers name what was cut, where one event holds it that event's id, and
# the command that prints the item's events and so recovers it.


def _shell_arg(arg: str) -> str:
    """``arg`` quoted for a shell, safe to print. An argument with no code
    point ``_escaped`` names is ``shlex.quote``d. One that holds such a code
    point (shlex would leave it raw) is spelled ``"$(printf '%b' '...')"``,
    which bash, zsh, macOS ``/bin/sh`` and dash all decode the same way. In
    the single-quoted ``%b`` operand a backslash is ``\\\\``, a quote is
    ``\\0047`` and every escaped code point is its UTF-8 bytes as
    ``\\0NNN`` (octal), so the printed text holds no control character and
    no quote that could end the word early, and the operand is one literal
    word to every shell.

    Known limit: command substitution drops trailing newlines, so an
    argument that ends in LF comes back without them (no one-word spelling
    keeps them in all four shells). An argument cannot hold NUL at all."""
    if not any(_escaped(char) for char in arg):
        return shlex.quote(arg)
    out = []
    for char in arg:
        if char == "\\":
            out.append("\\\\")
        elif char == "'":
            out.append("\\0047")
        elif _escaped(char):
            out.extend(f"\\0{byte:03o}" for byte in char.encode("utf-8"))
        else:
            out.append(char)
    return "\"$(printf '%b' '" + "".join(out) + "')\""


def _command(program: str, args: list[str]) -> str:
    """A printed command: ``program`` (already shell-quoted by
    ``invocation_prefix``) and each argument quoted by ``_shell_arg``, so an
    id holding a control character prints no raw control and a copied
    command still passes the stored id."""
    return " ".join([program, *(_shell_arg(arg) for arg in args)])


def recover_command(item_id: str, program: str = "ledger") -> str:
    """The command that prints every event the card was cut from."""
    # Flags first, then ``--``: an id with a leading hyphen or shell
    # metacharacters stays one safe token in a copied command.
    return _command(program, ['export-item', '--json', '--', item_id])


def footer_line(item_id: str, program: str = "ledger") -> str:
    """The card's last line: a projection, with what is authoritative."""
    return f"{FOOTER} ({_command(program, ['export-item', '--', item_id])})"


def _row_marker(count: int, command: str) -> str:
    """Marker for ``count`` rows cut, naming the command that prints them."""
    return f"(+{count} cut; {command})"


def _cut_count(count: int, item_id: str, program: str = "ledger") -> str:
    """Marker for rows or ids cut from a section or the header."""
    return _row_marker(count, recover_command(item_id, program))


def children_command(item_id: str, program: str = "ledger") -> str:
    """The command that prints every child ``item_id`` has when it runs."""
    # The --flag=value form keeps an id with a leading hyphen one argument.
    return _command(program, ['query', f'--parent={item_id}', '--all'])


def duplicates_command(item_id: str, program: str = "ledger") -> str:
    """The command that prints every item linked to ``item_id`` as its duplicate."""
    return _command(program, ['query', f'--duplicate-of={item_id}', '--all'])


def blockers_command(item_id: str, program: str = "ledger") -> str:
    """The command that prints every item with a blocks link to ``item_id``
    that is not closed: the blockers the card counts (closed ones are left
    out of the card)."""
    return _command(program, ['query', f'--blocks={item_id}', '--open', '--all'])


# The command that prints a section's rows held by other items' events.
_ELSEWHERE_COMMANDS: dict[str, Callable[[str, str], str]] = {
    "links": duplicates_command,
    "blockers": blockers_command,
}


def _cut_commands(
    section: str, count: int, elsewhere: int, item_id: str, program: str = "ledger"
) -> list[tuple[int, str]]:
    """(count, command) for each kind of row cut from ``section``: rows the
    item's own events hold first, then the ``elsewhere`` rows other items'
    events hold, under the query that lists them."""
    cuts: list[tuple[int, str]] = []
    if count > elsewhere:
        cuts.append((count - elsewhere, recover_command(item_id, program)))
    if elsewhere > 0:
        cuts.append((elsewhere, _ELSEWHERE_COMMANDS[section](item_id, program)))
    return cuts


def _cut_words(count: int, item_id: str, program: str = "ledger") -> str:
    """Marker for words trimmed from the title or next step."""
    return f"(+{count} words cut; {recover_command(item_id, program)})"


def _cut_marker(
    count: int, event_id: int, item_id: str, program: str = "ledger"
) -> str:
    """Inline marker for words cut from an ask field held by ``event_id``."""
    return (
        f"… (+{count} words cut; full text in event {event_id}; "
        f"{recover_command(item_id, program)})"
    )


# Words the ask marker adds; the count, the id and the item id are one token each.
_MARKER_WORDS = len(_cut_marker(1, 1, "x").split())


def _shown(
    row: Mapping[str, Any], path: str, value: str, item_id: str, program: str = "ledger"
) -> str:
    cut = int((row.get("omitted_words") or {}).get(path, 0))
    if cut <= 0:
        return value
    return f"{value} {_cut_marker(cut, int(row['asked_event_id']), item_id, program)}"


def _option_lines(
    row: Mapping[str, Any], item_id: str, program: str = "ledger"
) -> list[str]:
    lines: list[str] = []
    for index, option in enumerate(row.get("options") or []):
        label = str(option.get("label") or "").strip()
        description = str(option.get("description") or "").strip()
        if description:
            description = _shown(
                row, f"options.{index}.description", _one_line(description), item_id, program
            )
        letter = chr(ord("A") + index) if index < 26 else str(index + 1)
        # An option pick already labels its options with letters.
        if len(label) == 1 and "A" <= label <= "Z":
            letter, label = label, ""
        text = " — ".join(part for part in (_one_line(label), description) if part)
        lines.append(f"    {letter}) {text}" if text else f"    {letter})")
    return lines


def _default_only(payload: Mapping[str, Any]) -> bool:
    """True when the single option is the default itself (an ordinary ask)."""
    options = payload.get("options") or []
    if len(options) != 1:
        return False
    option = options[0]
    default = str(payload.get("default") or "").strip()
    return (
        bool(default)
        and str(option.get("label") or "").strip() == default
        and not str(option.get("description") or "").strip()
    )


def _fmt_questions(
    rows: tuple[dict[str, Any], ...],
    item_id: str,
    program: str,
    order: list[str],
) -> str:
    # The ask-field markers print here, before the section's own marker.
    _rendered(order, "ask")
    lines: list[str] = []
    for row in rows:
        lines.append(f"- event={row['asked_event_id']}: {_one_line(row['question'])}")
        if row.get("ask"):
            lines.append(f"  ask: {_shown(row, 'ask', _one_line(row['ask']), item_id, program)}")
        if row.get("options") and not row.get("default_only"):
            lines.append("  options:")
            lines.extend(_option_lines(row, item_id, program))
        for name in ASK_FIELDS:
            value = row.get(name)
            if value:
                lines.append(f"  {name}: {_shown(row, name, _one_line(value), item_id, program)}")
    return _fmt_list(lines)


def _fmt_links(rows: tuple[dict[str, Any], ...]) -> str:
    lines = [
        f"- {_one_line(row['rel'])}: {_one_line(row['target'])} (event={row['event_id']})"
        for row in rows
    ]
    return _fmt_list(lines)


def _fmt_notes(rows: tuple[dict[str, Any], ...]) -> str:
    lines = [
        f"- event={row['event_id']}: {_one_line(row['text'])}"
        for row in rows
    ]
    return _fmt_list(lines)


def _fmt_children(rows: tuple[dict[str, Any], ...]) -> str:
    lines = [
        f"- {_one_line(row['item_id'])}: {_one_line(row['title'])} "
        f"[{_one_line(row['status'])}] holder: {_one_line(_dash(row['holder']))}"
        for row in rows
    ]
    return _fmt_list(lines)


def _children_block(card: Card, order: list[str]) -> list[str]:
    """The Children section, or nothing for an item with no children."""
    if card.children_total <= 0:
        return []
    _rendered(order, "children")
    body = _fmt_children(card.children)
    cuts = _section_cuts(card, "children")
    if cuts:
        marker = "\n".join(_row_marker(count, command) for count, command in cuts)
        body = marker if body == "(none)" else f"{body}\n{marker}"
    return [
        "",
        f"## Children ({card.children_closed}/{card.children_total})",
        body,
    ]


def _fmt_blockers(blockers: tuple[str, ...]) -> str:
    return _fmt_list([f"- {_one_line(item)}" for item in blockers])


def _fmt_records(rows: tuple[dict[str, Any], ...]) -> str:
    lines: list[str] = []
    for row in rows:
        standing = _one_line(row["standing"])
        if row["standing"] == "superseded" and row.get("superseded_by"):
            standing += f" (by event {row['superseded_by']})"
        elif row.get("source_event_id"):
            standing += f" (source event {row['source_event_id']})"
        who = f"{_one_line(row['who'])} ({_one_line(row['who_kind'])}"
        if row.get("relayed_by"):
            who += f", relayed by {_one_line(row['relayed_by'])}"
        who += ")"
        lines.append(
            f"- event={row['event_id']} {standing}: {who} [{_one_line(row['phase'])}] "
            f"\"{_one_line(row['verbatim'])}\""
        )
        lines.append(f"  effect: {_one_line(row['effect'])}")
        tags = ", ".join(
            f"{_one_line(tag['type'])}:{_one_line(tag['id'])}" for tag in row["tags"]
        )
        lines.append(f"  tags: {tags}")
        if row.get("evidence"):
            lines.append(f"  evidence: {_one_line(row['evidence'])}")
        if row.get("result"):
            lines.append(f"  result: {_one_line(row['result'])}")
    return _fmt_list(lines)


def _fmt_tried(rows: tuple[dict[str, Any], ...]) -> str:
    lines = []
    for row in rows:
        line = f"- event={row['event_id']}: {_one_line(row['what'])}"
        if row.get("outcome"):
            line += f" -> {_one_line(row['outcome'])}"
        lines.append(line)
    return _fmt_list(lines)


def _fmt_reviews(
    rows: tuple[dict[str, Any], ...], item_id: str, program: str = "ledger"
) -> str:
    lines: list[str] = []
    for row in rows:
        lines.append(
            f"- event={row['event_id']} round {_one_line(row['round'])}: "
            f"{_one_line(row['verdict'])}"
        )
        lines.extend(f"  finding: {_one_line(finding)}" for finding in row["findings"])
        if row.get("findings_cut"):
            lines.append(
                f"  {_cut_count(row['findings_cut'], item_id, program)} findings; "
                f"full list in event {row['event_id']}"
            )
    return _fmt_list(lines)


def _fmt_stop(rows: tuple[dict[str, Any], ...]) -> str:
    return _fmt_list(
        [
            f"event={row['event_id']} [{_one_line(row['phase'])}]: {_one_line(row['point'])}"
            for row in rows
        ]
    )


def _fmt_pointers(rows: tuple[dict[str, Any], ...]) -> str:
    lines = []
    for row in rows:
        line = f"- {_one_line(row['ref'])}"
        if row.get("note"):
            line += f": {_one_line(row['note'])}"
        lines.append(line)
    return _fmt_list(lines)


_RESUME_FORMAT = (
    ("decision_records", "Decision records", _fmt_records),
    ("tried", "Tried", _fmt_tried),
    ("progress", "Progress", _fmt_notes),
    ("reviews", "Review rounds", _fmt_reviews),
    ("stop", "Stop point", _fmt_stop),
    ("skills", "Next seat skills", _fmt_blockers),
    ("refs", "References", _fmt_blockers),
    ("pointers", "Conversation pointers", _fmt_pointers),
)


def _omitted_count(card: Card, section: str) -> int:
    for name, count in card.omitted:
        if name == section:
            return count
    return 0


def _elsewhere_count(card: Card, section: str) -> int:
    for name, count in card.omitted_elsewhere:
        if name == section:
            return count
    return 0


def _section_cuts(card: Card, section: str) -> list[tuple[int, str]]:
    """(count, command) of each marker a capped section prints, in order."""
    count = _omitted_count(card, section)
    if count <= 0:
        return []
    if section == "children":
        # The children are other items' events: name the query that lists them.
        return [(count, children_command(card.item_id, card.program))]
    elsewhere = _elsewhere_count(card, section) if section in _ELSEWHERE_COMMANDS else 0
    return _cut_commands(section, count, elsewhere, card.item_id, card.program)


# Fields trimmed in place, each with one "(+K words cut; ...)" marker.
_INLINE_FIELDS = ("title", "owner", "claim", "next_step")


def _ask_cuts(card: Card) -> list[dict[str, Any]]:
    """One entry per ask-field marker the text prints, in print order, then
    the words cut from asks the card capped away (no marker prints them)."""
    command = recover_command(card.item_id, card.program)
    entries: list[dict[str, Any]] = []
    for row in card.open_questions:
        omitted_words = row.get("omitted_words") or {}
        options = range(len(row.get("options") or []))
        paths = ["ask", *(f"options.{index}.description" for index in options), *ASK_FIELDS]
        for path in paths:
            cut = int(omitted_words.get(path, 0))
            if cut > 0:
                entries.append(
                    {
                        "section": "ask",
                        "count": cut,
                        "unit": "words",
                        "command": command,
                        "event_id": int(row["asked_event_id"]),
                    }
                )
    left = _omitted_count(card, "ask") - sum(entry["count"] for entry in entries)
    if left > 0:
        entries.append({"section": "ask", "count": left, "unit": "words", "command": command})
    return entries


def _render_order(card: Card) -> list[str]:
    """The sections that can carry a cut marker, in the order the text card
    renders them: read off one rendering, so the JSON cannot drift from it."""
    order: list[str] = []
    _render_card(card, order)
    return order


def _cut_entries(card: Card) -> list[dict[str, Any]]:
    """The JSON ``cuts``: each marker the text card prints, as
    {section, count, unit, command}, in the order the text card prints them.
    A name with no marker of its own still gets one entry naming the item's
    export (after the rest when its section does not render), so no cut
    section goes out without its count and command."""
    order = _render_order(card)
    sections = [name for name in order if name in card.truncated]
    sections += [name for name in card.truncated if name not in order]
    entries: list[dict[str, Any]] = []
    for section in sections:
        if section == "ask":
            found = _ask_cuts(card)
        elif section in _INLINE_FIELDS:
            count = _omitted_count(card, section)
            found = []
            if count > 0:
                found.append(
                    {
                        "section": section,
                        "count": count,
                        "unit": "words",
                        "command": recover_command(card.item_id, card.program),
                    }
                )
        else:
            found = [
                {"section": section, "count": count, "unit": "rows", "command": command}
                for count, command in _section_cuts(card, section)
            ]
        if not found:
            found = [
                {
                    "section": section,
                    "count": _omitted_count(card, section),
                    "unit": "rows",
                    "command": recover_command(card.item_id, card.program),
                }
            ]
        entries.extend(found)
    return entries


def _rendered(order: list[str], section: str) -> None:
    """Note that ``section`` renders here, the first time it does."""
    if section not in order:
        order.append(section)


def _with_marker(body: str, card: Card, section: str, order: list[str]) -> str:
    _rendered(order, section)
    cuts = _section_cuts(card, section)
    if not cuts:
        return body
    marker = "\n".join(_row_marker(count, command) for count, command in cuts)
    if body == "(none)":
        return marker
    return f"{body}\n{marker}"


def _with_inline_marker(text: str, card: Card, section: str, order: list[str]) -> str:
    _rendered(order, section)
    count = _omitted_count(card, section)
    if count <= 0:
        return text
    return f"{text} {_cut_words(count, card.item_id, card.program)}"


def _expired_claim_lines(card: Card) -> list[str]:
    """The line under ``status: open`` when the recorded claim's lease expired."""
    if card.shown_status is None or card.shown_status == card.status:
        return []
    return [
        f"expired claim: holder {_one_line(_dash(card.expired_holder))}, "
        f"lease expired {_one_line(_dash(card.expires_at))}, "
        f"recorded status {_one_line(card.status)}"
    ]


def format_card(card: Card) -> str:
    """Render the stable text/markdown card, including the authority footer."""
    return _render_card(card, [])


def _render_card(card: Card, order: list[str]) -> str:
    """Render the card; append to ``order`` each section that can carry a cut
    marker, in the order it renders."""
    source = ", ".join(str(i) for i in card.source_event_ids)
    if card.source_omitted > 0:
        source = f"{source} {_cut_count(card.source_omitted, card.item_id, card.program)}"
    parts = [
        f"# {_one_line(card.item_id)}",
        f"revision: {card.revision_id} {card.revision_hash}",
        f"source_event_ids: {source}",
        f"type: {_one_line(card.type)}",
        f"title: {_with_inline_marker(_one_line(card.title), card, 'title', order)}",
        f"status: {_one_line(card.status if card.shown_status is None else card.shown_status)}",
        *_expired_claim_lines(card),
        f"owner: {_with_inline_marker(_one_line(_dash(card.owner)), card, 'owner', order)}",
        f"claim: {_with_inline_marker(_one_line(_dash(card.claim)), card, 'claim', order)}",
        f"spec {_dash(None if card.spec_version is None else f'v{card.spec_version}')}",
    ]
    moved = spec_moved_line(
        card.spec_claim_version, card.spec_version, card.spec_claim_hash, card.spec_hash
    )
    if moved:
        parts.append(moved)
    if card.hand_off is not None:
        if card.hand_off.get("unreadable"):
            parts.append("hand-off: unreadable")
        else:
            seams = card.hand_off["seams"]
            parts.append(
                f"hand-off: controller={card.hand_off['controller']}; seams: "
                + ", ".join(f"{name}={seams[name]}" for name in ("build", "review", "outward"))
            )
    parts += [
        "",
        "## Decisions",
        _with_marker(
            _fmt_decisions(card.decisions, card.notes), card, "decisions", order
        ),
        "",
        "## Open questions",
        _with_marker(
            _fmt_questions(card.open_questions, card.item_id, card.program, order),
            card,
            "open_questions",
            order,
        ),
        "",
        "## Next step",
        _with_inline_marker(_one_line(card.next_step), card, "next_step", order),
        "",
        "## Links",
        _with_marker(_fmt_links(card.links), card, "links", order),
        *_children_block(card, order),
        "",
        "## Blockers",
        _with_marker(_fmt_blockers(card.blockers), card, "blockers", order),
        "",
        "## Notes",
        _with_marker(
            _fmt_notes(tuple(row for row in card.notes if not _is_decided_note(row))),
            card,
            "notes",
            order,
        ),
    ]
    for section, heading, fmt in _RESUME_FORMAT:
        rows = getattr(card, section)
        if not rows and _omitted_count(card, section) <= 0:
            continue
        body = fmt(rows, card.item_id, card.program) if fmt is _fmt_reviews else fmt(rows)
        parts.extend(["", f"## {heading}", _with_marker(body, card, section, order)])
    if card.truncated:
        parts.extend(["", "## Truncated", "dropped: " + ", ".join(card.truncated)])
    parts.extend(["", footer_line(card.item_id, card.program)])
    return "\n".join(parts) + "\n"


def _record_ref_ids(card: Card) -> set[int]:
    """The events behind each decision record's standing and result: the
    latest standing event, the latest result event, the standing's source
    event and the decision that superseded it. The full card names them."""
    ids: set[int] = set()
    for row in card.decision_records:
        for key in ("standing_event_id", "result_event_id", "source_event_id", "superseded_by"):
            value = row.get(key)
            if value is not None:
                ids.add(int(value))
    return ids


def _content_ids(card: Card) -> set[int]:
    ids: set[int] = set()
    for row in card.decisions:
        ids.add(int(row["event_id"]))
    for row in card.open_questions:
        ids.add(int(row["asked_event_id"]))
    for row in card.links:
        ids.add(int(row["event_id"]))
    for row in card.notes:
        ids.add(int(row["event_id"]))
    for section in ("decision_records", "tried", "progress", "reviews", "stop"):
        for row in getattr(card, section):
            ids.add(int(row["event_id"]))
    return ids


def _with_source(card: Card, anchor: set[int], required: set[int]) -> Card:
    """Name the anchor and shown content ids, bounded to SOURCE_ID_LIMIT."""
    visible = _content_ids(card)
    shown, cut = _bound_ids(set(anchor) | visible, required, visible)
    return replace(card, source_event_ids=shown, source_omitted=cut)


def _record_omission(
    truncated: list[str], omitted: dict[str, int], section: str, count: int
) -> None:
    if count <= 0:
        return
    if section not in truncated:
        truncated.append(section)
    omitted[section] = omitted.get(section, 0) + count


def _latest_choice(decisions: tuple[dict[str, Any], ...]) -> str | None:
    rows = _election_rows(decisions)
    if not rows:
        return None
    return max(rows, key=lambda row: int(row["event_id"]))["chosen"]


def _next_step_ids(card: Card) -> set[int]:
    """Events the next step reads: every open ask and the latest election."""
    ids = {int(row["asked_event_id"]) for row in card.open_questions}
    elected = _election_rows(card.decisions)
    if elected:
        ids.add(max(int(row["event_id"]) for row in elected))
    return ids


def _key_step_ids(card: Card) -> set[int]:
    """The newest open ask and the latest election: never cut from the header."""
    ids: set[int] = set()
    if card.open_questions:
        ids.add(max(int(row["asked_event_id"]) for row in card.open_questions))
    elected = _election_rows(card.decisions)
    if elected:
        ids.add(max(int(row["event_id"]) for row in elected))
    return ids


def _bound_ids(
    ids: set[int], required: set[int], visible: set[int] = frozenset()
) -> tuple[tuple[int, ...], int]:
    """At most SOURCE_ID_LIMIT ids: ``required``, then ``visible``, then the newest.

    ``visible`` is every event id a shown row names (``event=N``). bound_card
    caps rows until required and visible ids fit, so on a bounded card the
    header always names every row it shows; within each tier the newest ids
    win if they ever do not fit.
    """
    ordered = sorted(ids)
    if len(ordered) <= SOURCE_ID_LIMIT:
        return tuple(ordered), 0
    keep: set[int] = set()
    for tier in (required, visible, ids):
        for event_id in sorted(set(tier) & set(ids), reverse=True):
            if len(keep) >= SOURCE_ID_LIMIT:
                break
            keep.add(event_id)
    return tuple(sorted(keep)), len(ordered) - len(keep)


def _shorten_paths(rows: tuple[dict[str, Any], ...]) -> list[tuple[int, str]]:
    """Shortenable ask fields, in the order they are shortened.

    Ask texts first, then option descriptions, then the other ask fields.
    Within each, the oldest question goes first: capping drops the oldest
    question first and the newest last, so the newest is shortened last.
    """
    paths = [(index, "ask") for index in range(len(rows))]
    for index, row in enumerate(rows):
        for option in range(len(row.get("options") or [])):
            paths.append((index, f"options.{option}.description"))
    for name in ASK_FIELDS:
        paths.extend((index, name) for index in range(len(rows)))
    return paths


def _get_path(row: Mapping[str, Any], path: str) -> str:
    if path.startswith("options."):
        _, option, key = path.split(".")
        return str(row["options"][int(option)].get(key) or "")
    return str(row.get(path) or "")


def _set_path(row: Mapping[str, Any], path: str, value: str) -> dict[str, Any]:
    updated = dict(row)
    if path.startswith("options."):
        _, option, key = path.split(".")
        options = [dict(item) for item in row["options"]]
        options[int(option)][key] = value
        updated["options"] = options
    else:
        updated[path] = value
    return updated


def _shorten_one(
    rows: tuple[dict[str, Any], ...],
    index: int,
    path: str,
    excess: int,
    *,
    overhead: int = 0,
    marker_words: int = _MARKER_WORDS,
) -> tuple[tuple[dict[str, Any], ...], int]:
    """Cut ``excess`` words (plus a new marker's own) from one ask field.

    ``excess`` already counts ``overhead``, the words the cut adds elsewhere
    on the card. The field keeps at least ASK_MIN_WORDS words. A cut that
    would not save more words than its marker and overhead add is skipped,
    so shortening never makes the card longer. Returns the new rows and the
    words cut.
    """
    row = rows[index]
    words = _get_path(row, path).split()
    omitted_words = dict(row.get("omitted_words") or {})
    already = int(omitted_words.get(path, 0))
    marker = 0 if already else marker_words
    room = len(words) - ASK_MIN_WORDS
    if room <= marker + overhead:
        return rows, 0
    cut = min(room, excess + marker)
    updated = _set_path(row, path, " ".join(words[: len(words) - cut]))
    omitted_words[path] = already + cut
    updated["omitted_words"] = omitted_words
    return rows[:index] + (updated,) + rows[index + 1 :], cut


def bound_card(card: Card) -> Card:
    """Fit the header ids, trim long fields, drop, shorten, cap, then trim.

    1. Cap the oldest visible rows (links, notes, decisions, questions) until
       the required ids plus every id a shown row names fit SOURCE_ID_LIMIT,
       so the header always names each row the card shows.
    2. Trim owner, claim and title to what the cap needs, never below
       FIELD_MIN_WORDS words, each with a "(+K words cut)" marker.
    3. Cap links (oldest first), then drop ordinary notes, then decided:
       notes oldest first; shorten ask fields; cap decisions, blockers,
       then questions; and as a last resort trim the title and next step.

    Before any of these, links are capped to the newest LINK_LIMIT.
    """
    # Keep naming the events the next step is derived from, even once their
    # rows are capped off the card. The header keeps them first when it has
    # to cut ids.
    base = {i for i in card.source_event_ids if i not in _content_ids(card)}
    anchor = base | _next_step_ids(card)
    required = base | _key_step_ids(card)

    def ids_over(candidate: Card) -> bool:
        return len(required | _content_ids(candidate)) > SOURCE_ID_LIMIT

    truncated: list[str] = list(card.truncated)
    omitted: dict[str, int] = dict(card.omitted)
    elsewhere: dict[str, int] = dict(card.omitted_elsewhere)
    current = card
    keep_newest = {
        "decision_records": True,
        "decisions": True,
        "blockers": False,
        "children": False,
        "open_questions": True,
        "refs": False,
    }

    def apply(**changes: Any) -> Card:
        if "next_step" not in changes:
            changes["next_step"] = derive_next_step(
                status=current.status,
                # Capping hides blockers, questions and decisions, and trims
                # owner and claim; it does not clear, answer or undo them,
                # so the next step reads the full card.
                blockers=card.blockers,
                open_questions=card.open_questions,
                owner=card.owner,
                claim=card.claim,
                item_type=current.type,
                chosen=_latest_choice(card.decisions),
                item_id=current.item_id,
                program=current.program,
                linked_blockers=card.inbound_blockers,
            )
        updated = replace(
            current,
            truncated=tuple(truncated),
            omitted=tuple((name, omitted[name]) for name in truncated),
            omitted_elsewhere=tuple(
                (name, elsewhere[name]) for name in truncated if name in elsewhere
            ),
            **changes,
        )
        return _with_source(updated, anchor, required)

    def cut_rows(section: str, rows: Iterable[Any]) -> None:
        """Count ``rows`` cut from ``section``, and those held elsewhere."""
        rows = list(rows)
        _record_omission(truncated, omitted, section, len(rows))
        if section == "links":
            held = sum(1 for row in rows if int(row["event_id"]) in card.inbound_links)
        elif section == "blockers":
            held = sum(1 for row in rows if row in card.inbound_blockers)
        else:
            held = 0
        if held:
            elsewhere[section] = elsewhere.get(section, 0) + held

    if len(card.links) > LINK_LIMIT:
        # The newest links stay, in their listed order; the rest are counted.
        newest = set(sorted(int(row["event_id"]) for row in card.links)[-LINK_LIMIT:])
        cut_rows("links", [row for row in card.links if int(row["event_id"]) not in newest])
        current = apply(links=tuple(row for row in card.links if int(row["event_id"]) in newest))
    if _card_word_count(current, card) <= WORD_LIMIT and not ids_over(current):
        return current

    for section in RESUME_ID_CAP_ORDER + ID_CAP_ORDER:
        items = list(getattr(current, section))
        while items and ids_over(current):
            if section == "links":
                # Own links are listed before inbound duplicated-by rows, so
                # the oldest link is not always first: drop the lowest event id.
                row = min(items, key=lambda row: row["event_id"])
                items.remove(row)
            elif section == "notes":
                ordinary = [row for row in items if not _is_decided_note(row)]
                pool = ordinary if ordinary else items
                row = min(pool, key=lambda row: int(row["event_id"]))
                items.remove(row)
            else:
                row = items.pop(0)
            cut_rows(_cut_section(section, row), [row])
            current = apply(**{section: tuple(items)})

    for field in ("owner", "claim", "title"):
        words = (getattr(current, field) or "").split()
        if len(words) <= FIELD_MIN_WORDS:
            continue
        size = _card_word_count(current, card)
        if size <= WORD_LIMIT:
            break
        saved = (list(truncated), dict(omitted))
        _record_omission(truncated, omitted, field, len(words) - FIELD_MIN_WORDS)
        trial = apply(**{field: " ".join(words[:FIELD_MIN_WORDS])})
        trial_size = _card_word_count(trial, card)
        if trial_size >= size:
            # The marker would cost more than the cut saves.
            truncated[:] = saved[0]
            omitted.clear()
            omitted.update(saved[1])
            continue
        keep = min(len(words) - 1, FIELD_MIN_WORDS + max(0, WORD_LIMIT - trial_size))
        omitted[field] = saved[1].get(field, 0) + len(words) - keep
        current = apply(**{field: " ".join(words[:keep])})

    for section in RESUME_DROP_ORDER + DROP_ORDER:
        if _card_word_count(current, card) <= WORD_LIMIT:
            return current
        items = getattr(current, section)
        if not items:
            continue
        if section == "links":
            # Capped, oldest first, only while the card is over the limit.
            links = list(items)
            while links and _card_word_count(current, card) > WORD_LIMIT:
                row = min(links, key=lambda row: row["event_id"])
                links.remove(row)
                cut_rows("links", [row])
                current = apply(links=tuple(links))
            continue
        if section == "notes":
            remaining = list(items)
            ordinary = [row for row in remaining if not _is_decided_note(row)]
            if ordinary:
                cut_rows("notes", ordinary)
                remaining = [row for row in remaining if _is_decided_note(row)]
                current = apply(notes=tuple(remaining))
            while remaining and _card_word_count(current, card) > WORD_LIMIT:
                row = min(remaining, key=lambda row: int(row["event_id"]))
                remaining.remove(row)
                cut_rows(_cut_section("notes", row), [row])
                current = apply(notes=tuple(remaining))
            continue
        cut_rows(section, items)
        current = apply(**{section: ()})

    # Shorten ask fields before any decision or question is capped. Each cut
    # is exact: it removes the excess plus the words of its own new marker.
    for index, path in _shorten_paths(current.open_questions):
        if len(_get_path(current.open_questions[index], path).split()) <= ASK_MIN_WORDS:
            continue
        size = _card_word_count(current, card)
        if size <= WORD_LIMIT:
            break
        # The first cut also adds "ask" to the Truncated section.
        header = 0
        if "ask" not in truncated:
            probe = replace(current, truncated=tuple(truncated) + ("ask",))
            header = _card_word_count(probe, card) - size
        rows, cut = _shorten_one(
            current.open_questions,
            index,
            path,
            size + header - WORD_LIMIT,
            overhead=header,
            marker_words=word_count(
                _cut_marker(1, 1, "x", _stand_in(current.program)),
            ),
        )
        if cut:
            _record_omission(truncated, omitted, "ask", cut)
            current = apply(open_questions=rows)

    # The stop point and the next seat's skills are never capped; references
    # go last, the last listed first, only when nothing else is left to cut.
    for section in ("children", "decision_records") + CAP_ORDER + ("refs",):
        items = list(getattr(current, section))
        while _card_word_count(current, card) > WORD_LIMIT and items:
            row = items.pop(0) if keep_newest[section] else items.pop()
            cut_rows(section, [row])
            current = apply(**{section: tuple(items)})

    for field in ("title", "next_step"):
        words = getattr(current, field).split()
        while _card_word_count(current, card) > WORD_LIMIT and len(words) > 1:
            words.pop()
            _record_omission(truncated, omitted, field, 1)
            current = apply(**{field: " ".join(words)})
    return current


def _elected_row(event: Any) -> dict[str, Any]:
    payload = event.payload
    return {
        "event_id": event.id,
        "asked_event_id": payload.get("asked_event_id"),
        "quote_ref": payload["quote_ref"],
        "question": payload["question"],
        "chosen": payload["chosen"],
        "chosen_description": payload.get("chosen_description", ""),
        "rejected": list(payload.get("rejected") or []),
        "scope": payload["scope"],
    }


def _question_row(
    row: Mapping[str, Any], payloads: Mapping[int, Mapping[str, Any]]
) -> dict[str, Any]:
    asked_id = int(row["asked_event_id"])
    payload = payloads.get(asked_id, {})
    return {
        "asked_event_id": asked_id,
        "question": row["question"],
        "ask": payload.get("ask"),
        "options": [
            {
                "label": option.get("label"),
                "description": option.get("description", ""),
            }
            for option in payload.get("options") or []
        ],
        "recommendation": row["recommendation"],
        "default": row["default"],
        "effort": payload.get("effort"),
        "added": payload.get("added"),
        "unblocks": payload.get("unblocks"),
        # Decided on the full ask, before any shortening.
        "default_only": _default_only(payload),
    }


def _link_row(event: Any) -> dict[str, Any]:
    return {
        "event_id": event.id,
        "rel": event.payload["rel"],
        "target": event.payload["target"],
    }


def _projected_links(events: list[Any]) -> tuple[dict[str, Any], ...]:
    """Project a loop build completion as the item's authoritative PR link."""
    rows = [_link_row(event) for event in events if event.kind == "item.linked"]
    seen_prs = {row["target"] for row in rows if row["rel"] == "pr"}
    for event in events:
        if (
            event.kind == "loop.done"
            and event.payload.get("operation") == "build"
            and (target := event.payload.get("target"))
            and target not in seen_prs
        ):
            rows.append({"event_id": event.id, "rel": "pr", "target": target})
            seen_prs.add(target)
    return tuple(rows)


def _note_row(event: Any) -> dict[str, Any]:
    return {"event_id": event.id, "text": event.payload["text"]}


def _row_text(text: str, event_id: int, limit: int | None = ROW_WORDS) -> str:
    """At most ``limit`` words (every word for None), then a marker naming the
    event with the rest."""
    words = text.split()
    if limit is None or len(words) <= limit:
        return " ".join(words)
    return f"{' '.join(words[:limit])} … (full text in event {event_id})"


def _record_row(record: Mapping[str, Any], full: bool = False) -> dict[str, Any]:
    event_id = int(record["decision_event_id"])
    words = None if full else ROW_WORDS
    name_words = None if full else STEP_NAME_WORDS
    row = {
        "event_id": event_id,
        "who": _clip(record["who"], name_words),
        "who_kind": record["who_kind"],
        "relayed_by": record["relayed_by"],
        "standing": record["standing"],
        "source_event_id": record["source_event_id"],
        "superseded_by": record["superseded_by"],
        "standing_event_id": record.get("standing_event_id"),
        "result_event_id": record.get("result_event_id"),
        "effect": _row_text(record["effect"], event_id, words),
        "tags": [dict(tag) for tag in record["tags"]],
        "verbatim": _row_text(record["verbatim"], event_id, words),
        "phase": record["phase"],
        "evidence": record["evidence"],
        "result": None,
    }
    if record["relayed_by"]:
        row["relayed_by"] = _clip(record["relayed_by"], name_words)
    if record["result"]:
        row["result"] = _row_text(record["result"], int(record["result_event_id"]), words)
    return row


def _tried_row(event: Any, full: bool = False) -> dict[str, Any]:
    payload = event.payload
    words = None if full else ROW_WORDS
    return {
        "event_id": event.id,
        "what": _row_text(payload["what"], event.id, words),
        "outcome": (
            _row_text(payload["outcome"], event.id, words) if payload.get("outcome") else None
        ),
    }


def _progress_row(event: Any, full: bool = False) -> dict[str, Any]:
    words = None if full else ROW_WORDS
    return {"event_id": event.id, "text": _row_text(event.payload["text"], event.id, words)}


def _review_row(event: Any, full: bool = False) -> dict[str, Any]:
    findings = list(event.payload.get("findings") or [])
    shown = findings if full else findings[:REVIEW_FINDINGS]
    words = None if full else ROW_WORDS
    return {
        "event_id": event.id,
        "round": event.payload["round"],
        "verdict": event.payload["verdict"],
        "findings": [_row_text(text, event.id, words) for text in shown],
        "findings_cut": len(findings) - len(shown),
    }


def _pointer_rows(
    pointers: PointerSource | None, item_id: str, full: bool = False
) -> tuple[dict[str, Any], ...]:
    """At most POINTER_LIMIT one-line pointers from an installed sidecar
    (every pointer, unclipped, for the full card)."""
    if pointers is None:
        return ()
    rows: list[dict[str, Any]] = []
    for entry in pointers(item_id):
        ref = " ".join(str(entry.get("ref") or "").split())
        if not ref:
            continue
        note = " ".join(str(entry.get("note") or "").split())
        rows.append({
            "ref": _clip(ref, None if full else REF_WORDS),
            "note": _clip(note, None if full else STEP_CHOSEN_WORDS) if note else None,
        })
        if not full and len(rows) >= POINTER_LIMIT:
            break
    return tuple(rows)


def _resume_sections(
    lg: Ledger,
    item_id: str,
    item_events: list[Any],
    pointers: PointerSource | None,
    full: bool = False,
) -> dict[str, Any]:
    stops = [event for event in item_events if event.kind == "item.stopped"]
    stop: tuple[dict[str, Any], ...] = ()
    skills: tuple[str, ...] = ()
    refs: tuple[str, ...] = ()
    if stops:
        latest = stops[-1]
        stop = ({
            "event_id": latest.id,
            "phase": latest.payload["phase"],
            "point": _row_text(
                latest.payload["point"], latest.id, None if full else 3 * ROW_WORDS
            ),
        },)
        skills = tuple(latest.payload.get("skills") or ())
        ref_words = None if full else REF_WORDS
        refs = tuple(_clip(ref, ref_words) for ref in latest.payload.get("refs") or ())
    return {
        "decision_records": tuple(
            _record_row(record, full) for record in lg.decision_records(item_id=item_id)
        ),
        "tried": tuple(_tried_row(e, full) for e in item_events if e.kind == "item.tried"),
        "progress": tuple(
            _progress_row(e, full) for e in item_events if e.kind == "item.progress"
        ),
        "reviews": tuple(
            _review_row(e, full) for e in item_events if e.kind == "review.recorded"
        ),
        "stop": stop,
        "skills": skills,
        "refs": refs,
        "pointers": _pointer_rows(pointers, item_id, full),
    }


def _children_with_sources(
    rows: Iterable[Mapping[str, Any]], events: Iterable[Any], item_id: str
) -> list[tuple[dict[str, Any], dict[str, int | None]]]:
    """Each child row of ``item_id`` (see children_of) with the ids of the
    events it was rendered from.

    The sources are the child's creation event, its current state event
    (None when it has none), the child-of link that makes it a child of
    ``item_id`` (the child's latest child-of link, as v_items resolves
    parent_id; None when the events read do not hold it), and the child's
    newest item.spec event (None when it has none).
    """
    specs = spec_by_item(events)
    kids = sorted(
        (row for row in rows if row.get("parent_id") == item_id),
        key=lambda row: int(row["created_event_id"]),
    )
    ids = {row["item_id"] for row in kids}
    before: dict[str, set[str]] = {i: set() for i in ids}
    anchor_link: dict[str, Any] = {}
    for event in events:
        if event.kind != "item.linked":
            continue
        rel = event.payload.get("rel")
        if rel == "child-of":
            if event.item_id in ids:
                held = anchor_link.get(event.item_id)
                if held is None or event.id > held.id:
                    anchor_link[event.item_id] = event
            continue
        if rel != "blocks":
            continue
        blocker, blocked = event.item_id, event.payload.get("target")
        if blocker in ids and blocked in ids and blocker != blocked:
            before[blocked].add(blocker)
    ordered: list[tuple[dict[str, Any], dict[str, int | None]]] = []
    placed: set[str] = set()
    left = list(kids)
    while left:
        pick = next((row for row in left if before[row["item_id"]] <= placed), left[0])
        left.remove(pick)
        placed.add(pick["item_id"])
        link = anchor_link.get(pick["item_id"])
        state_id = pick.get("state_event_id")
        spec = specs.get(pick["item_id"])
        ordered.append(
            (
                {
                    "item_id": pick["item_id"],
                    "title": projected_title(pick["title"], spec),
                    "status": pick["status"],
                    "holder": pick["owner"] if pick["owner"] is not None else pick["claim"],
                },
                {
                    "created_event_id": int(pick["created_event_id"]),
                    "state_event_id": None if state_id is None else int(state_id),
                    "link_event_id": (
                        link.id
                        if link is not None and link.payload.get("target") == item_id
                        else None
                    ),
                    "spec_event_id": None if spec is None else int(spec.id),
                },
            )
        )
    return ordered


def children_of(
    rows: Iterable[Mapping[str, Any]], events: Iterable[Any], item_id: str
) -> list[dict[str, Any]]:
    """The items whose current anchor is ``item_id``, one row each.

    A child that ``blocks`` another child comes before it; otherwise creation
    order. A cycle among the blocks links falls back to creation order for
    what is left.
    """
    return [row for row, _sources in _children_with_sources(rows, events, item_id)]


def _child_source_ids(
    item_id: str, children: Iterable[tuple[Mapping[str, Any], Mapping[str, int | None]]]
) -> set[int]:
    """The events behind the child rows: each child's creation, state (when it
    has one), child-of link event, and newest item.spec event (when it has
    one). A child whose creation or link event is missing is refused, never
    left out of the full card's header."""
    ids: set[int] = set()
    for row, sources in children:
        for key in ("created_event_id", "link_event_id"):
            value = sources[key]
            if value is None:
                # Internal invariant, not a reachable refusal. The rows and the
                # events come from one read snapshot (_read_snapshot), and
                # v_items resolves parent_id from the child's latest child-of
                # link, the same link _children_with_sources takes; a
                # concurrent writer cannot split them. Reaching this means the
                # view and this code disagree, so fail rather than drop the id.
                raise RuntimeError(
                    f"card --full: child {row['item_id']} of {item_id} has no {key}"
                    " in its read snapshot; the items view and the events disagree"
                )
            ids.add(int(value))
        state_id = sources["state_event_id"]
        if state_id is not None:
            ids.add(int(state_id))
        spec_id = sources["spec_event_id"]
        if spec_id is not None:
            ids.add(int(spec_id))
    return ids


def _blockers_with_sources(
    item_id: str,
    item_events: Iterable[Any],
    events: Iterable[Any],
    closed: set[str],
) -> list[tuple[str, dict[str, Any]]]:
    """Each Blockers row of ``item_id`` with the ids of the events that name it.

    A blocker is named by the item's own ``blocked_by`` (the latest item.state
    that states the set, carried forward by a later "blocked" state that does
    not restate it) or by a ``blocks`` link on the blocker that targets
    ``item_id``: a link {rel: "blocks", target: T} on item S blocks T, the
    direction v_ready reads (migrations/0001_initial.sql). The sources are
    that state event (None when only links name the blocker) and every such
    link event. Closed blockers are left out. Order: the ``blocked_by``
    order, then the blockers only links name, in link order.
    """
    named: list[str] = []
    named_by: int | None = None
    for event in item_events:
        if event.kind != "item.state":
            continue
        if "blocked_by" in event.payload:
            seen: list[str] = []
            for blocker in event.payload["blocked_by"]:
                text = str(blocker)
                if text not in seen:
                    seen.append(text)
            named = seen
            named_by = event.id
        elif event.payload["status"] != "blocked":
            # A transition to a non-blocked status ends the block. Only a
            # transition back to "blocked" without a restated set may carry
            # the previous set forward.
            named = []
            named_by = None
    order = list(named)
    links: dict[str, list[int]] = {}
    for event in events:
        if event.kind != "item.linked":
            continue
        if event.payload.get("rel") != "blocks":
            continue
        if event.payload.get("target") != item_id:
            continue
        if event.item_id in closed:
            continue
        if event.item_id not in order:
            order.append(event.item_id)
        links.setdefault(event.item_id, []).append(event.id)
    return [
        (
            blocker,
            {
                "state_event_id": named_by if blocker in named else None,
                "link_event_ids": tuple(links.get(blocker, ())),
            },
        )
        for blocker in order
        if blocker not in closed
    ]


def _blocker_source_ids(
    item_id: str, blockers: Iterable[tuple[str, Mapping[str, Any]]]
) -> set[int]:
    """The events behind the Blockers rows: the state event whose
    ``blocked_by`` names the blocker and every ``blocks`` link event that
    names it. A row with neither is refused, never left out of the full
    card's header."""
    ids: set[int] = set()
    for blocker, sources in blockers:
        state_id = sources["state_event_id"]
        link_ids = sources["link_event_ids"]
        if state_id is None and not link_ids:
            # Internal invariant, not a reachable refusal:
            # _blockers_with_sources only yields a blocker that a state
            # event or a link event named.
            raise RuntimeError(
                f"card --full: blocker {blocker} of {item_id} has no source event"
                " in its read snapshot"
            )
        if state_id is not None:
            ids.add(int(state_id))
        ids.update(int(value) for value in link_ids)
    return ids


@contextmanager
def _read_snapshot(lg: Ledger) -> Iterator[None]:
    """Hold one SQLite read snapshot over every read made inside the block.

    With no transaction open on the connection, BEGIN before the first read
    and ROLLBACK when the block ends, also on an exception. A caller that
    already holds a transaction is read inside it and left as it was.
    """
    conn = lg._conn
    own = not conn.in_transaction
    if own:
        conn.execute("BEGIN")
    try:
        yield
    finally:
        if own and conn.in_transaction:
            conn.execute("ROLLBACK")


def project_item(
    lg: Ledger,
    item_id: str,
    *,
    pointers: PointerSource | None = None,
    program: str = "ledger",
    full: bool = False,
) -> Card:
    """Build an unbounded card for ``item_id`` from current views and the
    item's events; raise KeyError if missing.

    Ephemeral events recorded before the item's latest close have decayed
    and are left out. ``pointers`` is the conversation-pointer sidecar, when
    installed. The rows are still clipped to a few dozen words, findings and
    pointers capped and the header bounded to SOURCE_ID_LIMIT ids, unless
    ``full``: then nothing is clipped, capped or cut.

    The item's own row and every other ledger read are made in one read
    snapshot, so no row or source id on the card is newer than its
    revision_id.
    """
    with _read_snapshot(lg):
        item = lg.item(item_id)
        if item is None:
            raise KeyError(item_id)
        return _project_item(lg, item, pointers=pointers, program=program, full=full)


def _card_events(lg: Ledger) -> list[Any]:
    try:
        return lg.events()
    except (json.JSONDecodeError, ChainBroken):
        # Only hand-off payloads may be unreadable on a card. Keep their
        # metadata (revision/hash/source ids); the shared reader below reads
        # the real payload and reports it unreadable, never absent.
        events = []
        for row in lg._conn.execute("SELECT * FROM events ORDER BY id"):
            try:
                event = _event_from_row(row)
            except (json.JSONDecodeError, ChainBroken):
                if row["kind"] != "loop.intent" or row["payload_version"] != LOOP_HAND_OFF_VERSION:
                    raise
                event = _event_from_row({**row, "payload": "{}"})
            events.append(event)
        return events


def _project_hand_off(lg: Ledger, item_id: str) -> dict[str, Any] | None:
    """Use the loop's one reader; an unreadable hand-off is never absence."""
    # loop -> receipts -> verbs imports card, so defer until projection.
    from .loop import open_hand_off

    try:
        intent = open_hand_off(lg, item_id)
        if intent is None:
            return None
        payload = validate_payload(intent.kind, dict(intent.payload), intent.payload_version)
    except (sqlite3.Error, ValueError, TypeError, ChainBroken):
        return {"unreadable": True}
    return {
        "event_id": intent.id,
        "controller": payload["controller"],
        "seams": dict(payload["seams"]),
    }


def _project_item(
    lg: Ledger,
    item: Mapping[str, Any],
    *,
    pointers: PointerSource | None,
    program: str,
    full: bool,
) -> Card:
    item_id = item["item_id"]
    events = _card_events(lg)
    tail = events[-1]
    own_events = [event for event in events if event.item_id == item_id]
    boundary = decay_boundary(own_events, item["status"] == "closed")
    item_events = [event for event in own_events if not decayed(event, boundary)]
    elected = tuple(
        _elected_row(event)
        for event in item_events
        if event.kind == "decision.elected"
    )
    asked_payloads = {
        event.id: event.payload
        for event in item_events
        if event.kind == "decision.asked"
    }
    open_rows = sorted(
        (row for row in lg.open_decisions() if row["item_id"] == item_id),
        key=lambda row: int(row["asked_event_id"]),
    )
    # A re-ask with the same question_id supersedes every earlier ask, but the
    # open-decisions view can still list an earlier one as open (an election
    # naming the newest ask closes only that ask). The latest ask per
    # question_id is taken over ALL of the item's asks, open or not, and an
    # older open row for that question is dropped.
    latest_by_qid: dict[str, int] = {}
    for asked_id, payload in asked_payloads.items():
        qid = payload.get("question_id")
        if qid:
            latest_by_qid[qid] = max(asked_id, latest_by_qid.get(qid, asked_id))

    def superseded(row: Mapping[str, Any]) -> bool:
        asked_id = int(row["asked_event_id"])
        qid = asked_payloads.get(asked_id, {}).get("question_id")
        return bool(qid) and latest_by_qid[qid] != asked_id

    open_questions = tuple(
        _question_row(row, asked_payloads)
        for row in open_rows
        if not superseded(row)
    )
    # A duplicate-of link lives on the duplicate and names the item kept; the
    # kept item's card shows it too, as duplicated-by.
    inbound = tuple(
        {"event_id": event.id, "rel": "duplicated-by", "target": event.item_id}
        for event in events
        if event.kind == "item.linked"
        and event.payload.get("rel") == "duplicate-of"
        and event.payload.get("target") == item_id
        and event.item_id != item_id
    )
    links = _projected_links(item_events) + inbound
    notes = tuple(
        _note_row(event) for event in item_events if event.kind == "item.note"
    )
    rows = lg.items()
    closed = {row["item_id"] for row in rows if row["status"] == "closed"}
    child_sources = _children_with_sources(rows, events, item_id)
    children = [row for row, _sources in child_sources]
    blocker_sources = _blockers_with_sources(item_id, item_events, events, closed)
    blockers = tuple(blocker for blocker, _sources in blocker_sources)
    # Named only by the blockers' own link events, not by this item's.
    linked_only = {
        blocker
        for blocker, sources in blocker_sources
        if sources["state_event_id"] is None
    }
    owner = item["owner"]
    claim = item["claim"]
    next_step = derive_next_step(
        status=item["status"],
        blockers=blockers,
        open_questions=open_questions,
        owner=owner,
        claim=claim,
        item_type=item["type"],
        chosen=_latest_choice(elected),
        item_id=item_id,
        program=program,
        full=full,
        linked_blockers=tuple(b for b in blockers if b in linked_only),
    )
    base: set[int] = set()
    created_id = item.get("created_event_id")
    if created_id is not None:
        base.add(int(created_id))
    state_id = item.get("state_event_id")
    if state_id is not None:
        base.add(int(state_id))
    spec = latest_spec_event(own_events)
    spec_claim = claim_spec_version(own_events, item)
    if spec is not None:
        base.add(spec.id)
    hand_off = _project_hand_off(lg, item_id)
    if hand_off is not None and "event_id" in hand_off:
        base.add(hand_off["event_id"])
    card = Card(
        item_id=item_id,
        type=item["type"],
        title=projected_title(item["title"], spec),
        status=item["status"],
        owner=owner,
        claim=claim,
        revision_id=tail.id,
        revision_hash=tail.hash,
        source_event_ids=(),
        decisions=elected,
        open_questions=open_questions,
        next_step=next_step,
        links=links,
        blockers=blockers,
        notes=notes,
        children=tuple(children),
        children_closed=sum(1 for row in children if row["status"] == "closed"),
        children_total=len(children),
        inbound_links=tuple(int(row["event_id"]) for row in inbound),
        inbound_blockers=tuple(b for b in blockers if b in linked_only),
        **_resume_sections(lg, item_id, item_events, pointers, full),
        spec_version=None if spec is None else spec.payload.get("version"),
        spec_claim_version=spec_claim,
        spec_hash=None if spec is None else spec.payload.get("content_hash"),
        spec_claim_hash=spec_content_hash(own_events, spec_claim),
        program=program,
        hand_off=hand_off,
    )
    if full:
        # The full card names every event it was projected from, including
        # each decision record's standing, result, source and superseding events,
        # each child row's creation, state, child-of link and newest spec events,
        # and each Blockers row's blocked_by state event and blocks link events.
        ids = (
            base
            | _content_ids(card)
            | _record_ref_ids(card)
            | _child_source_ids(item_id, child_sources)
            | _blocker_source_ids(item_id, blocker_sources)
        )
        return replace(card, source_event_ids=tuple(sorted(ids)))
    # The creation, state and current spec events are always named; past SOURCE_ID_LIMIT
    # the header keeps them, the newest open ask and the latest election,
    # then the newest of the rest.
    return _with_source(card, base, base | _key_step_ids(card))


def _with_lease_status(lg: Ledger, item: Mapping[str, Any], card: Card) -> Card:
    """``card`` with the read-side status; the recorded one stays in ``status``."""
    held = lease.current_lease(lg._conn, item["item_id"])
    shown = lease.read_status(item, held)
    expired = shown != item["status"]
    return replace(
        card,
        shown_status=shown,
        expired_holder=held["holder"] if expired else None,
        expires_at=held["expires_at"] if expired else None,
    )


def project_card(
    lg: Ledger,
    item_id: str,
    *,
    pointers: PointerSource | None = None,
    program: str = "ledger",
    full: bool = False,
    lease_status: bool = False,
) -> Card:
    """Project a bounded card for ``item_id`` (unbounded with ``full``);
    raise KeyError if missing. The item lookup and the whole projection read
    one snapshot (see _read_snapshot). ``lease_status`` (the card verb) adds
    the read-side status (``lease.read_status``) from the same snapshot."""
    with _read_snapshot(lg):
        # One item's row (v_items WHERE item_id = ?), not every item's.
        row = lg.item(item_id)
        if row is not None:
            card = _project_item(lg, row, pointers=pointers, program=program, full=full)
            if lease_status:
                card = _with_lease_status(lg, row, card)
            return card if full else bound_card(card)
    raise KeyError(item_id)


__all__ = [
    "ASK_FIELDS",
    "ASK_MIN_WORDS",
    "CAP_ORDER",
    "DROP_ORDER",
    "FOOTER",
    "LINK_LIMIT",
    "footer_line",
    "recover_command",
    "RESUME_SECTIONS",
    "WORD_LIMIT",
    "Card",
    "PointerSource",
    "blockers_command",
    "bound_card",
    "children_command",
    "duplicates_command",
    "children_of",
    "claim_spec_version",
    "derive_next_step",
    "format_card",
    "item_spec_moved",
    "spec_content_hash",
    "latest_spec_event",
    "project_card",
    "project_item",
    "spec_moved_line",
    "word_count",
]
