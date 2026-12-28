---
status: amended
date: 2026-09-02
amended-by: 0029-preserve-agent-runs-through-declared-codex-relocation.md, 0053-continue-an-orphaned-agent-run-when-its-session-resumes.md, 0067-observe-conversations-apart-from-the-runtimes-that-serve-them.md, 0075-end-an-orphaned-run-at-its-replacements-session-end.md, 0086-orphan-runs-of-a-stopped-or-restarted-managed-codex-daemon.md, 0164-keep-the-run-of-a-codex-session-resumed-inside-the-settlers-window.md, 0176-tell-a-resumed-codex-session-that-its-agent-run-ended.md, 0187-settle-a-background-claude-code-sessions-end-by-whether-it-starts-again.md, 0205-let-a-refused-session-end-change-nothing-and-an-accepted-one-speak-for-its-process-in-every-store.md
---

# Reconcile the session's Agent Run at SessionEnd

The Work Store is the sole authority for Issue association, and only an
explicit `dashpot work start` or `stop` from inside the session wrote to it.
An Agent Run left open when its Agent Session ended therefore became an
Orphaned Agent Run that a person had to end with `dashpot work stop --session`.
That cost pushed agents toward stopping early, after their own final push,
while delegated sub-agents sharing the same run kept working on the Issue
unobserved ([#89](https://github.com/ned2/dashpot/issues/89)). The guidance
that protects the invariant — any agent working on an Issue shows that
Issue's run — is *hold the binding until the whole engagement is done*, and
that guidance is only safe once a run cannot outlive its session.

Dashpot will end a session's Agent Run when the harness delivers the
session's graceful `SessionEnd`, at the same moment the hook removes the
session's own record:

- The hook publisher ends the Work Store record of the ended session and
  nothing else. The session is matched the way observation joins a run to
  its hook record: by the Agent Session Identity the hook published, or by
  the host process it observed. Every other session's run is untouched.
- The run is looked for at every Worktree of the Repository the session
  ended in, because a session holds one run across them
  ([ADR 0009](0009-hold-one-agent-run-per-session-across-worktrees.md)). A
  session that ends outside any Repository has no Work Store to reconcile.
- The record is removed, as the hook record is, rather than kept as a
  tombstone. The Work Store holds *active* runs; an ended record would be an
  active-looking entry every reader had to skip, and the hook record it
  would be forensically paired with is already gone.
- A Work Store that cannot be read is left for observation to diagnose. The
  hook must never break its harness, so reconciliation never raises.

[ADR 0029](0029-preserve-agent-runs-through-declared-codex-relocation.md)
adds one explicit exception: a Codex Agent Run carrying a Relocation Intent is
preserved before the old client's hook record is removed. The intended target
still has to publish the same Agent Session Identity without another live or
unobservable client before the run moves; without the intent, this decision's
ordinary end remains unchanged.

This is housekeeping of Dashpot's own ignored state by the hook that the
harness invokes for that session, the same class of write as removing the
hook record and pruning stale ones during observation, and so it stays inside
the boundary of
[ADR 0008](0008-let-management-commands-mutate-on-explicit-invocation.md):
it never reassigns Issue work and never ends another session's run.

[ADR 0038](0038-isolate-native-agent-session-identities.md) amends the
process-primary and identity-or-process matching described above. Confirmed
harness-scoped native identity is now required for Issue-work authorization;
process evidence corroborates lifecycle and never unifies named sessions.
Unnamed legacy runs require explicit targeted recovery.

[ADR 0053](0053-continue-an-orphaned-agent-run-when-its-session-resumes.md) amends the fallback below. An
Orphaned Agent Run stays listed as orphaned rather than raising a diagnostic,
and a same-identity resume at the same Worktree continues it once its
previous runtime is proven gone and exclusive to the session.

[ADR 0067](0067-observe-conversations-apart-from-the-runtimes-that-serve-them.md) extends the housekeeping: after reconciling the run, a
`SessionEnd` also removes the session's older hook records elsewhere in its
Repository, but only those naming the Host Process the `SessionEnd` itself
was observed from, both observed, and not newer than it. A shared Codex
process outlives the thread, so a record a Live Relocation left behind would
otherwise read live after the session ended. A `SessionEnd` carrying
`agent_id` is a sub-agent's and ends nothing.

[ADR 0075](0075-end-an-orphaned-run-at-its-replacements-session-end.md)
lets a session's own `SessionEnd` first continue an Orphaned Agent Run it
holds at that Worktree, under ADR 0053's conditions, and then end it, so a
replacement worker stopped before its first turn there ends its
predecessor's run.

[ADR 0086](0086-orphan-runs-of-a-stopped-or-restarted-managed-codex-daemon.md)
defers the end when the `SessionEnd` comes from the managed Codex daemon,
which publishes the same end when it unloads a thread as when it is stopped or
restarted. A settler ends the run only once the daemon is seen still running
10 s later, and otherwise leaves it an Orphaned Agent Run.
[ADR 0164](0164-keep-the-run-of-a-codex-session-resumed-inside-the-settlers-window.md)
keeps the run instead when the session starts again at the run's Worktree
before then.

[ADR 0187](0187-settle-a-background-claude-code-sessions-end-by-whether-it-starts-again.md)
defers the end of a Claude Code `--bg` session too, since its supervisor starts
a terminated session again. A settler ends the run 30 s later unless the
session has started again. That includes the `SessionEnd` of `/clear` in such a
session, which the last consequence below describes.

[ADR 0176](0176-tell-a-resumed-codex-session-that-its-agent-run-ended.md)
leaves a Codex session whose run ended a notice, apart from the Work Store,
which its next turn is told.

[ADR 0205](0205-let-a-refused-session-end-change-nothing-and-an-accepted-one-speak-for-its-process-in-every-store.md)
ends the run only when the hook store accepts the `SessionEnd`. One it refuses,
as stale or as another Host Process's, leaves the run as it is, except where a
replaced worker's end continues its session's orphaned run and ends it (ADR
0075).

## Considered options

- **Keep the run and rely on orphan detection:** rejected; it is the status
  quo whose cost drove agents to stop early.
- **Tombstone the record as `ended`:** rejected, as above. `dashpot work show`
  lists active work, and a tombstone answers no question the hook record's
  absence does not already answer.
- **Reconcile during observation instead of in the hook:** rejected because
  observation cannot tell a gone session from an unobservable one and must
  never treat *cannot observe* as *exited*; only the harness's own
  `SessionEnd` states that the session ended.

## Consequences

- `SessionEnd` is not guaranteed to fire — a killed harness or a dead
  machine delivers none — so Orphaned Agent Run detection and
  `dashpot work stop --session` remain as the fallback. This removes the
  common case, not the concept.
- The Issue work lifecycle in `AGENTS.md` can stop warning that a session
  ending with a run open leaves work for a human, and can tell agents to
  hold the binding until the whole engagement is done.
- A harness event that ends the Agent Session Identity without ending the
  process — Claude Code delivers `SessionEnd` for `/clear` and for `/resume`
  to another session — ends the run too: the session that follows declares
  its own work with `dashpot work start`.
