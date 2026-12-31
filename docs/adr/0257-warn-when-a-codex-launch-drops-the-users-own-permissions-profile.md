---
status: accepted
date: 2027-01-01
---

# Warn when a Codex launch drops the user's own permissions profile

**Note, 2027-01-01.** The preflight now reads a fourth key, the profile file's
`sandbox_mode`, and also warns in the case that the consequences below name as
unread: a profile file that sets it without `default_permissions` selects
Codex's legacy sandbox and drops the user's profile. Codex takes the selector
from the highest configuration layer that sets either key, and within one layer
`default_permissions` wins, so a file that sets both is judged by
`default_permissions` as before. Only whether the key is set is kept, never its
value. There is no warning for a value Codex does not have, since Codex refuses
such a launch. A run of Codex 0.180.0 with a synthetic configuration agreed:
under each of the three modes a file that the user's profile denies could be
read, and with both keys set and that profile selected or extended it could not
([#998](https://github.com/ned2/dashpot/issues/998)).

A user's Codex configuration can select a permissions profile of their own
with `default_permissions`. A launch profile that selects another one runs
without theirs, deny rules included, unless it extends it.
[ADR 0149](0149-offer-a-profile-file-launch-for-a-codex-lead.md) has the
execute-issues skill say so, but `dashpot preflight codex` passed such a
profile without comment.
[ADR 0159](0159-check-a-codex-arc-launch-profile-on-explicit-invocation.md)
kept profile contents out of that command, so nothing looked
([#700](https://github.com/ned2/dashpot/issues/700)).

## Decision

**An extending profile is preferred, not required.** Where the user's
configuration sets a `default_permissions` profile of their own, the skill
offers the profile file that extends it first, and the resume command second,
saying that the resume drops their profile. Otherwise the resume command still
comes first, also where `default_permissions` names a built-in, which holds no
rule of theirs to lose. The maintainer decided this on 2026-11-03, apart from
the exception for a built-in, which this change adds.

**The preflight warns, and does not fail.** It warns when the user's
`config.toml` sets `default_permissions` to a profile of their own, and the
launch profile's file selects one that neither is that profile nor extends it.
Warnings are a list of their own, in text and in JSON as `warnings`, so they
cannot change the exit status.

**It reads three keys from two files.** They are `$CODEX_HOME/config.toml` and
`$CODEX_HOME/<name>.config.toml`, and the keys are `default_permissions`,
the names of the `[permissions.<name>]` tables, and each table's `extends`.
Parsing loads each whole file into memory, but no other value is kept. The
warning prints two profile names, with control characters escaped. The Event
Log holds neither. ADR 0159's boundary stands otherwise: Dashpot writes
nothing in the Codex home, and rules, paths and credential values never leave
the files.

**It follows Codex's own resolution**, read from its source at
`rust-v0.180.0` and in agreement with the
[retained trace](../spikes/codex-lead-launch-qualification-spike.md) of a
profile file that extends the user's:

- The profile file is merged over `config.toml` key by key
  (`config/src/loader/mod.rs`). A file that sets no `default_permissions`
  inherits the user's, and a profile in both files is one profile, whose
  `extends` in the profile file wins.
- `extends` is followed through any number of profiles, in either file
  (`config/src/permissions_toml.rs`).
- A name that starts with `:` is a built-in, which ends the chain. A user's
  profile may extend `:read-only` and `:workspace`
  (`core/src/config/permissions.rs`), and never bears such a name.

**It never warns on a guess.** It says nothing when:

- the user's default is a built-in, which holds no rule of theirs;
- the chain has a cycle or names a built-in Codex does not have or does not let
  a profile extend, or a file cannot be read or parsed: Codex refuses such a
  launch, so the sandbox probes fail;
- the chain reaches a profile that neither file defines, since another
  configuration may define it;
- the Codex release or the platform is not the qualified one, whose rules
  these are.

## Considered options

- **Require the extending profile.** Rejected by the maintainer: it would
  remove a measured fallback.
- **Fail the preflight.** Rejected. The user may mean to replace their
  profile, and every capability the command checks can still be there.
- **Read the system, managed and project configuration too.** Rejected. Each
  can change the result, and whether a project's applies depends on Codex's
  record of trust. The command would read more of the user's files for a rare
  case, so the report's limits name the gap instead.
- **Ask Codex for the resolved configuration.** Rejected: it would bring
  every rule into Dashpot, to answer a question about names.

## Consequences

- Amends ADR 0159, which kept profile contents unread, and ADR 0149, whose
  skill offered the extending profile in place of the resume command.
- No warning does not prove that the user's rules are kept. The report's
  limits say so, and name `sandbox_mode`: a profile file that sets it without
  `default_permissions` also drops the user's profile
  (`config/src/permission_config.rs`), which the command does not read.
- A new qualified release needs these rules checked against its source.
