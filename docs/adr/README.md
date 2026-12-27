---
status: living
date: 2026-12-28
---

# Architecture decision records

Every architectural decision, by number. An `amended` ADR still holds,
with the change recorded in its own Consequences; a `superseded` one no
longer describes the code.

This index is generated. Run
`uv run python scripts/maintain_docs.py --write-indexes` after
adding or changing an ADR; the documentation gate fails while it is out
of date.

| ADR | Decision | Status | Resolved by |
| --- | --- | --- | --- |
| 0001 | [Own the Project and Issue model](0001-own-project-and-issue-model.md) | amended | [0003](0003-prefer-project-local-dashpot-state.md) |
| 0002 | [Require complete Issue profile snapshots](0002-require-complete-issue-profile-snapshots.md) | accepted | — |
| 0003 | [Prefer Project-local Dashpot configuration and work state](0003-prefer-project-local-dashpot-state.md) | amended | [0004](0004-observe-one-project-per-run.md), [0058](0058-record-runtime-events-locally-and-send-none.md), [0059](0059-keep-an-append-only-event-log-in-each-checkout.md) |
| 0004 | [Observe one Project per run](0004-observe-one-project-per-run.md) | accepted | — |
| 0005 | [Observe Branches without fetching](0005-observe-branches-without-fetching.md) | amended | [0008](0008-let-management-commands-mutate-on-explicit-invocation.md), [0014](0014-fetch-remotes-on-explicit-key-press.md) |
| 0006 | [Observe Agent Session activity at turn boundaries](0006-observe-agent-activity-at-turn-boundaries.md) | amended | [0016](0016-hold-a-session-running-while-its-sub-agents-work.md), [0162](0162-end-a-claude-code-turn-cut-short-only-when-it-is-the-one-running.md) |
| 0007 | [Identify sandboxed Agent Sessions by Agent Session Identity](0007-identify-sandboxed-sessions-by-agent-session-identity.md) | amended | [0038](0038-isolate-native-agent-session-identities.md) |
| 0008 | [Let named management commands mutate on explicit invocation](0008-let-management-commands-mutate-on-explicit-invocation.md) | amended | [0014](0014-fetch-remotes-on-explicit-key-press.md), [0019](0019-remove-branches-and-worktrees-on-explicit-confirmation.md), [0029](0029-preserve-agent-runs-through-declared-codex-relocation.md), [0058](0058-record-runtime-events-locally-and-send-none.md), [0059](0059-keep-an-append-only-event-log-in-each-checkout.md), [0095](0095-keep-an-ended-sessions-sub-agents-listed-until-they-stop.md), [0159](0159-check-a-codex-arc-launch-profile-on-explicit-invocation.md), [0175](0175-ask-codex-whether-it-runs-the-registered-hooks.md) |
| 0009 | [Hold one active Agent Run per Agent Session across a Repository's Worktrees](0009-hold-one-agent-run-per-session-across-worktrees.md) | amended | [0029](0029-preserve-agent-runs-through-declared-codex-relocation.md), [0067](0067-observe-conversations-apart-from-the-runtimes-that-serve-them.md), [0134](0134-place-a-session-by-its-freshest-current-hook-record.md) |
| 0010 | [Derive the Legend from the Glyphs the panes render](0010-derive-the-legend-from-rendered-glyphs.md) | amended | [0040](0040-summarize-integration-across-a-branch-rows-refs.md), [0050](0050-describe-every-pane-column-once-for-the-tooltip-and-the-legend.md) |
| 0011 | [Prepare Issue Worktrees by convention, and only report their removability](0011-prepare-issue-worktrees-by-convention.md) | amended | [0019](0019-remove-branches-and-worktrees-on-explicit-confirmation.md), [0039](0039-anchor-the-default-worktree-root-on-the-main-working-tree.md), [0052](0052-read-machine-local-settings-as-toml.md) |
| 0012 | [Observe Branch integration by commit reachability](0012-observe-branch-integration-by-reachability.md) | amended | [0017](0017-observe-branch-integration-by-content-when-commits-are-unreachable.md), [0018](0018-assess-remote-tracking-branch-integration.md), [0040](0040-summarize-integration-across-a-branch-rows-refs.md) |
| 0013 | [Adopt Pydantic models at validating seams, keep dataclasses for trusted values](0013-adopt-pydantic-models-by-seam.md) | amended | [0041](0041-distinguish-github-wire-models-from-configuration.md) |
| 0014 | [Fetch remotes on an explicit key press](0014-fetch-remotes-on-explicit-key-press.md) | accepted | — |
| 0015 | [Reconcile the session's Agent Run at SessionEnd](0015-reconcile-the-agent-run-at-session-end.md) | amended | [0029](0029-preserve-agent-runs-through-declared-codex-relocation.md), [0053](0053-continue-an-orphaned-agent-run-when-its-session-resumes.md), [0067](0067-observe-conversations-apart-from-the-runtimes-that-serve-them.md), [0075](0075-end-an-orphaned-run-at-its-replacements-session-end.md), [0086](0086-orphan-runs-of-a-stopped-or-restarted-managed-codex-daemon.md), [0164](0164-keep-the-run-of-a-codex-session-resumed-inside-the-settlers-window.md) |
| 0016 | [Hold a session running while its sub-agents work](0016-hold-a-session-running-while-its-sub-agents-work.md) | amended | [0067](0067-observe-conversations-apart-from-the-runtimes-that-serve-them.md), [0095](0095-keep-an-ended-sessions-sub-agents-listed-until-they-stop.md), [0097](0097-carry-a-live-sessions-sub-agents-through-its-own-session-start.md), [0107](0107-keep-a-sub-agent-listed-while-the-host-process-that-runs-it-lives.md), [0161](0161-observe-a-codex-sub-agents-follow-up-turn-from-the-call-that-starts-it.md) |
| 0017 | [Observe Branch integration by content when commits are unreachable](0017-observe-branch-integration-by-content-when-commits-are-unreachable.md) | amended | [0018](0018-assess-remote-tracking-branch-integration.md), [0040](0040-summarize-integration-across-a-branch-rows-refs.md) |
| 0018 | [Assess Remote-Tracking Branch integration](0018-assess-remote-tracking-branch-integration.md) | amended | [0040](0040-summarize-integration-across-a-branch-rows-refs.md) |
| 0019 | [Remove Branches and Worktrees on explicit confirmation](0019-remove-branches-and-worktrees-on-explicit-confirmation.md) | amended | [0036](0036-keep-cleanup-subjects-fixed-and-fetch-in-previews.md), [0054](0054-finish-a-worktree-with-its-branch-by-default.md), [0066](0066-block-worktree-removal-while-a-sub-agent-is-working.md), [0104](0104-block-worktree-removal-while-a-process-runs-inside-it.md), [0112](0112-let-a-person-remove-a-worktree-despite-the-sub-agents-a-preview-lists.md), [0125](0125-block-removing-a-worktree-that-holds-another-worktree.md), [0129](0129-disclose-what-a-cleanup-gates-on-and-share-one-removability-verdict.md) |
| 0020 | [Coalesce requests onto the observation in flight](0020-coalesce-requests-onto-the-observation-in-flight.md) | accepted | — |
| 0021 | [Bound each GitHub refresh by a budget](0021-bound-each-github-refresh-by-a-budget.md) | accepted | — |
| 0022 | [Refresh GitHub Issues incrementally between Reconciliations](0022-refresh-github-issues-incrementally-between-reconciliations.md) | superseded | [0033](0033-query-pages-and-independent-issue-resolution.md) |
| 0023 | [Reconcile GitHub Issues by identity in bounded parallel batches](0023-reconcile-github-issues-by-identity-in-bounded-parallel-batches.md) | superseded | [0033](0033-query-pages-and-independent-issue-resolution.md) |
| 0024 | [Build the command line on Cyclopts, with per-command options](0024-build-the-command-line-on-cyclopts.md) | accepted | — |
| 0025 | [Observe Linked Pull Requests from Pull Request changes](0025-observe-linked-pull-requests-from-pull-request-changes.md) | superseded | [0033](0033-query-pages-and-independent-issue-resolution.md) |
| 0026 | [Run fallback sweeps under their own Refresh Budget](0026-run-fallback-sweeps-under-their-own-refresh-budget.md) | superseded | [0033](0033-query-pages-and-independent-issue-resolution.md) |
| 0027 | [Keep the GraphQL change probe authoritative](0027-keep-the-graphql-change-probe-authoritative.md) | superseded | [0033](0033-query-pages-and-independent-issue-resolution.md) |
| 0028 | [Persist GitHub Issue snapshots as untrusted startup seeds](0028-persist-github-issue-snapshots-as-untrusted-startup-seeds.md) | superseded | [0033](0033-query-pages-and-independent-issue-resolution.md) |
| 0029 | [Preserve Agent Runs through declared Codex relocation](0029-preserve-agent-runs-through-declared-codex-relocation.md) | amended | [0053](0053-continue-an-orphaned-agent-run-when-its-session-resumes.md), [0067](0067-observe-conversations-apart-from-the-runtimes-that-serve-them.md), [0164](0164-keep-the-run-of-a-codex-session-resumed-inside-the-settlers-window.md) |
| 0030 | [Combine startup evidence with mandatory reads](0030-combine-startup-evidence-with-mandatory-reads.md) | superseded | [0033](0033-query-pages-and-independent-issue-resolution.md) |
| 0031 | [Observe complete Pull Request lifecycle history](0031-observe-complete-pull-request-lifecycle-history.md) | amended | [0032](0032-submit-pull-request-queries-to-github-advanced-search.md), [0033](0033-query-pages-and-independent-issue-resolution.md) |
| 0032 | [Submit Pull Request queries to GitHub advanced search](0032-submit-pull-request-queries-to-github-advanced-search.md) | amended | [0033](0033-query-pages-and-independent-issue-resolution.md) |
| 0033 | [Query pages and independent Issue resolution](0033-query-pages-and-independent-issue-resolution.md) | amended | [0055](0055-verify-the-query-context-in-the-response-that-carries-it.md), [0057](0057-observe-project-totals-in-the-query-page-request.md), [0139](0139-share-the-local-issue-reader-and-contain-linked-pull-request-completion.md) |
| 0034 | [Publish an alpha with patch-compatible interfaces](0034-publish-an-alpha-with-patch-compatible-interfaces.md) | amended | [0105](0105-raise-the-python-floor-to-3-13.md) |
| 0035 | [Open Worktrees on explicit key press](0035-open-worktrees-on-explicit-key-press.md) | accepted | — |
| 0036 | [Keep Cleanup subjects fixed and fetch inside their previews](0036-keep-cleanup-subjects-fixed-and-fetch-in-previews.md) | amended | [0054](0054-finish-a-worktree-with-its-branch-by-default.md) |
| 0037 | [Review locally and verify the PR head before integration](0037-review-locally-and-verify-pr-head-before-integration.md) | amended | [0044](0044-integrate-pull-requests-through-a-merge-queue.md), [0045](0045-drop-the-up-to-date-rule-where-a-merge-queue-is-unavailable.md) |
| 0038 | [Isolate native Agent Session identities](0038-isolate-native-agent-session-identities.md) | accepted | — |
| 0039 | [Anchor the default Worktree Root on the main working tree](0039-anchor-the-default-worktree-root-on-the-main-working-tree.md) | accepted | — |
| 0040 | [Summarize integration across a Branch row's refs](0040-summarize-integration-across-a-branch-rows-refs.md) | amended | [0050](0050-describe-every-pane-column-once-for-the-tooltip-and-the-legend.md) |
| 0041 | [Distinguish GitHub wire models from configuration](0041-distinguish-github-wire-models-from-configuration.md) | accepted | — |
| 0042 | [Group leaf and domain modules into subpackages](0042-group-leaf-and-domain-modules-into-subpackages.md) | amended | [0137](0137-hold-only-what-was-published-last-in-the-observation-store.md) |
| 0043 | [Retain distinct query and collection adapters](0043-retain-distinct-query-and-collection-adapters.md) | amended | [0139](0139-share-the-local-issue-reader-and-contain-linked-pull-request-completion.md), [0137](0137-hold-only-what-was-published-last-in-the-observation-store.md) |
| 0044 | [Integrate pull requests through a merge queue](0044-integrate-pull-requests-through-a-merge-queue.md) | amended | [0045](0045-drop-the-up-to-date-rule-where-a-merge-queue-is-unavailable.md), [0089](0089-leave-the-pr-merge-to-the-operator.md) |
| 0045 | [Drop the up-to-date rule where a merge queue is unavailable](0045-drop-the-up-to-date-rule-where-a-merge-queue-is-unavailable.md) | amended | [0089](0089-leave-the-pr-merge-to-the-operator.md) |
| 0046 | [Raise every refusal as a DashpotError subclass](0046-raise-every-refusal-as-a-dashpoterror-subclass.md) | accepted | — |
| 0047 | [Keep the dashboard screen as one Textual adapter](0047-keep-the-dashboard-screen-as-one-textual-adapter.md) | accepted | — |
| 0048 | [Adopt Python 3.13 typing backports on the 3.12 baseline](0048-adopt-python-3-13-typing-backports-on-the-3-12-baseline.md) | superseded | [0105](0105-raise-the-python-floor-to-3-13.md) |
| 0049 | [Interrupt observation commands at dashboard exit](0049-interrupt-observation-commands-at-dashboard-exit.md) | accepted | — |
| 0050 | [Describe every pane column once for the tooltip and the Legend](0050-describe-every-pane-column-once-for-the-tooltip-and-the-legend.md) | accepted | — |
| 0051 | [Adopt long-lived peer dashboard screens](0051-adopt-long-lived-peer-dashboard-screens.md) | accepted | — |
| 0052 | [Read machine-local settings as TOML](0052-read-machine-local-settings-as-toml.md) | accepted | — |
| 0053 | [Continue an Orphaned Agent Run when its session resumes](0053-continue-an-orphaned-agent-run-when-its-session-resumes.md) | amended | [0072](0072-keep-every-codex-host-process-non-exclusive.md), [0075](0075-end-an-orphaned-run-at-its-replacements-session-end.md) |
| 0054 | [Finish a Worktree with its Branch by default](0054-finish-a-worktree-with-its-branch-by-default.md) | accepted | — |
| 0055 | [Verify the query context in the response that carries it](0055-verify-the-query-context-in-the-response-that-carries-it.md) | accepted | — |
| 0056 | [Refresh GitHub queries on their own period](0056-refresh-github-queries-on-their-own-period.md) | accepted | — |
| 0057 | [Observe Project Totals in the Query Page request](0057-observe-project-totals-in-the-query-page-request.md) | accepted | — |
| 0058 | [Record Runtime Events locally and send none](0058-record-runtime-events-locally-and-send-none.md) | accepted | — |
| 0059 | [Keep an append-only Event Log in each checkout](0059-keep-an-append-only-event-log-in-each-checkout.md) | accepted | — |
| 0061 | [Warn of a low rate limit from the latest reading across Query Sources](0061-warn-of-a-low-rate-limit-from-the-latest-reading-across-query-sources.md) | accepted | — |
| 0064 | [Publish Runtime Events under their Event Log field names](0064-publish-runtime-events-under-their-event-log-field-names.md) | amended | [0099](0099-print-runtime-events-as-json-lines.md) |
| 0065 | [Pause GitHub queries after a rate limit refusal](0065-pause-github-queries-after-a-rate-limit-refusal.md) | accepted | — |
| 0066 | [Block Worktree removal while a sub-agent is working](0066-block-worktree-removal-while-a-sub-agent-is-working.md) | amended | [0067](0067-observe-conversations-apart-from-the-runtimes-that-serve-them.md), [0095](0095-keep-an-ended-sessions-sub-agents-listed-until-they-stop.md), [0104](0104-block-worktree-removal-while-a-process-runs-inside-it.md), [0112](0112-let-a-person-remove-a-worktree-despite-the-sub-agents-a-preview-lists.md) |
| 0067 | [Observe conversations apart from the runtimes that serve them](0067-observe-conversations-apart-from-the-runtimes-that-serve-them.md) | amended | [0086](0086-orphan-runs-of-a-stopped-or-restarted-managed-codex-daemon.md), [0109](0109-move-an-opencode-roots-working-sub-agents-with-it-to-another-project.md), [0164](0164-keep-the-run-of-a-codex-session-resumed-inside-the-settlers-window.md) |
| 0068 | [Pause GitHub queries while the dashboard is unattended](0068-pause-github-queries-while-the-dashboard-is-unattended.md) | accepted | — |
| 0069 | [Remove an ended session's records from every store of its Repository](0069-remove-an-ended-sessions-records-from-every-store-of-its-repository.md) | accepted | — |
| 0070 | [Refuse a Live Relocation on evidence it cannot read](0070-refuse-a-live-relocation-on-evidence-it-cannot-read.md) | accepted | — |
| 0072 | [Keep every Codex Host Process non-exclusive](0072-keep-every-codex-host-process-non-exclusive.md) | amended | [0164](0164-keep-the-run-of-a-codex-session-resumed-inside-the-settlers-window.md) |
| 0074 | [Carry a Claude Code run only on its worktree tools](0074-carry-a-claude-code-run-only-on-its-worktree-tools.md) | accepted | — |
| 0075 | [End an orphaned run at its replacement's SessionEnd](0075-end-an-orphaned-run-at-its-replacements-session-end.md) | accepted | — |
| 0077 | [Observe OpenCode through one publisher generation per plugin instance](0077-observe-opencode-through-one-publisher-generation-per-plugin-instance.md) | amended | [0080](0080-keep-a-retired-opencode-generations-backend-on-its-sessions.md), [0090](0090-observe-opencode-v2-through-its-own-session-identity-and-event-order.md) |
| 0078 | [Give an OpenCode command a claim only for its own bootstrap](0078-give-an-opencode-command-a-claim-only-for-its-own-bootstrap.md) | superseded | [0090](0090-observe-opencode-v2-through-its-own-session-identity-and-event-order.md) |
| 0079 | [Install OpenCode as one managed plugin, and keep it unsupported until acceptance](0079-install-opencode-as-one-managed-plugin-and-keep-it-unsupported-until-acceptance.md) | amended | [0081](0081-support-opencode-1-18-30-on-linux.md), [0090](0090-observe-opencode-v2-through-its-own-session-identity-and-event-order.md), [0103](0103-record-the-files-of-a-managed-skill-copy-in-a-manifest.md) |
| 0080 | [Keep a retired OpenCode generation's backend on its sessions](0080-keep-a-retired-opencode-generations-backend-on-its-sessions.md) | amended | [0090](0090-observe-opencode-v2-through-its-own-session-identity-and-event-order.md) |
| 0081 | [Support OpenCode 1.18.30 on Linux](0081-support-opencode-1-18-30-on-linux.md) | superseded | [0090](0090-observe-opencode-v2-through-its-own-session-identity-and-event-order.md) |
| 0085 | [Return a Claude Code session before entering another Issue Worktree](0085-return-a-claude-code-session-before-entering-another-issue-worktree.md) | accepted | — |
| 0086 | [Orphan the runs of a stopped or restarted managed Codex daemon](0086-orphan-runs-of-a-stopped-or-restarted-managed-codex-daemon.md) | amended | [0164](0164-keep-the-run-of-a-codex-session-resumed-inside-the-settlers-window.md) |
| 0089 | [Leave the PR merge to the operator](0089-leave-the-pr-merge-to-the-operator.md) | accepted | — |
| 0090 | [Observe OpenCode v2 through its own session identity and event order](0090-observe-opencode-v2-through-its-own-session-identity-and-event-order.md) | amended | [0094](0094-let-a-root-opencode-session-move-itself-for-issue-work.md), [0109](0109-move-an-opencode-roots-working-sub-agents-with-it-to-another-project.md) |
| 0092 | [Ship a user-invoked execute-issues skill for every harness](0092-ship-a-user-invoked-execute-issues-skill-for-every-harness.md) | amended | [0096](0096-attribute-a-leads-workers-to-their-issues-by-explicit-assignment.md), [0108](0108-keep-opencode-self-move-and-leading-workers-on-the-shared-service.md), [0124](0124-keep-sub-agent-workers-and-qualify-root-session-workers-per-harness.md), [0147](0147-keep-an-arcs-working-record-in-a-local-arc-ledger.md), [0186](0186-let-an-opencode-worker-launch-only-its-own-agent.md) |
| 0093 | [Install an OpenCode worker agent that cannot move sessions](0093-install-an-opencode-worker-agent-that-cannot-move-sessions.md) | amended | [0186](0186-let-an-opencode-worker-launch-only-its-own-agent.md) |
| 0094 | [Let a root OpenCode session move itself for Issue work](0094-let-a-root-opencode-session-move-itself-for-issue-work.md) | accepted | — |
| 0095 | [Keep an ended session's sub-agents listed until they stop](0095-keep-an-ended-sessions-sub-agents-listed-until-they-stop.md) | amended | [0097](0097-carry-a-live-sessions-sub-agents-through-its-own-session-start.md), [0101](0101-move-a-conversation-switchs-sub-agents-to-the-session-that-runs-them.md), [0107](0107-keep-a-sub-agent-listed-while-the-host-process-that-runs-it-lives.md), [0132](0132-refuse-a-session-end-only-on-another-named-host-process.md), [0164](0164-keep-the-run-of-a-codex-session-resumed-inside-the-settlers-window.md) |
| 0096 | [Attribute a Lead's Workers to their Issues by explicit assignment](0096-attribute-a-leads-workers-to-their-issues-by-explicit-assignment.md) | amended | [0137](0137-hold-only-what-was-published-last-in-the-observation-store.md), [0164](0164-keep-the-run-of-a-codex-session-resumed-inside-the-settlers-window.md) |
| 0097 | [Carry a live session's sub-agents through its own SessionStart](0097-carry-a-live-sessions-sub-agents-through-its-own-session-start.md) | amended | [0100](0100-keep-a-compacted-sessions-turn-state.md), [0101](0101-move-a-conversation-switchs-sub-agents-to-the-session-that-runs-them.md), [0107](0107-keep-a-sub-agent-listed-while-the-host-process-that-runs-it-lives.md), [0109](0109-move-an-opencode-roots-working-sub-agents-with-it-to-another-project.md) |
| 0098 | [Show Runtime Events and Stats as tabs of one temporary screen](0098-show-runtime-events-and-stats-as-tabs-of-one-temporary-screen.md) | accepted | — |
| 0099 | [Print Runtime Events as JSON Lines](0099-print-runtime-events-as-json-lines.md) | amended | [0146](0146-stream-the-event-log-by-utc-day-and-select-lines-before-validating-them.md) |
| 0100 | [Keep a compacted session's turn state](0100-keep-a-compacted-sessions-turn-state.md) | amended | [0101](0101-move-a-conversation-switchs-sub-agents-to-the-session-that-runs-them.md), [0106](0106-record-a-session-waiting-after-a-session-start-that-begins-no-turn.md) |
| 0101 | [Move a conversation switch's sub-agents to the session that runs them](0101-move-a-conversation-switchs-sub-agents-to-the-session-that-runs-them.md) | amended | [0102](0102-clear-a-stopped-sub-agent-from-the-records-a-moved-session-left-behind.md), [0106](0106-record-a-session-waiting-after-a-session-start-that-begins-no-turn.md) |
| 0102 | [Clear a stopped sub-agent from the records a moved session left behind](0102-clear-a-stopped-sub-agent-from-the-records-a-moved-session-left-behind.md) | amended | [0109](0109-move-an-opencode-roots-working-sub-agents-with-it-to-another-project.md) |
| 0103 | [Record the files of a managed skill copy in a manifest](0103-record-the-files-of-a-managed-skill-copy-in-a-manifest.md) | amended | [0110](0110-check-every-integrate-destination-before-writing-and-carry-on-past-a-failed-write.md), [0130](0130-write-integrates-configuration-where-each-harness-reads-it.md) |
| 0104 | [Block Worktree removal while a process runs inside it](0104-block-worktree-removal-while-a-process-runs-inside-it.md) | amended | [0112](0112-let-a-person-remove-a-worktree-despite-the-sub-agents-a-preview-lists.md), [0160](0160-name-the-agent-session-a-process-inside-a-worktree-descends-from.md) |
| 0105 | [Raise the Python floor to 3.13](0105-raise-the-python-floor-to-3-13.md) | accepted | — |
| 0106 | [Record a session waiting after a SessionStart that begins no turn](0106-record-a-session-waiting-after-a-session-start-that-begins-no-turn.md) | accepted | — |
| 0107 | [Keep a Sub-agent listed while the Host Process that runs it lives](0107-keep-a-sub-agent-listed-while-the-host-process-that-runs-it-lives.md) | accepted | — |
| 0108 | [Keep OpenCode self-move and leading Workers on the shared service](0108-keep-opencode-self-move-and-leading-workers-on-the-shared-service.md) | accepted | — |
| 0109 | [Move an OpenCode root's working Sub-agents with it to another Project](0109-move-an-opencode-roots-working-sub-agents-with-it-to-another-project.md) | accepted | — |
| 0110 | [Check every integrate destination before writing, and carry on past a failed write](0110-check-every-integrate-destination-before-writing-and-carry-on-past-a-failed-write.md) | amended | [0130](0130-write-integrates-configuration-where-each-harness-reads-it.md) |
| 0111 | [Integrate several harnesses, and every integrated one, in one command](0111-integrate-several-harnesses-and-every-integrated-one-in-one-command.md) | accepted | — |
| 0112 | [Let a person remove a Worktree despite the sub-agents a preview lists](0112-let-a-person-remove-a-worktree-despite-the-sub-agents-a-preview-lists.md) | accepted | — |
| 0113 | [Name a background command by its process, and show it on a waiting Claude Code session](0113-name-a-background-command-by-its-process-and-show-it-on-a-waiting-claude-code-session.md) | accepted | — |
| 0124 | [Keep sub-agent Workers, and qualify root-session Workers one harness at a time](0124-keep-sub-agent-workers-and-qualify-root-session-workers-per-harness.md) | accepted | — |
| 0125 | [Block removing a Worktree that holds another Worktree](0125-block-removing-a-worktree-that-holds-another-worktree.md) | accepted | — |
| 0129 | [Disclose what a Cleanup gates on, and share one removability verdict](0129-disclose-what-a-cleanup-gates-on-and-share-one-removability-verdict.md) | accepted | — |
| 0130 | [Write integrate's configuration where each harness reads it, and finish `--remove` past a failed step](0130-write-integrates-configuration-where-each-harness-reads-it.md) | accepted | — |
| 0131 | [Judge Session Liveness in the recorded PID namespace](0131-judge-session-liveness-in-the-recorded-pid-namespace.md) | accepted | — |
| 0132 | [Refuse a session's end only on another named Host Process](0132-refuse-a-session-end-only-on-another-named-host-process.md) | amended | [0134](0134-place-a-session-by-its-freshest-current-hook-record.md) |
| 0134 | [Place a session by its freshest current hook record](0134-place-a-session-by-its-freshest-current-hook-record.md) | accepted | — |
| 0137 | [Hold only what was published last in the observation store](0137-hold-only-what-was-published-last-in-the-observation-store.md) | accepted | — |
| 0139 | [Share the Local Issue reader and contain Linked Pull Request completion](0139-share-the-local-issue-reader-and-contain-linked-pull-request-completion.md) | accepted | — |
| 0146 | [Stream the Event Log by UTC day, and select lines before validating them](0146-stream-the-event-log-by-utc-day-and-select-lines-before-validating-them.md) | accepted | — |
| 0147 | [Keep an Arc's working record in a local Arc Ledger](0147-keep-an-arcs-working-record-in-a-local-arc-ledger.md) | amended | [0148](0148-let-workers-write-their-own-arc-ledger-files-and-commit-under-codexs-sandbox.md) |
| 0148 | [Let Workers write their own Arc Ledger files, and commit under Codex's sandbox](0148-let-workers-write-their-own-arc-ledger-files-and-commit-under-codexs-sandbox.md) | amended | [0149](0149-offer-a-profile-file-launch-for-a-codex-lead.md), [0163](0163-name-a-resumed-codex-leads-directories-as-writable-roots.md) |
| 0149 | [Offer a profile-file launch for a Codex Lead](0149-offer-a-profile-file-launch-for-a-codex-lead.md) | amended | [0163](0163-name-a-resumed-codex-leads-directories-as-writable-roots.md) |
| 0159 | [Check a Codex Arc launch profile on explicit invocation](0159-check-a-codex-arc-launch-profile-on-explicit-invocation.md) | amended | [0175](0175-ask-codex-whether-it-runs-the-registered-hooks.md) |
| 0160 | [Name the Agent Session a process inside a Worktree descends from](0160-name-the-agent-session-a-process-inside-a-worktree-descends-from.md) | accepted | — |
| 0161 | [Observe a Codex Sub-agent's follow-up turn from the call that starts it](0161-observe-a-codex-sub-agents-follow-up-turn-from-the-call-that-starts-it.md) | accepted | — |
| 0162 | [End a Claude Code turn cut short only when it is the one running](0162-end-a-claude-code-turn-cut-short-only-when-it-is-the-one-running.md) | accepted | — |
| 0163 | [Name a resumed Codex Lead's directories as writable roots](0163-name-a-resumed-codex-leads-directories-as-writable-roots.md) | accepted | — |
| 0164 | [Keep the run of a Codex session resumed inside the settler's window](0164-keep-the-run-of-a-codex-session-resumed-inside-the-settlers-window.md) | accepted | — |
| 0175 | [Ask Codex whether it runs the registered hooks](0175-ask-codex-whether-it-runs-the-registered-hooks.md) | accepted | — |
| 0186 | [Let an OpenCode worker launch only its own agent](0186-let-an-opencode-worker-launch-only-its-own-agent.md) | accepted | — |
