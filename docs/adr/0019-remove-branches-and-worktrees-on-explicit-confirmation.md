---
status: amended
date: 2026-09-02
amended-by: 0036-keep-cleanup-subjects-fixed-and-fetch-in-previews.md, 0054-finish-a-worktree-with-its-branch-by-default.md, 0066-block-worktree-removal-while-a-sub-agent-is-working.md, 0104-block-worktree-removal-while-a-process-runs-inside-it.md, 0112-let-a-person-remove-a-worktree-despite-the-sub-agents-a-preview-lists.md, 0125-block-removing-a-worktree-that-holds-another-worktree.md, 0129-disclose-what-a-cleanup-gates-on-and-share-one-removability-verdict.md, 0214-remove-finished-worktrees-together-after-one-confirmation.md, 0281-show-and-recheck-where-a-remote-branch-deletion-goes.md, 0282-refuse-a-worktree-removal-while-a-store-it-reads-cannot-be-listed.md, 0283-block-removing-a-worktree-that-holds-a-protected-checkout.md
---

# Remove Branches and Worktrees on explicit confirmation

Amended by [ADR 0036](0036-keep-cleanup-subjects-fixed-and-fetch-in-previews.md): Cleanup dialogs keep their concrete
primary subject fixed and permit explicit Remote Fetch while the preview is idle.
The fetch, observation, and re-inspection finish before confirmation is available.

Amended by [ADR 0054](0054-finish-a-worktree-with-its-branch-by-default.md): the
dashboard discloses a Worktree's ignored content instead of asking for its
acknowledgement, a Worktree preview also offers its Branch at its push remote,
and its local Branch starts selected by default — the Branch at the remote
only at the local Branch's tip; the command line's
`--delete-ignored` gate is unchanged.

Amended by [ADR 0066](0066-block-worktree-removal-while-a-sub-agent-is-working.md):
a live Claude Code sub-agent of an Agent Session in the Repository blocks the
removal of every Worktree of that Repository, since its hooks do not say which
Worktree it works in.

Amended by [ADR 0104](0104-block-worktree-removal-while-a-process-runs-inside-it.md):
a process whose working directory is inside a linked Worktree blocks its
removal. The preview, `dashpot worktree check`, and the re-inspection on
confirmation each read the host's processes again. A scan that could not
cover every visible process is stated beneath a removable Worktree.

Amended by [ADR 0112](0112-let-a-person-remove-a-worktree-despite-the-sub-agents-a-preview-lists.md):
a confirmation may carry a person's acknowledgement of the sub-agents the
preview lists, which lifts their `sub-agent` blockers and nothing else. The
re-inspection on confirmation refuses a different set, and each step up to
the Worktree's removal is preceded by another inspection of its occupants
and processes.

Amended by [ADR 0125](0125-block-removing-a-worktree-that-holds-another-worktree.md):
a Worktree that holds another registered Worktree is refused until that one
is removed or moved out, since an unforced removal deletes it unassessed.
The ignored-content inventory sets `--untracked-files=normal` rather than
following `status.showUntrackedFiles`, and an inventory Git refuses blocks
the removal.

Amended in place for [#539](https://github.com/ned2/dashpot/issues/539):
a named mutation's Git commands get a bound of their own, the Git timeout
raised to at least five minutes, and a command that outlasts its bound is
asked to stop with its whole process group before it is killed.

Amended in place for [#599](https://github.com/ned2/dashpot/issues/599):
`dashpot worktree create`'s `git worktree add` keeps Dashpot's session and
terminal, so on a timeout only `git` is signalled; see
[the add stays interactive](#the-add-of-worktree-create-stays-interactive--2026-10-06).

Amended by [ADR 0129](0129-disclose-what-a-cleanup-gates-on-and-share-one-removability-verdict.md):
the fingerprint covers every fact the preview discloses but named
exclusions, a Branch being rebased or bisected in another Worktree is in
use as Git derives it, every command a preview names is shell-quoted, and
`dashpot worktree check` assesses a Worktree by the preview's own sequence
and protection.

Amended by [ADR 0214](0214-remove-finished-worktrees-together-after-one-confirmation.md):
one confirmation in the dashboard may cover every Finished Worktree of a
Project that its preview lists. Each is still removed as a Cleanup of its own,
inspected again just before.

Amended in place on 2027-01-02 for
[#1027](https://github.com/ned2/dashpot/issues/1027): the push that deletes a
Branch at a remote passes `--no-follow-tags` and `--recurse-submodules=no`. A
person's `push.followTags` made it publish tags they had not selected, and
`push.recurseSubmodules=only` made it delete nothing and still exit 0. The rule
that a Cleanup mutates only the selected targets is unchanged.

Amended by [ADR 0281](0281-show-and-recheck-where-a-remote-branch-deletion-goes.md)
on 2027-01-02: a preview names the Push Destination of a Branch at a remote, a
confirmation is refused when that changed, and the check after `stale info` is
a dry-run push to that destination instead of `git ls-remote`. The command that
recreates a deleted Branch at a remote carries `--no-follow-tags` and
`--recurse-submodules=no` too.

Amended by [ADR 0282](0282-refuse-a-worktree-removal-while-a-store-it-reads-cannot-be-listed.md):
a Work Store or hook store that exists and cannot be listed refuses the
removal, rather than reading as empty.

Amended by [ADR 0283](0283-block-removing-a-worktree-that-holds-a-protected-checkout.md):
a Worktree that holds a protected checkout, such as a Repository Anchor that is
an independent clone in an ignored directory, is refused as `protected` too.

Dashpot reports whether a Branch is integrated
([ADR 0012](0012-observe-branch-integration-by-reachability.md),
[ADR 0017](0017-observe-branch-integration-by-content-when-commits-are-unreachable.md),
[ADR 0018](0018-assess-remote-tracking-branch-integration.md)) and whether a
Worktree could be removed (`dashpot worktree check`), but acting on either
means leaving Dashpot and re-deriving the same checks by hand.
[ADR 0008](0008-let-management-commands-mutate-on-explicit-invocation.md)
left Branch and Worktree removal for a separate product decision. This is
that decision.

Dashpot will delete a local Branch, delete a Branch at a remote, and remove a
linked Worktree when a person selects that concrete target from a preview and
confirms it. It is a named mutation under ADR 0008's boundary, invoked from
the dashboard's `x` key on a Branches or Worktrees row and from the
management commands `dashpot branch delete` and `dashpot worktree remove`,
and it mutates only the targets the person selected:

- **Preview, then confirm.** Every invocation first inspects, read-only, and
  presents each concrete target separately — the local ref, the Branch at
  each remote, the Worktree — with its own integration fact, blockers, and
  consequences. Every target starts unselected; nothing is deleted without a
  selection and a confirmation. Confirmation re-inspects, and when anything
  observed has changed since the preview it performs nothing and presents the
  revised preview instead.
- **Selection is the authority; integration is the gate.** A `⊆` or `≡` fact
  makes a Branch target eligible and explains it; it never chooses. A target
  that is `↑N`, `⊘`, checked out, held by an Agent Session or Agent Run,
  dirty, locked, or unavailable is shown as unavailable with the reason and
  the command a person could run. There is no force path.
- **Local Branch deletion is atomic.** The ref is deleted with
  `git update-ref -d refs/heads/NAME <oid>`, whose old-value check refuses a
  tip that moved after the preview, and the `branch.NAME.*` configuration is
  removed afterwards. `update-ref` does not refuse a Branch that is checked
  out in a Worktree — it deletes it and leaves that Worktree's HEAD dangling
  (verified on Git 2.53) — so the checked-out refusal is Dashpot's own, from
  `git worktree list` at inspection and again at confirmation. The
  Integration Branch is never a target.
- **Remote deletion is leased.** A Branch at a remote is deleted with
  `git push --no-follow-tags --recurse-submodules=no
  --force-with-lease=refs/heads/NAME:<oid> <remote> :refs/heads/NAME`, the
  lease being the Remote-Tracking Branch's tip as of the last Remote Fetch. Git
  rejects the push with `[rejected] (delete) -> NAME (stale info)` both when
  the remote advanced and when the ref is already gone there (verified on Git
  2.53), so the rejection is followed by one `git push --dry-run` to the same
  destination to tell them apart: a ref still present is `refused`, one that
  is gone is `already-absent`, and a remote that does not answer leaves the
  refusal as Git stated it. Where the push destination is the URL fetched
  from, the hint says to press `f`. Only the canonical
  fetch mapping `+refs/heads/*:refs/remotes/<remote>/*` and a remote with
  exactly one effective push URL are supported, so the Remote-Tracking
  Branch whose fact is shown is the ref the push acts on, and Git itself
  drops that Remote-Tracking Branch on a successful delete push. Dashpot
  issues no separate tracking-ref deletion and never fetches; a tracking ref
  that survives an unknown outcome is left for `f`. The remote's Integration
  Branch is never a target. The push runs non-interactively under a named
  mutation's bound, with the person's pre-push hook honoured rather than
  bypassed.
- **Worktree removal is unforced.** `git worktree remove PATH` is run without
  `--force`, so Git refuses modified or untracked files, a lock, or
  submodules, and Dashpot refuses first: a Worktree with an Agent Session,
  an Agent Run, or an unreadable Work Store; the main Worktree; a configured
  Repository Anchor; and the working directory of the Dashpot process
  itself. Unforced removal still deletes ignored content — in this project
  every Worktree's `.venv` and `.dashpot/state`, including its hook store and
  Work Store — so ignored paths are inventoried and must be acknowledged
  explicitly. A detached Worktree is removable only when its HEAD is
  reachable from another local, Remote-Tracking, or tag ref; otherwise the
  preview shows the rescue-Branch command. Unintegrated commits on the
  attached Branch do not block removing the Worktree while the Branch is
  retained; deleting that Branch is a separate target with its own gate,
  and while the Worktree cannot be removed the Branch stays checked out
  there, so it is shown unavailable rather than selectable and refused.
- **Ordering favours the revisable path.** A Worktree is removed before its
  Branch is deleted. A Branch at a remote is deleted before the local ref: a
  lease refusal is the strongest sign that someone is still working there,
  and a revised preview can only be offered while the local ref exists, so a
  refused or unknown remote outcome stops the local deletion. Dashpot never
  fetches on its own, so the preview cannot be revised in the same step: the
  outcome is reported with the local ref retained, and pressing `f` and then
  `x` again offers the revised preview. Operations are not transactional and
  a successful mutation is never rolled back.
- **Every target reports its own outcome.** `deleted`, `already-absent`,
  `refused`, or `unknown` — the last for a timeout or an interrupted remote
  operation that may have succeeded, which Dashpot never retries. Every Git
  command of a confirmed Cleanup, the re-inspection before its steps
  included, runs under a named mutation's bound rather than the Git timeout
  sized for reads: that timeout, raised to at least five minutes
  ([ADR 0014](0014-fetch-remotes-on-explicit-key-press.md)), so a delete
  push through a slow pre-push hook or a removal deleting a large ignored
  `.venv` finishes rather than stopping half-way. A command that outlasts
  the bound is asked to stop, with every helper in its process group, and
  killed only after a short grace, so Git can remove its lock files before
  the outcome is reported `unknown`. A deleted
  target reports its tip OID and the command that recreates it, so the `≡`
  case, whose original commits lose their last named ref, stays recoverable
  until Git prunes them.
- **One mutation per Project at a time.** Cleanup runs off the Textual event
  loop and excludes another cleanup and a Remote Fetch of the same Project,
  since a fetch with prune rewrites `refs/remotes` under a leased push.
  Afterwards the Project's Git state is re-observed the passive way; nothing
  is inferred from the mutation.
- **Which checkout runs Git.** A Branch target mutates at the Repository
  Anchor whose refs supplied the Branch observation, as Remote Fetch does; a
  Worktree target mutates at the Repository its path belongs to.

## Considered options

- **Keep reporting removability and never remove:** rejected because the
  report already computes every gate, and the person then re-derives the
  atomic deletion, the lease, and the checked-out and session checks in a
  shell, where `update-ref -d` and `branch -D` each lack one of them.
- **Delete on the key press, with an undo:** rejected because a remote
  deletion and a removed Worktree's ignored content cannot be undone by
  Dashpot; the preview and confirmation are the undo.
- **`git branch -D` for the local deletion:** it refuses a checked-out Branch
  and removes the Branch configuration, but has no old-value check, so a
  tip that moved between preview and confirmation would be deleted.
  `update-ref -d` with the expected OID is atomic; Dashpot supplies the
  checked-out check and the configuration removal it lacks.
- **Deleting the local ref before the remote:** rejected because a lease
  refusal after the local ref is gone cannot be revised, only reported.
- **Removing the Remote-Tracking Branch after a successful delete push:**
  rejected as redundant; under the canonical mapping Git already removes it,
  and issuing a second deletion would mask a non-canonical mapping.
- **Bulk or automatic deletion of every integrated Branch:** rejected; a
  fact as of the last fetch, without a forge check, is a gate, not an
  authority, and the person selects each target.
- **Forced removal of dirty or locked Worktrees, or stopping an Agent
  Session or Agent Run to free one:** rejected; the reason is shown with the
  command a person could run, and Dashpot runs none of them.
- **Live remote observation before deletion** (`git ls-remote`): rejected
  under [ADR 0005](0005-observe-branches-without-fetching.md); the lease
  answers the same question at the moment it matters. The one dry-run push
  Dashpot runs follows a `stale info` rejection, to name the outcome of a
  push Git has already refused; it observes nothing for the panes and writes
  nothing.
- **A disabled confirm button until the selection is valid:** rejected;
  Textual still lights a disabled button under the mouse and swallows the
  click without a word. The button always answers a press — deleting
  nothing, saying what is missing beneath the list and in a toast, and
  moving focus there — and turns red only once a press would delete.

## Consequences

- ADR 0008's exclusion of Worktree and Branch removal is lifted for this
  decision; its boundary is unchanged. The README's product statement and the
  AGENTS.md orientation name the mutating keys and commands together rather
  than calling `f` the dashboard's one mutation.
- The domain language gains **Remote Branch**, the branch at the remote as
  distinct from its Remote-Tracking Branch, and **Cleanup**, the confirmed
  removal of selected targets.
- Delivery is a PR series on one Issue
  ([#101](https://github.com/ned2/dashpot/issues/101)): read-only inspection
  with the removability assessments split out of `check_worktree`; the local
  management commands with `--dry-run` and JSON; remote deletion on its own;
  the `x` key and its modal; then documentation, the Legend, and fixtures.
  `dashpot worktree check` keeps its report, composed from the split
  assessments.
- The cleanup module calls the Git adapter with structured arguments and
  never executes the command strings `worktree check` renders for people;
  the dashboard injects it the way it injects the fetcher, so a construction
  without one refuses `x`.
- Non-goals: bulk deletion, custom remote-ref mappings, several push
  destinations, forge or open-PR checks, automatic fetching, and atomic
  rollback across filesystem, refs, and network. Each needs its own decision.

## Presentation refinement — 2026-09-12

The dashboard groups each explicit choice with its availability, every blocking
condition, and essential consequences. Repository context and the target name
stay visible; expandable evidence retains full paths, refs, recovery commands,
and remedial commands. Remote comparisons explicitly use last-fetched state.
Content integration does not imply that the original commits are retained by
the Integration Branch. Worktree removal states that its Branch is retained
unless selected separately, and ignored paths include their contents.

One scrollable body holds the preview and keyboard-accessible disclosures; a
compact footer keeps confirmation feedback and actions visible. The separate
ignored-content acknowledgement appears only when Worktree removal is selected
and resets when deselected. If no target is selectable, Close is the only action.
Otherwise an invalid confirmation still explains what is missing and focuses
its control. Every target starts unselected, and a changed preview resets both
selection and acknowledgement. (Since superseded in part: [ADR 0036](0036-keep-cleanup-subjects-fixed-and-fetch-in-previews.md)
retains an unchanged target's selection across a refreshed preview, and
[ADR 0054](0054-finish-a-worktree-with-its-branch-by-default.md) removes the
acknowledgement and selects a Worktree's Branches by default on a first
preview.) These presentation changes preserve the Cleanup
inspection and execution contract above ([#142](https://github.com/ned2/dashpot/issues/142)).

## The add of `worktree create` stays interactive — 2026-10-06

The #539 amendment stops a named mutation's command that outlasts its bound
with its whole process group, which only a command in a session of its own
has: a Cleanup's and a Remote Fetch's Git run non-interactively, with no
stdin and a session each. `dashpot worktree create`
([ADR 0011](0011-prepare-issue-worktrees-by-convention.md)) runs its one
mutating command, `git worktree add`, under the same bound but on the default
runner, in Dashpot's session and process group, so a post-checkout hook, Git
LFS, or a credential helper that `git` starts can still prompt on the
terminal. The operator decided on
[#599](https://github.com/ned2/dashpot/issues/599) to keep it so.

The accepted tradeoff: when the add outlasts its bound, at least five
minutes, only `git` is asked to stop and then killed. Dashpot's own process
group is never signalled, so a helper `git` started may run on, orphaned.
That is accepted as rare. A session of its own would let the timeout stop
the helper, but it has no terminal, so a hook or helper that prompts could
never be answered: the add would fail, or wait out the bound, every time
such a prompt came, rather than once in a while leaving a helper behind.

Considered and rejected: running the add in its own session, group-stopped
on a timeout, for that reason; and giving it a process group of its own
while keeping the terminal, which makes it a background job there, so a
helper that reads the terminal is stopped by `SIGTTIN` and waits out the
bound just the same.
