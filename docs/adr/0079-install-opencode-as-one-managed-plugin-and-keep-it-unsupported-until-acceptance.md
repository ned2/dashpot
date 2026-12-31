---
status: amended
date: 2026-10-02
amended-by: 0081-support-opencode-1-18-30-on-linux.md, 0090-observe-opencode-v2-through-its-own-session-identity-and-event-order.md, 0093-install-an-opencode-worker-agent-that-cannot-move-sessions.md, 0103-record-the-files-of-a-managed-skill-copy-in-a-manifest.md, 0220-find-an-opencode-sessions-pane-by-a-record-its-terminal-client-keeps.md, 0250-install-opencodes-integration-where-opencode-config-dir-points.md
---

# Install OpenCode as one managed plugin, and keep it unsupported until acceptance

Codex and Claude Code read hook definitions from a JSON file, and
`dashpot integrate` merges Dashpot's handlers into it. OpenCode has no
command hooks. It loads every JavaScript module in its global configuration
directory's `plugins/`, and finds skills in its own `skills/` and also in
Claude Code's and the shared `.agents` skill directories. The
[OpenCode design](../proposals/opencode-integration-design.md#installation-and-shared-skill-ownership)
left those installation questions open. Each supported harness release is
pinned by an acceptance run
([README](../../README.md#harness-acceptance-runs)). The OpenCode acceptance
run is the second half of [#163](https://github.com/ned2/dashpot/issues/163),
and has not yet passed.

## Decision

**The plugin.** `dashpot integrate opencode` writes one managed plugin,
`plugins/dashpot.js`, to OpenCode's global configuration directory. That
directory is `$XDG_CONFIG_HOME/opencode`, or `~/.config/opencode`. The
plugin is rendered from the asset shipped with Dashpot, bound to the
absolute path of this environment's `dashpot-opencode-hook` helper.

- **Ownership.** The plugin's first line is a marker. A file without the
  marker at that path is the user's own plugin: `integrate` refuses to
  overwrite it, and `--remove` leaves it in place.
- **Repair.** Rerunning `integrate` rewrites a plugin that differs from the
  rendered one, and leaves an identical one untouched.
- **Linked Worktrees.** A helper inside a linked Worktree is refused, as
  for the other harnesses.

**The skill.** OpenCode's integration installs and removes the Issue work
skill in `<config>/opencode/skills/` only. A copy in Claude Code's or the
`.agents` directory belongs to that harness's integration, and is never
touched by OpenCode's. `--status` warns about any such copy that differs
from the one this Dashpot ships, since OpenCode may use either. The fix it
names is that harness's own `integrate`.

**Status.** `dashpot integrate opencode --status` reports:

- whether the plugin is installed, current, and bound to an executable
  helper;
- the `opencode` release on PATH, against the measured 1.18.30;
- a warning when `OPENCODE_PURE` is set, since then OpenCode loads no
  plugin.

**Unsupported until acceptance.** `integrate` and `--status` both state that
OpenCode stays unsupported until the OpenCode acceptance run passes, and the
documentation says the same. The integration observes sessions and accepts
corroborated opt-in. No OpenCode release is accepted for Issue work before
that run.

## Considered options

- **A project-level plugin in `.opencode/plugins/`.** Rejected. It would
  have to be installed in every checkout and every Worktree. The user-level
  installation covers all of them, as for the other harnesses.
- **Register through `opencode.json`'s `plugin` list.** Rejected. That
  would edit a configuration file the user owns, where a dedicated file can
  be owned and removed whole.
- **Install the skill once, to a directory every harness reads.**
  Rejected. Removing one harness's integration would remove a skill another
  harness still uses, and no marker can say which integrations depend on
  it.

## Consequences

- Upgrading Dashpot requires rerunning `dashpot integrate opencode`.
  `--status` reports a stale plugin as an available update.
- An OpenCode started with `--pure`, or with `OPENCODE_PURE`, publishes
  nothing, and its commands cannot opt in.
- The second half of #163 measures the local TUI and accepts a release.
  Until then, no document claims OpenCode support.
- Amended by [ADR 0093](0093-install-an-opencode-worker-agent-that-cannot-move-sessions.md)
  ([#434](https://github.com/ned2/dashpot/issues/434)): `integrate opencode`
  also installs and removes the `dashpot-worker` agent. The skill rule above now
  covers more than the Issue work skill too: since
  [#418](https://github.com/ned2/dashpot/issues/418) it holds for every
  skill in the
  [bundled-skill registry](../../src/dashpot/sessions/integrate/registry.py).
- Amended by [ADR 0103](0103-record-the-files-of-a-managed-skill-copy-in-a-manifest.md)
  ([#436](https://github.com/ned2/dashpot/issues/436)): each managed skill
  copy keeps a manifest of the files Dashpot wrote into it, so an update
  removes a file a release stopped shipping and `--remove` takes it too,
  while a file the user added stays.
- Amended by [ADR 0220](0220-find-an-opencode-sessions-pane-by-a-record-its-terminal-client-keeps.md)
  ([#775](https://github.com/ned2/dashpot/issues/775)): `integrate opencode`
  installs a second plugin, for OpenCode's terminal clients, beside this one.
- Amended by [ADR 0250](0250-install-opencodes-integration-where-opencode-config-dir-points.md)
  ([#912](https://github.com/ned2/dashpot/issues/912)): with
  `OPENCODE_CONFIG_DIR` set, the directory it names is OpenCode's global
  configuration directory, and the integration goes there.
