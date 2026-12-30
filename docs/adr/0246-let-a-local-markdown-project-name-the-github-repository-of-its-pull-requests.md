---
status: accepted
date: 2026-12-30
---

# Let a Local Markdown Project name the GitHub repository of its Pull Requests

`.dashpot/config.json` named one source, `issueSource`, and Pull Requests came
from it. A Project that keeps its Issues in Markdown and its Pull Requests on
GitHub therefore had none in Dashpot. Its Pull Requests pane stayed empty,
`dashpot pr list` reported them as not configured, and no Worktree of it could
be shown to be finished, so `⚑`, `X`, `worktree check` and the
confirmation of `worktree remove` had nothing to work from
([ADR 0213](0213-let-a-person-remove-a-finished-worktree-while-sub-agents-are-listed.md),
[#940](https://github.com/ned2/dashpot/issues/940)).

Dashpot does not infer GitHub hosting from a Git remote, and a Local Markdown
Project never asks GitHub. Both have to hold for every Project that does not
opt in.

## Decision

**A Project with Local Markdown Issues may declare `pullRequestSource`. It names
one GitHub repository, and Dashpot reads the Project's Pull Requests from there.**

```json
"issueSource": { "kind": "markdown", "path": "issues" },
"pullRequestSource": { "kind": "github", "repositoryId": "R_kgDOUEerrg" }
```

### The key

- **It sits beside `issueSource` and has its shape.** `kind` is `github`, the
  only one, and leaves room for another host.
- **`repositoryId` is GitHub's durable id, not `OWNER/NAME`.** A merged Pull
  Request is evidence for removing a Worktree. A name can be given to another
  repository after a rename, and the evidence would then come from there.
  `OWNER/NAME` is refused with the command that prints the id.
- **It is declared, never guessed.** Dashpot does not compare it with `origin`,
  and the Project's own `repositoryId` is unchanged.
- **Every Repository Anchor of the Project declares the same one.** Anchors that
  differ, or of which only some have the key, are refused as anchors with
  different Issue Sources are. Otherwise the dashboard would show the Pull
  Requests of one repository while a Cleanup asked another.
- **A GitHub Project refuses it.** Its Pull Requests come from the repository
  its `repositoryId` names. The key could only repeat that or contradict it. It
  can be allowed later without breaking a configuration; taking it back could
  not.

### How `dashpot init` offers it

- `dashpot init --markdown PATH --pull-requests OWNER/NAME` asks GitHub for the
  repository's id through `gh` and writes the key. If GitHub does not answer,
  nothing is written.
- `dashpot init --markdown PATH` alone writes no key and asks GitHub nothing. It
  prints the same line for every Local Markdown Project, saying how to add the
  key. It does not read the remote to decide whether to.
- `--pull-requests` without `--markdown` is refused, for the reason above.

### Which period refreshes each query

Each query follows its own source, as
[ADR 0056](0056-refresh-github-queries-on-their-own-period.md) decided for a
Project with one source:

| Query | Refresh Period | Held by an Unattended Pause |
| --- | --- | --- |
| Issues and their Project Totals | Local | No |
| Bound and selected Issues | Local | No |
| Pull Requests and their Project Totals | GitHub | Yes |

`r` refreshes them all.

### What a failure reaches

- The Issues and the Pull Requests are observed separately, so a `gh` that is
  missing, logged out, offline or rate limited leaves the Issues readable and
  fresh. The Diagnostic's source is `github-pull-requests`, on the dashboard and
  in `dashpot --json`.
- GitHub gives one answer for a repository that no longer exists and for one the
  login cannot see. The Diagnostic says it is one or the other, and names the
  key.
- Cleanup's conditions are those of a GitHub Project. A Cleanup that needs a
  merged Pull Request asks GitHub itself, about the declared repository, and a
  lookup that fails is a condition not met. The Pull Requests the dashboard shows, fresh or stale, are never
  evidence, and a Pull Request from a fork still does not count.

## Consequences

- Without the key nothing asks GitHub, and the Pull Requests stay reported as
  not configured.
- An older Dashpot refuses a configuration that has the key, because the
  configuration's keys are a closed contract. No release has been made, so only
  a development install is affected. After 0.1.0 a new key needs a minor version
  ([ADR 0034](0034-publish-an-alpha-with-patch-compatible-interfaces.md)).
- The dashboard's timers no longer share one period for all queries. The local
  timer now also repeats a Local Issue Source's queries, under the refresh the
  Event Log records as `local`; they were recorded as `github` before.
- A Local Issue still has no Linked Pull Requests, and a Branch that lands
  without a Pull Request still has no evidence of it.

## Considered and rejected

- **Take the repository from `origin`.** A remote does not say that the Project
  uses GitHub's Pull Requests, and Projects that never asked GitHub would start
  to.
- **`"repository": "OWNER/NAME"`.** Easier to write by hand, but it follows a
  rename to whichever repository holds the name.
- **One key naming a list of sources by kind.** It would change every existing
  configuration to serve a need nobody has.
- **Print the hint only when `origin` is on GitHub.** That is a small inference
  from the remote, and the same line is just as useful without it.
