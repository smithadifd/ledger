# Recording a person's decision: four reported problems

This report reproduces four reported problems with recording a person's
decision, on commit `c26d704` (`ledger --version` prints `0.7.0`), and proposes
the smallest fix for each one that stands. No fix is built here.

| # | Reported problem | Reproduces? | Proposed fix |
|---|------------------|-------------|--------------|
| 1 | a settled `decision.recorded` cannot cite the harness's prompt capture | yes | accept a hook capture with no item when it holds the recorded words |
| 2 | an ask answered by a `decision.recorded` stays open | yes | let a settled record name the ask it answers |
| 3 | a message sent while a turn is running is not captured | not settled by this repository; needs one live check | none yet |
| 4 | an abandoned loop-managed item cannot be closed | yes | a loop writer that closes an item as abandoned |

**The decision to make:** build the fixes for 1, 2 and 4 as proposed? The
recommendation is yes: 1 and 2 first, then 4 as its own change, because 4 adds
a second way to close a loop-managed item, which today only a merge can do.

## Setup

Every command ran from a checkout, against a new database in a temporary
folder. Every event id below is from one run, in order. Some events that the
run also wrote are left out, so the ids have gaps.

```sh
unset LEDGER_DB LEDGER_SESSION LEDGER_MODEL
export LEDGER_OPERATOR=person LEDGER_AGENT=agent LEDGER_HARNESS=repro
export LEDGER_SESSION=s1 LEDGER_MODEL=none
ledger() { python3 -m ledger --db "<scratch>/ledger.db" "$@"; }
```

The examples pipe a made-up hook input into `ledger capture`. That is only for
a scratch database: in real use the harness's hooks run it, never an agent.

## 1. A settled record cannot cite a prompt capture

**Reproduces.**

```sh
ledger new --type ticket --title "Retry policy" --id p1
echo '{"hook_event_name":"UserPromptSubmit","session_id":"s1","prompt_id":"q1","prompt":"use backoff for the sync job"}' \
  | ledger capture --kind prompt
ledger append --item p1 --kind decision.recorded --payload '{"who":"person","who_kind":"person","standing":"settled","effect":"use backoff","tags":[{"type":"ticket","id":"p1"}],"verbatim":"use backoff","phase":"build","source_event_id":2}'
```

```text
created	p1	event=1	ticket	Retry policy
captured	hook:prompt	event=2
source-event-other-item:2          (exit 3)
```

Four related results from the same run:

- The same record with `"standing":"lean"` is accepted. Moving it to `settled`
  with a `decision.standing` that cites event 2 is refused in the same way.
- `ledger elect` accepts the same capture:

  ```sh
  ledger elect p1 --question "Which retry policy?" --chosen backoff \
    --chosen-description "Exponential backoff" --rejected fixed \
    --scope "the sync job" --quote-ref 2 --quote "use backoff"
  ```

  ```text
  elected	p1	event=4
  ```

- A settled `decision.recorded` that cites that election
  (`"source_event_id":4`) is accepted, so no copy of the person's words is
  needed.
- The reported workaround also works: an `utterance.captured` appended by hand
  on the item, with `--provenance-class submitted-prompt`, settles a record.
  So the rule refuses the harness's own record and accepts a retyped copy.

**Where it is decided.** `_require_source` in `ledger/decisions.py:89-92`
refuses a source event with no item, before any tag could link it. A hook
capture never has an item (`write_capture`, `ledger/verbs/capture.py:563-574`).
`elect` checks only that the event is an utterance whose body was stored and
that it holds each quote (`ledger/verbs/elect.py:104-148`).

**Proposed fix.** In `_require_source`, for a `decision.recorded`, accept a
source event with no item when all of these hold:

- it is an `utterance.captured` on a `hook:` channel, which only the capture
  writer can write (`ledger/store.py:1062-1066`);
- its body was stored (no `omitted_bytes`);
- the record's `verbatim` is an exact substring of its text, the rule `elect`
  already applies to quotes.

An utterance with no item that was appended by hand stays refused.
`decision.standing` also stays as it is, because it has no field for the
person's words; it can cite an election.

**Existing data.** Nothing changes: no event is rewritten, and the copies
already made stay valid. There is no migration. Restore runs the same guard
(`ledger/restore.py:226`), so an older ledger would refuse an export that
holds a record written under the new rule. The release notes must say so.

**What the contract should tell an agent today.** Never append a copy of the
person's words. Record a typed answer with
`ledger elect ITEM ... --quote-ref CAPTURE --quote "..."`, plus `--ask K` when
it answers an ask. If a decision record is wanted too, cite the election's
event id as its `source_event_id`. The contract already forbids the copy
("Never write the person's words yourself", `docs/agent-contract.md:51`) and
already points to `elect` for a typed answer (`:163-165`), but it never
mentions `decision.recorded`, so it does not lead a reader from the refusal to
this route.

## 2. A decision record does not close the ask it answers

**Reproduces.**

```sh
ledger new --type ticket --title "Release day" --id p2
ledger append --item p2 --kind decision.asked --payload '{"question":"Which day?","options":[{"label":"monday","description":"early"},{"label":"friday","description":"late"}],"scope":"the release","question_id":"release-day"}'
echo '{"hook_event_name":"UserPromptSubmit","session_id":"s1","prompt_id":"q2","prompt":"ship it on friday"}' \
  | ledger capture --kind prompt
ledger elect p2 --question "Which day?" --chosen friday --chosen-description late \
  --rejected monday --scope "the release" --quote-ref 12 --quote "friday"
ledger append --item p2 --kind decision.recorded --payload '{"who":"person","who_kind":"person","standing":"settled","effect":"answers ask 11: ship friday","tags":[{"type":"ticket","id":"p2"}],"verbatim":"ship it on friday","phase":"build","source_event_id":14,"source":"event:11"}'
ledger questions --item p2
ledger card p2
```

```text
created	p2	event=10	ticket	Release day
appended	decision.asked	event=11	item=p2
captured	hook:prompt	event=12
elected	p2	event=14
appended	decision.recorded	event=15	item=p2
0m	p2	Which day?
```

The card lists ask 11 under "Open questions" and says "Answer open questions
before continuing", with the settled record a few lines below it.

A record can name an ask only in free text, or as the source of a `lean`
record:

- a field for it is refused: `"asked_event_id":11` gives
  `unknown-key:asked_event_id`;
- a settled record cannot cite the ask as its source:
  `source-event-cannot-settle:decision.asked`.

**A replaced ask stays open too.** A second `decision.asked` with the same
`question_id` left two rows in `questions`. Electing the newer one with
`--ask 16` left the older one open. An ask on an item that was then closed also
stayed in `questions`.

**What does close an ask.** The report said only an election carrying the
ask's id does. There are two more ways, and the first is useful today:

```sh
ledger append --item p2 --kind decision.held --payload '{"status":"held","asked_event_id":11}'
ledger questions --item p2
```

```text
appended	decision.held	event=18	item=p2
no open questions                  (exit 1)
```

The other is an election that carries the ask's `question_id` and no
`asked_event_id`. `elect` cannot write that shape, since it copies the
`question_id` only with `--ask`. A block set by a notification integration
also hides an item's asks while it stands.

**Where it is decided.** The view `v_open_decisions`
(`ledger/migrations/0004_open_decisions_held.sql:18-70`) reads elections, that
block and `decision.held`, and never reads `decision.recorded`. `questions`
(`ledger/verbs/questions.py:124`) and the card (`ledger/card.py:2135`, through
`ledger/store.py:1582`) both read the view. The record's fields are in
`ledger/schema.py:666-691`.

**Proposed fix.** Add an optional `asked_event_id` to `decision.recorded`. The
guard requires it to be an open ask on the same item. A new migration replaces
the view so that a record naming the ask closes it unless the record's current
standing is `lean`. No gate changes: `bound_answer` reads only elections
(`ledger/answers.py:287`), so a record that closes an ask can never open one.

**Existing data.** The migration changes a view and no events. No stored
record carries the field, so asks that are open today stay open, including the
47 that were reported (that count was not checked here). Each of those needs
one `decision.held` event, as above, which a later `released` marker undoes. A
ledger without the migration refuses the database after the upgrade, as with
every migration.

This fix does not close replaced asks by itself. Closing every older ask that
shares a `question_id` would change what existing databases show, so it is
left out; `decision.held` covers that case.

**What the contract should tell an agent today.**

- When the person answers an ask, close it by its id: `ledger pick ITEM --ask K`
  for a picker answer, or `ledger elect ITEM ... --ask K` for a typed one. A
  `decision.recorded` or a note never closes an ask.
- Do not use `elect --ask K` for an ask that a gate waits on. It closes K
  without opening the gate, and `pick` then needs a fresh ask.
- When an ask is replaced, dropped or already answered elsewhere, withdraw it
  with the `decision.held` command above.

The contract says that only `decision.asked` and `item.stopped` go through
`ledger append` (`docs/agent-contract.md:47-50`), so `decision.held` would have
to be added to that list.

## 3. A message sent while a turn is running

**Not settled by this repository.** The code here cannot show whether the hook
receives such a message.

The plugin captures prompts from one event only, `UserPromptSubmit`
(`plugins/ledger-hooks/hooks/hooks.json:15-25`), which runs
`plugins/ledger-hooks/hooks/prompt.sh`. No other hook in the plugin reads a
typed message. Whether that event fires for a message sent during a turn is
decided by Claude Code, and nothing in this repository's code, tests or docs
says. No live session was run for this report.

If the event does fire, the message can still be lost in two ways. Both were
reproduced by feeding `ledger capture` a made-up input:

| Hook input | Result |
|------------|--------|
| a new message with its own `prompt_id`, or with none | captured |
| a new message that reuses the running turn's `prompt_id` | `idempotency_key 'capture:prompt:q2' already recorded as a different event` (exit 3) |
| text that starts with a harness frame such as `<system-reminder>` | `skipped	frame` (exit 0) |

These are decided at `ledger/verbs/capture.py:559-560` (the key) and
`:151-157` and `:601-602` (the frames).

**Next step.** One live check, before any fix is designed. In a session with
the plugin and a scratch `LEDGER_DB`, add a second `UserPromptSubmit` hook that
saves its raw input to a file, then send a message while a tool is running:

- no input saved: Claude Code does not send the event for these messages. The
  ledger cannot capture them through this hook, and that belongs in
  `KNOWN-LIMITS.md`;
- an input saved but no event stored: its `prompt_id` and first characters
  show which row of the table applies.

Until then, an agent that needs such a message on record should ask through
the picker, whose answer is captured by a different hook.

## 4. An abandoned loop-managed item cannot be closed

**Reproduces.** No command hands an item to the loop, so the setup uses the
library:

```python
from ledger import loop
from ledger.store import open_ledger

lg = open_ledger("<scratch>/ledger.db")  # item p4 made with `ledger new`
loop.take_item(lg, "p4", "seat-a", idempotency_key="p4:managed", claim_key="p4:claim:1")
loop.claim_operation(lg, "p4", "build", "b1", holder="seat-a")
done = loop.finish_operation(lg, "p4", "build", "b1", outcome="abandoned", holder="seat-a")
loop.close_item(lg, "p4", done.id, idempotency_key="p4:close", outcome="abandoned")
# ValidationError: loop-merge-done-required
```

```text
$ ledger state p4 --status closed
reserved-transition:loop-close     (exit 3)
$ ledger append --item p4 --kind loop.closed --payload '{"merge_done_event_id":1}'
reserved-kind:loop.closed          (exit 3)
```

So neither the commands nor the loop's own writer can close the item without a
merge. `ledger state p4 --status blocked --blocked-by abandoned` is accepted.
It takes the item out of `ready`, but `query --open` still lists it.

**Where it is decided.** `ledger/store.py:1104-1112` refuses the state change,
and `close_item` (`ledger/loop.py:836-852`) accepts only a finished merge. The
schema also requires `merge_done_event_id` (`ledger/schema.py:652-661`). The
first refusal is documented and intended (`docs/embedding.md:106`); the gap is
that no writer covers work that will never merge.

**Proposed fix.** Add `ledger.loop.abandon_item` and one dedicated command for
it, as `reclaim-handoff` did for a dead session. It writes `loop.closed` with
payload version 2: `outcome` fixed to `abandoned`, who declared it, and one line
of evidence, with no merge id. In the same transaction it refuses an item that
is not loop-managed or is already closed, one with a finished merge
(`close_item` covers that), one with an unfinished operation, and one under
another holder's live claim. `ledger state --status closed` stays refused.

Two readers need care:

- `is_settling` (`ledger/decisions.py:57-69`) treats every `loop.closed` as
  proof that can settle a decision. An abandoned close must not count, as a
  `seat-lost` merge does not today.
- The item views close an item on any `loop.closed`
  (`ledger/migrations/0010_child_of.sql:38-67`), so no migration is needed.

**Existing data.** Nothing changes until someone runs the command, once for
each abandoned item. On a database or export that holds the new event, `verify`
and restore in a ledger from before the change would stop with
`unknown-version:loop.closed:2`, as happened with earlier loop events.

**Until then.** Leave the item blocked, with a note that says why it was
dropped. Do not record a merge that did not happen in order to close it.
