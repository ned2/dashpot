---
status: research
date: 2026-12-30
---

# What Local Markdown Projects lack beside GitHub ones (2026-12-30)

A Project declares its Issues through one Issue Source: GitHub or Local
Markdown. This survey, made for
[#833](https://github.com/ned2/dashpot/issues/833), lists what differs in a
Local Markdown Project across the dashboard, the commands, the JSON, the
bundled skills and the documentation, and says for each difference whether it
is intended, inherent or a gap.

It describes commit `5223a11`; every source link is pinned to it. Most of the
gaps it found have since been closed, as the next section says. For how a Local
Markdown Project differs now, read
[the installation guide](../installation.md#how-a-local-markdown-project-differs).

## What has changed since

As of 2026-12-31, at `40d999b`. Every other section describes the older commit.

The maintainer decided on 2026-12-30 that Local Markdown Projects should match
GitHub ones as closely as reasonably possible, and that the differences that
remain should be documented
([the decision](https://github.com/ned2/dashpot/issues/833#issuecomment-8211825274)).

| Finding | Since |
| --- | --- |
| [G1](#g1-a-worktree-without-its-issue): a Worktree without its Issue | Closed by [#929](https://github.com/ned2/dashpot/issues/929): `worktree create` refuses a base that does not hold the Issue ([ADR 0248](../adr/0248-refuse-a-worktree-base-that-does-not-hold-its-local-issue.md)) |
| [G2](#g2-one-sided-blockers): one-sided blockers | Closed by [#930](https://github.com/ned2/dashpot/issues/930): a blocker that either file names counts |
| [G3](#g3-wording-that-suggests-a-failure): wording that suggests a failure | Closed by [#931](https://github.com/ned2/dashpot/issues/931), with Runtime Stats' wording and `init` accepting a missing directory, which this survey had thought not worth closing |
| [G4](#g4-no-one-place-to-read-this): no one place to read this | Closed with this document, by the section of the installation guide linked above and the README's description of `dashpot-execute-issues`. #931 gave the skill its stop instruction |
| No Pull Requests, no `⚑` and an empty `X` list | [#940](https://github.com/ned2/dashpot/issues/940) made this a choice: a Project may name the GitHub repository of its Pull Requests with `pullRequestSource` ([ADR 0246](../adr/0246-let-a-local-markdown-project-name-the-github-repository-of-its-pull-requests.md)). Without the key the rows below still hold |
| `dashpot-execute-issues` is GitHub only | Still so. [#941](https://github.com/ned2/dashpot/issues/941) is open |
| Search does not read an Issue's body | Still so. Found when the runs were repeated, after the decision, so the maintainer has not ruled on it |
| One bad file empties the Issues pane of an open dashboard | Still so. [#978](https://github.com/ned2/dashpot/issues/978) is open |
| GitHub's search qualifiers, comments, Linked Pull Requests, label colours, and evidence that work landed without a Pull Request | Still absent, and accepted by the decision |

## Verdict

The two sources agree on the core: resolving an Issue, starting Issue work,
Worktrees, Branches, Agent Sessions and Cleanup's safety checks. Most
differences come from one intended fact, that such a Project has no Pull
Requests, and most of those are documented.

Three things are faults whatever parity the maintainer wants:

1. `worktree create` makes a Worktree for a Local Issue its base does not
   hold, and Issue work cannot start there ([G1](#g1-a-worktree-without-its-issue)).
2. A blocker recorded only in the blocking Issue's file is ignored, so a
   blocked Issue is listed as Ready ([G2](#g2-one-sided-blockers)).
3. The dashboard says "not fetched" and "unavailable" about facts this source
   never has, and offers an ordering by comments that orders nothing
   ([G3](#g3-wording-that-suggests-a-failure)).

A fourth came to light when the runs were repeated: one bad file empties the
Issues pane of an open dashboard, where the grammar promises the last good
Issues as stale ([commands and JSON](#commands-and-json)).

No document gathers the intended differences for a user
([G4](#g4-no-one-place-to-read-this)).

## Method and limits

- **Read:** the source, the tests' names, the README, the documents under
  `docs/`, the Local Issue grammar, the bundled skills, and the ADRs linked
  below.
- **Run:** a copy of the commit against a throwaway Local Markdown Project
  with a local bare repository as `origin`: `init`, `issue show`,
  `issue list`, `pr list`, `--json`, `worktree check` and `worktree create`,
  and the dashboard. Rows marked **run** were seen there. The others come from
  reading.
- **Run again before this was committed:** the same on 2026-12-31, on
  `5223a11` and on `40d999b`, with the dashboard started by the `dashpot`
  command in a terminal. That run corrected the row on Issue search and the one
  on a bad file. It could not repeat what `X` lists, because Dashpot lists
  nothing in a dashboard that an agent started.
- **Not run:** the test suite, any harness, `work start`, a removal, and a
  GitHub Project side by side. The GitHub side of each comparison is read from
  code and documents.

**Intended** means that an ADR or a document says so. **Inherent** means that
the files cannot hold the fact. **Told** says whether a person learns of the
difference where they meet it.

## The dashboard

| Difference | Today | Told? | Verdict |
| --- | --- | --- | --- |
| Pull Requests pane | Always empty: "Pull Requests unavailable", "totals unavailable" (run) [panes.py](https://github.com/ned2/dashpot/blob/5223a11f277873b65ff56b58cebaf23411a4454b/src/dashpot/ui/panes.py#L175-L177) | Partly: the reason is in the Diagnostics box, but the pane reads as a failure | Absence intended ([README](../../README.md#what-it-observes)); wording is a gap, [G3](#g3-wording-that-suggests-a-failure) |
| Its search box | Prompts "Local text search (Enter)", with nothing to search (run) [markdown_queries.py](https://github.com/ned2/dashpot/blob/5223a11f277873b65ff56b58cebaf23411a4454b/src/dashpot/queries/markdown_queries.py#L70-L73) | No | Gap, [G3](#g3-wording-that-suggests-a-failure) |
| Alert line | Leaves out the unconfigured Pull Requests [alerts.py](https://github.com/ned2/dashpot/blob/5223a11f277873b65ff56b58cebaf23411a4454b/src/dashpot/ui/alerts.py#L181-L184) | Yes, one permanent `info` line in Diagnostics (run) | Intended ([design](../design.md)) |
| Comments and Linked Pull Requests in the Issue view | "not fetched" (run) [issue_view.py](https://github.com/ned2/dashpot/blob/5223a11f277873b65ff56b58cebaf23411a4454b/src/dashpot/ui/issue_view.py#L324-L328) | Wrongly: it suggests a fetch would fill them | Absence inherent; wording is a gap, [G3](#g3-wording-that-suggests-a-failure) |
| Ordering by `COMMENTS` | Accepted, but every count is unknown, so Issue Numbers decide (run) [markdown_queries.py](https://github.com/ned2/dashpot/blob/5223a11f277873b65ff56b58cebaf23411a4454b/src/dashpot/queries/markdown_queries.py#L75-L77) | No | Gap, [G3](#g3-wording-that-suggests-a-failure) |
| `LAST ACTION` | Shows `updatedAt`, which a person types; its description says any edit moves it [issue_table.py](https://github.com/ned2/dashpot/blob/5223a11f277873b65ff56b58cebaf23411a4454b/src/dashpot/ui/issue_table.py#L190-L193) | Wrongly | Value inherent; description is a gap, [G3](#g3-wording-that-suggests-a-failure) |
| Label colours | One neutral colour | No, and nothing is lost | Inherent |
| Issue search | Matches text in the title, number, labels, assignees, author, milestone, type and Project label, but not in the body, which GitHub's search reads (run) [search.py](https://github.com/ned2/dashpot/blob/5223a11f277873b65ff56b58cebaf23411a4454b/src/dashpot/issues/search.py#L20-L28) | Only that it is local text matching, by the prompt and the [README](../../README.md#keys) | Not settled: no document says why the body is left out |
| GitHub's search qualifiers | `label:bug` and `is:open` are looked for as words and find nothing (run). `sort:created` and `sort:updated` work | Yes, by the prompt and the README | Intended |
| Ready | Judged from the Project's own files; an unknown blocker counts as open (run) | Yes, README | Intended, apart from [G2](#g2-one-sided-blockers) |
| `⚑` and the `X` list | No Worktree is marked (run) and the list is empty; `X` gives the reason [paged_store.py](https://github.com/ned2/dashpot/blob/5223a11f277873b65ff56b58cebaf23411a4454b/src/dashpot/observation/paged_store.py#L185-L205) | Yes, in `X` and the README | Intended ([ADR 0213](../adr/0213-let-a-person-remove-a-finished-worktree-while-sub-agents-are-listed.md), [ADR 0214](../adr/0214-remove-finished-worktrees-together-after-one-confirmation.md)) |
| Refresh | Issues follow the local period, with no Unattended Pause [composition.py](https://github.com/ned2/dashpot/blob/5223a11f277873b65ff56b58cebaf23411a4454b/src/dashpot/composition.py#L68-L84) | Yes, domain language | Intended ([ADR 0056](../adr/0056-refresh-github-queries-on-their-own-period.md)) |
| Runtime Stats | "no GitHub response has reported the rate limit yet"; an Issue refresh is counted as `github` (run) [runtime_stats_view.py](https://github.com/ned2/dashpot/blob/5223a11f277873b65ff56b58cebaf23411a4454b/src/dashpot/ui/runtime_stats_view.py#L247) [app.py](https://github.com/ned2/dashpot/blob/5223a11f277873b65ff56b58cebaf23411a4454b/src/dashpot/ui/app.py#L1648-L1652) | Misleading, on a diagnostic screen | Small gap, not worth its own work |
| When an Issue change appears | When it reaches the Repository Anchor's checkout. An edit in a linked Worktree, or one only fetched, does not show | Only as a definition | Intended ([ADR 0001](../adr/0001-own-project-and-issue-model.md)); [G4](#g4-no-one-place-to-read-this) |

## Commands and JSON

| Difference | Today | Told? | Verdict |
| --- | --- | --- | --- |
| `init` | `--markdown PATH` is needed without a GitHub origin, and says so (run). A path that does not exist is accepted silently (run) [init.py](https://github.com/ned2/dashpot/blob/5223a11f277873b65ff56b58cebaf23411a4454b/src/dashpot/project/init.py#L57-L65) | The next command names the missing path | Small gap; see [G4](#g4-no-one-place-to-read-this) |
| `issue show`, `work start` | Also take the Issue's slug; GitHub URLs do not match (run for `issue show`) | Yes | Intended |
| `issue list` | Same shape. `activity` and `labelColors` are `null` (run) [markdown_queries.py](https://github.com/ned2/dashpot/blob/5223a11f277873b65ff56b58cebaf23411a4454b/src/dashpot/queries/markdown_queries.py#L234-L242) | `null` is honest | Inherent |
| `pr list` | Exits 0 with an `unavailable` page and `pull-requests-not-configured` (run) [markdown_queries.py](https://github.com/ned2/dashpot/blob/5223a11f277873b65ff56b58cebaf23411a4454b/src/dashpot/queries/markdown_queries.py#L41-L46) | Yes | Intended |
| `--json` | `pullRequestStatus` is `unavailable`, with the same Diagnostic (run) | Yes | Intended |
| One bad file | The whole collection is refused, for example for a `README.md` in the directory (run). An open dashboard then lists no Issue, though the grammar says that the last complete collection is reported as stale (run) [cached_source.py](https://github.com/ned2/dashpot/blob/5223a11f277873b65ff56b58cebaf23411a4454b/src/dashpot/queries/cached_source.py#L69-L85) | Yes, by name | Refusal intended ([grammar](../../conformance/issue/local-markdown.md#collection-and-failure-semantics)). Losing the last good Issues is a gap, [#978](https://github.com/ned2/dashpot/issues/978) |
| `worktree create` | Succeeds for an Issue the base does not hold (run) [create.py](https://github.com/ned2/dashpot/blob/5223a11f277873b65ff56b58cebaf23411a4454b/src/dashpot/repository/worktrees/create.py#L269-L315) | No | Gap, [G1](#g1-a-worktree-without-its-issue) |
| `worktree check` and `worktree remove` | Same checks. Listed sub-agents always block, since no Pull Request can show the work landed; the Sub-agent Override still works [merged_pull_requests.py](https://github.com/ned2/dashpot/blob/5223a11f277873b65ff56b58cebaf23411a4454b/src/dashpot/issues/merged_pull_requests.py#L240-L242) | Yes, [agent sessions](../agent-sessions.md) | Intended |
| Creating or closing an Issue | A file edit, by hand | Yes, [installation](../installation.md) | Intended: Dashpot writes to neither source |

## Bundled skills

| Skill | Today | Verdict |
| --- | --- | --- |
| `dashpot-issue-work` | Names no Issue Source, and works with both | No difference |
| `dashpot-execute-issues` | GitHub only: it reads the arc, merges and closes out with `gh`. It says it needs GitHub as the Issue Source, but tells the Lead what to do only when there is no Project [SKILL.md](https://github.com/ned2/dashpot/blob/5223a11f277873b65ff56b58cebaf23411a4454b/src/dashpot/skills/dashpot-execute-issues/SKILL.md#L35-L42) | Limit intended. A missing stop instruction, and a README that does not name the limit: [G4](#g4-no-one-place-to-read-this) |

## Gaps

### G1: a Worktree without its Issue

**Matters most.** `worktree create` finds the Issue in the anchor's working
tree and bases the new Worktree on `origin/HEAD`. A Local Issue that is not
yet committed, or not yet pushed, is missing from that base. In the run,
`worktree create new-one` succeeded without a warning, and `issue show new-one`
in the new Worktree then exited 2: "did not match an Issue in this Project".
`work start` resolves the Issue the same way, so by reading it would be
refused too. A GitHub Issue cannot go missing like this.

`worktree create` already refuses a base without the Project configuration,
because a session there could "never opt into Issue work". This is the same
fault, one file further on.

**Smallest fix:** refuse a base whose Local Issue documents do not hold the
Issue's identity, and tell the person to commit and push it or to pass
`--base`. Size S.

### G2: one-sided blockers

**Matters somewhat.** Each file states both `blockedBy` and `blocking`, and
only `blockedBy` is read ([lifecycle.py](https://github.com/ned2/dashpot/blob/5223a11f277873b65ff56b58cebaf23411a4454b/src/dashpot/issues/lifecycle.py#L19-L37)). In the
run, `b1` listed `b2` under `blocking`, `b2` had an empty `blockedBy`, and `b2`
was listed as Ready. GitHub keeps the two sides in step; hand-written files do
not. The README promises that "an Issue is never shown Ready on a guess".

**Smallest fix:** count a blocker that either file names. Size S.

### G3: wording that suggests a failure

**Matters a little, and a new user meets it first.** "Not fetched" and
"unavailable" are the words for facts Dashpot failed to get or has yet to get.
Here there is nothing to get.

**Smallest fix:** say that the Issue Source keeps no comments or Pull Requests,
say "not configured" in the Pull Requests pane, refuse the `comments` ordering,
and correct the `LAST ACTION` description. Size S.

### G4: no one place to read this

The facts are spread over the README, `docs/agent-sessions.md`,
`docs/domain-language.md` and two ADRs. A short section in
[`docs/installation.md`](../installation.md), beside its `init --markdown`
example, should say that in a Local Markdown Project:

- there are no Pull Requests, even when `origin` is on GitHub;
- no Worktree is marked finished and `X` lists nothing, so Worktrees are
  removed one at a time, and listed sub-agents block each removal until they
  stop or a person overrides them;
- there are no comments, Linked Pull Requests or label colours, and
  `updatedAt` is whatever the file says;
- search matches text, not GitHub's qualifiers;
- the dashboard reads Issues from the Repository Anchor's checkout, while a
  command reads them from the Worktree it runs in, so commit and push an Issue
  before making a Worktree for it;
- both sides of a relationship are written by hand;
- the directory must exist and hold only Local Issues, since one other
  Markdown file makes the whole collection unavailable;
- `dashpot-execute-issues` does not work there, and `dashpot-issue-work` does.

The README's description of `dashpot-execute-issues` should name GitHub as a
requirement. Size S.

One citation needs care when that is written. The domain language cites
[ADR 0021](../adr/0021-bound-each-github-refresh-by-a-budget.md) beside the
rule that hosting is not inferred from a Git remote, and #833 repeats it. That
ADR covers the refresh budget and does not state the rule, which the README
and the domain language do.

## Differences not worth closing

- **Runtime Stats' GitHub wording.** It is a diagnostic screen, and the zero
  request count beside it is correct.
- **GitHub qualifiers that match nothing.** The prompt says the search is
  local, and a warning would misfire on ordinary text holding a colon.
- **`init` accepting a missing directory.** The next command names it.
- **Label colours.** Nothing depends on them.

## How much parity to aim for

This section put the choice to the maintainer, who chose more than it
recommended: closer to B than to A. [What has changed
since](#what-has-changed-since) gives the decision and what came of it. The
options are kept as they were put.

| Option | What it adds | Cost |
| --- | --- | --- |
| **A. A smaller source, honestly labelled** (recommended here) | G1 to G4 only | Three small Issues and a documentation change |
| **B. A Pull Request source of its own** | A Local Markdown Project hosted on GitHub may name its Pull Requests' repository. The pane, `⚑`, `X` and the merged Pull Request check then work | M to L: a new key that an older Dashpot refuses, an ADR, a second kind of Query Source in one Project, and `gh` in a mode that needs none today |
| **C. Full parity** | B, evidence of landing that needs no Pull Request, commands that write Local Issues, and an `execute-issues` for files | L, several ADRs. [#817](https://github.com/ned2/dashpot/issues/817) already found Git's integration state too weak as evidence |

**Why this survey recommended A.** No request from a user of a Local Markdown
Project was found among the Issues; the known gaps came from planning #817.
What is lost today is convenience, since every Worktree can still be checked and
removed one at a time. B stays open, and A does nothing to make it harder. A
user who keeps Issues in files and Pull Requests on GitHub would be the reason
to choose B.
