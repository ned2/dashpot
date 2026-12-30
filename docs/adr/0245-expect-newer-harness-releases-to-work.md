---
status: accepted
date: 2026-12-30
---

# Expect newer harness releases to work

Until now Dashpot supported one release of each harness, the one its
[acceptance run](../../README.md#harness-acceptance-runs) last passed on, and
called every other release unsupported. The harnesses update themselves every
few days. Between 1 October and 30 December 2026 the three published 138
stable releases, and the verified release was the newest on about 6 to 12% of
days, depending on the harness. So the rule called most people's setup
unsupported, whether or not anything was wrong with it. The accepted release
had moved nine times by then, and three of those moves found seven breaks
between them. The counts, and the breaks, are in
[#416](https://github.com/ned2/dashpot/issues/416), where the maintainer
decided this on 2026-12-30.

## Decision

**A newer release is expected to work.** A break on a release newer than the
last verified one is a bug to report and fix, not an unsupported setup. This is
an expectation, not a guarantee: a break can reach people before a check finds
it.

**The last verified release is the one the acceptance run last passed on.**
That is its one name, in documents and messages. "Accepted release" is retired.

**An older release may work, and is not checked.** No lower bound is claimed or
searched for. One that turns up is still acted on, as Claude Code 2.1.335's is
([ADR 0243](0243-ask-each-harness-on-path-for-its-release.md)).

**The newest releases are checked about every two weeks**, by running the
acceptance runs on them by hand.

**OpenCode 2.x is reported as the other two harnesses are.** `integrate
opencode` and its `--status` say on one line whether a 2.x release, on PATH or
in the shared service, is the last verified one, newer or older, and warn of
none of them. The rest of the report stands, because it does not depend on
which release was verified. 1.x is refused
([ADR 0090](0090-observe-opencode-v2-through-its-own-session-identity-and-event-order.md)).
A later major release, under which the plugin observes nothing, and a release
Dashpot cannot read are warned about.

**`dashpot preflight codex` is unchanged.** It vouches for sandbox behaviour it
measured, so it still passes only on its qualified release
([ADR 0159](0159-check-a-codex-arc-launch-profile-on-explicit-invocation.md)).

## Considered options

- **Support only the verified release, as before.** Rejected: it says nothing
  useful about what breaks, and keeping people supported would take a Dashpot
  release for every harness release.
- **Expect newer releases of Codex and Claude Code only**, and keep OpenCode's
  warning, since five of the seven breaks were OpenCode's. Rejected: the warning
  showed on every newer 2.x release, broken or not, so it could not tell a
  person whether theirs was.
- **Detect a break from what the harness does.** Rejected as the answer. Of the
  seven breaks, Dashpot could have noticed one from an error its plugin
  received, and one from the harness's version.
- **Search for each harness's oldest working release.** Rejected: nobody has
  asked for an older release, and each new hook Dashpot subscribes can move the
  bound.
- **Keep a warning for an older OpenCode 2.x.** Rejected: an older Codex or
  Claude Code gets none for its age alone, and there is no measured bound to
  name.

## Consequences

- Amends ADR 0090: a 2.x release other than the verified one is no longer
  unsupported or warned about.
- Answers the question ADR 0243 left open, which releases are supported. Its
  report now covers OpenCode 2.x in the same words.
- The operating systems and hosting modes the acceptance runs cover do not
  change. A mode documented as not supported stays so on every release.
- A break now reaches people as a bug. Checking the newest releases is regular
  work, about 20 minutes of machine time for the three.
- The constants keep their names, `ACCEPTED_RELEASES` and
  `OPENCODE_ACCEPTED_VERSION`.
