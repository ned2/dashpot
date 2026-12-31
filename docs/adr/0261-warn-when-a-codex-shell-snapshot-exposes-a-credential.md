---
status: accepted
date: 2027-01-01
---

# Warn when a Codex shell snapshot exposes a credential

Codex saves the environment each thread starts with to a file under
`$CODEX_HOME/shell_snapshots`, tokens included. The umask of the process that
writes it decides who can read it, and a process that is killed leaves it behind
([measured on 0.180.0](../agent-harness-server-client-reference.md#shell-snapshots-at-01800)).
The [installation guide](../installation.md#risks-in-each-harness) says how to
avoid that, but nothing told a user that it had happened to them
([#804](https://github.com/ned2/dashpot/issues/804)).

## Decision

**`dashpot integrate codex --status` says so.** It warns of snapshots that hold a
credential-named variable and that either other users can read or no running
Codex process could have written. `dashpot preflight codex` does not: it predicts
a fresh launch, and accepts one Codex release only.

**Other users can read a file** when its mode lets everyone read it and the mode
of every directory above it, followed through links, lets everyone search it.
Access given to a group or by an access control list is not considered, so a
file can be exposed without a warning.

**A file has outlived its thread** when it is older, by more than five seconds,
than every running process of this user whose program is named for Codex.
Dashpot does not ask the daemon, which a passive command should not start or
depend on. The answer has limits both ways, so the warning says only that "no
running Codex process seen here could have written it":

- It misses a file that is newer than the oldest Codex process, such as one
  whose thread the same daemon resumed.
- It can be wrong where a Codex in another PID namespace, as in a container,
  uses the same directory. Where Dashpot itself runs in an isolated namespace it
  says that it could not tell.

**It prints variable names and file modes, never a value.** A name counts when it
contains `KEY`, `SECRET` or `TOKEN` in any case, as Codex's own default exclusion
has it, and the variable has a value. One that is exported without a value, with
an empty one, or as the reference `"${NAME-}"` that Codex's source writes for a
value it keeps elsewhere, is not reported. Neither names nor modes go into the
Event Log. The warning links to the advice in the installation guide.

**A snapshot is read as data and as little as possible.**

- Only a file that one of the conditions may apply to is opened, so a private
  file of a running Codex never is.
- Only the last section, the exports, is read for names, declaration by
  declaration with bash's and zsh's quoting. A line inside a multi-line value is
  never taken for a name: it is part of a value.
- At most 1000 files, 4 MiB of one file and 64 MiB in all are read.
- The processes are listed by user, start time and program name. Their arguments
  are not asked for, since those can hold secrets too.

**What it cannot tell, it says.** An unreadable file or directory, an unknown
form, a limit reached or a failed process list gives a "could not tell" line. A
file that goes while it is read is passed over, since its thread has just ended.
Nothing here changes the exit status or any file.

## Considered options

- **Warn of any snapshot other users can read, unopened.** Rejected. Every thread
  has one under the usual umasks, so the warning would stand for users whose
  environment holds no credential.
- **Ask the daemon, or read the rollouts, for the threads still loaded.**
  Rejected. The first needs a client of Codex's protocol and a running daemon.
  A rollout does not say whether its thread is loaded.
- **Correct the mode or delete the file.** Rejected. `--status` changes nothing,
  and the user may have another Codex that Dashpot cannot see.
- **Name each file.** Rejected. The remedies apply to the directory, and there
  can be hundreds of files.

## Consequences

- A credential under a name without those words, such as `DATABASE_URL`, is not
  reported. The guide says so.
- A Codex release that writes another form gives "could not tell" until the
  reading is updated, not silence. One that moves the directory gives silence.
