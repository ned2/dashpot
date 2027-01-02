---
status: living
date: 2027-01-02
---

# Design

The leaf and domain layers live in ten packages: `core` for shared
infrastructure and observation values, `project` for configuration and Workspace
resolution, `github` for the gateway and wire adapters, `issues` for Issue
Sources and resolution, `queries` for source queries and page navigation, and `sessions` for Agent
Session observation, the Work Store, Issue work, and integration; and
`repository` for Git observation, Remote Fetch, Worktree operations, and Cleanup;
`observation` for coordination, stores, and read models; `codeflow` for the
Code Map, which reads a checkout's code; and `ui` for Textual widgets, rendering,
and runners.
[ADR 0042](adr/0042-group-leaf-and-domain-modules-into-subpackages.md) records
the layout and its staged scope, and the [module index](module-index.md) lists every
module under the domain concept it serves. Pydantic bases live in
[`core/pydantic.py`](../src/dashpot/core/pydantic.py); the published
read model in [`core/model.py`](../src/dashpot/core/model.py), with the
Diagnostics and names it shares in modules beside it; trusted Workspace values in
[`project/anchors.py`](../src/dashpot/project/anchors.py).

Root-level [`composition.py`](../src/dashpot/composition.py) constructs the
collector and Query Sources and composes Cleanup into a report; the CLI parses
arguments and renders results. Cleanup has separate
[preview](../src/dashpot/repository/cleanup/preview.py),
[execution](../src/dashpot/repository/cleanup/perform.py), and
[dashboard adapter](../src/dashpot/repository/cleanup/adapter.py) modules over
shared [target values](../src/dashpot/repository/cleanup/targets.py) and
[obstacle assessments](../src/dashpot/repository/cleanup/obstacles.py), with
one owner for the [protected checkouts](../src/dashpot/repository/cleanup/protection.py).
Worktree [creation](../src/dashpot/repository/worktrees/create.py) and the
[removability report](../src/dashpot/repository/worktrees/removability.py) are
separate so removal checks never load creation; the report runs the Cleanup
preview's own [Worktree assessment](../src/dashpot/repository/cleanup/assessment.py)
([ADR 0129](adr/0129-disclose-what-a-cleanup-gates-on-and-share-one-removability-verdict.md)).
Where sub-agents are listed and a person asks, that assessment also decides
whether the Worktree is a
[Finished Worktree](../src/dashpot/repository/cleanup/finished.py), which asks
GitHub for the Branch's
[merged Pull Request](../src/dashpot/issues/merged_pull_requests.py)
([ADR 0213](adr/0213-let-a-person-remove-a-finished-worktree-while-sub-agents-are-listed.md)).
No observation runs it, so passive observation asks GitHub nothing for it.
Every command a Cleanup or `worktree check` shows a person is built from an
argument vector by [`core/shell.py`](../src/dashpot/core/shell.py).

Observation is scheduled per key rather than as one refresh: the Project's
Issue Source, Pull Request source and Repository State are observed
independently. Agent Runs are observed once per Workspace after a Project
publishes a changed binding input; Pull Request-only changes do not trigger
them. An [`ObservationCoordinator`](../src/dashpot/observation/collect.py) tracks a
generation per key so a superseded observation can never overwrite a newer
one, retains the last good result per key when a refresh fails, and composes
each Project from its latest accepted parts. A Project's collector observes
its Issues and Pull Requests through the Project's Query Source alone, the
source the dashboard pages too. A Local Markdown Project that names the GitHub
repository of its Pull Requests has a second Query Source for them, so either
can fail without the other ([ADR 0246](adr/0246-let-a-local-markdown-project-name-the-github-repository-of-its-pull-requests.md)).
[`source_factories.py`](../src/dashpot/issues/source_factories.py) checks that
the Repository Anchor can serve the configured Issue Source before the
collector is built, and builds the Issue Source that Issue resolution reads,
so resolving an Issue Hint never loads the coordinator. The Textual interface
publishes every accepted observation into a process-local
`PagedObservationStore` as soon as it lands, then re-queries its read
models; a slow GitHub call therefore never delays branch or dirty state. The
store holds what was published last: retention happens before publish
([ADR 0137](adr/0137-hold-only-what-was-published-last-in-the-observation-store.md)).
A key is observed at most once at a time: a request for a key whose
observation is still in flight coalesces onto it rather than superseding it,
so a slow Issue Source that outlasts its Refresh Period still publishes when
it lands instead of being discarded by every tick
([ADR 0020](adr/0020-coalesce-requests-onto-the-observation-in-flight.md)).
An automatic tick queues nothing further, the next tick being its rerun; a
key press, a Remote Fetch or Cleanup that changed the Repository, and a
follow-up of a publish each queue one more observation of the key for when
the running one lands. Two timers tick
([ADR 0056](adr/0056-refresh-github-queries-on-their-own-period.md)). Each
displayed page and its totals, and the bound and selected Issues, are repeated by
the timer of the source that answers them. The local timer, on the local Refresh
Period, observes every key and repeats the queries that read files. The GitHub
timer, on the GitHub Refresh Period, repeats the queries that ask GitHub, and
runs only where one does. An Agent Runs landing resolves the bound Issues, and those Workers
are assigned to, only when they changed. `r` refreshes every key in the Workspace, which with
one Project per run is the observed Project, and restarts both submitted source queries from page one, refreshing totals
and relevant identities. It never fetches: `f`
mutates, a Remote Fetch of the Repository Anchor whose refs
supplied the Branch observation ([`fetch.py`](../src/dashpot/repository/fetch.py),
[`fetch_flow.py`](../src/dashpot/ui/fetch_flow.py),
[ADR 0014](adr/0014-fetch-remotes-on-explicit-key-press.md)). It runs
off the event loop, once per Project at a time, and once any remote has been
fetched it schedules the passive Git observation of that Project, so the
Branches pane, the Integration Branch facts, and the Fetch Age reflect the
result without anything being inferred from the fetch itself.

Each configured collector retains up to 512 complete Branch integration
answers in memory, least recently used first for eviction, scoped to the
answering Repository Anchor and keyed by the Branch head and Integration
Branch commit IDs ([#317](https://github.com/ned2/dashpot/issues/317)), and by
where a shallow clone's history stops, since fetching more of it changes the
answers ([#1032](https://github.com/ned2/dashpot/issues/1032)). Analysis
uses those captured IDs, not moving refnames. Ref metadata and the merged-ref
listing stay fresh on every observation; a failed or incomplete analysis is
retried on the next. Nothing is persisted, and Cleanup still assesses its
targets afresh rather than using the observation cache.

`x` is another mutating key, a Cleanup
([`repository/cleanup/`](../src/dashpot/repository/cleanup/),
[`cleanup_flow.py`](../src/dashpot/ui/cleanup_flow.py),
[`cleanup_view.py`](../src/dashpot/ui/cleanup_view.py),
[ADR 0019](adr/0019-remove-branches-and-worktrees-on-explicit-confirmation.md)).
The highlighted Branches or Worktrees row is resolved through the observation
store into a request against its Repository Anchor, the read-only preview is
inspected off the event loop, and a modal lists every concrete target — the
local Branch, the Branch at each remote, the Worktree with its Branch locally
and at its push remote — with its integration fact, blockers, and
consequences beneath, disables the unavailable ones (a Worktree's Branches
among them while the Worktree cannot be removed), selects a Worktree's
local Branch by default on a first preview — and its Branch at the remote
only at the local Branch's tip — discloses the Worktree's ignored content
rather than asking for its acknowledgement, recaps what confirming removes
and deletes in a callout at the end of the list above a fixed-label button
([ADR 0054](adr/0054-finish-a-worktree-with-its-branch-by-default.md)),
and answers a premature press of the destructive button by deleting nothing,
saying why beneath the list and in a toast, and moving focus to what is
missing; the button stays pressable while the preview is idle and turns red
once the selection is one the performer accepts, and is disabled only through
a Remote Fetch, the post-fetch observation, and the re-inspection of the same
Cleanup request, or while that re-inspection has failed
([ADR 0036](adr/0036-keep-cleanup-subjects-fixed-and-fetch-in-previews.md)).
`Escape` cancels. Confirmation performs off the
event loop through the injected cleanup adapter (a construction without one
refuses `x`, as one without a fetcher refuses `f`), one mutation per Project
at a time: a Cleanup and a Remote Fetch of the same Project exclude each
other, each refusal naming the other. A preview that changed in between
performs nothing and reopens the revised preview for another confirmation;
otherwise the per-target outcomes and recovery commands are shown (a refused
or unknown remote outcome among them, with the local ref retained for a
revised preview after the next `f`), the
Project's Worktrees and Git state are re-observed the passive way, and the
row cursor settles on the deleted row's neighbour. The same adapter is
exercised by the acceptance scenarios in
[`tests/test_cleanup_scenarios.py`](../tests/test_cleanup_scenarios.py), each a
disposable Repository in a shape a real Issue Worktree takes: a finished Issue
whose Branch the forge deleted after a squash merge, a merged Branch still at
`origin`, pushed but unintegrated work, a second approach with commits of its
own, and a dirty Worktree on a Branch named unlike its directory.

The configured source owns Query Pages, Project Totals, identity resolution and
explicit Source Enumeration ([pages.py](../src/dashpot/queries/pages.py),
[cached_source.py](../src/dashpot/queries/cached_source.py)). GitHub searches use advanced
syntax, scoped by current Repository name and validated by opaque identity and
resource type. Search pages contain IDs for Issues, completed in batches of 24;
Pull Requests carry their existing complete compact records. Each required page
is accepted atomically under a Refresh Budget. Auxiliary engagement, colour and Open Blocker
observations have a separate budget and availability. The declared lowest-numbered
twenty Linked Pull Requests require deliberate connection completion when more
exist; there is no incremental bookkeeping or counterpart expansion.

Query and complete-collection adapters retain distinct cache and failure policies.
They share parsing, the Local Issue document reader, Profile completion, and
collection retention ([ADR 0139](adr/0139-share-the-local-issue-reader-and-contain-linked-pull-request-completion.md)); explicit export
crosses the Query Source enumeration seam before the collector shapes snapshot
output. [ADR 0043](adr/0043-retain-distinct-query-and-collection-adapters.md)
records the caller trace, remaining duplication, and rejected consolidation options.

The dashboard ([app.py](../src/dashpot/ui/app.py)) schedules Issue pages and
Pull Request pages, each counting its kind's Project Totals, targeted
identities and local observations independently: the page runner
([page_runner.py](../src/dashpot/ui/page_runner.py)) runs one source query per
key at a time and keeps each paged kind's navigation, and the observation
runner ([observation_runner.py](../src/dashpot/ui/observation_runner.py)) observes
each key at most once at a time, coalescing requests onto the observation in
flight ([ADR 0020](adr/0020-coalesce-requests-onto-the-observation-in-flight.md)).
Each drives the app through a narrow host protocol — run work off the loop
and, for the observation runner, start a timer and redraw the alert — so
their scheduling is tested without a running app. The two mutating flows
([`fetch_flow.py`](../src/dashpot/ui/fetch_flow.py),
[`cleanup_flow.py`](../src/dashpot/ui/cleanup_flow.py)) drive the app through
host protocols of their own: the Remote Fetch flow keeps the Projects being
fetched and the last failure per Project, and the Cleanup flow keeps the
Projects held from preview to report with the preview each holds, waits on
the observation runner's landings for the post-fetch Git facts, and asks the
app only to notify, push its screens and run its workers. Their refusals are
tested without a running app too; the previews and confirmations are driven
through the dashboard. Configured Projects are published before remote work.
The shipped Dashboard and Issues & Pull Requests peers are two thin Textual
adapters over those objects: their handlers gather widget facts, call the
module that owns the decision and paint the result. Both readouts — the alert
line and the Diagnostics box — are derived by
[`alerts.py`](../src/dashpot/ui/alerts.py). [ADR 0047](adr/0047-keep-the-dashboard-screen-as-one-textual-adapter.md)
set the thin-adapter rule, and [ADR 0051](adr/0051-adopt-long-lived-peer-dashboard-screens.md)
qualifies it as one adapter per long-lived peer rather than one for the whole
interface.
The page store ([paged_store.py](../src/dashpot/observation/paged_store.py)) never puts partial
query rows in complete snapshot inventory fields; every accepted page, total,
identity or Diagnostic a source reports about itself replaces the one it
held, and the Issue list is the accepted page's rows in the source's order.
A page's Issue joins the Project the store holds for it. It joins Agent
Runs to targeted identity evidence without changing Work Store Issue Bindings.
Opening a selected Issue works from the Issues table; relationship titles in
Issue Detail are resolved one level deep. Relevant identities are
refreshed directly, including relationship changes without an Issue timestamp
change: the bound Issues, those Workers are assigned to, and the selected Issue
with its relationships, all in one query of up to 24 Issues a request. The
dashboard keeps the Resolved Issues of the identities it last
requested and no others. A page that lists an Issue keeps its row unless the
Issue's Resolved Issue was observed after the page.

A Query Page has its submitted request, effective ordering, matching count,
returned count, continuation outcome and its own attempt/last-good times. Project
Totals are counted by the same request but have independent status and times
([ADR 0057](adr/0057-observe-project-totals-in-the-query-page-request.md)).
Source caches retain at most 16 pages and 256 identities. A failed request finds
its last good observation by source, configuration, principal and request, but not
by Markdown revision, which a failure could not read: one malformed Local Issue
file leaves the last page, totals and identities stale. Navigation retains eight
accepted pages. Previous reuses its retained observation; eviction requires
restart instead of reconstructing history.
Refreshing a page discards its forward history. A failed Next leaves the accepted
page under its original request and displays the navigation error. A continuation
the source refuses because its context changed — any Local Issue edit changes the
Markdown revision — restarts the navigation at page one instead, whether a refresh
or Next sent it, rather than repeating the refusal under the old page. New submissions,
lifecycle/sort changes and manual restart create generations; old completions are
discarded. Timer refresh does not supersede an in-flight user query.

Portable continuation includes a fingerprint of Project, Repository, effective
source configuration/location, authenticated principal, query, lifecycle, ordering
and page size. Markdown adds a deterministic digest of relevant paths and content.
Context must be observed before mismatch can be asserted. GitHub pages may change
between requests; only forward cursor traversal checks repetition. Search's
1,000-result ceiling is distinct from end of matches. Explicit export uses complete
repository connections, never search, and retains its existing wire semantics and
complete-last-good behavior. Incremental inventory processing and Snapshot Seeds
have been retired; deprecated `reconciliationSeconds` no longer schedules work.

Exceptional state is summarized in a
one-line alert above Diagnostics that takes no space while everything is
healthy: refresh failures, unavailable Projects and failed Pull Request
observations are errors; unavailable or stale worktrees and stale Issue or
Pull Request sources are warnings. A Local Markdown Project that names no
Pull Request Source has no alert for it. A refresh that has
been running longer than a moment, or a Remote Fetch from the moment it
starts, is shown as information. The alert is
derived from current observations and clears itself on recovery; toasts are
reserved for manual-refresh, Remote Fetch, and Cleanup outcomes (an automatic
tick's failure or recovery changes the alert and Diagnostics only), and Diagnostics keeps
the durable detail: the box takes no space while it is empty, and its
background takes the colour of the most severe line it holds. Headless JSON runs a coordinated barrier
over every key and serializes the store's `checkpoint()`, so it remains one
complete snapshot. Collection happens off the UI thread, and the table is
reconciled by stable row keys.

## Agent session evidence

A harness's hook event reaches Dashpot through one publisher
([`hook_publish.py`](../src/dashpot/sessions/hook_publish.py)), and everything
harness-native is decided at its edge by the harness's
[Harness Adapter](../src/dashpot/sessions/harnesses.py)
([ADR 0067](adr/0067-observe-conversations-apart-from-the-runtimes-that-serve-them.md)).
The adapter says which process is the Host Process, which Agent Session
Identity a command can claim, whether its Host Process is exclusive to one
session, and, through `locates`, which native events are the harness's
designated location evidence: for Codex a session-scoped `UserPromptSubmit`,
for Claude Code the `PostToolUse` of `EnterWorktree`, and of `ExitWorktree`
with `action: keep`
([ADR 0074](adr/0074-carry-a-claude-code-run-only-on-its-worktree-tools.md)).
`locates_session` adds the shared rule that a
child-scoped event, `SessionStart` or `SessionEnd` is never designated. An
event carrying `agent_id` is child-scoped (`is_child_scoped`) whichever
harness sent it. Claude Code's `PreToolUse` never reaches the publisher: the
hook command answers it first, and may refuse a Sub-agent's `dashpot work`
command
([`work_refusal.py`](../src/dashpot/sessions/work_refusal.py),
[ADR 0253](adr/0253-refuse-a-claude-code-sub-agents-issue-work-commands-in-a-hook.md)). OpenCode has no hook events: its plugin's helper
([`opencode_publish.py`](../src/dashpot/sessions/opencode_publish.py))
translates a session's own events, ordered by OpenCode's per-session
sequence, into these events, a child session's as its root's Sub-agent
([ADR 0090](adr/0090-observe-opencode-v2-through-its-own-session-identity-and-event-order.md)), and then calls the same publisher.
A plugin instance that finds a root session's turn running when it loads, its
start not known, publishes it as a start too
([ADR 0218](adr/0218-catch-up-on-the-turns-opencode-is-running-when-the-plugin-loads.md)).
A move made while no instance was loaded is published before the session's next
publication, and the turn of a running session that moved so is published as a
start at its new location even if its start is known
([ADR 0244](adr/0244-publish-the-move-of-an-opencode-session-that-no-plugin-instance-received.md)).
A turn whose start is known and that ended while no instance was loaded, a
Sub-agent's too, is published as ended once OpenCode's times and its `wait` both
say that it is over
([ADR 0251](adr/0251-publish-the-end-of-an-opencode-turn-that-no-plugin-instance-received.md)).
The plugin also asks the helper, once for each session a server takes up,
whether the session's Agent Run is orphaned. The question publishes nothing, and
the plugin adds the answer to the session for its agent
([ADR 0265](adr/0265-tell-opencode-and-claude-code-sessions-that-their-agent-run-is-orphaned.md)).
A permission ask and its answer are published as well. The record keeps the
open asks beside the state it stores, and the session reads `asking` while
there is one
([ADR 0219](adr/0219-show-an-opencode-session-waiting-on-a-permission-ask-as-asking.md)).
Claude Code's hooks do not say when a permission prompt is over, so a managed
[mod](../src/dashpot/plugins/claude-code/hooks/register.js), run inside Claude
Code, calls the same publisher as one opens and once none is open. It names no
asker and runs beside the hooks, so its events go to the session's freshest
record and never say where the session is
([ADR 0223](adr/0223-show-a-claude-code-session-at-a-permission-prompt-as-asking-by-a-mod.md)).
A turn that no prompt announced as it began, as a goal's or a queued prompt's in
Claude Code, begins from a Turn Report: that
mod's, or Codex's `PostModelRequest`
([`turn_reports.py`](../src/dashpot/sessions/turn_reports.py)). Nearly all of
Codex's change nothing, and exit before the publisher loads
([ADR 0226](adr/0226-show-a-turn-no-prompt-announced-as-running-from-the-harnesss-own-report.md)).
A Claude Code `Stop` also lists the Background Commands the session left running.
The Harness Adapter counts them, and the record keeps the number while the
session is in that wait
([ADR 0227](adr/0227-say-in-activity-that-a-waiting-session-waits-on-its-background-command.md)).

The publisher builds the hook record, then chooses its store: a child-scoped
event goes to the store holding the parent's freshest record, whose
location it keeps, and any other event is routed by its own `cwd`. The
store ([`hook_records.py`](../src/dashpot/sessions/hook_records.py)) derives
the live sub-agents, the turn clock, the prompts that tell the late end of an
overtaken turn, or of a sub-agent since resumed, from a current one
([ADR 0162](adr/0162-end-a-claude-code-turn-cut-short-only-when-it-is-the-one-running.md),
[ADR 0192](adr/0192-ignore-a-cut-short-turns-end-once-its-session-has-moved-on.md)),
the parents of its live sub-agents, which the publisher reads before the
store takes its lock
([ADR 0209](adr/0209-count-a-workers-own-sub-agents-as-its-issues-activity.md)),
and a compaction's turn state
([ADR 0100](adr/0100-keep-a-compacted-sessions-turn-state.md)) from its own
previous record, or from the session's fresher record in another store when
the same Host Process moved it here, so a move never forgets a live
sub-agent; `lastSessionStartAt` it carries from its own previous record alone. A child-scoped event with no
parent record to join writes nothing but a sub-agent boundary. A late end
writes nothing and is not reconciled. A sub-agent's
stop then also leaves every ended record of its Host Process
([ADR 0101](adr/0101-move-a-conversation-switchs-sub-agents-to-the-session-that-runs-them.md))
and the live records its session left behind in other stores
([ADR 0102](adr/0102-clear-a-stopped-sub-agent-from-the-records-a-moved-session-left-behind.md)).
Reconciliation ([`work_reconciliation.py`](../src/dashpot/sessions/work_reconciliation.py))
then runs in one order: an ended event its store would refuse is not reconciled
([ADR 0205](adr/0205-let-a-refused-session-end-change-nothing-and-an-accepted-one-speak-for-its-process-in-every-store.md)),
unless it is a replaced worker's, which the next step shows;
any other first continues an orphaned run the
session holds at its Worktree
([ADR 0075](adr/0075-end-an-orphaned-run-at-its-replacements-session-end.md)),
then ends the session's run before its record is written, or leaves it to a
settler when a managed Codex daemon
([ADR 0086](adr/0086-orphan-runs-of-a-stopped-or-restarted-managed-codex-daemon.md))
or a Claude Code `--bg` session's worker
([ADR 0187](adr/0187-settle-a-background-claude-code-sessions-end-by-whether-it-starts-again.md))
published the end, and afterwards
removes the session's older records elsewhere in the Repository; any other
session-scoped event takes at most one of declared relocation completion
(ADR 0029), Live Relocation
(`carry_live_session_work`), and orphan continuation (ADR 0053). A
child-scoped event reconciles nothing. The two that move a run between
Worktrees first read the Work Stores without a lock, and take no lock when
none holds a run of the session they could move; Live Relocation still takes
its locks when it cannot read one. Each route rereads the stores it
depends on under their locks and moves a run only through the Work Store's
compare-and-replace, so a concurrent hook or command loses cleanly rather
than duplicating a run.

Observation ([`agent_runs.py`](../src/dashpot/sessions/agent_runs.py)) reads the same
records and never writes beyond pruning. One `SessionHistory` per Agent
Session Identity decides which record places a session, for observation,
Cleanup, the `work` commands and claim validation alike: its freshest current
record, one live or unknown that no fresher ended or gone record superseded,
as one does unless the two name different Host Processes, or it names none
and the other names one
([ADR 0134](adr/0134-place-a-session-by-its-freshest-current-hook-record.md),
[ADR 0225](adr/0225-keep-a-sub-agent-whose-host-process-is-recorded-unreadably-listed-as-unknown.md)).
A superseded record still lists the Sub-agents another Host Process runs, and
is kept with what superseded it until none is listed
([ADR 0230](adr/0230-keep-a-sub-agent-of-another-live-host-process-through-its-sessions-move-end-and-supersession.md)).
A run left at another Worktree is reported as `work-session-elsewhere`, and a
pending Relocation Intent is diagnosed from that record first. Liveness that cannot be observed stays unknown and never
becomes gone. Classification
([`hook_scan.py`](../src/dashpot/sessions/hook_scan.py)) reads a record by its
Host Process, with one shared rule beside it: a record whose process is live
but which also says nothing observes the session there
(`sessionProcessUnobservable`, as an OpenCode server's last plugin instance
leaves its running sessions) reads unknown, while a gone process still reads
gone ([ADR 0080](adr/0080-keep-a-retired-opencode-generations-backend-on-its-sessions.md),
[ADR 0090](adr/0090-observe-opencode-v2-through-its-own-session-identity-and-event-order.md)).

The default liveness probe batches the validated hook records' Host Process
PIDs into one portable `ps` identity query, then batches previously unseen
Work Store PIDs as needed. It shares those answers only within that observation
pass. Start times keep the existing C-locale, UTC, whitespace-normalized `ps`
representation, so old hook records remain comparable. Missing or malformed
rows stay unknown; only the host's presence probe or a different start time
proves a process gone. Liveness never needs arguments; harness identification
continues to read both `comm` and `args` in separate probes because each is
free-form and may contain spaces.

## Accepted multi-screen target

[Issue #262](https://github.com/ned2/dashpot/issues/262) accepted the first
additional long-lived screen as one vertical design. [Issue #270](https://github.com/ned2/dashpot/issues/270)
ships that design: navigation, state restoration, both peers' contents and the
shared status summary are one coherent interface. Everything below about the two peers
holds as it did then; the third, [Code Map](#the-code-map-peer), has its own section.

### Screen topology and layout

`Dashboard` and `Issues & Pull Requests` are long-lived peers. Dashboard keeps
Sessions, Worktrees and Branches; the second peer moves both paged query panes
off Dashboard, with a content-capped Pull Requests pane above an Issues pane
that receives the remaining height. Issue Detail, Legend and Cleanup stay
temporary screens and dismiss to the peer that opened them. Peer switching
does not add Back history.

The persistent top row is Dashpot's own status bar, not Textual's default
`Header`. It names every peer, marks the active one without relying on colour,
and makes each complete label clickable. `1` and `2` are the equivalent direct
keyboard paths, and `3` that of the Code Map. `Ctrl+Shift+Left` and
`Ctrl+Shift+Right` move through the peers in status-bar order and wrap at either
end. Each choice is a distinct one-row background-filled block, separated by one
cell like a tmux window list. The active block uses a contrasting fill and bold
text, so current location does not depend on colour.
The wireframes surround the active label with `*` to represent bold rather
than literal characters. `◆` marks fresh displayed totals and `◇` marks a
retained stale total; the wireframes spell those marks as `<fresh>` and
`<stale>` for clarity. The final separator makes either mark apply to both
totals, and both marks use the same muted neutral colour so the binary shape is
available without becoming an attention signal.

Every content pane owns the same one-row top gutter. The first gutter separates
the content stack from the persistent status bar; each later gutter separates
adjacent panes. One terminal row is the smallest positive Textual spacing unit,
so the layout uses no separate status-bar padding or trailing pane margin.

A representative wide Dashboard is:

```text
+--------------------------------------------------------------------------------------------------+
| *1 Dashboard*  2 Issues & Pull Requests        Open PRs: 2 | Open Issues: 18 | <fresh>             |
+--------------------------------------------------------------------------------------------------+
| SESSIONS · 4                                                                                     |
| ...active Agent Sessions...                                                                      |
+--------------------------------------------------------------------------------------------------+
| WORKTREES · 3                                                                                    |
| ...main and linked Worktrees...                                                                  |
+--------------------------------------------------------------------------------------------------+
| BRANCHES · 12                                                                                    |
| ...Branch rows fitted with the other Dashboard inventories to the live height...                 |
+--------------------------------------------------------------------------------------------------+
| Alert / Diagnostics when present                                                      r  ?  q    |
+--------------------------------------------------------------------------------------------------+
```

The wide Issues & Pull Requests peer keeps both queries visible:

```text
+--------------------------------------------------------------------------------------------------+
| 1 Dashboard  *2 Issues & Pull Requests*        Open PRs: 2 | Open Issues: 18 | <fresh>             |
+--------------------------------------------------------------------------------------------------+
| PULL REQUESTS · Open 2 · Closed 3                                                            |
| [Open v]  [Search Pull Requests____________________________]  2/2 matches · fresh                |
| ...rows up to the content cap; the table scrolls beyond it...                                   |
+--------------------------------------------------------------------------------------------------+
| ISSUES · Open 18 · Closed 7                                                                      |
| [Open v]  [Search Issues___________________________________]  18 shown · 18 matches · fresh       |
| ...the Issue table owns the remaining height...                                                  |
|                                                                                                  |
+--------------------------------------------------------------------------------------------------+
| Alert / Diagnostics when present                                                      r  ?  q    |
+--------------------------------------------------------------------------------------------------+
```

At compact widths the same status bar may wrap instead of abbreviating a
screen name or hiding the summary. The wrapped summary prefers the left edge;
the shipped breakpoint is 100 columns:

```text
+----------------------------------------------------------+
| *1 Dashboard*  2 Issues & Pull Requests                   |
| Open PRs: 2 | Open Issues: 18 | <fresh>                    |
+----------------------------------------------------------+
| SESSIONS · 4                                             |
| ...                                                      |
+----------------------------------------------------------+
| WORKTREES · 3                                            |
| ...                                                      |
+----------------------------------------------------------+
| BRANCHES · 12                                            |
| ...scrolling rows...                                     |
+----------------------------------------------------------+
```

```text
+----------------------------------------------------------+
| 1 Dashboard  *2 Issues & Pull Requests*                   |
| Open PRs: 2 | Open Issues: 18 | <fresh>                    |
+----------------------------------------------------------+
| PULL REQUESTS · Open 2 · Closed 3                        |
| [Open v] [Search Pull Requests______] 2/2 matches · fresh|
| ...bounded scrolling rows...                             |
+----------------------------------------------------------+
| ISSUES · Open 18 · Closed 7                              |
| [Open v] [Search Issues_________] 18/18 matches · fresh  |
| ...flexible scrolling table...                           |
| ...                                                      |
+----------------------------------------------------------+
```

An honest empty or unavailable Pull Requests pane still keeps its filter and
one-line state while height permits and gives unused height back to Issues. At
every supported width both panes remain present; there is no compact-only tab
or collapsed section. The existing content-fitting rule remains the starting
point for the exact Pull Request cap, rather than making terminal layout an
extension interface.

### Navigation, focus and state

Dashboard is the default peer and initially focuses Sessions. The first visit
to Issues & Pull Requests focuses its Pull Requests table because that is the
first pane in visual order. Thereafter each peer restores its last focused
control. Clicking the inactive status-bar label or pressing its number switches
directly; clicking the active label is a no-op. The number keys insert text
instead of switching while an editable input has focus, and neither peer key is
active on a temporary screen. Temporary screens cover the peer status bar and
`Escape` returns to the exact originating peer.

Within either peer, `Tab`, `Shift+Tab` and an arrow move at a table's row
boundary through only that peer's tables, wrapping in composition order. On the
query peer, `/` enters the focused pane's search, or the Issue search where that
pane has nothing to search; normal Textual traversal then moves through the
entered pane's lifecycle selector, search and table. A refresh never
steals focus.

| State | Owner | Screen-switch behaviour |
| --- | --- | --- |
| Workspace observations, Project Totals and Query Pages | `PagedObservationStore` on `DashpotApp` | Shared; collection and accepted results continue while either peer is active. |
| Accepted request, retained pages and current page | `PageRunner` and each kind's `PageNavigation` | Shared app state; initial Issue and Pull Request pages are requested eagerly. |
| Submitted query record and unsubmitted search text | `ListQueries` and controls on Issues & Pull Requests | Preserved with the long-lived query peer; switching alone submits nothing. |
| Issue columns and selected stable row identity | `IssueTableController` on Issues & Pull Requests | Preserved and reconciled against accepted pages. |
| Focus, active table row, table scroll and control cursor | Long-lived Textual screen and widgets | Preserved natively while the peer is inactive; not persisted across a Dashpot restart. |
| Active peer | App navigation | Replaced directly by `1`, `2` or a status-bar click, or cyclically with wrapping by `Ctrl+Shift+Left` / `Ctrl+Shift+Right`; no peer Back history. |
| Alert and Diagnostics content | Existing app-owned derivations | Rendered on both peers from the same facts, including changes accepted while one is inactive. |

Page Navigation history and table navigation are deliberately different. The
former retains accepted Query Pages and opaque continuation positions; the
latter is widget state. Dashpot does not layer a cursor-history abstraction
over Textual: the native `DataTable` behaviour restored by
[PR #268](https://github.com/ned2/dashpot/pull/268) remembers the active row and
scroll when focus leaves and returns, while reconciliation continues to use
stable row keys when data changes.

`X` in the Worktrees pane is a Cleanup with several subjects, the Finished
Worktrees of the row's Project
([`finished_worktrees.py`](../src/dashpot/repository/cleanup/finished_worktrees.py),
[`finished_flow.py`](../src/dashpot/ui/finished_flow.py),
[`finished_view.py`](../src/dashpot/ui/finished_view.py),
[ADR 0214](adr/0214-remove-finished-worktrees-together-after-one-confirmation.md)).
The list is made of ordinary Worktree previews, taken off the event loop in two
passes: the first holds every linked Worktree to the conditions this host can
check, and the second previews those whose Pull Request GitHub says merged, in
one request about them all. One process scan serves both. Reasons that hold for
the whole Repository are carried apart from a Worktree's own, so the dialog says
them once. Confirmation runs one ordinary Cleanup per Worktree, required to be
finished before each step, on a thread that outlives the dashboard. Each outcome
is posted as it is known, the Project is held until the last, and
[`launch.py`](../src/dashpot/ui/launch.py) prints the outcomes of a run the
person quit. The adapter is injected apart from the one `x` uses, and both
share one check, so both hold to one Rate Limit Pause. The `⚑` mark and the
count in the pane's title come from the
[Worktrees read model](../src/dashpot/observation/worktree_list.py) alone.

Screen actions follow ownership rather than whichever handler happens to see a
key:

| Key or action | Dashboard | Issues & Pull Requests |
| --- | --- | --- |
| `1`, `2`, clickable screen labels | Switch directly | Switch directly |
| `Ctrl+Shift+Left`, `Ctrl+Shift+Right` | Move through peers with wrapping | Move through peers with wrapping |
| `r`, `?`, `q` | Refresh, what this screen shows, quit | Refresh, what this screen shows, quit |
| `f`, `x` | Remote Fetch; Cleanup of the selected Branch or Worktree | Unavailable |
| `X` | Cleanup of the Finished Worktrees of the Project a Worktrees row belongs to | Unavailable |
| `/`, `o`, `n`, `p`, `g` | Unavailable | Search, lifecycle and page action of the pane that owns focus, including its controls |
| `c` | Unavailable | Issue columns, only while the Issues pane owns focus |
| `y` | Copies the Worktree path from the Worktrees table, and on an Orphaned Agent Run's Sessions row the command that resumes its session | Unavailable |
| `d` | Reviews the changes of the Worktree a Sessions or Worktrees row names | Unavailable |
| `m` | Shows those changes as functions, on [Code Map](#the-code-map-peer) | Unavailable |
| `Enter` | Opens the Worktree from the Worktrees table, and shows the selected session's tmux pane from the Sessions table; has no Session-to-Issue action | Opens Issue Detail from an Issue row; unbound for Pull Requests |

These are the built-in keys. Each action with a key has a Key Action ID, and
a Key Override in the settings replaces its key
([ADR 0217](adr/0217-override-dashboard-keys-one-action-at-a-time.md)):
[`key_actions.py`](../src/dashpot/ui/key_actions.py) holds the IDs and their
built-in keys, Textual's keymap applies the overrides, and every text that
names such a key holds the ID in braces until it is shown.
[`key_settings.py`](../src/dashpot/ui/key_settings.py) checks the overrides
against the binding declarations of every place a key can be pressed, before
any is applied.

The Footer exposes the active peer's available actions. `?`, "Info" in the
Footer, lists the keys of the screen it is pressed on, and the Legend those of
every screen, each group under the place where its keys are pressed. Peer
Screen navigation stays out of the compact Footer because the persistent
status bar already presents the direct destinations; the information screen of
each peer and the Legend still list every navigation key. Number keys keep
typing in an editable query input, while the modified-arrow peer keys are priority
bindings and keep navigating from that focus; all peer keys are inactive on
temporary screens. A Session cursor no longer opens or highlights an Issue
across screens; relationship emphasis that is meaningful among Sessions,
Worktrees and Branches remains within Dashboard. An ordinary peer switch never
chases, filters or repositions the other screen.

### The Code Map peer

The third Peer Screen, on `3`, holds the widget that `dashpot map` shows, opened on the
imports of the checkout that the dashboard was started in
([ADR 0298](adr/0298-give-the-code-map-a-peer-screen-of-its-own.md)). It has the same
status bar and Diagnostics, and the same keys for peers, Runtime and quit. It differs
from the other two in this:

- It is mounted, and its modules loaded, only when it is first shown. The dashboard's
  start pays for none of it, except to check a person's Key Overrides.
- The map shows no observation. The refresh loop updates the totals, alert and
  Diagnostics around it and never the map, and `r` reads the map again instead of
  refreshing.
- A title row names the checkout and says what the marks on the map mean, or a message in
  their place. The alert lies over its right end. Three rows at the bottom say what is
  selected, and count what the map leaves out, what is in doubt and what else there is to
  know. They never move, and the alert must not cover them
  ([ADR 0325](adr/0325-count-what-a-map-leaves-out-and-doubts-in-a-strip-that-never-moves.md)).
  `?` opens an information screen with everything that is known of the map in
  full. `dashpot map` has both too
  ([ADR 0323](adr/0323-name-the-marks-of-the-code-map-in-a-title-row-and-explain-the-rest-on-one-key.md)).
- Its Footer shows each key whole and leaves out the least used where there is no room
  for all, but never `q` or `?`.
- A function's map asks a language server, the only process that the dashboard keeps
  running. There is at most one. It starts with the first function, and has ended before
  another checkout is mapped, before a Cleanup removes its Worktree, and before Dashpot
  exits. It is also stopped after ten minutes without a question
  ([ADR 0299](adr/0299-run-one-language-server-from-the-dashboard-and-see-it-end.md)).
- Nothing is read ahead while another screen is shown.
- Its state is the widget's: the steps a person went, each with what was opened and
  selected. It lasts until another checkout is mapped
  ([`code_map_screen.py`](../src/dashpot/ui/code_map_screen.py)).

`m` on a row of Sessions or Worktrees is the one way in that names a checkout: it opens
this screen on the row's Worktree, at the Changed Symbols since the commit that `d`
compares with ([ADR 0308](adr/0308-compare-changed-code-by-name-and-run-no-filter.md)).
Where that Worktree is mapped already, they come on top of the steps a person went. Where
there is nothing to list, the imports take their place, with the reason.

### Navigation summary

The right side of the status bar renders exactly
`Open PRs: {value} | Open Issues: {value}` on every peer. It reads independent
Project Totals, never the filtered Query Pages. Pane titles retain their open
and closed inventories, and filter bars retain the accepted page's matching count:
the three readouts intentionally report different facts. No repository-wide
attention or changed-since-visit fact is inferred, so no new observation is
needed.

| Project Total state | Value | Aggregate freshness Glyph |
| --- | --- | --- |
| Fresh nonzero | Its exact open count | Fresh when every displayed number is fresh |
| Fresh zero | `0` | Fresh when every displayed number is fresh |
| Retained stale value | Its last known exact count | Stale if either displayed number is stale |
| Loading without a retained value | `-` | Contributes no freshness state |
| Unavailable without a retained value | `-` | Contributes no freshness state |
| Pull Requests intentionally unconfigured | `-` | Contributes no freshness state |

Thus a fresh Issue count beside an unavailable Pull Request count shows
`Open PRs: - | Open Issues: 18 | ◆`; when neither side is numeric neither the
final separator nor the freshness Glyph appears. Availability remains in the
placeholder and existing Diagnostics, while the one binary Glyph says only
whether the numbers actually shown are fresh or stale. Both states use the same
muted neutral colour; filled versus hollow carries the distinction.

### Adapter shape

Each peer remains a thin Textual adapter over app-owned runners and stores and
screen-owned presentation collaborators. Shared chrome and summary derivation
are plain modules or reusable widgets, not message handlers inherited through
a common screen base: Textual invokes every class in the MRO that defines a
handler. This is the second-screen condition that
[ADR 0047](adr/0047-keep-the-dashboard-screen-as-one-textual-adapter.md) said
would qualify its single-adapter conclusion; [ADR 0051](adr/0051-adopt-long-lived-peer-dashboard-screens.md)
records the selected ownership and rejected alternatives.

## Pane read models and presentation

Dashboard lists every active Agent Session, observed Worktree and Branch in
three full-width panes. Issues & Pull Requests keeps both query panes visible:
Pull Requests is content-sized to its cap and Issues receives the remaining
height. Both query pane titles show Project Totals, whatever the page's query.
In a Local Markdown Project without a Pull Request Source, the Pull Requests
pane instead says that Pull Requests are not configured, in its title, its count
and its table, and its search box is disabled.
Dashpot sees a session only through a harness's integration, so an empty
Sessions pane says `no integrated harness found` and names the command where
none is, and `no active sessions` otherwise. That covers a harness integrated in
part, and hooks that could not be read: neither shows that no session could be
seen. The dashboard asks `any_harness_integrated` in
[`across.py`](../src/dashpot/sessions/integrate/across.py) off the event loop,
when it opens and on `r`, and with each local refresh while the answer is no. It
only reads files, as its own environment locates them, so the message says what
was found rather than what is integrated.
Lifecycle selection, Ready Issues included, constrains source results before
pagination. Draft filtering uses `draft:true` or `draft:false` in the query.
A search box
submits on Enter; clearing search submits the default source query. GitHub owns
advanced syntax and ordering; Markdown uses local lexical matching and local
ordering before pagination.

Dashboard panes seek enough height for their complete inventories. Small and
empty panes take only what they need; panes with remaining rows share the live
body height fairly and scroll when their combined content cannot fit. Terminal
resize and record-count changes rerun the same content-aware allocation, without
a fixed terminal-height assumption. Pull Requests alone has a record ceiling of
eight; its content-height cap shrinks before the Issue table would drop below
its minimum height. A body too short even for that collapses the Issue pane to
its frame and count, so `Tab` and the arrow keys skip its filter controls and
table rather than focus them out of sight. A horizontal scrollbar occupies one of those bounded
content lines when the table is narrow. An ordinary empty list pane costs three
lines. The Sessions list starts with focus on Dashboard and Pull Requests starts
with focus on the query peer. `Tab`, `Shift+Tab`, `Down` at the last row and `Up`
at the first row cycle within the active peer only; an empty list moves on
immediately, and each list keeps its row cursor when focus
returns — from another pane or from the terminal after a window switch, which
Textual reports as `AppBlur` and `AppFocus` and which a table cannot tell from
pane entry, so the cursor is left where a stock `DataTable` leaves it
([`focus_table.py`](../src/dashpot/ui/focus_table.py)). The row cursor
in the Sessions, Worktrees, Branches and Pull Requests panes is for scrolling,
copying and refresh scope (`r`); only
the Issue table drives the Issue selection, `Enter`
on an Issue opens it in the full-screen Issue view (its location on the left
of the heading line, `opened 3d ago by ned2` on the right, and both panes'
borders in the Issue's state colour). A refresh updates the open Issue view in
place, changing only what it renders differently, so each pane keeps the place
a person scrolled it to. `Enter` on a session shows its tmux pane
([ADR 0198](adr/0198-show-a-sessions-tmux-pane-on-explicit-key-press.md),
[ADR 0220](adr/0220-find-an-opencode-sessions-pane-by-a-record-its-terminal-client-keeps.md)) and
is unbound on Pull Requests. `d` on a session or a Worktree reviews what
changed there since it left the Integration Branch
([ADR 0210](adr/0210-review-a-worktrees-changes-on-explicit-key-press.md)). Each
list pane is declared once as a spec in
[`panes.py`](../src/dashpot/ui/panes.py) — its columns, empty state, the read
model it lists, its filtering controls, and how its rows take part in
relationship emphasis — so each peer composes, refreshes and cycles its own
spec tuple; the Issue table's query state and rows belong to
[`issue_table_controller.py`](../src/dashpot/ui/issue_table_controller.py), and
the messages the dashboard posts to itself — the outcomes of off-loop work
and the body's layout — are the dataclass messages of
[`messages.py`](../src/dashpot/ui/messages.py). The Sessions pane is its own read model
([`session_list.py`](../src/dashpot/observation/session_list.py), queried through
`PagedObservationStore.query_sessions` and rendered by
[`session_cells.py`](../src/dashpot/ui/session_cells.py)): every active Agent Session of the
observed Project exactly once, sorted asking → running → waiting → orphaned →
unknown and then by most recent activity, with any bound Issue joined from the Work Store's
accepted bindings, an `outside Project` marker in place of a target the
observed Project does not own, an intentional `no active Issue work` value
when unbound, its working directory relative to its Observation Target, and
long paths, branches and titles clipped with an ellipsis. Its columns are
the agent-activity column (`◈`), `HARNESS`, `ISSUE`, `ACTIVITY`, `TARGET`,
`BRANCH`, and `DIRECTORY`, so that what a row works on and how it goes stay in
view on an 80-column terminal. `TARGET` is dropped
altogether while every listed session shares one Observation Target, which is
the usual shape of a Project with no linked Worktrees; it returns as soon as a
session sits in another Worktree or outside the Project, or a Worker is listed. Exactly one column
names the Target, so while `TARGET` is dropped the working directory is shown
in full (`~`-abbreviated) rather than relative to a Target the pane no longer
displays. `ACTIVITY` names the age it is showing rather than leaving one
number to mean several things: `asking 14m` is how long the oldest open
permission ask has waited, `running 14m` is how long the current turn has been
going, `idle 14m` is how long the session has been quiet since its last
observed event, `waiting on command 14m` is the same quiet in a session that a
Background Command's end will wake, and `started 3d ago` is a run nothing has observed yet, whose
Work Store start time is reported as the different fact it is. Activity is
observed at turn boundaries and, permission asks aside, not within a turn,
which is a measured decision rather than an omission
([ADR 0006](adr/0006-observe-agent-activity-at-turn-boundaries.md)).

Under a Lead's row, each Worker it assigned has a row of its own for as long as
its Worker Assignment lasts
([ADR 0252](adr/0252-list-each-assigned-worker-under-its-lead-in-the-sessions-pane.md)):

```text
╭─ SESSIONS · 3 · 4 Workers · 1 asking, 1 unknown ─────────────────────────────────────────────────╮
│ ◈  HARNESS      ISSUE                             ACTIVITY         TARGET            BRANCH      │
│ ▲  OpenCode     #400 Arc: worker safety           asking 3m        ~/p/dash          main        │
│ ▲  ├ Worker     #436 PR #441 Keep blockers afte…  asking 3m        ⇢ ~/wt/issue-436  -           │
│ ●  ├ Worker     #458 Carry the listing on /clear  working          ⇢ ~/wt/issue-458  -           │
│    └ Worker     #427 PR #430 Stale blockers aft…  not listed       ⇢ ~/wt/issue-427  -           │
│ ●  Claude Code  #500 Arc: release notes           running 2h       ~/p/dash          main        │
│ ●  └ Worker     #512 Draft the changelog          working, asks ?  ⇢ ~/wt/issue-512  -           │
│ ◐  Codex        no active Issue work              idle 14m         ~/p/dash          main        │
╰──────────────────────────────────────────────────────────────────────────────────────────────────╯
```

A Worker's row is no session. The title counts the Workers after the sessions,
then those waiting on a person and those that may be with nothing to say so. The
row shows the Issue the Worker is assigned to, with the newest open Pull Request
linked to it, or the newest merged one. `⇢` marks the Worktree its Lead declared,
which nothing observed, and `asks ?` a harness that does not say which Worker
asks. The row offers no keys and takes no part in relationship emphasis, and when
it goes from under the cursor, the cursor moves to its Lead's row.

The Worktrees pane
is likewise its own read model
([`worktree_list.py`](../src/dashpot/observation/worktree_list.py),
`WorkspaceObservationStore.query_worktrees`, rendered by
[`worktree_cells.py`](../src/dashpot/ui/worktree_cells.py)): every observed Observation
Target of the Project, identified by `(Project Identity, target path)`
and sorted main before linked, then path, with its Git topology kind (`main` or
`linked`) reported in its own column,
and exceptional `stale` or `unavailable` state. Its columns are the
agent-activity column (`◈`), `SESSIONS`, `PATH`, `KIND`, `BRANCH`, and
`TREE`: `SESSIONS`
counts the active Agent Sessions located there, `KIND` distinguishes Git's
`main` and `linked` Worktrees, normal Branches omit HEAD, detached checkouts
include their short HEAD, and the working tree remains clean/dirty/unknown.
`PATH` keeps
the full home-abbreviated path and the table scrolls horizontally when its
content is wider than the pane. Healthy rows
do not repeat `available`. Target-specific diagnostics stay in Diagnostics
and the alert line; the row only points there. The
Branches pane ([`branch_list.py`](../src/dashpot/observation/branch_list.py),
`WorkspaceObservationStore.query_branches`, rendered by
[`branch_cells.py`](../src/dashpot/ui/branch_cells.py)) joins the local ref and the
Remote-Tracking Branches of one branch name into one row, so a branch is
never listed twice and never needs a second pane. `LOCAL` and `REMOTE` show
`✓` when a ref exists in that namespace: `LOCAL` is a ref under `refs/heads`,
and `REMOTE` is a Remote-Tracking Branch as of the last fetch, which can
outlive the Branch at the remote until a fetch prunes it, so the Legend
qualifies the check with the Fetch Age the border carries and the `f` key
that prunes. A ref under `refs/remotes/` that lies under no configured remote,
as an improvised fetch can leave, is not a Remote-Tracking Branch and has no
row; where configured remote names overlap, the longest one names the remote
([`refs.py`](../src/dashpot/repository/refs.py)). `UPSTREAM` is the local ref's
relation to its configured upstream (`=` in sync, `↑2 ↓1`, `∅` no upstream,
or `✗` upstream gone). `INTEGRATED` is whether the Integration Branch holds
all the work the row represents — the local Branch and every same-name
Remote-Tracking Branch, as of the last fetch — summarized across those refs
(`integration_summary` in `branch_list.py`,
[ADR 0040](adr/0040-summarize-integration-across-a-branch-rows-refs.md)):
`⊆` when every ref's commits are reachable, `≡` when every ref has landed and
at least one only by content, as after a squash merge, `↑` when any ref has
retained commits whose content is not found, or `⊘` when no ref is known
unintegrated but a comparison is unavailable. Known unintegrated work
outranks a missing comparison, which outranks integrated refs, so an
integrated local ref never hides remote work and missing evidence never
reads as integrated; refs at different tips can still all have landed. The
`↑` is unnumbered because per-ref counts overlap; the Cleanup preview keeps
the exact count per target. An integrated row is the prerequisite for
considering a Cleanup, not a promise that each target is deletable. The
result is followed by
the age of the row's newest commit. The pane subtitle names the Integration Branch
and the age of the Remote-Tracking Branches. The Worktrees pane names the
Branch checked out at every Worktree. Rows are sorted checked-out first, then
most recent commit. Its columns are the agent-activity column (`◈`),
`SESSIONS`, `BRANCH`, `LOCAL`, `REMOTE`, `UPSTREAM`, `INTEGRATED`, and
`LAST COMMIT`, each a `ListColumn` in `branch_cells.py` that carries its
description and the Glyphs its cells render, from which both its header
tooltip and its Legend section are built. The
refs are read with `git for-each-ref` from the first answering Repository
Anchor; observation never runs `git fetch`, so the lower-right pane border
carries the Fetch Age (`remote last fetched 3h ago`,
`remote fetch time unknown`, or `remote never fetched`) as the honest freshness
of everything remote
([ADR 0005](adr/0005-observe-branches-without-fetching.md),
[ADR 0284](adr/0284-date-the-last-fetch-by-the-newest-record-with-content-in-any-checkout.md)),
and `f`
fetches and prunes that anchor's remotes on request
([ADR 0014](adr/0014-fetch-remotes-on-explicit-key-press.md)).

The panes trade words for Glyphs to stay narrow, and `?` explains those of
the screen it is pressed on
([`screen_information.py`](../src/dashpot/ui/screen_information.py)). Each
screen names its own part: the keys of the screen, of its panes and of its dialogs, and
the sections of the Legend for what it shows. After that comes what it shares: the
global keys, the status bar on a Peer Screen, and the severities of the alert
and Diagnostics. So the Dashboard explains its three panes and the
relationship emphasis, Issues & Pull Requests its two, Issue Detail the Issue
state and labels, and Runtime its keys alone. A temporary screen leaves out the
global keys that only a Peer Screen has
([ADR 0324](adr/0324-explain-the-screen-that-the-key-is-pressed-on.md)).

The Legend, which the command palette opens, has every section and every key
at once ([`legend.py`](../src/dashpot/ui/legend.py)). Its sections follow the peers in
reading order, starting with status-bar freshness and then one per column of
each pane — Sessions, Worktrees, Branches, Pull Requests, and the Issue table,
its optional columns included whether or not they are chosen — each headed by
the surface and the column and holding the
column's Column Description: the Glyphs its cells render, one line each in
the colour the cell shows, followed by what the column reports. So the
Sessions family `▲` asking, `●` running, `◐` waiting and `○` unknown appears
under the Sessions `◈` column, which describes the session's own state, or a Worker's on its row, and again
under the Worktrees, Branches, and Issues `◈` columns, which describe the
liveliest located Agent Session or, for Issues, the liveliest explicitly
bound Agent Run — one Glyph vocabulary, four facts, each named where it is
seen. The marks of a Worker's row, `├` and `└` before `Worker` and `⇢` before its
declared Worktree, sit under the Sessions `HARNESS` and `TARGET` columns. The
Branches presence, `UPSTREAM`, and `INTEGRATED` vocabularies, the
Pull Requests `STATE`, `REVIEW`, `CHECKS`, and `MERGE` vocabularies, the
Issues `◉` Issue state column (`■` in the state colour: open, completed, not
planned or duplicate) sit under their columns the same way, and the `✖`
error, `⚠` warning and `↻` observation severities the alert line and
Diagnostics share close the list. What is not a column has a section of
its own: the Sessions pane's `Enter · d · y` and the Worktrees pane's
`x · X · Enter · d · y` actions, the Issues
`column headers` note that carries the `↕ ↑ ↓` sort markers and lists the
columns `c` can add, and the relationship emphasis under `RELATED ROWS`. The Legend is generated from the same column
definitions the panes build their tables from and the `Glyph` values the
cells render with ([`glyphs.py`](../src/dashpot/ui/glyphs.py)), each pane
owning its own vocabulary; a test scans the source for any symbol the
Legend does not explain, so a Glyph cannot be added without appearing there
and no symbol carries two meanings
([ADR 0010](adr/0010-derive-the-legend-from-rendered-glyphs.md)) — save the
`↑` that the Branches `INTEGRATED` cell and the Issues sort marker share,
each read on its own surface
([ADR 0040](adr/0040-summarize-integration-across-a-branch-rows-refs.md)) —
and an inventory test reads the pane specs and the Issue column catalogue,
so a column declared without a description or missing from the Legend fails
the gate
([ADR 0050](adr/0050-describe-every-pane-column-once-for-the-tooltip-and-the-legend.md)).
Its mouse complement is a header tooltip, offered by the shared
`FocusCursorTable` ([`focus_table.py`](../src/dashpot/ui/focus_table.py)) from
the segment meta the header render stamps, so it follows the hovered header
through scrolling, resizing, column choice and redeclaration, and the
conditional `PRIORITY` column, and clears over the body and on leaving.
Every header of every pane reads its column's description and Glyph
meanings from the same definition its Legend section is built from — the
list panes' `ListColumn` and the Issue table's `ColumnSpec` through the
`DescribedColumn` protocol in
[`list_rows.py`](../src/dashpot/ui/list_rows.py) — so neither can drift.
The descriptions are derived from the read models: each names the absent or
unknown value (`-`, `detached`, `no active Issue work`, `not fetched`,
`not kept`, `n/a`), which time an `ACTIVITY` or `UPDATED` age or a
`LAST ACTION` date names, and how fresh the fact is, and the Pull Requests `REVIEW`, `CHECKS`,
and `MERGE` descriptions say what each observation establishes and what it
leaves to the base Branch's protection rules. The Legend also lists every
shipped key, grouped by where it is pressed — global keys, each peer, each
pane table that binds keys of its own, and each temporary screen — and a test holds
it to every `BINDINGS` under `ui/`, and another every section and group to the
part of some screen; the Branches `INTEGRATED` description
and the Worktrees actions note say what `x` checks — the `INTEGRATED` one
distinguishing the row summary from the Cleanup preview's per-target
checks — where the person deciding what to delete reads it. See
[`textual-implementation-notes.md`](textual-implementation-notes.md) for
the framework research behind the current implementation.

The [module index](module-index.md) names the module that owns each domain concept,
and the package layout of
[ADR 0042](adr/0042-group-leaf-and-domain-modules-into-subpackages.md#completed-layout)
places coordination, accepted stores, and query read models in `observation/`,
and Textual runners, messages, widgets, and rendering in `ui/`. Observation
imports no UI modules. Shared list results carry typed summaries, and the
Workspace observation store owns snapshot indexing.
