---
status: accepted
date: 2026-12-30
---

# Ask each harness on PATH for its release

Dashpot is measured on one release of each harness, the one its
[acceptance run](../../README.md#harness-acceptance-runs) last passed on.
`integrate` compared only OpenCode's release with it, so a person on another
Codex or Claude Code was told nothing, and one on a Claude Code older than
2.1.335 was not told that no hook runs there until a Settings Warning is
answered ([#909](https://github.com/ned2/dashpot/issues/909)).

## Decision

**Ask all three.** `integrate` and `--status` run `--version` on the `codex`,
`claude` or `opencode` on PATH, with five seconds to answer. Codex and Claude
Code are asked whether or not a Dashpot hook is registered, since which release
is installed does not depend on it. The all-harness `--status` still gives one
that is not integrated a single line, and does not ask it.

**Report, and refuse nothing.** The line says whether the release is the last
verified one, newer or older, and that a running session may use another. A
harness that is absent, fails, or prints what Dashpot cannot read is reported as
such, and the exit status stays the same. OpenCode v1 is still refused
([ADR 0090](0090-observe-opencode-v2-through-its-own-session-identity-and-event-order.md)).
This decides nothing about which releases are supported.

**Warn of a Claude Code below 2.1.335 while `Interrupt` is registered.** Without
that hook it opens no Settings Warning.

**Ask Codex with a `CODEX_HOME` that cannot exist**, a path below `/dev/null`,
set for that one command. A Codex that refuses to answer so is reported as
unreadable; it is not asked again with the person's own directory.

## What asking runs

Measured with `strace` on Linux, each in a throwaway home without a login:

- `claude --version`, 2.1.358, wrote nothing in the home and opened no socket.
- `codex --version`, 0.180.0, opened no socket, but created helper links under
  `tmp/arg0-linux/` in its configuration directory, and `~/.codex` itself where
  it was missing.
- The same with `CODEX_HOME` below `/dev/null` wrote nothing, warned on stderr,
  and still printed its release with status 0. No other Codex release was tried.

## Considered options

- **Ask Codex in the person's own configuration directory**, as
  [ADR 0175](0175-ask-codex-whether-it-runs-the-registered-hooks.md) must to
  learn of their approvals. Rejected: the release does not depend on the
  directory, and a report should write no more than it needs to.
- **Read the release from the installed files.** Rejected: each installer lays
  them out its own way, and only the program says what runs.

## Consequences

- Amends ADR 0175: `integrate codex` and `--status` now run Codex for its
  release as well as its hooks, and for its release with no hook registered. A
  Codex that hangs can add about seven seconds: the five, and the time it is
  given to stop.
- Amends [ADR 0162](0162-end-a-claude-code-turn-cut-short-only-when-it-is-the-one-running.md):
  Dashpot now reads the Claude Code release. It still subscribes `Interrupt`
  whatever the release, because the hooks are installed once per user while the
  release changes under them.
- The accepted releases have one home, `ACCEPTED_RELEASES` in
  `core/harness_names.py`, which `preflight codex` qualifies too, so moving
  Codex's also needs the qualification
  [ADR 0159](0159-check-a-codex-arc-launch-profile-on-explicit-invocation.md)
  asks for.
