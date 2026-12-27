---
status: accepted
date: 2026-12-28
---

# Record the hook events `integrate` registers, so a refresh can add new ones

`dashpot integrate --installed` is the documented upgrade command, and
[ADR 0111](0111-integrate-several-harnesses-and-every-integrated-one-in-one-command.md)
has it refresh a harness only when every one of Dashpot's hooks is registered.
A release that subscribes another event therefore made every earlier
installation partial: `--installed` left it unchanged, exited 0, and the new
state went unobserved until the person ran `dashpot integrate <harness>`.
[#731](https://github.com/ned2/dashpot/pull/731) and
[#743](https://github.com/ned2/dashpot/pull/743) each did so
([#746](https://github.com/ned2/dashpot/issues/746)).

ADR 0111 accepted that because an event can also be missing where a person
removed it, and the hooks file alone cannot say which.

## Decision

**`integrate` records the subscriptions it registers.** For a harness whose
hooks are in its own hooks file, Codex and Claude Code, it writes
`.dashpot-hooks.json` in the configuration directory, beside that file, naming
every subscription as `--status` spells it. OpenCode needs none: its plugin
registers every event at once.

**A missing event is new when everything recorded is still there.** A harness
that lacks some of this release's subscriptions is:

- **integrated**, when the hooks file still registers every subscription in the
  record. What it lacks is what this release adds. `--installed` adds it, and
  `--status` reports a hook update, naming the events.
- **partial**, when any recorded subscription is gone, or there is no readable
  record. `--installed` leaves it unchanged and reports it, as before, and
  the report names every event it lacks, new ones included.

**The record follows the hooks.** It is written once the hooks file is, so
hooks that could not be written are never recorded. A harness whose hooks are
current but unrecorded gains the record at its next `integrate` or
`--installed`. `--remove` deletes the record after the hooks. A record that
cannot be written, as in a read-only configuration directory, is reported
beside the hooks and neither refuses the installation nor leaves it
incomplete, so it is not among the destinations
[ADR 0110](0110-check-every-integrate-destination-before-writing-and-carry-on-past-a-failed-write.md)
checks: the hooks work without it.

**An older release keeps what a newer one recorded.** Refreshing with an
earlier Dashpot leaves the handlers of an event it does not know, and so
keeps that event in the record too. Otherwise the next upgrade would restore
one the person had removed. That harness is partial again at each release that
adds an event, until `integrate` runs from one that knows the removed event.
For an event it does know, it replaces both the
handlers and the recorded matchers with its own.

**An installation from before the record behaves as it did.** Lacking an event,
it is partial, and `dashpot integrate <harness>` completes and records it.

This amends ADR 0111's definition of an integrated harness, and its consequence
that a release subscribing another event leaves every earlier installation for
its own `integrate`. That now holds only without a record, or where a recorded
event is gone. `--installed` still never widens an opt-in: it adds an event
only where the person has kept every hook Dashpot registered, as it already
adds a new bundled skill.

## Considered options

- **List in the code which events each release subscribed.** Rejected. A hooks
  file with exactly an earlier release's events may be that release's, or a
  current one with the newest events removed, so it would restore what a person
  took out.
- **Mark each handler in the hooks file.** Rejected. Codex approves a hook's
  exact definition, so a marker would make every user approve every hook again,
  and handlers that are present say nothing of one that is missing.
- **Record the events in the Issue-work skill's manifest.** Rejected. Codex
  reads skills from `~/.agents`, whatever `CODEX_HOME` names, so one copy can
  serve several hooks files.
- **Keep the record in Dashpot's state directory.** Rejected. It would need a
  key for each configuration directory, and would not follow one that is moved
  or copied.
- **Have `--installed` complete every partial harness.** Rejected, as in
  ADR 0111: it would undo a removal the person had begun.

## Consequences

- The first release must write the record for the second to use it.
- A person who removes one of Dashpot's hooks by hand keeps it removed across
  upgrades, and is told at each one that the harness is partial.
- `--installed` can still restore a removed hook when the record is behind the
  hooks file: its last write failed, which is reported; the hooks file is
  shared between machines but the record is not; or an older release that
  subscribes fewer matchers of the same event has run since.
- A release that stops subscribing an event must also drop it from the hooks
  file and the record, or the record keeps it as a newer release's.
- Someone who shares a configuration directory between machines through a
  dotfiles manager sees one more file there. Leaving it out is safe: without
  the record, a harness behaves as it did before.
- Codex skips an added hook until the person approves it, and `--installed`
  names it ([ADR 0175](0175-ask-codex-whether-it-runs-the-registered-hooks.md)).
