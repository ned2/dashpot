---
status: accepted
date: 2027-01-02
---

# Run one language server from the dashboard, and see it end

The Code Map of the dashboard showed the imports of a checkout and what each file
defines, and named a command for the rest
([ADR 0298](0298-give-the-code-map-a-peer-screen-of-its-own.md)). To map a function it
has to ask a language server ([#1019](https://github.com/ned2/dashpot/issues/1019)).
That is a process which works in the checkout, holds hundreds of megabytes, and does
not end by itself while Dashpot runs. `dashpot map` has one for as long as a person
looks at a map. The dashboard stays open all day, on Worktrees that come and go.

## Decision

**It starts as the first function is gone into,** and not with the screen or with the
imports. Which server may run is decided as `dashpot map` decides it
([ADR 0297](0297-trust-a-repository-before-running-its-own-programs.md)). The dashboard
asks nothing: where only the Repository's own server could answer, the map stays where
it is and says the whole `dashpot trust add` command. Once that is given in a terminal,
the next `Enter` goes in.

**There is never more than one.** The map's one `LinkReader` has it
([ADR 0304](0304-hold-one-language-server-while-a-map-is-open.md)). No other checkout
is mapped before the server of the one before has ended.

**Each way of stopping it returns once it has ended,** with what it started, also while
it is starting or answering. It is stopped:

- when another checkout is mapped;
- when Dashpot ends, by `q`, by an interrupt or a request to end, or because its
  terminal went away. The dashboard now closes on `SIGINT`, `SIGTERM` and `SIGHUP` as it
  does on `q`, and its status is 128 and the signal's number;
- before a Cleanup removes its Worktree;
- when the checkout is found to be gone, whatever removed it; and
- when nothing was asked of it for ten minutes.

If Dashpot is killed outright, nothing can stop the server. Its input then closes, on
which ty and basedpyright end. One that hangs and no longer reads its input would stay,
and has to be ended by hand.

**An idle server is stopped after ten minutes.** ty held from 80 to 600 MB in checkouts
of 600 files and more, by how much had been asked, and basedpyright 530 MB in a smaller
one. What was read stays, so the map, its history and the selection are as they were,
and the next question starts a server again. In a checkout of 300,000 lines that took
from half a second to six seconds more, which is little after ten minutes and much after
one. The widget has the rule, so `dashpot map` has it too.

**A Cleanup stops only the server in the Worktree that it removes,** once the person has
confirmed, every check has passed, and the next step is `git worktree remove`. A Cleanup
that is cancelled or refused before that leaves it alone. None starts there until Git
is done. `perform_cleanup` and `remove_finished_worktrees` take a `vacated` context for
this, so the Cleanup knows nothing of maps. If Git itself refuses, the next question
starts a server again. The map stays as it was last read, and says that a Cleanup
removed its checkout.

**The check for processes inside a Worktree still leaves out Dashpot's own**
([ADR 0104](0104-block-worktree-removal-while-a-process-runs-inside-it.md)). The check
exists so that no process loses the directory it works in. Of Dashpot's own, the Git
commands of an observation end by themselves, and the language server is now stopped
before the directory goes. Counting it would refuse a person's Cleanup because of a map
they once opened, and have them look for a process that the dashboard can end itself.
A Cleanup from another terminal does count it, by its name and process ID, as it cannot
stop it in an orderly way. It may be ended as the refusal says: the map starts another
when it is next asked.

**Nothing of the map runs while another screen is shown,** but for what a person asked
for before they left. Reading ahead stops there, and under a temporary screen, and goes
on as the map is shown again.

**`--goto` reaches the dashboard's map** from when it was first shown. A place switches
to the Code Map from another Peer Screen. Where a temporary screen is open, such as a
Cleanup to confirm, the place is refused with that reason, since what a person is
deciding there must not vanish. As with several maps in terminals, the one used last
answers.

## Considered and rejected

- **Stopping the server each time the screen is left.** People go to and fro between
  the map and the Worktrees, and each return would wait for a start.
- **Keeping it until Dashpot ends.** A glance at one function would hold its memory for
  the day.
- **Stopping it in the preview of a Cleanup.** Most of its checks come later, and a
  person may cancel.
- **Counting the server as an occupant in the dashboard too.** See above.
- **Tying the server to Dashpot with a signal on the parent's death.** Linux alone has
  it, it follows the thread that started the server and not the process, and the closed
  input already does it.

## Consequences

- An ending by a signal waits for a mutation that is under way, such as a Cleanup, as
  `q` does. Before, the signal ended Dashpot at once and left Git to finish by itself.
- The first question after an edit waits for a new server, as in `dashpot map`. In that
  checkout `r` on a function took one to seven seconds after an edit, as its first map
  did, and reading the imports again under one. Going back to a map read before an edit
  reads nothing, and says that files changed. Going between the screens took a few tenths
  of a second while the server read.
- A dashboard that never maps a function has no process more than before.
