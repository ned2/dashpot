---
status: research
date: 2026-12-28
---

# Whether Codex's status line shows which terminal displays a session

The spike for [Issue #776](https://github.com/ned2/dashpot/issues/776), after
the [#770 spike](shared-server-session-terminal-spike.md#codex) rejected the
terminal title. Codex can also show the whole thread id in the status line under
its composer. This spike reads that line from the pane with `tmux capture-pane`
and asks whether it says which tmux pane shows a conversation hosted by Codex's
managed daemon, at **codex-cli 0.180.0** and **tmux 3.8a** on Linux.

The rule is #770's: a wrong pane is worse than none. Nothing in `src/` changed.

Each answer is marked:

- **measured**: the retained trace shows it, and its verifier checks it. A table
  cell is measured unless the text says otherwise;
- **source**: read from
  [`rust-v0.180.0`](https://github.com/openai/codex/tree/rust-v0.180.0) under
  `codex-rs/tui/src/`;
- **inference**: concluded from those, not observed.

## Answer

**The status line does not meet the rule, though it comes close.** With
`thread-id` first in the line the client actually draws, it named no wrong pane
at rest, whatever was put on the screen. Three things count against it:

- **It is silent at every approval prompt**, which is when `Enter` is most
  useful. Codex takes the line off the screen there, so no reader of the screen
  can do better.
- **It depends on the layout of Codex's screen**, which is not a contract and
  which any release may change.
- **When one client takes a terminal over from another, the old client's id
  stays readable until the new one draws.** That took 5 to 24 ms when a stopped
  client came back on an idle machine, and about 280 ms when a new one started.
  With the client held back by the scheduler it took up to 4.5 seconds, and it
  has no upper limit (inference). No check tried or found here that only reads
  closes it for a reader that looks once (inference); one
  [possible check](#a-check-not-tried) was not tried.

The gap appeared only when the program that passed the terminal on wrote nothing
itself. A stand-in did that:
[`handover.py`](../../scripts/experiments/codex-776/handover.py). In all 65
handovers through an interactive `bash`, 40 on an idle machine and 25 on a loaded
one, this reader saw no wrong id (measured). That is where the shell's text
happened to land, not something `bash` or Codex guarantees (inference).

| | Leave it unsupported | The tmux hook on the title (#770) | The status line |
| --- | --- | --- | --- |
| Wrong pane at rest | None | None, but for the full-screen agents overview | None, if `thread-id` is first in the line the client draws. In another place, a [conversation's name](#the-setting) can take its place |
| Wrong pane as clients change | None | Seen when a client was killed just as its title changed and a stopped one came back, and **it stays** until the title next changes. Run only with the silent stand-in, never through a shell, and [asked only three seconds later](#the-hooks-race) | **For a moment**, when a client takes over a terminal from the same silent stand-in. Not seen through a shell |
| Right pane refused | Always | A stopped client brought back after another ran there, and a conversation reopened where its client was killed (#770), until the title changes | **At every approval prompt**, picker and overview, and with a side conversation |
| What the person sets up | Nothing | Codex's title and a hook in `tmux.conf` | Codex's status line, with `thread-id` first |
| What it depends on | Nothing | The title's last part | The layout of Codex's screen |

**Recommendation: leave Codex unsupported** until it can say which client shows
a thread. The status line would leave `Enter` doing nothing for the sessions that
wait for an approval, and would have to be checked against the screen of each
Codex release. The gap comes third: it is short and was not seen through a shell,
but it does break the rule as written. The hook answers during an approval, but
breaks the rule too, needs two settings, and its wrong answer stays.

If the operator would accept a rule of "never wrong at rest", the choice between
the two is closer. The status line needs one setting instead of two, changes
nothing in tmux, and corrects itself; the hook answers during an approval. The
two could be combined, naming a pane only when both agree or the footer is
absent, but that was not built or measured.

## The locator

With this in `config.toml`, the first thing under the composer is the id:

```toml
[tui]
status_line = ["thread-id", "model-with-reasoning"]
```

[`status_line.py`](../../scripts/experiments/codex-776/status_line.py) names a
pane only when all of these hold:

1. One interactive Codex client is in the foreground of the pane's terminal and
   has not given the terminal to a program of its own.
2. The bottom of the captured screen has the shape of a live composer: a prompt
   row, the cursor in it, a border above and below, then the status line and at
   most one row of hints.
3. The item at the configured place is a whole thread id. No other id on the
   screen counts.
4. The client is the same process, by pid and start time, after the capture.
5. No other pane passes for the same thread.

It never reads Codex's configuration; the caller says what the line holds.

## The gap

A pane keeps what the last client drew. A stopped client that comes back clears
the screen and draws in one update (source, `tui/job_control.rs`, `tui.rs`), so
a leftover lasts until that update. A sampler read one pane over
and over, at a median of 2 to 8 ms a read, while a client showing conversation B
was killed and one showing A took its place. It timed how long B's id was read
from the line with A in front. It applied the locator's checks 2 and 3 and
looked for the client's pid before and after each capture. It did not compare
start times, look for a program the client had given the terminal to, tell
`codex exec` from an interactive client, or ask whether another pane passed too.

| How A takes over | Idle machine | Loaded | Starved | Held back |
| --- | --- | --- | --- | --- |
| Silent: A was stopped and is continued | **17–24 ms** (20 runs) | 53–94 ms (10) | 310–418 ms (5) | 1.7–4.5 s (5) |
| The same, one or both clients inline | 5–12 ms (24) | 21–42 ms (15) | | |
| Silent: A is started | **273–281 ms** (20) | 386–429 ms (10) | 1.1–1.5 s (5) | Not run |
| The same, both inline | 274–279 ms (8) | 374–461 ms (5) | | |
| An interactive shell: A started after B is killed | None (8) | None (5) | | |
| The shell: `fg` after B is killed, also with a tall draft in B or both inline | None (24) | None (15) | | |
| The shell: `fg` after B is stopped | None (8) | None (5) | | |

A time can be off by about one sample either way: A can be in front before the
first sample that finds it there, and the last sample that read B's id ends after
its capture. For the same reason "none" means none that lasted longer than a
sample. The longest sample was 30 ms, but for three starved starts, where it was
up to 145 ms (measured).

"Silent" means that a program with no output of its own passed the terminal on,
so the next client met exactly the dead one's screen. "Loaded" shares one core
with three busy loops, "starved" also yields to them, and "held back" lets the
client run only when that core is idle. The last two stand for any reason a
client is slow to draw, such as one whose memory was swapped out while it was
stopped (inference).

- **An interactive shell left no gap in any run.** The shell's notice, prompt
  and `fg` land on the composer or move the cursor out of it, so the reader
  refuses until the next client draws (measured). That is luck in where the text
  falls, not a guarantee.
- **A shell does not protect a careless reader.** One that takes the last id
  near the bottom of the screen was wrong for 284 to 292 ms after a new
  client was started from a shell on the idle machine (measured).
- **The wrong answer did not come back.** In the half second that each run was
  watched after A's id was first read, no sample read B's id again (measured).
  That it stays right after that is inference. The title, by contrast, was still
  wrong 20 seconds later (#770).
- **The wrong pane is the one just left.** It is where B was on screen until its
  client was killed, not some unrelated terminal. The rule still counts it as
  wrong.
- **One client changing conversation leaves no gap.** Through `/resume`, the
  picker and `/new`, no sample read the old id without the old conversation's
  prompt on the screen, or over the new one's, and none read the old id after the
  new one (measured).

### Whether a check closes it

No check tried or found here that only reads closes the gap for a reader that
looks once (inference: these are the ones we thought of).

| Check | Verdict |
| --- | --- |
| The client's pid and start time, before and after | Does not help: the new client is in front throughout the gap |
| A client at least five seconds old | Covers a new client whose gap is under five seconds, as each one here was. No help with a stopped client that comes back, which is old already |
| Two agreeing reads a second apart | Shrinks it only. Refused the stopped client that came back starved; **wrong in 4 of 5** with it held back |
| When the client last came to the foreground | Not recorded by tmux or Linux (inference, from tmux 3.8a's formats and `/proc`). A Dashpot that keeps running could remember when it first saw the client in front, but that is not enough alone: no wait is long enough for a client that has not drawn (inference) |
| tmux's own state, such as the time or count of the pane's output | Does not help: it says that something was written, not by which process (inference) |
| A challenge: widen the pane by a column and wait for a border as wide as the new pane | Never wrong in 25 tries, a stopped client held back among them; not tried on a new client held back. But it writes: it resizes the person's window and leaves tmux's `window-size` option on `manual` for it (by tmux's manual), which the prototype does not undo. And it cannot work where Codex fills the composer with a colour and draws no borders, which it does when it knows the terminal's background (source, `bottom_pane/chat_composer.rs`) |

The prototype itself, asked as soon as A was in front, five times each. "Wrong"
is B's id, and the rest are right unless they say refused:

| | One read | Two reads and the age | The challenge |
| --- | --- | --- | --- |
| A started, idle | **5 wrong** | 5 refused | 5 refused |
| A started, starved | **5 wrong** | 5 refused | 5 refused |
| A continued, idle | 5 right | 5 right | 5 right |
| A continued, starved | **5 wrong** | 5 refused | 5 right |
| A continued, held back | **5 wrong** | **4 wrong**, 1 refused | 4 right, 1 refused |

The two checks in the middle column did different work (measured). All 10
refusals of a new client came from its age. Two reads alone were not tried on a
start. The second read refused the 5 starved clients that came back, and 1 of the
5 held back. The age check costs a refusal of every client in its first five
seconds, and the second read costs a second at every `Enter`. If this is ever
built, the age check is the one that covers a new client, which had the longest
gap on an idle machine. Neither changes the verdict.

### A check not tried

A full-screen client that has come back may give a sign that it has drawn. By
source (`tui/size_monitor.rs`, `tui/job_control.rs`, `tui/alternate_screen.rs`),
a thread in each client started inside tmux asks tmux for its mouse setting,
through a child process, about every two seconds. It does so only while the
client has the alternate screen, which a client gives up when it stops and takes
back in the update that clears and redraws. So a new `tmux` child after `fg` may
show that the redraw has happened (inference). Its limits, by source:

- Taking the screen back asks tmux a question of its own just before the clear,
  as does the client's return from the stop. A reader would have to tell those
  children, a `display-message`, from the monitor's `if-shell`.
- The client counts as having the alternate screen a moment before the clear, so
  even the monitor's child is not proof.
- The reader has to watch for the child at every `Enter`: for up to about two and
  a half seconds to see one, and longer to see a second.
- It says nothing about an inline client, which has no alternate screen.
- A new full-screen client's monitor first asks two seconds after it starts at the
  earliest. The same sign might serve there (inference), but the age check is
  simpler.
- The monitor starts no child when no terminal is attached to the tmux server.

## The cases of the #770 spike

The status line named no pane that showed something else at any of the
33 steps (measured).

| Situation | The status line | The tmux hook |
| --- | --- | --- |
| One terminal; two; while working | Right | Right |
| Before the first prompt | An id that is not yet a stored conversation | Not asked |
| After `/new`, or a choice in the picker | Right | Right |
| After `/resume`, or a choice in the overview, of a conversation another pane shows too | Right in both panes, so none is named | None is named |
| Two terminals on one conversation | Both, so none is named | None is named |
| Approval prompt | **Refused** | Right |
| Agents overview, docked beside the conversation | **Refused**: the screen is split | Right |
| Agents overview, full screen | Refused | Names the conversation it was opened from |
| `/side`, beside the conversation | **Refused** | None |
| `/side`, alone in a narrow pane | The side conversation's own id | None |
| Stopped, exited, killed or terminated client | Refused | Refused |
| `codex resume`'s picker where a client was killed | Refused | Refused |
| A stopped client brought back after a second one there was stopped or killed | Right | None until its title changes |

While `/new` asks where to work, its pane is refused, so another pane on the
same conversation is named alone. That pane is right.

## Forging the footer

Nothing the person, the model or another program put on a screen made the
locator name the other conversation (measured).

| What held another conversation's id | The locator | The last id on the screen |
| --- | --- | --- |
| The model's answer: a copy of the whole footer, as code and as Markdown | Right | Right |
| The same while browsing the transcript | Refused | Right |
| The command in an approval prompt | Refused | No id |
| A draft holding the copy, in panes from 24 rows down to 4 | Right, or refused where the real line does not fit | **Wrong** in low panes |
| The person's external editor, showing the copy | Refused, only because the client has a child in front | No id |
| Another program printing the copy | Refused, only because no client is in front | No id |
| `codex exec` printing the model's copy | Refused | **Wrong** |

Text in the transcript and the composer is indented and cannot reach a border's
full width, and the lowest composer counts. The two "only because" rows show
that the screen alone is not evidence: the look at the processes is needed too.

## How often a right pane is refused

The share of samples that named the right pane, over 1.5 seconds in each state,
at widths of 140, 80, 60 and 40 columns, full screen, full screen with a filled
composer, and inline (`--no-alt-screen`). None was wrong.

| State | Named, in every mode and width |
| --- | --- |
| Idle, a draft, a long draft, tmux copy mode | 100% |
| Working, with or without a draft | 100% |
| Slash menu, file menu, shortcut help | 100% |
| An answer streaming, with or without a draft | 98.5 to 100% |
| **Approval prompt** | **0%** |
| Agents overview; browsing the transcript | 0% |
| History search, model picker, resume picker | 0% |

Each miss while an answer streamed was a frame in which the cursor was outside
the composer (measured). The lowest shares were 267 of 271 samples with a draft
in a filled composer, and 542 of 548 inline, both at 40 columns.

An approval prompt replaces the status line, so no reader of the screen can do
better there.

## The setting

- **Not configured.** Codex's default line has no id, and an empty list draws no
  line. Both are refused (measured). A client reads the file when it starts, so
  adding the setting does nothing for one already running (measured).
- **Only first place is safe.** Codex leaves out an item that has no value. With
  `["thread-name", "thread-id", "pull-request-number"]` and no pull request, a
  conversation named `x · <another id>` put that id where the reader looked, and
  it named the **wrong** conversation even though it knew the list (measured).
- **At the end the id is lost sooner.** At 40 columns a line with the id last
  broke inside the id and was refused (measured).
- **The file does not say what a client draws.** `-c tui.status_line=…` and
  `/statusline` change one client and not the file. A reader that trusted the
  file was **wrong** for both, when the line now began with a conversation named
  as another's id (measured).
- **One hole is left in first place.** While a new client starts, before its
  thread exists, the id is left out and the second item stands first. A project
  directory named as a thread id was read as the id for 11 to 16 ms in each of
  eight starts (measured). `["thread-id"]` alone, or a second item that cannot be
  an id, avoids it (inference).

So a reader should not work the position out. It should require `thread-id`
first, look only there, and document that. Someone who puts a name there instead
and names a conversation as another's id would still mislead it; that takes both.

## The hook's race

#770 left as an inference that its tmux hook could record the wrong writer.
Here a stopped client came back as soon as the second one, just after setting its
title, was killed (measured). The terminal passed between them through the same
silent stand-in as in [the gap](#the-gap). The race was never run through a
shell.

| The second client was killed | The hook's answer three seconds later |
| --- | --- |
| At once | **Wrong in 5 of 5** |
| 25, 50 or 100 ms later | Named no pane in 15 of 15 |

The hook was asked only then, so an answer that was wrong for a moment and then
corrected was not looked for. By source nothing corrects the record until the
title next changes. The status line was right in every one of these panes at
that moment (measured).

When the killed client was replaced by a new one, instead of a stopped one, the
hook was not wrong (3 runs, measured), since the new client wrote a title of its
own. That is weak evidence. In those runs the stand-in kept both clients in its
own process group, so the writer the hook recorded was the stand-in, the same for
both, and the record could not have told them apart.

25 ms is probably not a safe limit (inference): on a busier machine, runs that
were not retained were wrong at 25 and 50 ms too.

## Prior art

Three tools read this line with `capture-pane`. Their code was read for ideas,
not run or copied.

- [Ovis](https://github.com/ovis-sh/ovis) (`apps/host/agents/codex/codex-display.ts`
  at `893e20be`) finds the composer first and the rows under it, refuses a split
  screen, and compares the client's pid and start time before and after.
- [botmux](https://github.com/deepcoldy/botmux)
  (`src/services/codex-terminal-session.ts` at `ef161e94`) takes an id only at the
  start of an item, so that a path holding one does not count.
- [tmux-rc](https://github.com/querystory/tmux-rc) (`openbus/expunge.py` at
  `c053dfb1`) reads the order from the person's configuration and takes the item
  at that place, "never just any UUID-shaped one".

None of the files read deals with the gap or with a line that differs from the
file. A wrong answer costs those tools less than it would `Enter` (inference).

## What upstream support would change this

What #770 [asked for](shared-server-session-terminal-spike.md#what-upstream-support-would-change-this)
still holds. A status item with the client's own pid beside the thread id would
also close the gap, since the reader could compare it with the client in front.
[openai/codex#58431](https://github.com/openai/codex/issues/58431) and
[openai/codex#60625](https://github.com/openai/codex/issues/60625) were open on
2026-12-28.

## Not measured

- macOS, and Codex installed by npm, whose client runs under a Node launcher.
- Any other Codex release. The layout is not a contract.
- A nested tmux, a terminal over SSH, and a real login or model.
- Voice mode, a sub-agent's view, and a prompt from an MCP server.
- Shells other than a `bash` with no start-up files, and other programs that hand
  a terminal between clients.
- A client whose memory was really swapped out. Only its CPU was held back.
- Reading many panes at once on a busy tmux server.
- [Codex's own question to tmux](#a-check-not-tried) as a sign that it has drawn.
- Two reads without the age check on a new client, and any check on a new client
  held back.
- The hook's race through a shell, and what the hook says in the first three
  seconds.

## Reproduce

The run needs Node (the retained one used v26.14.0), Python 3.13, tmux,
`taskset`, `chrt` and the pinned binary. Run it detached, from outside any
harness:

```bash
setsid -f sh -c 'node scripts/experiments/codex-776/run.mjs ~/.codex/packages/standalone/releases/0.180.0-x86_64-unknown-linux-musl/bin/codex > codex.log 2>&1'
node scripts/experiments/codex-776/verify.mjs /var/tmp/dashpot-codex-776-SUFFIX/trace.jsonl
```

It prints its fixture root and takes about 50 minutes. Every Codex process runs
in a pane of a tmux server whose socket is inside the fixture, with its own home
and configuration, a loopback model, the updater off and no credentials.
`verify.mjs --summary` prints the numbers in the tables above.

In the retained run two panes had to be set up again, because a client drew
nothing for a minute as it started. Nothing had been measured in them, and the
cause was not found.

| Evidence | Value |
| --- | --- |
| Codex | `codex-cli 0.180.0`, the musl standalone release, SHA-256 `046cfe6da4cb02263537141873d63f8a7b457062aabc4a47d99a08c37ccec51b` |
| Trace | [`issue-776-codex-trace.jsonl`](measurements/issue-776-codex-trace.jsonl), 706 records, SHA-256 `41026d98ccded8b7dade21359dc7e979299c8dccd07582e273c1d22a1d5f0846` |
