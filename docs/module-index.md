---
status: living
date: 2027-01-02
---

# Module index

Where each concept of the [domain language](domain-language.md) lives in
`src/dashpot`: the concept, the module or modules that own it, and each one's
role in a line. Look a concept up here before searching for it; a module's own
docstring carries the rest of its contract.

The index lists every module Dashpot ships, each linked by its own path, and
every asset beside them. An empty package initializer is left out, since it
holds nothing; an initializer with any content, such as one that exports a
seam, is listed with its package.
`uv run python scripts/maintain_docs.py` fails while a shipped module or asset
is missing from the index or the index links one that is not shipped, so a new
module is added here in the change that creates it, under the concept it
serves.

[ADR 0042](adr/0042-group-leaf-and-domain-modules-into-subpackages.md) records
why the packages are grouped as they are and the
[layering](adr/0042-group-leaf-and-domain-modules-into-subpackages.md#package-layering)
that `tests/test_module_boundaries.py` holds them to: `core` imports no other
package, then `github`, `project`, `issues`, `queries`, `sessions`,
`repository`, `observation` and `ui`, with the entry points above them all.
`codeflow`, which reads code rather than declared work, imports only `core`
([ADR 0271](adr/0271-keep-what-is-particular-to-a-language-behind-one-seam.md)).
[`design.md`](design.md) describes how the pieces fit together, and the coding
rules are in [AGENTS.md](../AGENTS.md#code-conventions).

## Entry points and composition

| Concept | Module | Role |
| --- | --- | --- |
| Package | [`__init__.py`](../src/dashpot/__init__.py) | Exports the values a library caller reads: the Workspace Snapshot and its parts, and the Issue Profile. |
| | [`py.typed`](../src/dashpot/py.typed) | Marks the package as typed for type checkers. |
| Installed commands | [`entry.py`](../src/dashpot/entry.py) | The console scripts: loads the module a command or hook runs, then runs it, unless a Codex Turn Report changes nothing. |
| Command line | [`__main__.py`](../src/dashpot/__main__.py) | Runs `python -m dashpot`. |
| | [`cli/__init__.py`](../src/dashpot/cli/__init__.py) | Re-exports `main`, which the `dashpot` console script runs. |
| | [`cli/__main__.py`](../src/dashpot/cli/__main__.py) | Runs `python -m dashpot.cli`. |
| | [`cli/root.py`](../src/dashpot/cli/root.py) | Gathers the command groups on the root App and maps a command line to its exit status. |
| | [`cli/shared.py`](../src/dashpot/cli/shared.py) | The options, Event Log hand-off and outcome recording every command group shares. |
| | [`cli/observe.py`](../src/dashpot/cli/observe.py) | The default command: opens the dashboard, or prints a headless Workspace Snapshot. |
| | [`cli/init.py`](../src/dashpot/cli/init.py) | `dashpot init`: declares the current Repository a Project. |
| | [`cli/work.py`](../src/dashpot/cli/work.py) | `dashpot work`: Issue work for the enclosing Agent Session, and Worker Assignments. |
| | [`cli/worktrees.py`](../src/dashpot/cli/worktrees.py) | `dashpot worktree` and `dashpot branch`: create, check and remove Issue Worktrees, delete Branches. |
| | [`cli/sources.py`](../src/dashpot/cli/sources.py) | `dashpot issue` and `dashpot pr`: read-only questions to the configured Query Source. |
| | [`cli/integrate.py`](../src/dashpot/cli/integrate.py) | `dashpot integrate`: install, check or remove a Harness Integration. |
| | [`cli/preflight.py`](../src/dashpot/cli/preflight.py) | `dashpot preflight codex`: report an operator-written launch profile's capabilities and remedies. |
| Codex launch preflight | [`preflight.py`](../src/dashpot/preflight.py) | Resolves Repository paths, validates sandbox probe results, and publishes the bounded capability report. |
| | [`preflight_probe.py`](../src/dashpot/preflight_probe.py) | Standard-library-only, bounded provisioning queries inside the named Codex profile; emits boolean observations only. |
| | [`preflight_permissions.py`](../src/dashpot/preflight_permissions.py) | Tells whether a launch profile drops the user's own Codex permissions profile, reading only profile names, and whether `sandbox_mode` is set, from two files. |
| | [`cli/map.py`](../src/dashpot/cli/map.py) | `dashpot map`: finds the place asked about, and shows its Function Map as text, JSON or a picture, or opens it to move over. Given a directory or nothing, draws every import of the checkout, or opens the map of them; given a file alone, opens what it defines. |
| | [`cli/map_lines.py`](../src/dashpot/cli/map_lines.py) | The lines of `dashpot map --print`. |
| | [`cli/map_picture.py`](../src/dashpot/cli/map_picture.py) | The lines of `dashpot map --draw`, in a terminal's colours. |
| | [`cli/trust.py`](../src/dashpot/cli/trust.py) | `dashpot trust`: gives, lists and takes back Trust, and puts a question at a terminal. |
| | [`cli/map_imports.py`](../src/dashpot/cli/map_imports.py) | The picture `dashpot map --draw` prints of a checkout's imports: what is open, and which directory has its lines drawn. |
| | [`cli/events.py`](../src/dashpot/cli/events.py) | `dashpot events`: read the Event Log, or remove its older files. |
| Hook publisher | [`hook.py`](../src/dashpot/hook.py) | What every lifecycle hook that reports an event runs: reads one hook event from standard input and publishes it. |
| Composition | [`composition.py`](../src/dashpot/composition.py) | Builds the collector and Query Sources for an entry point, and composes Cleanup's preview, selection and execution into a report. |
| Headless output | [`serialization.py`](../src/dashpot/serialization.py) | The published JSON contract: one document shape per command. |

## Declared work

| Concept | Module | Role |
| --- | --- | --- |
| Project | [`project/init.py`](../src/dashpot/project/init.py) | Writes a new Project configuration into the current Repository. |
| | [`project/project_config.py`](../src/dashpot/project/project_config.py) | Reads the Project configuration tracked at a Worktree's root, and decides which checkout's Local Issues are read. |
| Workspace, Repository Anchor | [`project/anchors.py`](../src/dashpot/project/anchors.py) | The Workspace and Repository Anchor values. |
| | [`project/workspace.py`](../src/dashpot/project/workspace.py) | Loads the Workspace inventory and resolves its Repository Anchors to one Project. |
| | [`project/settings.py`](../src/dashpot/project/settings.py) | Machine-local settings — the Worktree Root, Refresh Periods, idle period and Event Level — and the configuration directory they share with the Workspace inventory. |
| Issue Profile | [`core/issue_profile.py`](../src/dashpot/core/issue_profile.py) | Validates the source-neutral facts every Issue Source conforms its Issues to. |
| Issue Source | [`issues/issue_sources.py`](../src/dashpot/issues/issue_sources.py) | The Issue Source seam, and the parser of the Issue Hints that name Issues. |
| | [`issues/source_factories.py`](../src/dashpot/issues/source_factories.py) | Builds the Issue Source a Project's configuration declares. |
| | [`issues/retaining_source.py`](../src/dashpot/issues/retaining_source.py) | Retains a complete source observation through a diagnosed refresh failure. |
| GitHub Issue | [`issues/github_issues.py`](../src/dashpot/issues/github_issues.py) | Observes a GitHub Issue Source and conforms its Issues, with their Linked Pull Requests, to the Issue Profile. |
| Local Issue | [`issues/local_markdown_issues.py`](../src/dashpot/issues/local_markdown_issues.py) | Observes a Local Markdown Issue Source and conforms its Issues to the Issue Profile. |
| Issue Hint | [`issues/issue_resolution.py`](../src/dashpot/issues/issue_resolution.py) | Resolves an Issue Hint to one Issue through the configured Issue Source. |
| Ready Issue, Open Blocker | [`issues/lifecycle.py`](../src/dashpot/issues/lifecycle.py) | Decides which Issues a lifecycle choice lists: open, Ready, closed or all. |
| Issue search and order | [`issues/search.py`](../src/dashpot/issues/search.py) | Parses the search subset item lists share, and matches Issues against it. |
| | [`issues/ordering.py`](../src/dashpot/issues/ordering.py) | Derives the facts Issues are ordered by: priority, comment activity, dates. |
| Pull Request | [`issues/pull_request_sources.py`](../src/dashpot/issues/pull_request_sources.py) | The seam for observing a complete Pull Request collection. |
| | [`issues/github_pull_requests.py`](../src/dashpot/issues/github_pull_requests.py) | Observes a Project's GitHub Pull Requests as one bounded complete collection. |
| | [`issues/merged_pull_requests.py`](../src/dashpot/issues/merged_pull_requests.py) | Asks GitHub for the Pull Requests that merged Branches, each at one commit, on a Cleanup's request alone. |
| GitHub gateway, Refresh Budget, Rate Limit Pause | [`github/github.py`](../src/dashpot/github/github.py) | Asks GitHub through `gh`: classifies failures as Diagnostics, bounds a refresh by its Refresh Budget, and holds requests through a Rate Limit Pause. |
| | [`github/authentication.py`](../src/dashpot/github/authentication.py) | Names the cause of a GitHub authentication failure: the credential source `gh` used, and whether the credential was missing, could not be read, or was rejected. |
| | [`github/github_wire.py`](../src/dashpot/github/github_wire.py) | The selected GitHub response shapes and GraphQL field selections. |
| Repository Identity on GitHub | [`github/github_repository.py`](../src/dashpot/github/github_repository.py) | Identifies a GitHub repository: the reference a remote names, and its durable id. |

## Source queries

| Concept | Module | Role |
| --- | --- | --- |
| Query Source, Query Page | [`queries/pages.py`](../src/dashpot/queries/pages.py) | Query Pages, their requests, and the Query Source contract. |
| | [`queries/cached_source.py`](../src/dashpot/queries/cached_source.py) | Keeps a Query Source's failures and bounded last-good observations behind one seam. |
| | [`queries/github_queries.py`](../src/dashpot/queries/github_queries.py) | The GitHub Query Source: pages, Project Totals and Resolved Issues without reading whole history; and the one for only the Pull Requests of a Local Markdown Project. |
| | [`queries/markdown_queries.py`](../src/dashpot/queries/markdown_queries.py) | The Local Markdown Query Source, over a deterministic revision of the Local Issue documents. |
| Page navigation | [`queries/page_navigation.py`](../src/dashpot/queries/page_navigation.py) | Retains the bounded accepted pages a person moves between, never reconstructing evicted ones. |

## Observation

| Concept | Module | Role |
| --- | --- | --- |
| Workspace Snapshot | [`core/model.py`](../src/dashpot/core/model.py) | The published observation read model: the Workspace Snapshot, its Projects and Agent Runs. |
| Diagnostic | [`core/diagnostics.py`](../src/dashpot/core/diagnostics.py) | The published Diagnostic, apart from the read model so a hook loads it alone. |
| | [`core/observation_errors.py`](../src/dashpot/core/observation_errors.py) | Names the expected failures an observation boundary contains. |
| Observation scheduling | [`observation/collect.py`](../src/dashpot/observation/collect.py) | The `ObservationCoordinator`: observes each Project's keys, generation by generation, and publishes the Workspace Snapshot. |
| | [`observation/keys.py`](../src/dashpot/observation/keys.py) | Names the scheduled observations, and carries their tickets and outcomes. |
| Observation store | [`observation/observation_store.py`](../src/dashpot/observation/observation_store.py) | Holds the accepted observations per Project and derives the Workspace Snapshot from them. |
| | [`observation/paged_store.py`](../src/dashpot/observation/paged_store.py) | Joins Query Pages and Resolved Issues into the store the dashboard reads. |
| Pane read models | [`observation/list_result.py`](../src/dashpot/observation/list_result.py) | Carries one list query's rows and summary together. |
| | [`observation/issue_list.py`](../src/dashpot/observation/issue_list.py) | The Issues pane read model. |
| | [`observation/pull_request_list.py`](../src/dashpot/observation/pull_request_list.py) | The Pull Requests pane read model. |
| | [`observation/session_list.py`](../src/dashpot/observation/session_list.py) | The Sessions pane read model: every active Agent Session, once, with a row for each Worker its run assigned. |
| | [`observation/worktree_list.py`](../src/dashpot/observation/worktree_list.py) | The Worktrees pane read model: every Observation Target, once. |
| | [`observation/branch_list.py`](../src/dashpot/observation/branch_list.py) | The Branches pane read model: every Branch, once by name. |
| | [`observation/related_rows.py`](../src/dashpot/observation/related_rows.py) | Selects the related rows a focused pane emphasises in the others. |
| Repository State, Branch, Integration Branch | [`repository/observe.py`](../src/dashpot/repository/observe.py) | Observes a Repository's Observation Targets, Branches and their integration. |
| | [`repository/refs.py`](../src/dashpot/repository/refs.py) | Names a Repository's Branch refs and chooses its Integration Branch among them. |
| | [`repository/scratch_objects.py`](../src/dashpot/repository/scratch_objects.py) | Gives a comparison merge a temporary directory to write its objects to, outside the Repository. |
| Worktree topology | [`core/worktree_paths.py`](../src/dashpot/core/worktree_paths.py) | Locates paths within a Repository's Worktrees, without loading Git observation. |
| | [`repository/worktrees/records.py`](../src/dashpot/repository/worktrees/records.py) | Locates and identifies Worktrees in Git's topology records. |

## Repository mutations

The modules that change a Repository — a Remote Fetch, an Issue Worktree's
creation, a Cleanup — and the checks a Cleanup runs before it. Each change runs
only on explicit invocation and touches only what it names; observation never
calls them. The `work` commands, which change the Work Store, are under
[Agent Sessions](#agent-sessions).

| Concept | Module | Role |
| --- | --- | --- |
| Remote Fetch | [`repository/fetch.py`](../src/dashpot/repository/fetch.py) | Fetches every remote of one Repository Anchor on explicit invocation. |
| Issue Worktree, Worktree Root | [`repository/worktrees/create.py`](../src/dashpot/repository/worktrees/create.py) | Prepares an Issue Worktree after validating its plan. |
| | [`repository/worktrees/base.py`](../src/dashpot/repository/worktrees/base.py) | Resolves a new Worktree's base ref and commit. |
| Cleanup | [`repository/cleanup/__init__.py`](../src/dashpot/repository/cleanup/__init__.py) | The Cleanup seam the CLI, serialization and dashboard import. |
| | [`repository/cleanup/targets.py`](../src/dashpot/repository/cleanup/targets.py) | Cleanup requests, targets, blockers and preview evidence. |
| | [`repository/cleanup/preview.py`](../src/dashpot/repository/cleanup/preview.py) | Inspects Cleanup targets without mutating their Repository. |
| | [`repository/cleanup/destination.py`](../src/dashpot/repository/cleanup/destination.py) | Tells which repository a push to a remote reaches, and spells pushes of one Branch. |
| | [`repository/cleanup/obstacles.py`](../src/dashpot/repository/cleanup/obstacles.py) | Assesses each thing that obstructs removing a Worktree or deleting its Branch. |
| | [`repository/cleanup/assessment.py`](../src/dashpot/repository/cleanup/assessment.py) | Assesses removing one Worktree: the one verdict the preview and `worktree check` share. |
| | [`repository/cleanup/sub_agents.py`](../src/dashpot/repository/cleanup/sub_agents.py) | Explains a `sub-agent` blocker by its session, its assigned Workers with their own sub-agents, and its unassigned ones. |
| | [`repository/cleanup/unlisted_workers.py`](../src/dashpot/repository/cleanup/unlisted_workers.py) | Warns of a Worker declared to work in a Worktree and not listed as working. |
| | [`repository/cleanup/protection.py`](../src/dashpot/repository/cleanup/protection.py) | Names the checkouts a Cleanup never removes, and blocks a Worktree that is or holds one, or holds its Repository. |
| | [`repository/cleanup/selection.py`](../src/dashpot/repository/cleanup/selection.py) | Retains a person's Cleanup choices against refreshed evidence. |
| | [`repository/cleanup/perform.py`](../src/dashpot/repository/cleanup/perform.py) | Performs the confirmed targets after rechecking their evidence, and reports each outcome. |
| | [`repository/cleanup/adapter.py`](../src/dashpot/repository/cleanup/adapter.py) | Adapts Cleanup inspection and execution for the dashboard. |
| | [`repository/worktrees/removability.py`](../src/dashpot/repository/worktrees/removability.py) | The `dashpot worktree check` report, built on the Cleanup preview's Worktree verdict. |
| Sub-agent Override | [`repository/cleanup/override.py`](../src/dashpot/repository/cleanup/override.py) | Lets a person's acknowledgement lift the `sub-agent` blockers a preview names. |
| Finished Worktree | [`repository/cleanup/finished.py`](../src/dashpot/repository/cleanup/finished.py) | Tells whether a Worktree is finished, and names each condition it fails. |
| | [`repository/cleanup/finished_worktrees.py`](../src/dashpot/repository/cleanup/finished_worktrees.py) | Lists a Project's Finished Worktrees, and removes the confirmed ones in turn. |

## Agent Sessions

| Concept | Module | Role |
| --- | --- | --- |
| Harness | [`core/harness_names.py`](../src/dashpot/core/harness_names.py) | The closed set of Harnesses, the names a person reads, and the last verified release of each. |
| Harness Adapter | [`sessions/harnesses.py`](../src/dashpot/sessions/harnesses.py) | The Harness Adapters: how each harness identifies an Agent Session and which events locate it. |
| Host Process, Session Liveness | [`sessions/processes.py`](../src/dashpot/sessions/processes.py) | Observes host processes, harness ancestry and PID-namespace isolation, and lists this user's processes. |
| | [`sessions/liveness.py`](../src/dashpot/sessions/liveness.py) | Derives Session Liveness from a session's recorded Host Process. |
| | [`sessions/session_matching.py`](../src/dashpot/sessions/session_matching.py) | Keeps Agent Session Identity apart from shared Host Process evidence. |
| Background Command | [`sessions/working_directories.py`](../src/dashpot/sessions/working_directories.py) | Finds the processes on this host whose working directory is inside a directory. |
| Hook publication, Session History | [`sessions/hook_publish.py`](../src/dashpot/sessions/hook_publish.py) | Publishes a hook event to its Agent Session's record stores. |
| | [`sessions/hook_records.py`](../src/dashpot/sessions/hook_records.py) | The hook record and its store: what each event writes, under the store's lock. |
| | [`sessions/record_places.py`](../src/dashpot/sessions/record_places.py) | Where hook records are kept, and what a session's record is named. |
| Turn Report | [`sessions/turn_reports.py`](../src/dashpot/sessions/turn_reports.py) | What a harness says of a turn no prompt announced, and whether it changes the session's record. |
| Sub-agent, Issue work | [`sessions/work_refusal.py`](../src/dashpot/sessions/work_refusal.py) | Refuses a Claude Code Sub-agent's `dashpot work` commands that change Issue work, before they run. |
| Sub-agent | [`sessions/subagent_parents.py`](../src/dashpot/sessions/subagent_parents.py) | Follows each Sub-agent's parents, and groups a session's Sub-agents under its assigned Workers. |
| | [`sessions/claude_subagent_metadata.py`](../src/dashpot/sessions/claude_subagent_metadata.py) | Reads what started a Claude Code Sub-agent from the metadata file Claude Code keeps of it. |
| | [`sessions/hook_scan.py`](../src/dashpot/sessions/hook_scan.py) | Classifies and scans hook records into each session's Session History. |
| | [`sessions/hook_claims.py`](../src/dashpot/sessions/hook_claims.py) | Validates a claimed Agent Session Identity against hook evidence. |
| | [`sessions/deferred_end.py`](../src/dashpot/sessions/deferred_end.py) | Settles a deferred `SessionEnd`: a managed Codex daemon's by the daemon's fate and whether the session has started again, and a Claude Code `--bg` session's by whether it has started again. |
| Publisher Generation, Publisher Record | [`sessions/opencode_publish.py`](../src/dashpot/sessions/opencode_publish.py) | Translates an OpenCode plugin publication into the shared hook record rules. |
| | [`sessions/opencode_publisher_records.py`](../src/dashpot/sessions/opencode_publisher_records.py) | Keeps the Publisher Record of one hook store's OpenCode sessions. |
| Agent Session labels | [`sessions/session_labels.py`](../src/dashpot/sessions/session_labels.py) | Formats an Agent Session's display label, never its identity. |
| Leaving a Worktree, resuming a session | [`sessions/session_exits.py`](../src/dashpot/sessions/session_exits.py) | Names each harness's way to move or end a session, its resume command, and what clears the Sub-agents it lists, for every surface that tells a person. |
| Showing a session's tmux pane | [`sessions/session_panes.py`](../src/dashpot/sessions/session_panes.py) | On `Enter`, finds the pane of an Agent Session's Host Process, or of the OpenCode terminal that displays it, and switches the dashboard's tmux client there; it changes no session. |
| Displayed-Session Record | [`sessions/displayed_sessions.py`](../src/dashpot/sessions/displayed_sessions.py) | Reads the fresh records OpenCode's terminal clients keep of the session each displays; it writes and removes none. |
| Agent Run | [`sessions/agent_runs.py`](../src/dashpot/sessions/agent_runs.py) | Observes Agent Runs and Agent Sessions across the Work Stores and hook stores. |
| Orphaned Agent Run | [`sessions/orphaned_runs.py`](../src/dashpot/sessions/orphaned_runs.py) | Tells an Orphaned Agent Run by the one rule observation, `work`, Cleanup and hooks share, and finds the one a session is told of. |
| Issue Binding | [`sessions/agent_bindings.py`](../src/dashpot/sessions/agent_bindings.py) | Validates observed Agent Runs' Issue Bindings against the Issues. |
| Issue work | [`sessions/session_identity.py`](../src/dashpot/sessions/session_identity.py) | Identifies the Agent Session enclosing a `work` command. |
| Person or agent | [`sessions/person.py`](../src/dashpot/sessions/person.py) | Says why a command may be an agent's rather than a person's, for what only a person may do. |
| | [`sessions/work.py`](../src/dashpot/sessions/work.py) | Declares, relocates, ends and shows Issue work for the enclosing Agent Session. |
| Ended-Run Notice | [`sessions/ended_run_notices.py`](../src/dashpot/sessions/ended_run_notices.py) | Leaves a Codex session word of the Agent Run its end ended, and hands it over once. |
| Work Store | [`sessions/work_store.py`](../src/dashpot/sessions/work_store.py) | Persists and reads each Agent Session's active Issue work at one Worktree. |
| Relocation Intent, Live Relocation | [`sessions/work_reconciliation.py`](../src/dashpot/sessions/work_reconciliation.py) | Reconciles Agent Runs from published hook events: ends, continues, carries and completes relocations. |
| Worker Assignment | [`sessions/worker_assignments.py`](../src/dashpot/sessions/worker_assignments.py) | Assigns a Lead's working Sub-agents, as Workers, to Issues, and ends those assignments. |
| | [`sessions/worker_evidence.py`](../src/dashpot/sessions/worker_evidence.py) | Reads what a Lead's hook records report of its assigned Workers. |
| | [`core/assigned_worker.py`](../src/dashpot/core/assigned_worker.py) | The published Worker, with its assignment and observed state. |
| Harness Integration | [`sessions/integrate/__init__.py`](../src/dashpot/sessions/integrate/__init__.py) | The integration seam the CLI imports. |
| | [`sessions/integrate/registry.py`](../src/dashpot/sessions/integrate/registry.py) | What each harness's integration installs and where, and the skills and agents it bundles. |
| | [`sessions/integrate/environment.py`](../src/dashpot/sessions/integrate/environment.py) | What one `integrate` command installs and asks of its host: the bundled skills and agents, the harness version probe, the Codex hook probe, the process lookup, the list of the user's processes and the environment variables, the process's own by default. |
| | [`sessions/integrate/harness.py`](../src/dashpot/sessions/integrate/harness.py) | Installs, removes, checks and describes one harness's integration. |
| | [`sessions/integrate/across.py`](../src/dashpot/sessions/integrate/across.py) | Installs, refreshes and reports several harnesses' integrations in one command, and tells whether any harness is integrated. |
| | [`sessions/integrate/arguments.py`](../src/dashpot/sessions/integrate/arguments.py) | Refuses `dashpot integrate` arguments that name no one action, and totals its harnesses' reports. |
| | [`sessions/integrate/installer.py`](../src/dashpot/sessions/integrate/installer.py) | The interface a hook installer implements. |
| | [`sessions/integrate/hooks_file.py`](../src/dashpot/sessions/integrate/hooks_file.py) | Installs, removes and reports Dashpot's handlers in a Codex or Claude Code hooks file, and records the events it registered there. |
| | [`sessions/integrate/claude_code_mod.py`](../src/dashpot/sessions/integrate/claude_code_mod.py) | Installs, removes and reports Claude Code's managed mod, beside its hooks file. |
| | [`sessions/integrate/codex_hooks.py`](../src/dashpot/sessions/integrate/codex_hooks.py) | Asks Codex which hooks it loads, and reports which of Dashpot's it skips as unapproved, changed, disabled or not loaded. |
| | [`sessions/integrate/codex_snapshots.py`](../src/dashpot/sessions/integrate/codex_snapshots.py) | Warns of a credential-named variable in a Codex shell snapshot that other users can read or that outlived its thread, naming variables and modes, never a value. |
| | [`sessions/integrate/opencode_plugin.py`](../src/dashpot/sessions/integrate/opencode_plugin.py) | Installs, removes and reports OpenCode's managed server and terminal plugins, and the OpenCode they run under. |
| | [`sessions/integrate/opencode_configuration.py`](../src/dashpot/sessions/integrate/opencode_configuration.py) | Finds the configuration directories OpenCode reads, and reports other definitions of a bundled agent in them. |
| | [`sessions/integrate/releases.py`](../src/dashpot/sessions/integrate/releases.py) | Asks a harness on PATH for its version, and compares a release with the last verified one. |
| | [`sessions/integrate/skill_copies.py`](../src/dashpot/sessions/integrate/skill_copies.py) | Manages each harness's copy of a bundled skill. |
| | [`sessions/integrate/agent_copies.py`](../src/dashpot/sessions/integrate/agent_copies.py) | Manages each harness's copy of a bundled agent. |
| | [`sessions/integrate/writes.py`](../src/dashpot/sessions/integrate/writes.py) | Checks every destination `integrate` writes before writing any, then writes each. |
| | [`sessions/integrate/publisher.py`](../src/dashpot/sessions/integrate/publisher.py) | Binds a managed plugin or mod to the hook publisher, and reports the publisher `integrate` binds and the linked Worktree it may live in. |
| | [`sessions/integrate/diagnostics.py`](../src/dashpot/sessions/integrate/diagnostics.py) | Reports failed hook runs, the session record stores and the Agent Session Identity claimed where `--status` runs. |
| Bundled skills, agent, plugins and mod | [`skills/dashpot-issue-work/`](../src/dashpot/skills/dashpot-issue-work/) | The model-invoked skill for Issue work: opt-in, Worktree dispatch, handoff, recovery and finish. |
| | [`skills/dashpot-execute-issues/`](../src/dashpot/skills/dashpot-execute-issues/) | The user-invoked skill a Lead runs to land an Arc of Issues through Workers. |
| | [`agents/dashpot-worker.md`](../src/dashpot/agents/dashpot-worker.md) | The OpenCode agent each Worker of `dashpot-execute-issues` runs as, denied OpenCode's session move and creation, its questions, and every other agent as a Sub-agent. |
| | [`plugins/claude-code/.claude-plugin/plugin.json`](../src/dashpot/plugins/claude-code/.claude-plugin/plugin.json) | The manifest that names the Claude Code mod. |
| | [`plugins/claude-code/hooks/hooks.json`](../src/dashpot/plugins/claude-code/hooks/hooks.json) | Names the mod's module to Claude Code. |
| | [`plugins/claude-code/hooks/register.js`](../src/dashpot/plugins/claude-code/hooks/register.js) | The Claude Code mod that tells the hook publisher when a permission prompt opens, when none is open, and when a turn goes on after its `Stop`. |
| | [`plugins/opencode.js`](../src/dashpot/plugins/opencode.js) | The OpenCode plugin that hands OpenCode's own session events to the hook publisher, in OpenCode's order. |
| | [`plugins/opencode-tui.js`](../src/dashpot/plugins/opencode-tui.js) | The OpenCode terminal plugin that keeps the Displayed-Session Record of its own client, and clears those of dead ones. |

## Presentation

| Concept | Module | Role |
| --- | --- | --- |
| Dashboard | [`ui/launch.py`](../src/dashpot/ui/launch.py) | Assembles the dashboard around one collector and runs it until it closes. |
| Peer Screen | [`ui/app.py`](../src/dashpot/ui/app.py) | `DashpotApp` and two of its Peer Screens, `DashboardScreen` and `IssuesPullRequestsScreen`, with their panes. |
| | [`ui/code_map_screen.py`](../src/dashpot/ui/code_map_screen.py) | The third Peer Screen: names the checkout it maps, changes it, and says why there is no map. |
| | [`ui/peer_screen.py`](../src/dashpot/ui/peer_screen.py) | What the Peer Screens share: their status bar, alert, Diagnostics and Footer, and that a switch neither restyles a screen nor rebuilds a Footer that has not changed. |
| | [`dashpot.tcss`](../src/dashpot/dashpot.tcss) | The dashboard's stylesheet, which `ui/app.py` loads from the package root. |
| | [`ui/messages.py`](../src/dashpot/ui/messages.py) | The messages the dashboard posts to itself: off-loop outcomes and a layout. |
| | [`ui/status_bar.py`](../src/dashpot/ui/status_bar.py) | Renders navigation and exact Project Totals on every Peer Screen. |
| | [`ui/navigation_summary.py`](../src/dashpot/ui/navigation_summary.py) | Derives the Peer Screen navigation summary from Project Totals. |
| | [`ui/alerts.py`](../src/dashpot/ui/alerts.py) | The alert line and the Diagnostics box. |
| Observation runners | [`ui/observation_runner.py`](../src/dashpot/ui/observation_runner.py) | Runs the keyed observations behind the dashboard, one per key at a time, and sizes its thread pool. |
| | [`ui/page_runner.py`](../src/dashpot/ui/page_runner.py) | Runs the source queries behind the pages, totals and Resolved Issues. |
| Unattended Pause | [`ui/attendance.py`](../src/dashpot/ui/attendance.py) | Whether anyone attends the dashboard, and the Unattended Pause while nobody does. |
| List panes | [`ui/panes.py`](../src/dashpot/ui/panes.py) | Declares each list pane once: what it shows, reads, controls and relates. |
| | [`ui/list_pane.py`](../src/dashpot/ui/list_pane.py) | Presents content-sized, read-only lists in a Peer Screen's pane row. |
| | [`ui/list_rows.py`](../src/dashpot/ui/list_rows.py) | The widget-free shape of a pane row: its columns, cells and clipping. |
| | [`ui/pane_layout.py`](../src/dashpot/ui/pane_layout.py) | The height arithmetic that fits list panes within a Peer Screen. |
| | [`ui/session_cells.py`](../src/dashpot/ui/session_cells.py) | The Sessions pane's columns, state Glyphs, cells and title. |
| | [`ui/session_table.py`](../src/dashpot/ui/session_table.py) | Dispatches the Sessions pane's keyboard actions apart from mouse selection. |
| | [`ui/worktree_cells.py`](../src/dashpot/ui/worktree_cells.py) | The Worktrees pane's columns, colours and cells. |
| | [`ui/worktree_table.py`](../src/dashpot/ui/worktree_table.py) | Dispatches Worktree keyboard activation apart from mouse selection. |
| | [`ui/branch_cells.py`](../src/dashpot/ui/branch_cells.py) | The Branches pane's columns, Glyphs and cells. |
| | [`ui/pull_request_cells.py`](../src/dashpot/ui/pull_request_cells.py) | The Pull Requests pane's columns, Glyphs and cells. |
| Issue table | [`ui/issue_table.py`](../src/dashpot/ui/issue_table.py) | The Issue table's column catalogue and view state. |
| | [`ui/issue_table_controller.py`](../src/dashpot/ui/issue_table_controller.py) | Drives the Issue table's submitted query, columns, rows and selection. |
| | [`ui/issue_cells.py`](../src/dashpot/ui/issue_cells.py) | The Issue table's cells, Glyphs and chips. |
| | [`ui/column_editor.py`](../src/dashpot/ui/column_editor.py) | Edits which Issue table columns the dashboard shows. |
| Issue Detail | [`ui/issue_view.py`](../src/dashpot/ui/issue_view.py) | The full-screen, read-only rendering of one Issue. |
| | [`ui/detail_fields.py`](../src/dashpot/ui/detail_fields.py) | Renders one selected item's detail fields. |
| Filter bars | [`ui/list_queries.py`](../src/dashpot/ui/list_queries.py) | Owns the queries the Issue and Pull Request filter bars submit. |
| | [`ui/item_filter.py`](../src/dashpot/ui/item_filter.py) | Presents a filter's status, query and matched count. |
| Glyph | [`ui/glyphs.py`](../src/dashpot/ui/glyphs.py) | The Glyph vocabulary: a rendered symbol is never separated from its meaning. |
| Legend, Column Description | [`ui/legend.py`](../src/dashpot/ui/legend.py) | The Legend: every column, Glyph and key the Peer Screens render, explained; and how a screen names its own part of it. |
| Key Action, Key Override | [`ui/key_actions.py`](../src/dashpot/ui/key_actions.py) | Every Key Action ID with its built-in key, the keys in effect, and the key names filled into text. |
| | [`ui/key_names.py`](../src/dashpot/ui/key_names.py) | Turns a key as a person writes it into the name Textual matches, and back into prose. |
| | [`ui/key_settings.py`](../src/dashpot/ui/key_settings.py) | Loads the Key Overrides and refuses any that would lose an action. |
| Tables and widgets | [`ui/focus_table.py`](../src/dashpot/ui/focus_table.py) | A table whose row cursor shows only while focused, with a header tooltip for each column, and whose string cells are shown as written, never read as markup. |
| | [`ui/spread_table.py`](../src/dashpot/ui/spread_table.py) | A table whose columns share its spare width. |
| | [`ui/keyed_table.py`](../src/dashpot/ui/keyed_table.py) | Keeps a keyed table's selection across refreshes. |
| | [`ui/marked_widgets.py`](../src/dashpot/ui/marked_widgets.py) | `MarkedSelectionList` and `MarkedCheckbox`: toggles whose `X` shows only when on. |
| Remote Fetch on `f` | [`ui/fetch_flow.py`](../src/dashpot/ui/fetch_flow.py) | Runs the Remote Fetch a person asks for, one Project at a time. |
| Reviewing a Worktree's changes | [`repository/change_review.py`](../src/dashpot/repository/change_review.py) | Works out the commit to compare with and opens the review on `d`, through `review_command` or hunk; it changes nothing. |
| | [`ui/review_table.py`](../src/dashpot/ui/review_table.py) | Requests a review of the Worktree a Sessions or Worktrees row names. |
| Opening a Worktree | [`repository/worktree_launcher.py`](../src/dashpot/repository/worktree_launcher.py) | Opens the selected Worktree on `Enter` through one bounded launcher request; it changes nothing. |
| Cleanup on `x` | [`ui/cleanup_flow.py`](../src/dashpot/ui/cleanup_flow.py) | Runs a Cleanup: preview, confirm, perform, re-observe. |
| | [`ui/cleanup_view.py`](../src/dashpot/ui/cleanup_view.py) | The Cleanup dialog: each target's choice, blockers, consequences and evidence; and `RemovalDialog`, the arrow keys it shares with the list below. |
| Cleanup of Finished Worktrees on `X` | [`ui/finished_flow.py`](../src/dashpot/ui/finished_flow.py) | Runs it: list, confirm once, remove each, report. |
| | [`ui/finished_view.py`](../src/dashpot/ui/finished_view.py) | The list of Finished Worktrees, and the report of their removals. |
| Runtime screen | [`ui/runtime_view.py`](../src/dashpot/ui/runtime_view.py) | The Runtime screen that holds the Events and Stats tabs. |
| | [`ui/runtime_events_view.py`](../src/dashpot/ui/runtime_events_view.py) | The Events tab: Runtime Events, this dashboard's or the Event Log files', one per row. |
| | [`ui/event_files.py`](../src/dashpot/ui/event_files.py) | Reads and filters a Project's Event Log files for the Events tab, off the event loop. |
| | [`ui/runtime_stats_view.py`](../src/dashpot/ui/runtime_stats_view.py) | The Stats tab: this dashboard's Runtime Stats. |

## Code Map

| Concept | Module | Role |
| --- | --- | --- |
| Code Map, Function Map | [`codeflow/model.py`](../src/dashpot/codeflow/model.py) | The values of the Code Map: a `Symbol`, a `Link` between two, and the `FunctionMap` around a Focus. |
| | [`codeflow/links.py`](../src/dashpot/codeflow/links.py) | Builds the Function Map of a Focus: every Link in and out of it, and what could not be told. |
| | [`codeflow/document.py`](../src/dashpot/codeflow/document.py) | The Pydantic models of the `dashpot map --json` document. |
| Possible Use | [`codeflow/possible.py`](../src/dashpot/codeflow/possible.py) | Finds the uses of a name that a language server leaves out, and those it cannot explain. |
| Override | [`codeflow/overrides.py`](../src/dashpot/codeflow/overrides.py) | Finds what a method or field replaces in base classes, and what replaces it in subclasses. |
| | [`codeflow/answers.py`](../src/dashpot/codeflow/answers.py) | Asks a language server about the names of a checkout, and reads its answers as Symbols. |
| | [`codeflow/checkout.py`](../src/dashpot/codeflow/checkout.py) | The files of one language in a checkout: which there are, which have a name in their text, and what each says. |
| Picture of a Function Map | [`codeflow/picture.py`](../src/dashpot/codeflow/picture.py) | Draws a Function Map as data: rows of text, where each entry is, and which are next to each other. |
| | [`codeflow/entries.py`](../src/dashpot/codeflow/entries.py) | What the picture lists on each side, in which order and groups, and what it says in words. |
| | [`codeflow/canvas.py`](../src/dashpot/codeflow/canvas.py) | Text at its places in terminal cells, cut or wrapped to a width, and the lines that join it. |
| Code of an entry | [`codeflow/passage.py`](../src/dashpot/codeflow/passage.py) | Which lines of a file an entry is about, and those lines read from it, made safe to draw and cut where they are too long. |
| | [`ui/code_pane.py`](../src/dashpot/ui/code_pane.py) | Shows those lines between the map and the strip, coloured and wrapped, and says where they are from. |
| Map to move over | [`codeflow/reader.py`](../src/dashpot/codeflow/reader.py) | Reads the Function Maps of one checkout while a map is open: one language server, what it answered, and when files changed. |
| | [`ui/function_map.py`](../src/dashpot/ui/function_map.py) | The map of one function after another: moving, going in and back, groups, the filter, reading ahead, and what the strip says of it. |
| | [`ui/picture_view.py`](../src/dashpot/ui/picture_view.py) | Paints a picture with one entry selected, and scrolls to keep that in view. |
| | [`ui/code_map.py`](../src/dashpot/ui/code_map.py) | The whole widget: the maps a person went through, from the imports into a function and back, and what they share. |
| | [`ui/map_step.py`](../src/dashpot/ui/map_step.py) | What each of those maps has in common: going in and out, the title row, and the strip. |
| Title Row | [`ui/map_title.py`](../src/dashpot/ui/map_title.py) | The row over every view: the Worktree's name, and the Marks, a message or what is typed. |
| Strip | [`ui/map_strip.py`](../src/dashpot/ui/map_strip.py) | The rows under every view: what is selected, and how much the map leaves out, doubts and notes, cut to the room there is. |
| Mark | [`ui/map_marks.py`](../src/dashpot/ui/map_marks.py) | What each mark means, in a few words and in full: the one place that says it. |
| Information Screen | [`ui/information_screen.py`](../src/dashpot/ui/information_screen.py) | Shows parts of text, terms and keys in full over any screen; knows nothing of a map. |
| | [`ui/screen_information.py`](../src/dashpot/ui/screen_information.py) | What `?` explains on a screen of the dashboard: its keys and its sections of the Legend, as those parts. |
| | [`ui/map_information.py`](../src/dashpot/ui/map_information.py) | Puts what is known of a map into those parts. |
| | [`codeflow/map_notes.py`](../src/dashpot/codeflow/map_notes.py) | Sorts what is said of a map, in full, into left out, in doubt, notes, and what always holds. |
| | [`ui/map_footer.py`](../src/dashpot/ui/map_footer.py) | The key bar under a map, which leaves out whole keys where there is no room. |
| | [`ui/endings.py`](../src/dashpot/ui/endings.py) | The signals that close the dashboard and `dashpot map` as their own key does, and the status that gives. |
| | [`ui/map_app.py`](../src/dashpot/ui/map_app.py) | The app around the widget that `dashpot map` opens, and how it ends. |
| | [`ui/mapped_checkout.py`](../src/dashpot/ui/mapped_checkout.py) | Finds the checkout that the dashboard maps, with what reads it, when the Code Map is first shown. |
| | [`ui/open_places.py`](../src/dashpot/ui/open_places.py) | Opens the Places that a map asks for, each once at a time, and says why one did not open. |
| Changed Symbol | [`codeflow/changes.py`](../src/dashpot/codeflow/changes.py) | Reads what differs between a commit and a checkout as it now is, as Symbols by file; runs no program of the checkout's. |
| | [`codeflow/changes_picture.py`](../src/dashpot/codeflow/changes_picture.py) | Lists those by file, with the tests in a group, and says what the list leaves out. |
| | [`ui/changes_view.py`](../src/dashpot/ui/changes_view.py) | The list to move over, which `m` on a row opens: reads it on a thread, and goes into a file or function. |
| Outline | [`codeflow/outline.py`](../src/dashpot/codeflow/outline.py) | Reads what a file defines, and draws the list of it. |
| | [`ui/file_functions.py`](../src/dashpot/ui/file_functions.py) | The list of a file's functions, classes and values, from which one goes into a Function Map. |
| Place, sent by `--goto` | [`codeflow/channel.py`](../src/dashpot/codeflow/channel.py) | Sends a Place to the map open on a checkout that was used last, over a socket only the same user can reach. |
| Place, opened on `v` | [`repository/editor_launcher.py`](../src/dashpot/repository/editor_launcher.py) | Opens a Place in the person's editor, through `editor_command` or in a tmux window; it changes nothing. |
| Language seam | [`codeflow/language.py`](../src/dashpot/codeflow/language.py) | `Language` and the `Source` it reads a file into: all that shared code knows of a programming language. |
| | [`codeflow/languages.py`](../src/dashpot/codeflow/languages.py) | The languages the Code Map reads, and which one a file is in. |
| | [`codeflow/python/language.py`](../src/dashpot/codeflow/python/language.py) | Python's files, its language servers ty and basedpyright, and how each is started and set up. |
| | [`codeflow/python/environment.py`](../src/dashpot/codeflow/python/environment.py) | Tells which checkout a Python environment kept elsewhere is for. |
| | [`codeflow/python/source.py`](../src/dashpot/codeflow/python/source.py) | Reads the Symbols of a Python file, and what it calls, names, sets and builds on, with the standard library's parser. |
| | [`codeflow/python/tests_setting.py`](../src/dashpot/codeflow/python/tests_setting.py) | Reads from pytest's settings which files of a checkout are tests, and where they have imports start. |
| Language server | [`codeflow/lsp.py`](../src/dashpot/codeflow/lsp.py) | Starts a language server, asks it one question at a time under a time limit, and stops it with all it started. |
| | [`codeflow/protocol.py`](../src/dashpot/codeflow/protocol.py) | The Pydantic models of the language server protocol's answers. |
| | [`codeflow/git.py`](../src/dashpot/codeflow/git.py) | Git for a checkout that may not be trusted: no program of the checkout's runs. Also finds which checkouts' programs are a project's own. |
| Trust | [`codeflow/trust.py`](../src/dashpot/codeflow/trust.py) | Keeps a person's answer on whether a Repository's own code may run, and tells whether a Repository is still the one it was for. |
| | [`codeflow/places.py`](../src/dashpot/codeflow/places.py) | Tells which checkout a path is of, by files alone, and leaves their places out of `PATH`. |
| | [`codeflow/programs.py`](../src/dashpot/codeflow/programs.py) | Chooses the language server to ask, and says which may not run and why; words the question about Trust. Also finds another program of the person's, such as an editor. |
| Import Map | [`codeflow/import_map.py`](../src/dashpot/codeflow/import_map.py) | The values of an Import Map: what each file imports, and which files are tests or could not be read. |
| | [`codeflow/import_reader.py`](../src/dashpot/codeflow/import_reader.py) | Keeps one Import Map for all that show it while a map is open, and stops the read of it. |
| | [`ui/import_map.py`](../src/dashpot/ui/import_map.py) | The map to move over: opening directories, what is marked or shown alone, and what the strip says of it. |
| | [`codeflow/import_search.py`](../src/dashpot/codeflow/import_search.py) | Finds the files and directories of an Import Map by part of their path, and counts the matches it leaves out. |
| | [`ui/import_list.py`](../src/dashpot/ui/import_list.py) | The list beside the map, in which a person selects one import. |
| | [`ui/map_colors.py`](../src/dashpot/ui/map_colors.py) | The colours of every map and of the code, each made readable on its background in the theme that is on. |
| | [`ui/layers_view.py`](../src/dashpot/ui/layers_view.py) | Paints the picture with its directories' names kept in view, and scrolls to the selected Box. |
| Doubt | [`codeflow/import_details.py`](../src/dashpot/codeflow/import_details.py) | Says of one Box which files import which, and each Doubt about them. |
| | [`codeflow/imports.py`](../src/dashpot/codeflow/imports.py) | Reads the Import Map of a checkout, each language's files by its own tool, and the lines of the imports that are asked for. |
| Import Root | [`codeflow/python/imports.py`](../src/dashpot/codeflow/python/imports.py) | Guesses where Python's imports start, has ruff resolve them, and settles those it may have followed to the wrong file. Finds the line of each import's statement. |
| Box | [`codeflow/layers.py`](../src/dashpot/codeflow/layers.py) | Gathers files into Boxes by which directories are open, and puts the Boxes in layers, with loops in one. |
| | [`codeflow/import_picture.py`](../src/dashpot/codeflow/import_picture.py) | Draws an Import Map as rows of text pieces and the place of each Box, without a terminal. |

## Runtime

Four modules with near-identical names split the Event Log between them.
[`event_logs.py`](../src/dashpot/event_logs.py), at the package root, decides
where one process's Event Log is and at which Event Level, then opens it;
[`core/event_log.py`](../src/dashpot/core/event_log.py) is the writer that
open returns, appending events and timing spans;
[`core/event_log_files.py`](../src/dashpot/core/event_log_files.py) works on
the files afterwards, finding, reading, measuring and removing them; and
[`core/event_log_index.py`](../src/dashpot/core/event_log_index.py) holds what
that reader read, for the dashboard to filter. The opener sits at the root because it reads the machine-local settings
([`project/settings.py`](../src/dashpot/project/settings.py)), which `core`
may not import. [`observability-design.md`](observability-design.md#implementation)
holds the design they implement.

| Concept | Module | Role |
| --- | --- | --- |
| Event Log, Event Level | [`event_logs.py`](../src/dashpot/event_logs.py) | Opens one process's Event Log: chooses its checkout or the machine-local fallback, and its Event Level. |
| | [`core/event_log.py`](../src/dashpot/core/event_log.py) | The `EventLog` writer: appends a process's Runtime Events and times its work as spans. |
| | [`core/event_log_files.py`](../src/dashpot/core/event_log_files.py) | Finds, reads, measures and removes an Event Log's files, merging a Repository's by time. |
| | [`core/event_log_index.py`](../src/dashpot/core/event_log_index.py) | Holds the files compactly for the Events tab, reading again only those that changed. |
| Runtime Event | [`core/runtime_events.py`](../src/dashpot/core/runtime_events.py) | The closed models of every Runtime Event, and the tolerant reader of one line. |
| | [`core/event_filter.py`](../src/dashpot/core/event_filter.py) | `EventFilter`: which Runtime Events the Events tab shows, a Runtime Stats figure counts and `dashpot events` picks by kind or failure. |
| | [`core/command_outcomes.py`](../src/dashpot/core/command_outcomes.py) | Records a management command's `command.outcome` Runtime Event. |
| | [`ui/refresh_spans.py`](../src/dashpot/ui/refresh_spans.py) | Times each dashboard refresh, and every key it asks for, as spans. |
| | [`ui/change_events.py`](../src/dashpot/ui/change_events.py) | Records the Agent Session and Diagnostic changes a dashboard observes as Runtime Events. |
| Runtime Stats | [`core/runtime_stats.py`](../src/dashpot/core/runtime_stats.py) | Aggregates a dashboard's buffered Runtime Events into its Runtime Stats. |
| Running Dashpot | [`core/distribution.py`](../src/dashpot/core/distribution.py) | Describes the running Dashpot: its version, how it was installed, and its commit. |

## Shared infrastructure

| Concept | Module | Role |
| --- | --- | --- |
| Interruptible Command | [`core/commands.py`](../src/dashpot/core/commands.py) | Runs one external command to completion through a replaceable runner that a dashboard's exit can interrupt, without the inherited variables that would choose another Repository for Git. |
| tmux | [`core/tmux.py`](../src/dashpot/core/tmux.py) | Asks the tmux server Dashpot runs inside, finds the client showing the dashboard, and escapes outside text for it. |
| Git | [`core/git.py`](../src/dashpot/core/git.py) | The one Git adapter for a Repository Anchor, and the runners and timeouts every Git command uses. |
| URLs a person reads | [`core/urls.py`](../src/dashpot/core/urls.py) | Takes the credential out of a remote's URL before anybody is shown it. |
| Commands a person reads | [`core/shell.py`](../src/dashpot/core/shell.py) | Spells a command Dashpot shows a person so it survives a paste into a shell. |
| Validating seams | [`core/pydantic.py`](../src/dashpot/core/pydantic.py) | The Pydantic bases and annotated types for every validating seam. |
| | [`core/json_records.py`](../src/dashpot/core/json_records.py) | Reads strings out of untrusted hook inputs and records. |
| Project-local state | [`core/state_paths.py`](../src/dashpot/core/state_paths.py) | Locates Dashpot's own state: a configured checkout's, or the machine-local fallback. |
| | [`core/record_store.py`](../src/dashpot/core/record_store.py) | The locked, atomic JSON record store beneath the hook and Work stores. |
| | [`core/file_locks.py`](../src/dashpot/core/file_locks.py) | Per-record lock files a pruner may delete without breaking exclusion. |
| Errors | [`core/errors.py`](../src/dashpot/core/errors.py) | The CLI error contract: `DashpotError`, the one-line refusal every seam's error derives from. |
| Given path | [`core/given_paths.py`](../src/dashpot/core/given_paths.py) | Expands a path from an option, a variable or a setting, or refuses it by name on one line. |
| Working directory | [`core/working_directory.py`](../src/dashpot/core/working_directory.py) | Reads a command's working directory, refusing once it no longer exists. |
| Time and wording | [`core/timestamps.py`](../src/dashpot/core/timestamps.py) | Stamps and reads the RFC 3339 UTC instants Dashpot records, and shows them on the local clock. |
| | [`core/ages.py`](../src/dashpot/core/ages.py) | Says how long ago an observed timestamp was. |
| | [`core/text.py`](../src/dashpot/core/text.py) | Words the English a person reads the same way on every surface. |
