---
status: living
date: 2026-12-29
---

# GitHub rate limits

A GitHub-backed Project observes GitHub continuously. An open dashboard asks
for its Query Pages, Project Totals and Resolved Issues on every automatic
refresh, whether or not anything changed. GitHub meters those requests
against an hourly allowance that belongs to the person, not to Dashpot. Every
dashboard, every agent running `gh`, and every other tool acting as the same
user draws on it. When it runs out, Dashpot's GitHub observations go stale
until the hour resets. This document records the limits for each way of
authenticating, how Dashpot spends them, and how to stay inside them.

GitHub notes that "the formula for calculating points and the rate limit are
subject to change". The figures here were checked against GitHub's
documentation on the date above. The evidence behind the cost figures is in
the [GitHub API batching research](research/github-api-batching-research.md#1-graphql-rate-limits-and-query-limits).

## How Dashpot authenticates

Dashpot keeps no credential. It asks GitHub every question by running
`gh api`, so it acts as whichever account the GitHub CLI resolves: a
`GH_TOKEN` or `GITHUB_TOKEN` in the environment when one is set, otherwise the
login stored by `gh auth login`. `GH_HOST` selects the GitHub host. Check the
account in use with `gh auth status`; the rate limit Dashpot works within is
that account's. A token in the environment depends on where `gh` runs: one
the main checkout's environment supplies may be missing in a linked Worktree
and from an agent's commands there, as
[Credentials in a linked Worktree](installation.md#credentials-in-a-linked-worktree)
describes.

Almost everything Dashpot asks goes through GraphQL. Query Pages, Project
Totals, Resolved Issues, Issue Hint resolution and Source Enumeration are all
GraphQL queries. The one REST request resolves a Repository Anchor's GitHub
identity, once per anchor, when `dashpot init` runs or a Workspace is
resolved. The GraphQL allowance is therefore the limit that matters.

## Primary limits by authentication method

| Authentication | GraphQL points per hour | REST requests per hour |
| --- | --- | --- |
| None | GraphQL requires authentication | 60, per originating IP address |
| A user: `gh auth login`, a classic or fine-grained personal access token | 5,000 | 5,000 |
| A user in a GitHub Enterprise Cloud context | 10,000 | 15,000 |
| A GitHub App installation | 5,000, plus 50 for each repository and each user beyond 20, up to 12,500 | The same scaling |
| A GitHub App installation on GitHub Enterprise Cloud | 10,000 | 15,000 |
| `GITHUB_TOKEN` in GitHub Actions | 1,000 per repository | 1,000 per repository |
| `GITHUB_TOKEN` for an enterprise account's resources | 15,000 per repository | 15,000 per repository |

What the table implies for Dashpot:

- **Plan tier does not matter.** Free, Pro and Team personal accounts have the
  same limits. Only GitHub Enterprise Cloud raises a user's allowance.
- **A user's allowance is shared.** GitHub counts requests from all of a
  user's tokens and from apps acting on their behalf against the same 5,000
  points. A second token does not add capacity.
- **A personal account running Dashpot has 5,000 GraphQL points an hour.**
  That covers `gh auth login` and any personal access token.
- **Search is paid in GraphQL points.** REST search has its own per-minute
  limits, but Dashpot's Query Pages use GraphQL `search`, which draws on the
  GraphQL allowance instead.

## Secondary limits

GitHub also enforces limits that apply per minute rather than per hour, and
that no rate-limit query reports:

- No more than 100 concurrent requests, shared by REST and GraphQL.
- No more than 2,000 GraphQL requests a minute (a query costs one secondary
  point, whatever its primary cost), and 900 REST points a minute.
- No more than 60 seconds of GraphQL server CPU time in any 60 seconds.
- Limits GitHub does not disclose, which it may apply at any time.

Dashpot runs at most three queries at once, one per Query Source, plus up
to four during Source Enumeration. Its per-minute request count is far below
2,000. Secondary limits become a risk mainly when requests continue after a
refusal: GitHub asks clients to wait for `retry-after`, otherwise until
`x-ratelimit-reset`, otherwise at least a minute, backing off exponentially.
Dashpot stops sending after a refusal
([below](#when-the-allowance-runs-out)).

## How Dashpot spends the allowance

Every query below costs one GraphQL point, except one page of Source
Enumeration. Request count, not query shape, sets the spend.

| Operation | Requests |
| --- | --- |
| Issues Query Page | One search, which also counts the Issues' Project Totals, and one batch per 24 Issues on the page: 4 for a full page of 50 |
| Pull Requests Query Page | One search, which also counts the Pull Requests' Project Totals: 1 |
| Resolved Issues | One batch per 24 identities |
| Repository/principal context, on its own | Once for the first Query Page a source asks for, and before each continuation (a page after the first) |
| Issue Hint resolution (`work start`, `worktree create`, `issue show`) | 1 |
| `issue list` or `pr list` | One Query Page, which counts its Project Totals |
| Cleanup preview (`x`, `worktree remove`) or `worktree check`, by a person while sub-agents are listed | 1 for each Worktree that may be a [Finished Worktree](agent-sessions.md#a-finished-worktree); confirming asks once more, before the first step |
| List of Finished Worktrees (`X`), by a person | 1 for all of them, when any passes the local conditions; confirming asks once more for each Worktree, before its first step |
| Source Enumeration (`dashpot --json`) | 6 points per 100 Issues plus the Pull Request pages, bounded by the Refresh Budget |
| Lifecycle hooks, `work show`, `work stop`, local observation | None |

GitHub queries refresh on their own Refresh Period, 60 seconds by default,
while local observation keeps refreshing every 15 seconds and costs nothing
([ADR 0056](adr/0056-refresh-github-queries-on-their-own-period.md)). One
automatic GitHub refresh re-queries both Query Pages, each counting its kind's
Project Totals in the same request
([ADR 0057](adr/0057-observe-project-totals-in-the-query-page-request.md)),
and resolves the Issues that Agent Runs are bound to (plus the selected
Issue's relationships). Between GitHub refreshes, the bound and selected
Issues are resolved again only when the set of them changes, as when an Agent
Run starts or changes Issue work, or an opened Issue's relationships arrive.
Each request verifies the Repository and principal in its own response
([ADR 0055](adr/0055-verify-the-query-context-in-the-response-that-carries-it.md)),
so a refresh sends no separate context request.

On 2026-09-30 one dashboard was measured for exactly an hour on this
Repository, which had 30 open Issues, at the default Refresh Periods. Its
Event Log records every GitHub request as a `github.request` span with the
cost GitHub reported ([Runtime Events on disk](observability-design.md#on-disk);
[Read the Event Log](installation.md#read-the-event-log)). Over the hour
there were 61 GitHub refreshes of 5 requests each: 2 Query Pages, each
counting its Project Totals, the 2 Issue batches that complete the Issues
page, and 1 Resolved Issues batch. Two more Resolved Issues batches went out
when the set of bound Issues changed. None was a separate context request,
and the local refreshes between GitHub refreshes sent nothing. The hour came
to 307 requests and 307 points, every request costing 1 point and none
failing. One open dashboard spends about 300 points an hour, 6% of a personal
account's 5,000, at the low end of the 300 to 420 measured over four minutes
after ADR 0057. It spent about 3,500 before ADR 0055 removed the separate
context requests, 1,900 to 2,400 at the 15-second period before ADR 0056,
and 420 to 540 with separate Project Totals requests before ADR 0057.

That is the final measurement for
[#308](https://github.com/ned2/dashpot/issues/308), which has brought an
open dashboard well inside the allowance. Each of the 5 requests is needed:
each Query Page is one request that carries its Project Totals, the Issue
batches complete the Issues page, and the bound-Issue batch keeps bound
Issues current within the GitHub Refresh Period. Folding that batch into the
Issues page would save at most a point a minute, but a slow or failed page
would then stale the bound Issues
([ADR 0033](adr/0033-query-pages-and-independent-issue-resolution.md)). The
last sub-issue, [#354](https://github.com/ned2/dashpot/issues/354), stops
GitHub refresh while nobody is watching the dashboard
([ADR 0068](adr/0068-pause-github-queries-while-the-dashboard-is-unattended.md)).

## Staying inside the limit

- **Keep one dashboard open.** Dashboards do not share observations, so each
  one costs the full amount. Close a dashboard left running in another
  terminal.
- **Lengthen the GitHub Refresh Period.** GitHub queries refresh on their own
  period, 60 seconds by default, while Worktrees and Agent Sessions keep
  refreshing every 15 seconds
  ([ADR 0056](adr/0056-refresh-github-queries-on-their-own-period.md)). Set
  `github_refresh_seconds` in the
  [machine-local settings](installation.md#machine-local-settings), or pass
  `--github-refresh-seconds` for one run: 120 spends half the default, and 0
  stops automatic GitHub refresh, while `r` still refreshes on demand.
- **Let an unattended dashboard pause.** GitHub refreshes pause after
  `unattended_seconds` (two hours by default) without a key or mouse event,
  and, inside tmux, while no client is attached to the dashboard's session.
  Ending `ssh` or closing its terminal detaches its client at once; a client
  whose connection dropped silently, as a sleeping laptop's does, counts as
  attached until TCP gives up retransmitting the dashboard's redraws and sshd
  ends the session, about 16 minutes later on Linux's defaults while the
  dashboard is on screen
  ([measured](spikes/tmux-dropped-ssh-client-spike.md)).
  The Diagnostics show one `github-unattended-paused` line, Runtime Stats
  leads its allowance section with it, and the Event Log records an
  `unattended_pause.changed` event when it starts and ends. Any key resumes
  with a GitHub refresh at once. A Rate Limit Pause in force still holds
  that refresh's requests
  ([ADR 0068](adr/0068-pause-github-queries-while-the-dashboard-is-unattended.md)).
- **Count the other consumers.** An agent running `gh` in a loop, or `gh pr
  checks --watch`, spends the same allowance as the dashboard.
- **Read the allowance from GraphQL itself:**

  ```bash
  gh api graphql -f query='{ rateLimit { limit used remaining resetAt } }'
  ```

  On 2026-09-26 the `graphql` entry of `gh api rate_limit` reported 96 points
  used, while the query above and the `x-ratelimit-*` response headers
  reported 1,016. Trust the figure a GraphQL response carries.

## When the allowance runs out

GitHub refuses further GraphQL queries until the hour's reset. Dashpot keeps
each Query Page's last good observation and shows it as stale, with a
`github-rate-limit` Diagnostic; a page it never observed is unavailable.
Project Totals and Resolved Issues degrade the same way. Worktrees, Branches
and Agent Sessions are local observations and keep refreshing.

After the first refusal, the dashboard stops sending GitHub queries
([ADR 0065](adr/0065-pause-github-queries-after-a-rate-limit-refusal.md)).
This Rate Limit Pause holds every Query Source's GraphQL requests until the
reset the latest reading named, when that reading showed fewer than a tenth
of the hour's points left. Otherwise, as when GitHub refused for a secondary
limit, it holds them for a minute, doubling with each refusal in a row up to
an hour. While it lasts:

- The Diagnostics show one `github-rate-limit-paused` warning naming when
  queries resume, on the local clock with its UTC offset
  ([ADR 0098](adr/0098-show-runtime-events-and-stats-as-tabs-of-one-temporary-screen.md)).
- Runtime Stats (`s`, the Runtime screen's Stats tab) leads its GitHub
  allowance section with the pause.
- The Event Log records a `rate_limit_pause.changed` event when the pause
  starts, and when it lapses or is lifted.
- A GitHub refresh sends nothing. `r` lifts the pause for one attempt: the
  next GraphQL request goes to GitHub and the rest stay held. Its success
  ends the pause; a refusal pauses again.

One refusal in a rate limit's words is not the account's limit. When `gh` has
a stored login but cannot read its token, as when the keyring is locked, it
sends its request with none, and GitHub answers "API rate limit exceeded for"
an IP address and "Authenticated requests get a higher rate limit". GraphQL
answers no request without a token, so waiting does not help: Dashpot reports
`github-authentication` instead, saying to unlock the keyring or log in, and
starts no pause. Where a token variable is set, which `gh` uses before any
stored login, the message names that variable instead. GitHub's refusal of a
signed-in account names a user or installation ID and gives no such advice, so
Dashpot requires both the address and the advice before it reads a refusal
this way.

The pause belongs to one dashboard. Another dashboard, or an agent's `gh`,
still spends the allowance and is refused in its own way.

Before the allowance runs out, every query Dashpot sends reads the remaining allowance from its
own response. While fewer than a tenth of the hour's points remain, the
dashboard's Diagnostics show one `github-rate-limit-low` warning, taken from
the most recent response any of its queries received, and `issue list` and
`pr list` add it to the Diagnostics of the page they print
([ADR 0061](adr/0061-warn-of-a-low-rate-limit-from-the-latest-reading-across-query-sources.md)).
It says when that response was read, how many points remained then, and when
the hour was due to reset, with both times on the local clock with its UTC
offset. While nothing is asked, as during an Unattended Pause, it stays past
that reset until a query brings a new reading, so read its "as of" time
first. Runtime Stats dates the points left too, on the local clock without
the offset.

## Sources

- [Rate limits and query limits for the GraphQL API](https://docs.github.com/en/graphql/overview/rate-limits-and-query-limits-for-the-graphql-api)
- [Rate limits for the REST API](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api)
- [ADR 0033](adr/0033-query-pages-and-independent-issue-resolution.md) for the
  Query Page, Project Totals and Resolved Issue request arithmetic
