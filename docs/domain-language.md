---
status: living
date: 2027-01-02
---

# Domain language

Dashpot uses the following terms consistently across its interface, code, and
documentation. The _Avoid_ notes distinguish similar concepts; they are usage
guidance rather than a conformance standard.

## Declared work

**Project**:
A durable body of work rooted in exactly one Git Repository. It remains the same
Project across checkout moves, clones, branches, and worktrees.

**Git Repository**:
The single logical Git repository that roots a Project. Its hosting location and
local checkouts may change without changing the Project.
_Avoid_: Repository when referring to a checkout path

**Repository Identity**:
A stable opaque identity for a Git Repository, independent of remote URLs and
local checkouts.

**Issue**:
A declared unit of Project work conforming to Dashpot's source-neutral Issue
model. An Issue may be represented on GitHub or in local Markdown.
_Avoid_: Task, work item

**Issue Profile**:
The source-neutral set of facts every Issue Source must provide for an Issue. A
profile is complete; unavailable source facts are observation failures rather
than ambiguous Issue values.

**Issue Provenance**:
Source-specific evidence identifying the representation from which an Issue was
observed. Provenance does not participate in semantic equivalence.

**GitHub Issue**:
The GitHub Issues representation of an Issue.

**Pull Request**:
A proposal to integrate one head Branch into one base Branch of the
Project's Git Repository, observed from the configured GitHub repository. Its
opaque GitHub node ID is identity; its Pull Request Number is only a compact
Project-local label. Dashpot observes open, closed without merging, and merged
Pull Requests independently of the Project's Issue Source collection. Open
includes drafts and non-drafts. The Closed summary groups closed without
merging and merged Pull Requests; each row and the published model preserve
the distinction. Draft status is independent of lifecycle. Open / Closed
summaries are Project Totals independent of search and lifecycle selection
([ADR 0032](adr/0032-submit-pull-request-queries-to-github-advanced-search.md)).
_Avoid_: Linked Pull Request for a repository-wide Pull Request; Issue for a
Pull Request merely because GitHub shares their number space

**Pull Request Search**:
A person-submitted query evaluated through the configured Issue Source, using
GitHub's advanced semantics for a GitHub Project. Results are Query Pages with
their own ordering, coverage and freshness. A different request cannot inherit
another request's last-good rows.

**Linked Pull Request**:
A pull request GitHub reports as closing a GitHub Issue, shown with the
Issue's engagement facts rather than in its profile. The first twenty are
listed in Pull Request Number order and the count of any beyond them is shown
beside the list. Targeted and page observations deliberately complete the display
subset independently of required Issue Profile relationships; missing auxiliary
observations remain unavailable rather than known empty. A complete Issue
collection that cannot complete one Issue's connection counts all of that
Issue's Linked Pull Requests as unlisted and warns, rather than failing the
collection ([ADR 0139](adr/0139-share-the-local-issue-reader-and-contain-linked-pull-request-completion.md)).
_Avoid_: using this Issue relationship as the repository-wide Pull Request
observation

**Open Blocker**:
An Issue that blocks another and is still open. In a Local Markdown Project
either side of the relationship is enough, the blocked Issue's `blockedBy` or
the blocker's `blocking`, and a blocker that both name is one Open Blocker;
GitHub keeps the two sides in step. A GitHub source reports each blocker's
state beside the Profile with the page's auxiliary facts; a Markdown source
judges each against its own Issues, and a blocker that is not one of them
counts as open, since nothing shows it closed. An Open Blocker is named by
number in the blocked Issue's Repository, by Reference outside it, and by
identity when neither is known.
_Avoid_: dependency, which could mean either direction of the relationship;
blocker for a closed Issue that once blocked

**Ready Issue**:
An open Issue with no Open Blocker, so work on it can start now. Ready is an
Issue lifecycle choice beside Open, Closed and All, never a Pull Request one.
An open Issue that is not Ready waits on its Open Blockers; a closed Issue is
neither.
_Avoid_: unblocked, which GitHub also uses for an Issue whose blockers are all
closed but which may itself be closed

**Local Issue**:
The local Markdown representation of an Issue. A Project has one copy of them,
the files in the Repository's main working tree, which every Worktree reads
whether or not Git tracks them. Where Git can name no main working tree, a
Worktree reads its own
([ADR 0259](adr/0259-read-local-issues-from-the-main-working-tree.md)).
A Local Issue's file keeps no comments and no Linked Pull Requests, so Dashpot
shows each as **not kept**: the Issue Source has no such fact, so nothing was to
be fetched and no value, zero included, is known.
_Avoid_: not fetched or unavailable for a fact the Issue Source does not keep;
they say that a fact it keeps did not arrive

**Issue Source**:
The authoritative representation through which a Project declares its Issues.
A Project has exactly one active Issue Source.

**Pull Request Source**:
Where a Project's Pull Requests are observed. In a Project with a GitHub Issue
Source it is the same GitHub repository. A Project with a Local Markdown Issue
Source has one only where its configuration names a GitHub repository, by durable
id, under `pullRequestSource`; Dashpot never infers one from a Git remote
([ADR 0246](adr/0246-let-a-local-markdown-project-name-the-github-repository-of-its-pull-requests.md)).
_Avoid_: second Issue Source

**Project Identity**:
A stable opaque identity for a Project, independent of repository hosting and
local filesystem location.

**Project Display Label**:
A mutable, human-readable label for a Project. It helps people recognize a
Project but never participates in identity.
_Avoid_: Project name when identity is intended

**Issue Identity**:
A stable opaque identity for an Issue, globally unique within Dashpot's Issue
universe and independent of its Project membership, reference, and location.

**Issue Number**:
A positive Project-local integer used as an Issue's compact human label, such
as `#16`. It may change with Project membership and never participates in Issue
identity.

**Issue Reference**:
A mutable, human-readable shorthand for an Issue, such as `ned2/dashpot#9` or a
local slug.

**Issue Location**:
An actionable, mutable locator for an Issue, such as a GitHub URL or a Markdown
file and line number.

## Observation

**Workspace**:
The named set of Repository Anchors that resolves to the one Project a Dashpot
run observes. It owns no Project configuration or work state and never
participates in Project or Issue identity; anchors resolving to more than one
Project are refused before observation starts.

**Repository Anchor**:
A configured local checkout through which Dashpot locates a Project and asks Git
for its linked worktrees. It does not choose which copy of the Local Issues is
read. An anchor may itself be a linked Worktree; what belongs to the Repository
rather than to one checkout — the main working tree, the Local Issues in it, and
the default Worktree Root beside it — is asked of Git, not read from the
anchor's path. One exception: `git init --separate-git-dir` leaves a Git
directory that does not record its checkout. Unless a person sets
`core.worktree` there, Dashpot knows that checkout's path only when an anchor,
the directory a command runs in, or the Worktree path a command takes names it,
and Git confirms it
([ADR 0233](adr/0233-name-the-checkout-of-a-separate-git-directory-only-from-a-path-dashpot-is-given.md)).

**Worktree**:
A local working tree of a Project's Git Repository, including its main working
tree and any Git-linked working trees.

**Observation Target**:
A Worktree Dashpot discovered and refreshes at runtime. It is observed state,
not persisted Workspace membership or durable identity.

**Branch**:
A named line of development of a Project's Git Repository, observed as a
local ref (`refs/heads/*`) and as any Remote-Tracking Branches of the same
name. Identity is the full refname; a branch name that is only local or only
remote is a fact about the branch, not a different kind of record.

**Remote-Tracking Branch**:
The Repository's local copy of a remote's branch (`refs/remotes/<remote>/*`),
as of the last `git fetch`. Observation reads it and reports its age; only a
Remote Fetch brings it up to date.
_Avoid_: remote branch for the local copy, which may be behind the remote

**Fetch Age**:
How long ago the Repository last fetched, whoever ran the fetch and in whichever
of its checkouts, and so how old its Remote-Tracking Branches may be. It is the
time of the newest `FETCH_HEAD` that names a source other than `.`, the
Repository itself. A fetch that could not reach its remote never makes it newer,
nor does `git fetch .`, though one from another local path does. It is unknown
when Git's records exist but give no time, and the Repository never fetched only
when there is no record. It is not a verification of any one remote
([ADR 0284](adr/0284-date-the-last-fetch-by-the-newest-record-with-content-in-any-checkout.md)).
_Avoid_: never fetched for an unknown time

**Remote Branch**:
A branch as it exists at a remote. Observation never sees it directly: its
Remote-Tracking Branch is the last-fetched copy, and only a Remote Fetch or
the outcome of a leased push says anything about its current state. A
Cleanup target is a Branch at one named remote, never the Remote-Tracking
Branch that stands for it.
_Avoid_: Remote-Tracking Branch for the branch at the remote

**Push Destination**:
The URL a push to a remote goes to, after Git's `pushurl`, `insteadOf` and
`pushInsteadOf`, without any credential in it. It can be another repository
than the one the remote's Remote-Tracking Branches were fetched from, so a
Cleanup shows it for every Branch at a remote, warns where the two URLs
differ, and is refused when either changed since the preview
([ADR 0281](adr/0281-show-and-recheck-where-a-remote-branch-deletion-goes.md)).
_Avoid_: remote for the destination, since a remote can have two

**Remote Fetch**:
A named mutation the dashboard performs, on the `f` key: `git fetch --prune`
of every configured remote, one remote at a time, at the single Repository
Anchor whose refs supplied the Branch observation. It is bounded by the Git
timeout raised to at least five minutes, as every named mutation is,
non-interactive, reported remote by remote — a remote whose fetch timed out
as unknown rather than failed — and followed by a passive re-observation of
that Project's Git state; a refresh never fetches.
The same explicit `f` invocation is available in an idle Cleanup preview at
its captured Repository Anchor. Confirmation waits for post-fetch observation
and re-inspection; fetching never continues into Cleanup.
_Avoid_: refresh for a fetch, or fetch for a refresh

**Cleanup**:
The explicitly confirmed removal of concrete targets a person selected from
a read-only preview: a local Branch, a Branch at one remote, or a linked
Worktree, each with its own gate, outcome, and recovery facts. Integration
makes a Branch target eligible; the selection is the authority. Confirmation
re-inspects and performs nothing when the preview has changed; a successful
mutation is never rolled back, and the Project is re-observed afterwards
([ADR 0019](adr/0019-remove-branches-and-worktrees-on-explicit-confirmation.md)).
Invoked from the dashboard's `x` key on a Branches or Worktrees row and from
the `branch delete` and `worktree remove` commands.
A removal dialog is the dashboard screen that confirms one: the Cleanup
preview on `x`, or the list of Finished Worktrees on `X`.
The dashboard keeps its concrete primary target fixed; optional additional
targets require selection. Its `X` key on a Worktrees row is a Cleanup of the
Project's Finished Worktrees: one preview lists them all selected, one
confirmation covers those left selected, and each is then removed as a Cleanup
of its own ([ADR 0214](adr/0214-remove-finished-worktrees-together-after-one-confirmation.md)). A Worktree Cleanup's targets are the Worktree, its
local Branch, and the same Branch at its push remote — the remote a plain
`git push` of it reaches. On a first preview the local Branch starts
selected, and the Branch at the remote only at the local Branch's tip
([ADR 0054](adr/0054-finish-a-worktree-with-its-branch-by-default.md)). A
Worktree preview cannot authorize Branch-only deletion when its primary
removal is blocked. A Branch is in use, and no Cleanup deletes it, while any
Worktree has it checked out, is rebasing it (including one
`rebase --update-refs` moves), or is bisecting it, as Git itself derives it
([ADR 0129](adr/0129-disclose-what-a-cleanup-gates-on-and-share-one-removability-verdict.md)).
_Avoid_: prune for a Cleanup, which is the Remote Fetch's removal of gone
Remote-Tracking Branches; cleanup for anything observation does

**Sub-agent Override**:
A person's acknowledgement, given to one Cleanup, that none of the
Sub-agents a Worktree preview lists as working works in that Worktree: the
exact set, by session and agent ID, with `--despite-subagents` or the
Cleanup dialog's toggle. It lifts only those `sub-agent` blockers, only while
the processes inside the Worktree were all checked and none was found, and
refuses when the listed set changes before any step. It is recorded in the
Event Log, and no agent gives it
([ADR 0112](adr/0112-let-a-person-remove-a-worktree-despite-the-sub-agents-a-preview-lists.md)).
A Finished Worktree needs none.
_Avoid_: force for it, which lifts every blocker; treating a Worker
Assignment's Worktree as the evidence it stands in for; giving it on a
person's behalf

**Finished Worktree**:
A linked Worktree whose work is known to have landed and which nothing is
known to use: its Branch's own Pull Request merged the Branch's tip into the
Integration Branch, Git finds the work there, nothing but listed Sub-agents
blocks its removal, the processes inside it were all checked, and no Worker is
assigned to it. Every Agent Run record and hook record that could say
otherwise was read. Listed Sub-agents warn a person who removes one, whether
they start before or after the preview, and still block an agent. A condition
that is not known fails, so the verdict is never a guess
([ADR 0213](adr/0213-let-a-person-remove-a-finished-worktree-while-sub-agents-are-listed.md)).
A Worktree the pane marks `⚑` only looks finished: the mark uses what is
already observed, and the Cleanup preview gives the verdict
([ADR 0214](adr/0214-remove-finished-worktrees-together-after-one-confirmation.md)).
_Avoid_: finished for a Worktree whose Branch only reads as integrated, as a
new Branch does; merged or landed Worktree, since a Branch lands and a
Worktree does not; reading it as proof that no Sub-agent works there

**Integration Branch**:
The Branch against which Dashpot observes whether every commit of an observed
Branch ref is reachable: `origin/HEAD`, else the unique local `main` or
`master`. It is selected from local Git facts and never fetched. Integration
is exact commit reachability first; a Branch whose commits are not reachable
is then integrated by content when its squash commit is found there, or when
neither merging it nor replaying it from any of its own commits would change
the Integration Branch's tree. Work it undid after landing is then retained
work, within the limits ADR 0222 lists. A Remote-Tracking Branch's result is
only as fresh as the last Remote Fetch
([ADR 0017](adr/0017-observe-branch-integration-by-content-when-commits-are-unreachable.md),
[ADR 0018](adr/0018-assess-remote-tracking-branch-integration.md),
[ADR 0222](adr/0222-read-a-landed-branch-that-later-undid-work-as-unintegrated.md)).
Patch equivalence is not used, so a cherry-pick remains unintegrated until a
person reviews it. A Branches row's `INTEGRATED` cell summarizes every ref
the row represents — the local Branch and each
same-name Remote-Tracking Branch — integrated only when each ref is, with
known unintegrated work outranking a missing comparison and a missing
comparison outranking integrated refs; it is the prerequisite for
considering a Cleanup, while the Cleanup preview judges each concrete target
on its own
([ADR 0040](adr/0040-summarize-integration-across-a-branch-rows-refs.md)).
_Avoid_: upstream, which is a local Branch's configured synchronization
target and not part of the row's integration scope unless it is one of its
refs

**Comparison Merge**:
A merge of a Branch that Dashpot has Git work out only to compare its tree, when
it asks whether the Branch is integrated by content. It changes no ref, index or
working file, and its objects go to a temporary directory, never to the
Repository
([ADR 0285](adr/0285-write-a-comparison-merges-objects-to-a-temporary-directory.md)).
_Avoid_: trial merge, which is a Lead's check that Branches merge together

**Repository State**:
The observed Git facts of one Project's Repository as one carrier: its
Observation Targets and Branches, with when the Remote-Tracking facts were
last fetched, which Integration Branch reachability compares against, and
which Repository Anchor supplied the Branches. It is observation, never
configuration or identity.

**Diagnostic**:
One line an observation reports beside its data: its source, a stable code, a
severity, and a message a person can act on. A failed refresh reports one
Diagnostic and retains the last good result; a complete refresh may still
carry a warning (a rate limit running low, or Linked Pull Requests it
could only count). A Query Source may also report
Diagnostics about itself rather than any one observation: a GitHub source
warns with `github-rate-limit-low` from the most recent rate limit reading
any of the dashboard's queries received
([ADR 0061](adr/0061-warn-of-a-low-rate-limit-from-the-latest-reading-across-query-sources.md)),
and with `github-rate-limit-paused` while a Rate Limit Pause holds its
queries. A dashboard reports `github-unattended-paused`, an `info` line, while
an Unattended Pause holds its GitHub refreshes. Codes are prefixed by the source
family — a GitHub Issue Source reports `github-authentication`,
`github-permission`, `github-not-found`, `github-repository`,
`github-rate-limit`, `github-rate-limit-low`, `github-rate-limit-paused`,
`github-unattended-paused`, `github-refresh-budget`,
`github-timeout`, `github-network`, `github-pagination`,
`github-malformed-response`, `github-profile` and
`github-linked-pull-requests` — and
are read from the tracker's structured signals before its prose. A Project
whose Issue Source is Local Markdown, and that names no GitHub repository for its
Pull Requests, reports `pull-requests-not-configured`
rather than inferring GitHub hosting from a Git remote
([ADR 0246](adr/0246-let-a-local-markdown-project-name-the-github-repository-of-its-pull-requests.md)). The
dashboard's own failures are Diagnostics too: a failed refresh of one
observation reports `refresh-failed` from `refresh:<kind>:<Project>`, and a
failed Remote Fetch `remote-fetch-failed` from `fetch:<Project>`. A
Diagnostic is the same one while its Project, source and code are, whatever
its message says; that is how its appearing and clearing are recorded as
Runtime Events.

**Refresh Budget**:
The bound on what one refresh of a GitHub observation may fetch before it is
abandoned: a number of requests and a wall-clock duration, each checked
before the next request is sent. An abandoned refresh is a failed refresh,
reported by one `github-refresh-budget` Diagnostic naming what it fetched,
with that observation's last good collection retained; nothing partial is
ever published
([ADR 0002](adr/0002-require-complete-issue-profile-snapshots.md),
[ADR 0021](adr/0021-bound-each-github-refresh-by-a-budget.md),
[ADR 0023](adr/0023-reconcile-github-issues-by-identity-in-bounded-parallel-batches.md)).

**Refresh Period**:
The interval between a dashboard's automatic refreshes of one kind of work;
zero switches it off. A dashboard has two. The local period (default 15
seconds) paces local observation — Worktrees, Branches, Agent Sessions and
Agent Runs — and the queries of a Query Source that costs nothing, such as a
Local Markdown Issue Source. The GitHub period (default 60 seconds) paces a
GitHub Query Source's Query Pages, Project Totals and Resolved Issues, which
spend the account's hourly allowance. A manual refresh (`r`) refreshes both
at once
([ADR 0056](adr/0056-refresh-github-queries-on-their-own-period.md)).
_Avoid_: polling interval, or one refresh period for the whole dashboard

**Rate Limit Pause**:
A stretch after GitHub refused a GraphQL request for its rate limit when no
gateway sharing that rate limit sends another; each request is held,
failing with `github-rate-limit` without reaching GitHub. It lasts until the
reset the latest reading names when that reading showed the points running
low, or otherwise for a backoff that doubles with each refusal in a row. A
manual refresh (`r`) lifts it for one attempt, whose success ends it. Local
observation never pauses. A dashboard's Query Sources share one pause, so one refusal holds
them all; another dashboard, or an agent's `gh`, is not held
([ADR 0065](adr/0065-pause-github-queries-after-a-rate-limit-refusal.md)).
_Avoid_: backoff alone, which is how long one kind of pause lasts; throttling,
which suggests requests are slowed rather than held

**Unattended Pause**:
A stretch when a dashboard's automatic GitHub refreshes send nothing because
nobody attends it: inside tmux, no client is attached to the dashboard's
session; anywhere, no key or mouse event has come for the idle period
(`unattended_seconds`, two hours by default; zero turns that signal off).
Terminal blur alone is not a sign. Any key, a mouse event, focus-in, or a
tmux client reattaching ends it, with a GitHub refresh at once. It is a
hold at the GitHub Refresh Period's timer, not at the gateway, so nothing
fails or goes stale; it is independent of a Rate Limit Pause, which ending it
does not lift. Local observation continues. Only a dashboard with a GitHub
Query Source pauses
([ADR 0068](adr/0068-pause-github-queries-while-the-dashboard-is-unattended.md)).
_Avoid_: idle mode or sleep, which suggest the whole dashboard stops; away,
which names the person rather than the dashboard

**Interruptible Command**:
A `git` or `gh` child an observation or query runs, which the dashboard's
exit may stop rather than wait for: it is held in the registry the thread
running it adopted, and an exit closes that registry and sends every held
child a termination request, to its whole process group when it runs in a
session of its own. An interrupted command is a failed command,
never an answer, so its observation is discarded whole. Every observation
and query command is interruptible; the named mutations — a Remote Fetch, a
Cleanup — opt out and run to completion
([ADR 0049](adr/0049-interrupt-observation-commands-at-dashboard-exit.md)).
A `gh` command is not even asked to stop: it may be renewing a login, so the
exit lets it go and it finishes on its own
([ADR 0224](adr/0224-leave-a-command-that-may-be-renewing-a-gh-login-to-finish.md)).
_Avoid_: cancel for an interruption, which is what a Textual worker does to
work not yet started; kill for the termination request, which lets Git
remove its lock files

**Snapshot Seed**, **Incremental Refresh**, **High-Water Mark**, **Reconciliation**:
Historical complete-inventory mechanisms retired by
[ADR 0033](adr/0033-query-pages-and-independent-issue-resolution.md).
Ordinary observation refreshes Query Pages and relevant Resolved Issues;
explicit export uses bounded one-shot Source Enumeration. Saved seeds do not
supply accepted page data or trigger startup inventory reads.

**Observation Location**:
Where an agent session is executing, such as a branch, Worktree, or working
directory. It is evidence about execution, never Project or Issue identity.
A `cd` inside a tool call is wrong-location evidence for Issue-work
commands, not relocation
([ADR 0009](adr/0009-hold-one-agent-run-per-session-across-worktrees.md)).
Under
[ADR 0067](adr/0067-observe-conversations-apart-from-the-runtimes-that-serve-them.md)
only the harness's designated location evidence (the session-scoped events
its Harness Adapter names; for Codex, a session-scoped `UserPromptSubmit`;
for Claude Code, the `PostToolUse` of `EnterWorktree` or of `ExitWorktree`
with `action: keep`; for OpenCode, a root session's `session.moved`,
decided in [ADR 0090](adr/0090-observe-opencode-v2-through-its-own-session-identity-and-event-order.md)) can carry an Agent Run to a new location, and a
Sub-agent's event never places its parent nor makes its record older. The
session's freshest current hook record (see Session History) still says where
it is; a run left at another Worktree is reported as `work-session-elsewhere`.
_Avoid_: treating tool cwd as the session's location

**Agent Session**:
The lifetime of one harness conversation, such as one Codex thread or Claude
Code conversation. A resumed conversation keeps its Agent Session Identity
even when a new harness process continues it; its Host Process is liveness
evidence, not the definition of the session. `SessionEnd` normally ends the
session's Agent Run; when that run carries a Relocation Intent, it instead ends
the old Codex client while the declared conversation continuation remains
pending. A Claude Code `--bg` session's `SessionEnd` ends its run only once the
session has not started again for 30 s
([ADR 0187](adr/0187-settle-a-background-claude-code-sessions-end-by-whether-it-starts-again.md)). A session is never permanently bound to an Issue; its lifecycle state
(asking, running, waiting, or unknown) and activity age (how long its oldest
open Permission Ask has waited, how long the current turn has run, or how long
it has been idle) are observations of the session itself, taken at turn
boundaries, from a Turn Report, and, for OpenCode and Claude Code, as a
Permission Ask opens and ends.

**Turn Report**:
A harness's word, inside a turn, that a session's own turn is at work, or is
over with no `Stop`. It begins a turn that no prompt announced as it began, such
as one a goal starts or continues, or one that a prompt queued in Claude Code's
terminal starts, and ends only a turn that a report began. It changes
nothing else about the session: not its place, its last event or its Agent Run.
The hook of a Codex follow-up call stored before a turn's first report counts
as one for that turn
([ADR 0226](adr/0226-show-a-turn-no-prompt-announced-as-running-from-the-harnesss-own-report.md),
[ADR 0231](adr/0231-report-only-a-claude-code-turn-its-hooks-did-not-announce.md))

**Permission Ask**:
A tool call waiting for a person to grant or refuse it. While one is open its
session's lifecycle state is **asking**, whether the tool is the session's own
or a Sub-agent's; several open at once read as one. An ask ends when it is
answered, and otherwise at the next boundary of the execution that made it:
the session's own for its own ask, the Sub-agent's for a Sub-agent's. It never
outlives its Host Process. Claude Code does not say who asks, so all of a
session's permission prompts are one ask, which the session's own boundary
leaves open while a Sub-agent is listed. A Codex session at an approval prompt
reads running, since no reliable signal of the answer is in use yet
([ADR 0219](adr/0219-show-an-opencode-session-waiting-on-a-permission-ask-as-asking.md),
[ADR 0223](adr/0223-show-a-claude-code-session-at-a-permission-prompt-as-asking-by-a-mod.md)).
_Avoid_: the state name `waiting` for a session that asks, since that state
means idle between turns; calling OpenCode's `question` tool a Permission Ask

**Agent Run**:
A time-bounded period during one Agent Session when it is explicitly working
on exactly one Issue. Starting, switching, or stopping Issue work begins or
ends Agent Runs without ending or restarting the session. A live Agent
Session holds at most one active Agent Run across the linked Worktrees of one
Git Repository: a session that has moved to another Worktree of the same
Repository and starts work there switches its run rather than adding one
([ADR 0009](adr/0009-hold-one-agent-run-per-session-across-worktrees.md)).
Work that closes several Issues in one Pull Request is still one run, bound to
the primary Issue; the Issues rolled in with it show no Agent Run of their own
([ADR 0254](adr/0254-bind-one-issue-when-one-pull-request-closes-several.md)). A
Codex run can keep its identity and `startedAt` through a sequential resume
only when its old client declared a Relocation Intent and the intended target's
hook evidence completes it
([ADR 0029](adr/0029-preserve-agent-runs-through-declared-codex-relocation.md)),
and through a Live Relocation
([ADR 0067](adr/0067-observe-conversations-apart-from-the-runtimes-that-serve-them.md)),
which also carries a Claude Code run through its worktree tools. A Codex run
also keeps them when the managed daemon unloads its thread and the session
starts again at the run's Worktree before that end is settled, under the
resumed session's Host Process if that is another one
([ADR 0164](adr/0164-keep-the-run-of-a-codex-session-resumed-inside-the-settlers-window.md)).
_Avoid_: Agent Run as a synonym for the whole session; a second run at
another Worktree for a session that has relocated

**Relocation Intent**:
The explicit, temporary destination attached to an active Codex Agent Run by
`work relocate` before its client exits. It preserves the run at its original
Worktree until a hook for the same Agent Session Identity proves a sequential
resume at exactly that linked Worktree; completion moves the Work Store record
without changing its Issue Binding, identity, or `startedAt`. A pending intent
never places the session, creates work, expires by time, or authorizes a fresh
Agent Session. It remains visible until completed, cancelled by the same
session at its origin, or explicitly stopped. A Live Relocation to exactly
its target completes it too, and one to any other Worktree is refused and
reported as `work-relocation-mismatched`
([ADR 0067](adr/0067-observe-conversations-apart-from-the-runtimes-that-serve-them.md)).
_Avoid_: treating a planned path as an Observation Location

**Live Relocation**:
A same-identity live location change: an Agent Session keeps its Agent
Session Identity and Host Process and continues at another Worktree of the
same Git Repository, with no `SessionEnd`, no `SessionStart`, and no
Relocation Intent, as after a controller's Codex `turn/start` with a `cwd`
override or a Claude Code `EnterWorktree` or `ExitWorktree` (`keep`). The hook
publisher carries the session's active Agent Run with it, unchanged, only on
the harness's designated location evidence and under ADR 0067's guards; an
unbound session stays unbound. It is a route beside the sequential
relocation of ADR 0029, not a replacement, and says nothing about who may
trigger the move. Decided in
[ADR 0067](adr/0067-observe-conversations-apart-from-the-runtimes-that-serve-them.md);
Claude Code designates only its worktree tools, so a persistent shell `cd`
places its session without carrying the run
([ADR 0074](adr/0074-carry-a-claude-code-run-only-on-its-worktree-tools.md)).
OpenCode designates a root session's `session.moved`
([ADR 0090](adr/0090-observe-opencode-v2-through-its-own-session-identity-and-event-order.md)),
and the Issue-work skill has a root session make that move itself
([ADR 0094](adr/0094-let-a-root-opencode-session-move-itself-for-issue-work.md)).
_Avoid_: calling a resume in a new process, or a shell `cd`, a Live
Relocation

**Agent Session Identity**:
The stable, opaque identity a harness gives one Agent Session, as its
lifecycle hooks publish it, scoped to that harness. The confirmed pair
`(harness, native session ID)` identifies the session on both visible and
sandboxed process routes. Distinct native identities never become one session
because they share a Host Process. Process evidence corroborates lifecycle and
location; it cannot authorize Issue work without a confirmed native identity
([ADR 0038](adr/0038-isolate-native-agent-session-identities.md)).
_Avoid_: session key, which is the Work Store's record name, and process
identity, which is evidence of Session Liveness

**Harness**:
The coding-agent product hosting an Agent Session: Codex, Claude Code, or
OpenCode. Its last verified release is the one its acceptance run last passed
on. A newer release is expected to work, and a break on one is a bug; an older
one may work, and is not checked
([ADR 0245](adr/0245-expect-newer-harness-releases-to-work.md)). OpenCode v1 is
refused
([ADR 0090](adr/0090-observe-opencode-v2-through-its-own-session-identity-and-event-order.md)).
The closed `Harness` union in `core/harness_names.py` names each one by its identifier
(`codex`, `claude-code`, `opencode`) and `HARNESS_DISPLAY` holds the name a person reads,
so every model, record, and label spells a harness the same way. _Avoid_:
"agent" or "tool" for the harness, a bare string where the union fits, and
"accepted release" or "supported release" for the last verified one.

**Harness Adapter**:
The per-harness contract through which Dashpot identifies an Agent Session
from a command running inside it: which Host Process is the harness itself
(never a sandbox helper), what Agent Session Identity the command can see,
whether its Host Process is exclusive to one session, and which hook events
are its designated location evidence (`locates`,
[ADR 0067](adr/0067-observe-conversations-apart-from-the-runtimes-that-serve-them.md)).
Work Store and observation code speak to the adapters and never to one
harness's internals.

**Harness Integration**:
The opt-in hooks, or for OpenCode the managed plugins, together with the
managed skill copies and agents, that `dashpot integrate` installs for one
harness. A harness is **integrated** when every one of Dashpot's lifecycle
hooks is registered for it, however stale its skills or agents; **partial**
when only some are, or when a managed skill, agent or OpenCode terminal
plugin is left without any; and **not integrated** otherwise. Hooks that are
there but cannot be read do not tell which it is, and are never reported as
**not integrated**. OpenCode's
lifecycle hooks are its server plugin's alone, so an installation without the
terminal plugin is integrated, with an update available
([ADR 0220](adr/0220-find-an-opencode-sessions-pane-by-a-record-its-terminal-client-keeps.md)). A hook event this release adds does not
make a harness partial while every event Dashpot recorded registering there
is still registered
([ADR 0197](adr/0197-record-the-hook-events-integrate-registers.md)).
`dashpot integrate --installed` refreshes only integrated harnesses
([ADR 0111](adr/0111-integrate-several-harnesses-and-every-integrated-one-in-one-command.md)).
Integrated says that the hooks are registered, not that the harness runs
them: Codex skips a hook until the person **approves** its exact definition,
and again whenever the definition, or the hook's position in its file,
changes. `integrate codex` and `--status`
report what Codex says of each hook, and only the person approves one
([ADR 0175](adr/0175-ask-codex-whether-it-runs-the-registered-hooks.md)).
In code, a `HarnessIntegration` describes what one harness's integration
installs and where, and an `IntegrationPresence` says how far it is
installed.
_Avoid_: a bare "integrated" where it could be read as a Branch integrated
into the Integration Branch; say "integrated harness". Trusted, for a hook the
person approved, outside Codex's own field names.

**Publisher Generation**, **Publisher Record**:
A Publisher Generation is one instance of Dashpot's OpenCode plugin, named by
a random value it draws when OpenCode sets the instance up. One OpenCode
server sets up an instance per location it serves, and every live instance
on a Host Process may publish any of its sessions: a generation no longer
owns publication, and OpenCode's own per-session sequence orders it, save
for a Permission Ask and its answer, which have none and keep the order they
were published in. As it is set up, a generation catches up on the turns its
Host Process is already running at its location, publishing each root
session's as a start unless that start is already known
([ADR 0218](adr/0218-catch-up-on-the-turns-opencode-is-running-when-the-plugin-loads.md))
and the session has not moved since the last live instance went. Such a move,
which no instance received, is published first
([ADR 0244](adr/0244-publish-the-move-of-an-opencode-session-that-no-plugin-instance-received.md)).
It publishes as ended each turn known to be running, a root's or a Sub-agent's,
that OpenCode says ended while no instance was live
([ADR 0251](adr/0251-publish-the-end-of-an-opencode-turn-that-no-plugin-instance-received.md)).
It also publishes as answered each Permission Ask known at its location that is
no longer open
([ADR 0219](adr/0219-show-an-opencode-session-waiting-on-a-permission-ask-as-asking.md)). A
Host Process whose last live instance is cleaned up leaves its running
sessions unobserved
([ADR 0090](adr/0090-observe-opencode-v2-through-its-own-session-identity-and-event-order.md)).
The Publisher Record, one per hook store, holds each OpenCode session's
highest accepted sequence, each child session with its root, and the
sessions OpenCode deleted. A generation is neither an Agent Session Identity
nor an Agent Run, and neither corroborates a claim; the record is not a hook
record, and holds no session's lifecycle, only how far each session's
publications have reached.
_Avoid_: incarnation, which is a span of one Host Process holding a session;
plugin session or plugin identity

**Displayed-Session Record**:
What one OpenCode terminal client last reported of its own screen: the session
it displays and that session's root, with the client's pid, start time and PID
namespace. Dashpot's **terminal plugin**, which runs in the client, keeps it in
the machine-local state directory; the **server plugin**, whose instances are
Publisher Generations, runs in the Host Process and has no part in it. It is
evidence of which terminal shows a session only while it is fresh and its
client is in the foreground of that terminal, and `Enter` in the Sessions pane
is its one reader. It is not a hook record, names no Host Process, and says
nothing of whether a session is live
([ADR 0220](adr/0220-find-an-opencode-sessions-pane-by-a-record-its-terminal-client-keeps.md)).
_Avoid_: attached session, current session, or active session, for the session
a client displays; client record

**Host Process**:
The nearest harness process that executes an Agent Session's turns, keyed by
pid and start time: a Claude Code interactive, headless or supervised worker
process, a Codex TUI, `exec`, app-server or daemon process, or the OpenCode
server that runs the session's shells: the shared `opencode serve
--service`, or a `--standalone` client's private server
([ADR 0090](adr/0090-observe-opencode-v2-through-its-own-session-identity-and-event-order.md)). It is the session's liveness and runtime
evidence. An OpenCode Host Process's **mode**, which `integrate opencode
--status` reports beside a confirmed identity, is `shared-service`,
`standalone` (a private `opencode serve --stdio`), or `unknown`; the bundled
skills move a session, and lead Workers, only in `shared-service`
([ADR 0108](adr/0108-keep-opencode-self-move-and-leading-workers-on-the-shared-service.md)). Each span of one Host Process holding a session, begun by
`SessionStart`, is an incarnation; every `SessionStart` begins another,
whether a resume in a new process, a cold resume inside the same daemon, or
a `/clear`. A hook record keeps the start of the latest incarnation its
store saw (`lastSessionStartAt`), so a restart is never taken for a Live
Relocation. One Host Process can serve several Agent Sessions, which never makes them one; the Harness
Adapter says whether it is exclusive to one session. A supervisor, PTY host,
client or terminal attached to a server is not a Host Process and is not recorded
([ADR 0067](adr/0067-observe-conversations-apart-from-the-runtimes-that-serve-them.md)).
Nor is a **shell daemon**, a process a harness keeps to run its shells under,
such as OpenCode's `opencode-pty`, where a PTY host holds one worker: it only
shows that a shell runs in that harness, even after the server that started
it has exited.
_Avoid_: backend, server, runtime, or worker as synonyms without saying which
process is meant; the supervisor as a session's process

**Sub-agent**:
Delegated work a harness runs inside an Agent Session: a Codex sub-agent
thread, a Claude Code sub-agent in its parent's process, or an OpenCode child
session with a `parentID`. A hook event carrying
`agent_id` is child-scoped: Dashpot subscribes to Codex's and Claude Code's
sub-agent boundaries, which add to the parent's live sub-agents and hold the
parent running
([ADR 0016](adr/0016-hold-a-session-running-while-its-sub-agents-work.md)).
A Codex Sub-agent's follow-up turn publishes no `SubagentStart`, so an
accepted `followup_task` or `send_input` call that names the Sub-agent by
thread ID adds it to the live Sub-agents
([ADR 0161](adr/0161-observe-a-codex-sub-agents-follow-up-turn-from-the-call-that-starts-it.md)).
A follow-up addressed by path stays unobserved.
A Claude Code Sub-agent that an API error ends publishes a `StopFailure`
rather than a `SubagentStop`, and that is its stop
([ADR 0162](adr/0162-end-a-claude-code-turn-cut-short-only-when-it-is-the-one-running.md)).
One that arrives after a later turn resumed the Sub-agent stops nothing
([ADR 0192](adr/0192-ignore-a-cut-short-turns-end-once-its-session-has-moved-on.md)).
A Claude Code Sub-agent waiting on background work of its own publishes a
`SubagentStop` too, so it is not a live Sub-agent until the `SubagentStart`
of its resumption
([ADR 0188](adr/0188-leave-a-claude-code-sub-agent-unlisted-while-it-waits-on-its-own-background-work.md)).
A child-scoped event is written to the store of its parent's freshest record,
with that record's location; it never binds, ends, places or moves the
parent, and a Sub-agent's own claim never authorizes Issue work
([ADR 0067](adr/0067-observe-conversations-apart-from-the-runtimes-that-serve-them.md)).
A Claude Code Sub-agent has no claim of its own, only its session's, so a hook
refuses its commands that would change Issue work, as far as it can read them
([ADR 0253](adr/0253-refuse-a-claude-code-sub-agents-issue-work-commands-in-a-hook.md)). A fork is a separate Agent Session, not a Sub-agent.
A Sub-agent can outlive its parent: a session that ends while it lists live
Sub-agents keeps them in an ended record until each one's stop, until their
Host Process is gone, or until a person runs `dashpot work forget-subagents`
([ADR 0095](adr/0095-keep-an-ended-sessions-sub-agents-listed-until-they-stop.md)).
A person can also forget a Sub-agent by name, with `--agent`, whether or not
its session has ended; it is then not a live Sub-agent until a
`SubagentStart`, or the follow-up call that starts a Codex Sub-agent's turn,
lists it again
([ADR 0207](adr/0207-let-a-person-forget-named-sub-agents-of-any-session.md)).
A Sub-agent belongs to the Host Process that runs it, which another Host
Process taking its session on does not end: it stays listed while that
process lives, and its own events never change the Host Process a parent's
record names
([ADR 0107](adr/0107-keep-a-sub-agent-listed-while-the-host-process-that-runs-it-lives.md)).
Nor does its session's move or end, or a fresher record that supersedes the
one listing it, end its listing
([ADR 0230](adr/0230-keep-a-sub-agent-of-another-live-host-process-through-its-sessions-move-end-and-supersession.md)).
One whose Host Process is recorded unreadably is of an **unknown Host
Process**, which is never taken for its session's: no process's exit is
evidence that it ended, while its own stop, or a person, ends its listing
([ADR 0225](adr/0225-keep-a-sub-agent-whose-host-process-is-recorded-unreadably-listed-as-unknown.md)).
So is one listed with no Host Process of its own in a record whose
`sessionProcess` is unreadable, though not in one that names none
([ADR 0234](adr/0234-read-a-sub-agent-as-unknown-where-its-records-own-host-process-is-unreadable.md)),
and every one listed in a record whose `subagentProcesses` is there but is not an
object ([ADR 0262](adr/0262-read-every-sub-agent-as-unknown-where-its-records-host-process-tags-are-unreadable.md)).
Its **parent** is what started it: another Sub-agent, or the session itself.
Claude Code alone reports it where Dashpot reads, in a metadata file, so on
another harness, and until that file is read, a Sub-agent is of **unknown
parentage**, which never means the session started it. A Sub-agent's descendants are those it started
and all that they started. Parentage attributes and explains, and never lifts
a Cleanup blocker
([ADR 0209](adr/0209-count-a-workers-own-sub-agents-as-its-issues-activity.md)).
_Avoid_: child session for a fork; treating a Sub-agent's location as its
parent's Observation Location; treating a session's end as its Sub-agents'
end

**Background Command**:
A shell command an Agent Session's turn leaves running after the turn ends:
a Claude Code `run_in_background` Bash command, a Codex background terminal,
or an OpenCode shell command run with `background: true`. It is neither a
Sub-agent nor a session, and no hook places it. It can outlive its session's
move, `/clear`, end or deletion. Cleanup names it only as a process inside
the Worktree it works in, by pid and command, never by the session that
started it
([ADR 0113](adr/0113-name-a-background-command-by-its-process-and-show-it-on-a-waiting-claude-code-session.md)).
A waiting Claude Code session **waits on** those its latest `Stop` reported
running, since the end of one wakes it with no answer from a person. Its state
is still waiting
([ADR 0227](adr/0227-say-in-activity-that-a-waiting-session-waits-on-its-background-command.md)).
_Avoid_: background task for it, which Claude Code also uses for a
background Sub-agent and for a monitor, a command its `Monitor` tool watches
for events; reading the session its environment names as its
owner

**Conversation Switch**:
A Host Process ending one Agent Session and starting another in its place,
as Claude Code's `/clear`, `/resume` and `/branch` do: a `SessionEnd` whose
`reason` is `clear` or `resume`, then a `SessionStart` whose `source` is
`clear`, `resume` or `fork` for another session id from the same process.
The Sub-agents the first session left working go on under the second, which
takes over their listing
([ADR 0101](adr/0101-move-a-conversation-switchs-sub-agents-to-the-session-that-runs-them.md)).
A compaction keeps its session id and is not a Conversation Switch, and
neither is a Codex `/clear` or `/new`, whose old thread keeps its own
Sub-agents.
_Avoid_: treating a Conversation Switch as one session going on; the
session it starts is another Agent Session, even when `/resume` names one
that ran before

**Lead**:
The Agent Session that runs the bundled `dashpot-execute-issues` skill to
land an Arc of Issues through Workers. It alone holds the Arc's Agent Run
and Issue Binding, declares a Worker Assignment for each Worker it launches,
creates and removes the Issue Worktrees, and merges only when the user grants
it that authority. It stays at the Worktree where it bound while any Worker
runs
([ADR 0092](adr/0092-ship-a-user-invoked-execute-issues-skill-for-every-harness.md),
[ADR 0096](adr/0096-attribute-a-leads-workers-to-their-issues-by-explicit-assignment.md)).
_Avoid_: lead for any Agent Session that merely delegates work;
orchestrator or coordinator

**Worker**:
A background Sub-agent of a Lead that takes one Issue, or several rolled into
one Pull Request, to an open PR in its own Issue Worktree. It shares the Lead's
Agent Session, so it has no Agent Run or Issue Binding of its own and runs no
`work` command. The Worktree it works in is where its commands run, never its Observation Location
([ADR 0092](adr/0092-ship-a-user-invoked-execute-issues-skill-for-every-harness.md)).
Its Lead's Worker Assignment attributes it to its Issue. A Worker stays a
Sub-agent on every harness until an ADR lets a Worker run as its own root
Agent Session on that harness
([ADR 0124](adr/0124-keep-sub-agent-workers-and-qualify-root-session-workers-per-harness.md)).
_Avoid_: worker for a Host Process, such as a Claude Code supervised worker
process; reading a Worker's Issue Worktree as bound to its Issue; Worker,
unqualified, for a root Agent Session a Lead launches, until an ADR rules on
the vocabulary

**Worker Assignment**:
A Lead's explicit declaration, with `dashpot work assign`, that one of its
Workers, named by the harness-native Sub-agent identity its launch returned,
works on an Issue, by Issue Identity, with its commands in a named Worktree.
It is held on the Lead's Agent Run, which it leaves unchanged, and ends with
that run or with `dashpot work unassign`. The Issue counts the Worker's
activity only while the Lead's hook records report the Worker, or a Sub-agent
that descends from it, working
([ADR 0209](adr/0209-count-a-workers-own-sub-agents-as-its-issues-activity.md)),
so an assignment alone lights no Issue. In the Sessions pane it gives the
Worker's row, under its Lead's, for as long as it lasts
([ADR 0252](adr/0252-list-each-assigned-worker-under-its-lead-in-the-sessions-pane.md)).
A working Worker is **asking** while an
open Permission Ask names it or such a descendant. Only an OpenCode ask names
who asks: Claude Code's show on the Lead alone, and Codex's are not observed
([ADR 0249](adr/0249-show-a-worker-that-its-harness-names-as-asking-as-asking.md)).
The Worktree it names is a declaration, never evidence that the Worker is there,
which the row marks with `⇢`
([ADR 0096](adr/0096-attribute-a-leads-workers-to-their-issues-by-explicit-assignment.md)).
An offered removal of that Worktree warns of a Claude Code Worker that is not
listed as working, and nothing is blocked by it
([ADR 0206](adr/0206-warn-of-an-assigned-worker-not-listed-as-working-beside-the-worktree-it-was-sent-to.md)).
It does keep that Worktree from being a Finished Worktree, whether or not the
Worker is listed. A Worker has one assignment at a time. One given several
Issues for one Pull Request is assigned to the primary Issue
([ADR 0254](adr/0254-bind-one-issue-when-one-pull-request-closes-several.md)).
_Avoid_: binding or Agent Run for an assignment; assignment for an Issue's
assignees on its Issue Source; session for a Worker's row; done for a Worker
not listed; inferring an assignment from a Branch, a
Worktree name or a hook `cwd`; reading an assignment as occupancy, drainage or
completion

**Arc**, **Wave**:
An Arc is the set of Issues a Lead lands in one engagement: an epic's
sub-issues, or a list the user gives, usually chosen to unblock a goal. Its
Agent Run is bound to one of them, the epic or the list's critical-path
root. A Wave is every Issue of the Arc whose ungated work can start at once,
dispatched to Workers together
([ADR 0092](adr/0092-ship-a-user-invoked-execute-issues-skill-for-every-harness.md)).
_Avoid_: reading an Arc's other Issues as bound, since the Lead's Issue
Binding names only one of them; sprint or batch

**Arc Ledger**:
The local working record of one Arc, kept by its Lead under
`.dashpot/state/skills/dashpot-execute-issues/` in the checkout where the
Lead bound: a summary other Leads read, the record appended as the Arc
runs, the filled brief template, the Arc's reserved numbers, the Lead's
broadcasts, and a file of reports for each Worker that has no other channel
to the Lead. Each Worker writes only its own file, and the Lead writes the
rest
([ADR 0148](adr/0148-let-workers-write-their-own-arc-ledger-files-and-commit-under-codexs-sandbox.md)).
Nothing in it is published; the Arc's outcomes go to GitHub as PRs, Issues
and comments
([ADR 0147](adr/0147-keep-an-arcs-working-record-in-a-local-arc-ledger.md)).
_Avoid_: record Issue or run records for the ledger; reading it as a private
memory store, or as Dashpot state Dashpot's own code reads

**Session Liveness**:
An observation of whether an Agent Session's recorded Host Process is live,
gone, or unknown. Unknown means the process could not be observed, or that it
is live while nothing observes the session in it, as for the running
sessions of an OpenCode Host Process whose last plugin instance was cleaned
up ([ADR 0080](adr/0080-keep-a-retired-opencode-generations-backend-on-its-sessions.md),
[ADR 0090](adr/0090-observe-opencode-v2-through-its-own-session-identity-and-event-order.md)),
and is never evidence that the session ended. A Host Process is probed only
from the PID namespace it was recorded in; one recorded in another is
unknown ([ADR 0131](adr/0131-judge-session-liveness-in-the-recorded-pid-namespace.md)).

**Session History**:
One Agent Session Identity's readable hook records across every reachable
hook store, freshest first by `lastActivityAt`; of two stamped alike, the
first read leads. A record is *current* while it is live or unknown and no
fresher ended or gone record supersedes it, as one does unless the two name
different Host Processes, or it names none and the other names one
([ADR 0225](adr/0225-keep-a-sub-agent-whose-host-process-is-recorded-unreadably-listed-as-unknown.md)).
The freshest current record places the session and gives its
state; a session with no current record is over
([ADR 0134](adr/0134-place-a-session-by-its-freshest-current-hook-record.md)).
A superseded record still lists the Sub-agents another Host Process runs
([ADR 0230](adr/0230-keep-a-sub-agent-of-another-live-host-process-through-its-sessions-move-end-and-supersession.md)).
_Avoid_: placing a session by its freshest record whatever its outcome, or by
any live record however old

**Orphaned Agent Run**:
An active Work Store record whose Agent Session's recorded Host Process is
gone although no graceful `SessionEnd` ended its run, as after a crash, or
after a managed Codex daemon is stopped or restarted, whose `SessionEnd`
leaves the run in place ([ADR 0086](adr/0086-orphan-runs-of-a-stopped-or-restarted-managed-codex-daemon.md)),
or for the 30 s in which a Claude Code `--bg` session whose worker has ended may
start again ([ADR 0187](adr/0187-settle-a-background-claude-code-sessions-end-by-whether-it-starts-again.md)). It
stays listed, marked orphaned, until its Claude Code session resumes at the
same Worktree and continues it ([ADR 0053](adr/0053-continue-an-orphaned-agent-run-when-its-session-resumes.md)),
until its session, resumed or reloaded on a new Host Process, runs `dashpot
work start` with the run's Issue in the run's Worktree, which reports that it
restarted the run and binds a new run, with a new `startedAt`, in its place
(the recovery of a [Codex](agent-sessions.md#codex-hosting-modes) or an
[OpenCode](agent-sessions.md#opencode-hosting-modes) run), or
until a person ends it with `dashpot work stop --session`; a gone session
without a run is only stale observation state. A run whose relocation is
pending is not orphaned while its old client exits: observation, `work`, and
Cleanup tell an Orphaned Agent Run by one rule
([ADR 0129](adr/0129-disclose-what-a-cleanup-gates-on-and-share-one-removability-verdict.md)).
Orphaned is what a person reads about the run, beside its turn state, which
is then unknown. At each `SessionStart` of a Codex session whose run is
orphaned, a hook tells the agent so and names the `work start` that recovers it
([ADR 0255](adr/0255-tell-a-restarted-codex-session-that-its-agent-run-is-orphaned.md)).
An OpenCode session is told once by each server that takes it up, and a Claude
Code session at its first prompt after it is resumed away from the run's
Worktree
([ADR 0265](adr/0265-tell-opencode-and-claude-code-sessions-that-their-agent-run-is-orphaned.md)).
_Avoid_: interrupted, crashed, or dead run, which claim a cause Dashpot does
not observe; orphaned session for a gone unbound session

**Ended-Run Notice**:
What Dashpot leaves a Codex Agent Session whose end ended its Agent Run, for
the session's next turn to take. Its hook then tells the agent once that the
Issue work ended and that `dashpot work start` starts it again
([ADR 0176](adr/0176-tell-a-resumed-codex-session-that-its-agent-run-ended.md)).
It is kept apart from the Work Store, beneath the Worktree the run was at, and
is neither an Agent Run nor an Issue Binding: nothing lists it. An Orphaned
Agent Run leaves none.
_Avoid_: ended run or tombstone for the notice; suspended or resumable run

**Work Store**:
The versioned, Project-local record of active Agent Runs and any Relocation
Intent or Worker Assignments attached to one. Each record is stored beneath the Worktree its run is
at (`.dashpot/state/`), and the records
at all linked Worktrees of one Git Repository are jointly the sole authority
for which sessions are working on which Issues in that Repository
([ADR 0009](adr/0009-hold-one-agent-run-per-session-across-worktrees.md)).
Independent clones keep distinct Work Stores
([ADR 0003](adr/0003-prefer-project-local-dashpot-state.md)).
_Avoid_: treating one Worktree's records as the whole authority for a session
that may have moved to another Worktree of the same Repository

**Issue Binding**:
A durable association between an Agent Run and an Issue by Issue Identity,
created by an explicit opt-in from the running session and stored in the Work
Store. It survives changes to Project membership, Issue Reference, and Issue
Location and is observed relationship state rather than part of the Issue
entity. An Agent Run has one. When one Pull Request closes several Issues, the
binding names the **primary Issue** and the others are **rolled in**: the Pull
Request names them, and a rolled-in Issue shows no Agent Run of its own
([ADR 0254](adr/0254-bind-one-issue-when-one-pull-request-closes-several.md)).
_Avoid_: secondary binding; reading an Issue without an Agent Run as one nobody
works on

**Issue Hint**:
A mutable Issue Reference used only to establish an Issue Binding at opt-in
time. A hint never becomes identity and must resolve unambiguously within the
observed Project.

**Issue Worktree**:
A linked Worktree `dashpot worktree create` prepared for an Issue, on a new
Branch from a base commit that carries the Project's configuration
([ADR 0011](adr/0011-prepare-issue-worktrees-by-convention.md)). Its
path and Branch name are Issue Hints for people and launchers; only a
`work start` run inside a session there creates an Issue Binding, and one
Issue may have any number of Issue Worktrees.
_Avoid_: "the" Worktree of an Issue; reading a Worktree or Branch as Issue work

**Worktree Root**:
The machine-local directory new Issue Worktrees are created under:
`--worktree-root`, else `DASHPOT_WORKTREE_ROOT`, else the `worktree_root`
setting in machine-local `config.toml`, else the sibling
`<main name>.worktrees/` of the Repository's main working tree, so every
checkout of one Repository shares one default pool
([ADR 0039](adr/0039-anchor-the-default-worktree-root-on-the-main-working-tree.md)).
The `worktree_root` setting, unlike the default, names one directory for
every Repository on the machine.
It is never part of the tracked Project configuration.
_Avoid_: deriving the default from the Worktree the command runs in

## Presentation

**Peer Screen**:
One of Dashpot's three long-lived primary navigation destinations of equal rank:
Dashboard, Issues & Pull Requests, or Code Map. Issue Detail, Legend, Runtime,
Cleanup and the Information Screen are temporary screens over a Peer Screen
rather than peers of it
([ADR 0298](adr/0298-give-the-code-map-a-peer-screen-of-its-own.md)).
_Avoid_: tab; a Peer Screen is a full primary destination, not a pane selector

**Glyph**:
One rendered symbol paired with the fact it stands for and, when the cell
colours it, its light and dark colour. Every pane renders from `Glyph`
values, so a symbol is never separated from its meaning. A symbol has one
meaning wherever it is seen, except the shared Issue and Pull Request state
block, whose colours distinguish its states, the `↑` that the Branches
`INTEGRATED` cell and the Issues header sort marker share, and the `◆` of
fresh totals in the status bar and of a Box that nothing imports, each read on
its own surface
([ADR 0040](adr/0040-summarize-integration-across-a-branch-rows-refs.md)).
The shared agent-activity column (`◈`) uses `▲` asking, `●` running, `◐`
waiting, and `○` unknown. Sessions shows one Agent Session, or on a Worker's
row that Worker; Worktrees and
Branches summarize located Agent Sessions; Issues summarizes explicitly bound Agent Runs and the
Workers assigned to each Issue that their Lead's hooks report working, through
their own Sub-agents too, never a Lead's own state on its Workers' Issues. The
liveliest state wins and an absent aggregate is blank. While Sessions,
Worktrees, or Branches has focus on Dashboard, related-row emphasis follows
only direct accepted relationships within that peer. Sessions links its
observed Worktree and Branch; Worktrees and Branches link checked-out topology
and their directly associated Sessions. Worktree–Branch topology needs no
Session. Shared locations
never recursively expand membership. Joins use Project-scoped paths and Branch
names, opaque Issue Identity, and accepted Agent Run membership, never Issue
Hints or shared backend processes; distinct native Agent Session identities stay
separate. Each pane keeps its cursor across focus changes, and refresh
preserves a surviving cursor key. Unsupported controls and modals clear
emphasis; Issues and Pull Requests are excluded as sources and destinations.
A related row lights its `◈` agent-activity cell with an emphasis background,
blank or not, and bolds its identifying cells (HARNESS and TARGET for Sessions,
PATH for Worktrees, BRANCH for Branches); the rest of the row keeps its own
background, and Glyph colours, activity, and counts are preserved. The pinned
agent-activity column paints no background of its own, so the lit cell stands
alone.
Emphasis never changes destination cursors or scroll positions, submits queries,
or mutates Issue work.

_Avoid_: icon or symbol for the value; the symbol is one field of a Glyph

**Legend**:
The listing of every column and every Glyph the Peer Screens render,
generated from the same column definitions the panes build their tables
from and the same `Glyph` values the cells render, organised by pane and
column, with the keys of every screen after them. The command palette opens it.
`?` opens the Information Screen, which has the part of it that is about one
screen ([ADR 0324](adr/0324-explain-the-screen-that-the-key-is-pressed-on.md)).
Each pane's sections are
its Column Descriptions, one per column whether or not the column renders a
Glyph and whether or not an optional Issue column is currently shown; what
is not a column — the Worktrees pane's actions, the Issue table's choice of
columns, relationship emphasis — has a section of its own
([ADR 0050](adr/0050-describe-every-pane-column-once-for-the-tooltip-and-the-legend.md)).
_Avoid_: help screen; the Legend also lists the keys, but it explains what is
on screen rather than how to use the app; Legend for what `?` opens, which is
the Information Screen

**Column Description**:
What one pane column shows, declared once on the column beside the Glyphs
its cells render, and read by both the column's header tooltip and its
Legend section, so the mouse and the keyboard are told the same thing from
one source
([ADR 0040](adr/0040-summarize-integration-across-a-branch-rows-refs.md),
[ADR 0050](adr/0050-describe-every-pane-column-once-for-the-tooltip-and-the-legend.md)).
It is derived from the read model and the cell, not from the label: it says
what the observed value is, what its absent or unknown value means, which
time an age names, and how fresh the fact is. Every column of every pane
carries one, the list panes' `ListColumn` and the Issue table's
`ColumnSpec` alike, through the `DescribedColumn` protocol.
_Avoid_: tooltip text or Legend note as a separate string; each is a
presentation of the Column Description. A description shared between
columns that show different facts, such as the activity column's located
Agent Sessions and the Issue table's bound Agent Runs

**Key Action**:
An action of the dashboard, or of a map open in a terminal, that a person can press a
key for, named by a stable ID such as `app.refresh`. The ID is a contract with every
settings file, so it is never renamed. Most keys that lead out of a dialog or move
within a list are fixed and belong to no Key Action
([ADR 0217](adr/0217-override-dashboard-keys-one-action-at-a-time.md)).
_Avoid_: binding ID or shortcut name; a binding is one place a Key Action is
offered, and one Key Action can have several

**Key Override**:
The one key the machine-local settings give a Key Action in place of its
built-in key. The key in effect is the override's, or else the built-in one,
and it is the one every surface names.
_Avoid_: keymap; there is no second complete set of keys, only what differs

## Code Map

**Code Map**:
Dashpot's view of how the code of one checkout fits together, asked for with
`dashpot map` or shown on the Peer Screen of that name. It reads the code and what a
language server or an import reader says of it, changes nothing in the checkout, and
needs no Project
([ADR 0270](adr/0270-show-how-a-checkouts-code-fits-together-beside-its-declared-work.md)).
_Avoid_: call graph for the whole; calls are one part of it. The list of
Dashpot's own modules is the module index, not a Code Map

**Symbol**:
One named function, method, property, class or value of a checkout's code, or the
code of a file that is in none of them. A value is a constant, at the top level of
a file, or a field, of a class or its objects. The functions that get, set and delete one
property are one Symbol.
_Avoid_: definition or node; a Symbol is not its place in a picture

**Focus**:
The Symbol a Function Map is drawn around: the innermost one around the line
that was given, or the one a person went into from another map.
_Avoid_: selection, which is the entry of the map that a key acts on; keyboard
focus, which a pane or control has

**Function Map**:
One Focus with the Links in and out of it, and its Overrides. It names what it
does not show and what it could not follow, so finding no use is never said as
there being none.
_Avoid_: unused or dead code for a Focus with no known use

**Place**:
A file of a checkout and a line in it: where a person's editor is to open, or what an
open map is to go to. The Focus is then the innermost Symbol around it
([ADR 0301](adr/0301-open-a-place-in-the-persons-editor-and-let-it-move-an-open-map.md)).
_Avoid_: location or position; selection, which is an entry of the map

**Group**:
Entries of a Function Map shown as one row with how many Symbols it holds, such as
all tests, or the many callers in one file. A person opens and folds it. What is
folded, or hidden by the filter, is always counted, so it is never taken for absent.
_Avoid_: collapsed node; section, which is a side's order and not a row

**Link**:
One Symbol's use of another: it calls it, sets it, reads it, or makes a Mention of
it. Two Symbols have at most one Link each way, of the first of these kinds that
applies. Where all that is known is a Possible Use, the Link is a possible one.
_Avoid_: edge, dependency

**Mention**:
A Link that names a function or class without calling it, as where one is passed
along, kept in a table or used as a type. An import, or a list of exported names,
is not one.
_Avoid_: reference, which for a language server is any place with a name

**Possible Use**:
A place that has the Focus's name where the language server cannot tell what the
name stands for. It is shown as only possible, never as a use that was found and
never left out
([ADR 0302](adr/0302-ask-about-every-place-that-has-a-symbols-name.md)).
_Avoid_: unresolved call, which is one the Focus makes

**Override**:
A method or field that takes the place of one with its name in a base class. A use
through the base class is a Link of the base class's own. One is only possible
where the language server cannot tell what its class builds on.
_Avoid_: implementation

**Trust**:
A person's answer that one Repository's own code may run on their machine, as the
Code Map has it do to ask the project's own language server. It covers every Worktree
and Branch of that Repository, is kept outside it, and can be taken back. It is given
on no other Repository's behalf, a submodule's included
([ADR 0297](adr/0297-trust-a-repository-before-running-its-own-programs.md)).
_Avoid_: trusting a program, a Branch or a Worktree; a harness's own trust of a
directory, which is its own setting

**Import Map**:
Every import between the files of one checkout, which files are tests, and which
files could not be read, so a file is never said to import nothing when it was
only not read. Its picture has layers: each box is above all it imports, except
in a loop, whose boxes share a layer.
_Avoid_: dependency graph; libraries are not in it

**Import Root**:
A directory of a checkout where the absolute imports of some file may start. The
project does not say which these are, so Dashpot guesses them from where the
files are.
_Avoid_: source root; package root, which is a package's own directory

**Box**:
What an Import Map's picture has one place for: a file, or a closed directory
standing for every file below it. Opening a directory gives each thing in it a
Box of its own.
_Avoid_: node; module for a directory

**Doubt**:
What a person must know of one file before trusting what an Import Map shows of it:
it was not read in full, an import of it is drawn on a supposition, or a file with an
imported name was passed over. Each is said of every file it is about, and the map
itself always says that there is one.
_Avoid_: warning or error; nothing failed, and the import may well be right

**Mark**:
A symbol that a picture of the Code Map draws beside a name or around it, such as `◆`
for a file that nothing on the map imports. It is defined once, with a few words for the
Title Row and its full meaning
([ADR 0323](adr/0323-name-the-marks-of-the-code-map-in-a-title-row-and-explain-the-rest-on-one-key.md)).
The Legend shows those of an Import Map as Glyphs, with the same meaning.
_Avoid_: icon; Glyph outside the Legend, as that is of a pane's cell

**Title Row**:
The row on top of every view of the Code Map: the Worktree's name, and at the other end
what the Marks mean, or a message in their place, or what is typed to search or filter.
_Avoid_: header; Strip, which is under the map

**Strip**:
The three rows under every view of the Code Map, over the key bar: at the left where the
selection is, what points to it and what it points to, and at the right how much the
whole map leaves out and doubts, and how many other notes there are. It is always in the
same place, as one row where the terminal is very short, and the Information Screen has
in full what it counts
([ADR 0325](adr/0325-count-what-a-map-leaves-out-and-doubts-in-a-strip-that-never-moves.md)).
_Avoid_: status row or status bar; the status bar is the dashboard's row of Peer Screens

**Information Screen**:
What explains the screen that a person is on, opened with `?` and called "Info" in the key
bar. On the Code Map it has all that is known of the map that is shown: what it leaves
out and doubts, its Marks, and its keys. On every other screen it has that screen's keys,
with those of its dialogs, then the Legend's sections for what the screen shows, and last
what it shares with other screens.
_Avoid_: Legend, which explains every screen at once; help screen

**Outline**:
The Symbols that one file defines, in the order of the file, each class's own under
it. It is how a person goes from a file of an Import Map to a Function Map.
_Avoid_: table of contents; the functions of a file, for the whole, which has classes
and values too

**Changed Symbol**:
A Symbol with lines of its own that differ from those of the commit that a Worktree's
changes are reviewed from, or whose name that commit has not in the file, which makes it
a new one. A line is the innermost Symbol's alone, so a class has not changed because a
method of it did. A deleted Symbol is only counted
([ADR 0308](adr/0308-compare-changed-code-by-name-and-run-no-filter.md)).
_Avoid_: diff or hunk, which are of lines; modified or touched function

## Source queries

**Query Source**:
The configured adapter that observes one Project's Query Pages, Project Totals,
Resolved Issues and Source Enumeration on demand. The dashboard is built from
one Query Source per query it runs; the command line constructs them beside
the collector. The queries of one Project can ask different places: its Issues
from Markdown files and its Pull Requests from GitHub. _Avoid_: treating a Query Source as a collector — it never
publishes a Workspace Snapshot.

**Query Page**:
A bounded ordered observation of complete Issues or Pull Requests matching one
submitted source query and lifecycle constraint. It reports matching count,
continuation coverage and its own observation times. It is never a Project
inventory, even when pagination reaches the end of matches.

**Project Totals**:
An Open / Closed count for all Issues or Pull Requests of the configured
Project, unaffected by query, lifecycle selection or page. Each Query Page
request counts its kind's totals, which keep their own status and times: a
page that fails after its response counted them still lands them fresh
([ADR 0057](adr/0057-observe-project-totals-in-the-query-page-request.md)).

**Resolved Issue**:
The outcome of observing one opaque Issue Identity independently of query
membership: within the Project, outside its configured Repository, not resolved
(missing or inaccessible), or unavailable. Only within-Project resolution carries
a complete Issue Profile; outside-Repository evidence never establishes membership.

**Source Enumeration**:
An explicit complete collection observation for Workspace Snapshot export, bounded
by a Refresh Budget. Complete records on a Query Page do not constitute enumeration.

## Runtime

**Launch Preflight**:
An explicitly requested check of the capabilities an operator's harness
launch profile supplies. Its result is an observation of that profile at
that time, never task authority, an Issue Binding, or evidence that a
resumed Agent Session or a Worker inherited those capabilities. Checks
inside the Agent Session remain authoritative
([ADR 0159](adr/0159-check-a-codex-arc-launch-profile-on-explicit-invocation.md)).
A check that cannot tell is unknown: it does not pass, and says nothing
against the capability
([ADR 0221](adr/0221-never-renew-a-gh-login-in-a-check-that-can-be-stopped.md)).
A warning names a consequence of the profile for the operator to weigh, and
fails nothing
([ADR 0257](adr/0257-warn-when-a-codex-launch-drops-the-users-own-permissions-profile.md)).
_Avoid_: treating a passing preflight as provisioning or permission to act;
reading an unknown login as signed out

**Runtime Event**:
One record of what a Dashpot process did, kept on the machine that did it
([ADR 0058](adr/0058-record-runtime-events-locally-and-send-none.md)). It
comes in two kinds. A span is a timed unit of work — a refresh, an
observation or query within it, a command or GitHub request within that —
with an ID, its parent's ID, a duration and a status; it fails only when its
work could not be done, so a non-zero exit read as an answer is an attribute
of a successful span. A standalone event is something that is not a unit of
work: a process starting or ending, a level change, a hook's or management
command's outcome, an Agent Session changing, a Diagnostic appearing or
clearing, a Rate Limit Pause starting, lapsing or being lifted, an
Unattended Pause starting or ending. Every
Runtime Event names its process by an opaque run ID and kind, and the Agent Session Identity, Project, Worktree and Issue when they
are known; an event a dashboard records about an Agent Session or a
Diagnostic names that subject's instead of its own. It holds identifiers and
measurements, never free text: an error is its code or class, never its
message.
_Avoid_: telemetry, which implies sending data off the machine; log entry or
log line for a Diagnostic, which is shown to a person rather than recorded

**Event Log**:
The append-only files of Runtime Events one checkout keeps under
`.dashpot/state/events/`, split by UTC date, or the machine-local fallback
for a process outside every configured checkout
([ADR 0059](adr/0059-keep-an-append-only-event-log-in-each-checkout.md)).
Hooks and one-shot commands share `events-YYYY-MM-DD.jsonl`; each dashboard
run writes its own file. `dashpot events` reads a Repository's Event Logs
merged by time. Dashpot never deletes, compresses or renames one on its own;
only an explicit command removes its files dated before a day
(`dashpot events remove`).
_Avoid_: telemetry; log for a Diagnostic, or for the Diagnostics box; prune
for removing an Event Log, which is the Remote Fetch's word

**Event Level**:
How much of what a process does its Event Log records: `off` writes
nothing; `standard`, the default, writes process starts and ends, outcomes,
Agent Session and Agent Run changes, Diagnostic transitions, level changes,
every GitHub request span and every failed span; `full` adds every
refresh, observation, query and command span. The `event_level` setting chooses it,
`DASHPOT_EVENT_LEVEL` overrides that, and a running dashboard may change its
own for the rest of the run. Each Runtime Event carries the level it belongs
to, and a count read from the Event Log's files counts only what is always
written at the level in force; a dashboard's in-memory buffer keeps every
event whatever the level, so Runtime Stats counts everything in it.
_Avoid_: telemetry level; log level or verbosity, which suggest the
severity of a Diagnostic

**Runtime Stats**:
A running dashboard's aggregation of its own recent Runtime Events — GitHub
allowance spent, refresh health, commands by program, and the process
itself — computed when read from an in-memory buffer, never kept as running
totals ([#315](https://github.com/ned2/dashpot/issues/315)). It is the Stats
tab of the dashboard's Runtime screen, whose Events tab lists the same
buffered Runtime Events one by one
([ADR 0098](adr/0098-show-runtime-events-and-stats-as-tabs-of-one-temporary-screen.md)),
or on request the Runtime Events of one Repository's Event Log files, which
Runtime Stats never counts
([ADR 0216](adr/0216-read-the-event-log-files-on-the-events-tab.md)). The
Events tab's Source control chooses between the two; it is neither
an Issue Source nor a Query Source.
A **figure** marked `→` opens the events it counts there, through the one
event filter that defines both
([ADR 0215](adr/0215-open-a-stats-figures-events-through-the-filter-that-counted-them.md)).
_Avoid_: telemetry; metrics or counters kept beside the events; log for the
Diagnostics a dashboard shows
