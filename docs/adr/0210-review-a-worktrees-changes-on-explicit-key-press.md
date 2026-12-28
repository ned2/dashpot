---
status: accepted
date: 2026-12-29
---

# Review a Worktree's changes on explicit key press

The Sessions pane says that an agent is waiting. Seeing what it changed still
meant finding its Worktree, working out what to compare with, and starting a
diff tool there ([#793](https://github.com/ned2/dashpot/issues/793)). Dashpot
already knows the Worktree and the Integration Branch, for every harness and
without finding a session's pane.

## Decision

**`d` in the Sessions and Worktrees panes opens a review of the row's
Worktree.** It shows everything there since `HEAD` left the Integration
Branch, whoever changed it: commits, and staged, unstaged and untracked
changes. Like Open Worktree
([ADR 0035](0035-open-worktrees-on-explicit-key-press.md)), it is an explicit
external action: a mouse click on a row never does it, it runs off the UI loop
with a timeout, and it is not retried. Dashpot fetches nothing, writes no state
and changes no Agent Session, Agent Run or Issue Binding.

**The base is a commit id, worked out at the key press in the Worktree
itself.** It is the merge base of `HEAD` and the Integration Branch, chosen by
the one rule of [ADR 0012](0012-observe-branch-integration-by-reachability.md).
Without an Integration Branch, or a commit in common with it, it is the commit
at `HEAD`, so only uncommitted changes show. It is never the word `HEAD`, so
that commits made while the review is open stay in it.

**`review_command` opens the review, else hunk does inside tmux.** The
machine-local setting follows the rules of `worktree_open_command`, with a
`{base}` argument beside `{path}`. A command that fails, or a settings file that
cannot be read, is reported and never replaced by hunk. Without the setting,
Dashpot runs `hunk diff <base> --watch` in a new tmux window. Without tmux or
hunk it opens nothing and names what is missing. Dashpot neither installs nor
requires hunk.

**The window names its tmux session and what is compared.** It opens in the
tmux session of the client showing the dashboard, found as
[ADR 0198](0198-show-a-sessions-tmux-pane-on-explicit-key-press.md) finds it.
With no target, tmux could open it in another tmux session of a group. The
window's name carries the comparison, since a message in the dashboard would be
behind it.

**A review that fails keeps its window.** `remain-on-exit failed` is set on its
pane in the same tmux call as `new-window`, which exits 0 even when hunk fails
at once. tmux's own line about the dead pane is turned off there: on tmux 3.8a
it scrolled the first line of hunk's error, the reason, out of sight.

## Considered options

- Falling back to `git diff` leaves out untracked files, so a file an agent had
  just created would be missing without a warning.
- A split pane is too narrow for a side-by-side diff.
- Changes since the last prompt need a starting point recorded at each prompt,
  and its cost to the hook measured.
- Finding a review that is already open would need Dashpot to track windows.
  Pressing `d` again opens another.

## Consequences

An open review has its working directory in the Worktree, so it blocks removing
it ([ADR 0104](0104-block-worktree-removal-while-a-process-runs-inside-it.md)).
hunk's background daemon keeps the directory of the review that started it, and
can go on blocking for about a minute after the last review closes.

On the Integration Branch itself, commits not on `origin` show only when
`origin/HEAD` is set. Without it, only uncommitted changes do.
