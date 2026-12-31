---
status: accepted
date: 2027-01-01
---

# Do not run the Claude Code pilot of root-session Workers

[ADR 0124](0124-keep-sub-agent-workers-and-qualify-root-session-workers-per-harness.md)
keeps every Worker a background Sub-agent of its Lead. It also authorised one
pilot, on Claude Code, of Workers that are root Agent Sessions of their own,
started with `claude --bg`, and fixed what the pilot had to pass.
[#533](https://github.com/ned2/dashpot/issues/533) held the plan. The pilot
never ran.

Its main reason was a Worker that goes on when its Lead's terminal closes. ADR
0124 asked for a cheaper route to the same end to be measured too: a Lead that
is itself a `claude --bg` session, with ordinary sub-agent Workers. Such a Lead
runs under Claude Code's supervisor and needs no terminal.

[#937](https://github.com/ned2/dashpot/issues/937) measured that route on Claude
Code 2.1.358
([harness reference](../agent-harness-server-client-reference.md#background-leads-and-their-sub-agents-at-21358)).
A `--bg` Lead whose own turn had ended, with no client attached, kept its
process for the 75 minutes its Sub-agent worked, while an idle session beside it
was retired after 61. The Sub-agent's end woke the Lead. When the Lead's process
was killed, the supervisor started the session again and the same Sub-agent went
on, without the result of the command it had been running.

## Decision

The maintainer decided on #533 (2027-01-01) that **the pilot is not run.** A
`claude --bg` Lead already gives sub-agent Workers what the pilot was mainly
for, with no second kind of Worker and no Dashpot change.

**The rest of ADR 0124 stands.** Workers are Sub-agents on every harness, and the
Codex, OpenCode and any-harness triggers in its table are unchanged. For Claude
Code, the trigger "the pilot below passes" is replaced by the one below.

**What would reopen it:** a real Arc that needs its Workers to go on after their
Lead's session is stopped or removed. #533 can then be reopened, and the run
sheet in its comments still applies.

## Limits of the evidence

- **Each case ran once,** with a loopback model in place of a real one, one
  Sub-agent to a Lead, and permission prompts bypassed.
- **Not measured:**
  - a real model leading an Arc this way;
  - several Workers to a Lead;
  - how often a `--bg` Lead waits on a permission prompt;
  - a client that attaches and leaves while a Sub-agent works;
  - a supervisor that ends or is updated meanwhile;
  - a machine that sleeps.
- **The Workers still depend on the Lead's session.** `claude stop` or
  `claude rm` on the Lead stops them, measured on
  [2.1.287](../spikes/claude-code-worker-mechanics-spike.md#7-interruption-and-session-end-or-delete)
  and again on 2.1.358. A root-session Worker is a session of its own, so
  stopping its Lead should not stop it. That is not measured.

## Considered options

- **Run the pilot anyway.** Rejected: it takes two real Issues and may need a
  person to answer prompts, and a pass would leave the execute-issues skill with
  two shapes of Worker to keep, for a gain a `--bg` Lead already gives.

## Consequences

- What ADR 0124 left to the pilot or to an ADR adopting its result stays
  undecided, and nothing is planned for it: the Lead link, a root-session
  Worker's credentials and permission posture, what happens when its Lead ends
  first, teardown authority, the vocabulary, reviewers as root sessions, and
  `work workers` and `work wait`.
- Whether a real model in a `--bg` Worker commits without asking and stays in its
  Worktree, and how often `auto` stops for a person, stay unmeasured.
- The [Lead and Worker design](../proposals/lead-worker-design.md) is superseded
  by ADR 0124 and this ADR, and kept as evidence.
- Amends
  [ADR 0124](0124-keep-sub-agent-workers-and-qualify-root-session-workers-per-harness.md).
