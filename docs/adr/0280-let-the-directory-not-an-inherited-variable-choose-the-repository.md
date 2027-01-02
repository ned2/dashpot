---
status: accepted
date: 2027-01-02
---

# Let the directory, not an inherited variable, choose the Repository

Dashpot runs each Git command in the directory of the checkout it asks about.
Git lets the environment override that: `GIT_DIR`, `GIT_WORK_TREE` and
`GIT_INDEX_FILE` win over the directory. Git also sets them itself. A shell
alias, a `rebase --exec` or a hook started in a linked Worktree gets `GIT_DIR`,
and a commit hook gets `GIT_INDEX_FILE` in any checkout. A Dashpot started from
one of these read one checkout's facts as another's. In less usual starts it
deleted a Branch in a Repository the person had not named, and removed a
Worktree that held uncommitted work
([#1035](https://github.com/ned2/dashpot/issues/1035)).

## Decision

**The directory decides which Repository Git reads and changes.** Dashpot
removes the inherited variables that would choose another from the environment
of the commands it runs. `REPOSITORY_VARIABLES` in
[`commands.py`](../../src/dashpot/core/commands.py) lists them:

| Variables | What they choose |
| --- | --- |
| `GIT_DIR`, `GIT_COMMON_DIR`, `GIT_WORK_TREE`, `GIT_IMPLICIT_WORK_TREE`, `GIT_PREFIX` | The Repository, its checkout, and the place in it |
| `GIT_INDEX_FILE` | The index |
| `GIT_OBJECT_DIRECTORY`, `GIT_ALTERNATE_OBJECT_DIRECTORIES` | Where objects are |
| `GIT_REFERENCE_BACKEND`, `GIT_NAMESPACE`, `GIT_REPLACE_REF_BASE` | Where refs are, which refs a remote shows or takes, and which refs replace objects |
| `GIT_GRAFT_FILE`, `GIT_SHALLOW_FILE` | One Repository's altered or cut-off history |
| `GIT_ATTR_SOURCE` | The commit or tree attributes are read from, which another checkout may not have |
| `GIT_CONFIG` | The one file `git config` then reads, in place of the Repository's |

**A person's configuration and credentials still apply.** The list names each
variable, because the two ready-made rules remove too much. Every `GIT_*`
variable, and the output of `git rev-parse --local-env-vars`, both include
`GIT_CONFIG_COUNT` and `GIT_CONFIG_PARAMETERS`, which can carry the settings
that let Git log in. The first also includes `GIT_SSH_COMMAND` and `GIT_ASKPASS`.

**A value Dashpot gives one command is kept.** Only what is inherited is
removed, before the command's own values are added. Dashpot can therefore still
point one Git command at other objects.

**The removal is in the command runner**, `run_command`. Every `git`, `gh` and
`tmux` command passes through it, whether the CLI, the dashboard, a lifecycle
hook or a test started it.

What starts a program some other way:

| Start | Covered | Why |
| --- | --- | --- |
| `worktree_open_command` and `review_command` | Yes | The review tool runs Git in the Worktree, and a terminal opened there passes the variables to the person's own Git. |
| The language server of `dashpot map` | Yes | It works in the checkout, and may run Git or a program that does. |
| The sandbox probe of an Arc launch profile | Yes, by the runner | The runner starts the sandbox it runs in. |
| The process that settles a deferred session end | No need | It is Dashpot, so its own Git commands go through the runner. |
| `ps`, `lsof` and `sysctl` | No | They never read the variables. |
| `codex app-server`, asked which hooks are approved | No | It is asked about the person's Codex configuration, in Codex's own directory, not about a Repository. |

## Consequences

- **A `GIT_DIR` set on purpose no longer selects a Repository.** Where a
  checkout has no `.git`, Dashpot says there is no Repository. A `.git` file
  that names the Git directory, as `git init --separate-git-dir` writes one,
  makes the checkout usable.
- Run from a commit hook, Dashpot reads the checkout's own index. During
  `git commit <path>` that is not the temporary index Git is committing.
- A tmux server passes its own environment to a new pane. If the server was
  started with `GIT_DIR` set, a pane Dashpot opens there has it. Dashpot neither
  sets nor removes it.
- A future Git may add such a variable, which must then be added to the list.

Measured with Git 2.55 on Linux: each variable in the table but two can, on its
own, change what Git answers or where it pushes. `GIT_IMPLICIT_WORK_TREE` acts
only beside `GIT_DIR`, and `GIT_PREFIX` changed nothing tried. Both describe the
checkout Dashpot was started in.

## Considered options

- **Remove them once, from Dashpot's own environment at startup:** rejected.
  One removal would cover every program Dashpot starts, but each entry point
  would have to do it, hooks included, and a caller or test that uses the Git
  adapter directly would still be misdirected.
- **Pass `--git-dir` and `--work-tree` to every command:** rejected. Dashpot
  would first have to find both without Git, and a hook Git runs would inherit
  them as variables again.
- **Honour the variables for the checkout Dashpot starts in:** rejected. Dashpot
  cannot tell a value a person chose from one Git exported.
