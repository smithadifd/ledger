# The agent contract

This is the one page an agent needs. If you are an agent working in a project
that has a ledger, read this once; `ledger resume --brief` prints the short
form of it at the start of every session, and `ledger contract` prints this
whole page from the installed package.

The ledger is where this work's state lives: what is open, what was decided,
where the last session stopped. It is append-only and every write is stamped
with who made it. Your session's memory ends; the ledger does not.

## Write triggers

Write to the ledger at each of these moments, and write without asking. A
person should never have to remind you; asking first is the failure this page
exists to prevent.

- **item opened** — a new piece of work starts: `ledger new --type TYPE --title TITLE`.
- **item picked up** — you start work on an item that already exists:
  `ledger claim ITEM`.
- **item closed** — the work is done or dropped: `ledger state ITEM --status closed`.
- **decision made** — a choice was settled in the work and the reason should
  outlive the session: `ledger note ITEM --text "decided: ... because ..."`.
- **decision elected** — the person chose between options: ask through the
  question picker, then `ledger pick ITEM --ask K` (see below).
- **brief ratified** — the person approved a brief or plan. A ratification is
  an election, not a note: ask for it through the picker and `ledger pick`
  the answer. Link the brief itself by path with
  `ledger link ITEM --rel url --target PATH`.
- **follow-up filed** — work in a session turns up something to do later (a
  hardening finding, a flake, a deferred piece of your own work): make a
  source `SRC` from the parent's id, a colon and a short slug of the
  follow-up (`it-1a2b3c4d5e6f:flaky-retry`), create the follow-up with
  `ledger new --type TYPE --title TITLE --source SRC`, then link it to the
  item it came from with
  `ledger link NEW --rel child-of --target PARENT`.
  If you are interrupted between the two, run both again unchanged, even
  from a later session: the same source reaches the same child, and a link
  it already has to that parent writes nothing, so one link remains.
- **thread parked** — work pauses with more to do: write `item.stopped`.
- **thread stopped** — a session ends mid-item: write `item.stopped`.

`ledger new --type` takes one of `topic`, `ticket`, `initiative`, `decision`,
`gate` or `guidance`, and refuses any other word. There is no `task`: use
`ticket`.

A loop-managed item refuses `ledger state ITEM --status closed`
(`reserved-transition:loop-close`). When its work will never merge, close it
with `ledger abandon-item ITEM --declare-abandoned --declared-by NAME --evidence REF`.

Use the verbs `note`, `link`, `ask-display`, `pick` and `elect`. Never write
a hand-made append script. Two events have no verb of their own and go
through one plain `ledger append` command each: `decision.asked` (the
question you put to the person) and `item.stopped` (see the close rule).
`append` takes the item as `--item ITEM`, never as a bare word.
Before an `append`, run `ledger kinds KIND`: it prints the kind's payload
keys (required or optional), their allowed values and limits, and one
example payload, all read from the validator's own tables; `ledger kinds`
lists the kinds and marks the ones `append` refuses as reserved. It opens
no database.
Never write the person's words yourself: the harness captures them.

To write several events on one item, all or none, use
`ledger append-many ITEM`. It reads the events from standard input as one
JSON array of objects. Each object takes `kind` and `payload` (a JSON
object), both required, and may add `idempotency_key`, `payload_version`,
`channel`, `provenance_class` and `item_id` (which must equal `ITEM`); any
other key is refused:

```sh
echo '[{"kind": "item.note", "payload": {"text": "decided: A because B"}},
  {"kind": "item.stopped", "payload": {"point": "A is in", "phase": "build"}}]' |
  ledger append-many ITEM
```

## Reading order

When you start, or come back to an item:

1. `ledger resume` lists every open item with a stop stamp: where it stopped,
   the skills to invoke next, the files to read, and the exact command to
   continue. `ledger resume --item ID` shows one item.
2. `ledger card ITEM` is the bounded card: fields, decisions, open questions,
   the next step, notes.
3. `ledger export-item ITEM` prints the item's full event history. Read it
   when the card shows a cut (a `Truncated` section), because the card is a
   projection and the events are the record.

A claim whose lease has expired reads `open` in `query`, `ready` and `card`;
the JSON keeps `recorded_status` (`claimed`), `expired_holder` and
`expires_at`. Take it over with `ledger claim ITEM`, which records the
holder it replaced. A claim with no lease stamp never expires; `ledger
doctor` lists one older than 7 days as a stale claim with a release command
to run only when its holder is gone.

## Finding things

- `ledger search WORD...`: a decision or a topic, by words; reach for it when you have words for it but no id.
- `ledger context ITEM`: an item with what it links to; reach for it when you take the item up, for a bounded orientation pack.
- `ledger links ITEM`: the links to and from an item; reach for it when you need every link, in both directions, which the bounded pack may cut.
- `ledger questions`: what waits on the person; reach for it before you ask something that may already be asked.
- `ledger decisions`: what was settled, with each decision's standing; reach for it before you reopen a choice, and read the standing on each row.

## Electing a ratification

A ratification, a choice between options, or any "yes, do it that way" from
the person is a decision, and a decision is an election. A gate counts it
only when the person answered in the question picker and the harness
captured that answer for this question.

1. Record the question as an ask, with two to four options and the scope
   the answer covers:
   `ledger append --item ITEM --kind decision.asked --payload '{"question": "...", "options": [{"label": "apply", "description": "..."}, {"label": "hold", "description": "..."}], "scope": "..."}'`.
   The output names the event id, K.
2. `ledger ask-display K` prints the picker input. Send it as your
   AskUserQuestion call exactly as printed; never write the picker yourself.
3. Once the person has answered, the harness has recorded the answer. Record
   the election from it: `ledger pick ITEM --ask K`.

`pick` takes nothing else: the chosen option, the rejected ones, the
question, the scope and the quote all come from the ask and the captured
answer. It refuses when no answer was captured (`capture_missing`), when two
answers disagree (`capture_conflict`), when the person typed an answer or
added a note (`picker_typed`, `picker_annotated`), or when the picker shown
was not the one `ask-display` printed (`display_differs`). Ask again with a
fresh ask; never work around a refusal.

The picker prints the ask's question id, scope, question, and each option's
label and description, and the answer binds to exactly that text, so what is
shown must be what is stored. None of it may hold a control character (C0
U+0000-U+001F, which includes ESC and so every ANSI escape; DEL U+007F; C1
U+0080-U+009F), a format character (Unicode Cf: the bidi embeddings,
overrides and isolates, the zero-width space and joiners), a surrogate,
private-use or unassigned code point, a default-ignorable code point (which
adds the variation selectors such as U+FE0F and U+034F), a White_Space
character other than U+0020 (so no other space, no line or paragraph
separator and no tab), or a blank: U+2800 BRAILLE PATTERN BLANK, the Hangul
fillers (U+115F, U+1160, U+3164, U+FFA0), U+13441 EGYPTIAN HIEROGLYPH FULL
BLANK, U+13442 EGYPTIAN HIEROGLYPH HALF BLANK, U+16FE4 KHITAN SMALL SCRIPT
FILLER, U+FFFC OBJECT REPLACEMENT CHARACTER and U+1D159 MUSICAL SYMBOL NULL
NOTEHEAD. Each must be in Unicode NFC, must not start with a combining mark,
and must not start or end with whitespace. Such an ask is refused when you
write it
(`ask_control_character:<field>`, the one reason for every class, naming
the field, for example `ask_control_character:question_id`); the one
exception is a newline (U+000A) inside the question text, which a long
question may use. The question id, scope, labels and descriptions take no
newline, and a carriage return or tab is refused everywhere. There is no
emoji exception: a single emoji code point such as U+1F600 is fine in the
question, but a joined emoji (code points joined by U+200D, such as a family
emoji) or an emoji followed by U+FE0F is refused, so write one emoji code
point or words instead. An ask stored before this rule that holds one reads
`ask_not_pickable` (the reason names the field, the class, such as "control
character", "invisible character" or "blank character", and the code
point), and no pick,
election or grant binds through it. The same text in an election is refused
the same way. The rule refuses; it never strips, escapes or normalizes, so
write the ask again without the character.

The White_Space and blank lists are written out in `ledger/schema.py`
(`WHITE_SPACE_CODE_POINTS` and `BLANK_CODE_POINTS`, beside
`DEFAULT_IGNORABLE_RANGES`) instead of being read from the interpreter's
Unicode database, so every supported Python decides those characters the
same way. Their source is the Unicode Character Database, version 17.0.0:
White_Space is the property in PropList.txt (the same 25 code points since
Unicode 6.3.0). The blanks come from two sources: the characters whose
name in UnicodeData.txt holds the word BLANK or FILLER, less those drawn as
a visible mark (U+2422 BLANK SYMBOL and the scribal gap and line fillers
U+A8F9, U+10AF6, U+1144E, U+11945 and U+11F48); and the code points the
rule otherwise allows that a fallback font draws with no ink (U+FFFC, which
Menlo draws as an empty full-width cell, and U+1D159, a notehead placeholder
with no ink of its own). To update them on a Unicode version bump: on the
new Python, `python3 -m pytest -q -p no:cacheprovider
ledger/tests/test_ask_display_text_rule.py -k unicode_table` fails on the
unlisted version and lists every BLANK or FILLER name the blank list does
not know. Re-derive the lists from that version's PropList.txt,
DerivedCoreProperties.txt (Default_Ignorable_Code_Point) and UnicodeData.txt.
Then re-run the no-ink probe: list every code point the rule allows, draw
each one alone with the platform's text renderer and its font fallback (on
macOS, CoreText starting from Helvetica and again from Menlo), count the
inked pixels, draw each allowed combining mark on a base letter and compare
with the letter alone, and add every code point that leaves no ink other
than U+0020 and U+000A. Change each list, its copy in that test and
`UNICODE_TABLE_VERSIONS` together.

A typed answer in the chat can still be recorded as evidence with
`ledger elect`, quoting the harness's capture of that prompt, but no gate
opens on it. Never run `ledger capture`: it belongs to the harness's hooks.
Never record only a note such as "approved by the person". A note carries no
quoted evidence, and `ledger lint-quotes` can only check an election.

Never append a copy of the person's words to an item, not even to give a
decision record its source. A settled `decision.recorded` names its source in
`source_event_id`, and it may cite the harness's capture of the person's
typed prompt (channel `hook:prompt`) directly: the capture's event id, when
the record's `verbatim` is an exact substring of the captured text. A picker
capture (`hook:picker`) is refused: its text holds the question you
displayed as well as the person's choice, so words in it need not be the
person's. A picker capture, a capture whose body was left out for its size,
a `verbatim` that is not in its text, and every other source with no item
are refused with `source-event-other-item:N`. On that refusal, record the
answer as an election instead:
`ledger elect ITEM ... --quote-ref CAPTURE --quote "..."`, plus `--ask K`
when it answers an ask, then cite the election's event id as the record's
`source_event_id`. That is also the route for a person's picker choice.
`elect` also refuses a capture whose body was left out (`pointer_utterance`),
so neither route records the words of a prompt too large to store. A
`decision.standing` that settles a record cannot cite a capture; cite an
election.

## Actor stamps

Every event is stamped from the environment. Set these before you write; the
plugin or harness that starts your session normally exports them.

| Variable | What it is for |
|----------|----------------|
| `LEDGER_OPERATOR` | the person on whose behalf you write |
| `LEDGER_AGENT` | which seat or process is writing (the actor is `<operator>/<agent>`) |
| `LEDGER_HARNESS` | the runtime you run in; every write refuses without it |
| `LEDGER_MODEL` | the model id, so a later reader knows what wrote it |
| `LEDGER_SESSION` | the session id, so every event of one session can be found together |

Check them before you write with `ledger doctor`. It prints the actor,
harness, model and session a write from this environment would be stamped
with, one line each, and the word `missing` for one that is unset;
`ledger doctor --json` carries the same under `stamps`. It reads only these
variables and prints no other part of the environment, so you do not need
`env` or `printenv`. Like the rest of `doctor`, it needs the database to
exist. When a stamp shows `missing`, set it before you write.

The database path comes from `LEDGER_DB` (or `--db`). There is no default
path; the supported location is `~/.local/share/ledger/<system>.db`, or
whatever `LEDGER_DB` names.

## The close rule

End every session by writing an `item.stopped` event on each item you worked,
then print the exact resume command for the next session. Print the command,
never a prose summary of it.

```sh
ledger append --item ITEM --kind item.stopped \
  --payload '{"point": "what is done and what is next", "phase": "build", "skills": ["review"], "refs": ["plan.md"]}'
ledger resume --item ITEM
```

`phase` is one of `orient`, `plan`, `build`, `review`, `close`. `skills` and
`refs` are optional: the skills the next session should invoke and the files,
pull requests or event ids it should read. The newest stop on an item is the
one `resume` shows.

The stop has limits, and a write over one is refused with the reason first,
then the limit and the length you gave, for example
`too-long:point; max 600, got 643`:

- `point` is one string of 1 to 600 characters. Write where you stopped and
  the next step; put anything longer in a note on the item.
- `skills` holds at most 12 names and `refs` at most 20 entries. Each ref is
  at most 300 characters on one line.
- Each ref is one of these forms, with one example of each:
  - a file path: `src/app.py:12` (absolute, or relative with a `/` or an
    extension, with an optional `:LINE` or `:START-END`)
  - a pull request or issue: `#12`
  - a pull request or issue with its repository: `owner/repo#12`
  - a branch: `branch:feat/x`
  - a commit sha of 7 to 40 lowercase hex digits: `3f2a9c1`
  - an event: `event:42`
- A URL is not a ref and is refused (`bad-type:refs[0]`, followed by the
  allowed forms). Put the URL on the item with
  `ledger link ITEM --rel url --target URL`.
