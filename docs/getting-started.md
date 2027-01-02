---
status: living
date: 2027-01-02
---

# Get started with Dashpot

Six steps take you from installing Dashpot to seeing your own Agent Session work
on an Issue. You need Linux on x86-64, Git 2.39 or newer, and one of Codex,
Claude Code or OpenCode already installed and logged in
([supported environments](installation.md#supported-environments)).

When a step goes wrong, look for its symptom in the
[diagnosis table](installation.md#diagnose-an-installation). Each step below
names the symptoms you are most likely to meet.

## 1. Install Dashpot

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then:

```bash
uv tool install --python 3.14 dashpot
dashpot --version
```

The second command prints the version. Before the first release is published,
install it [another way](installation.md#install-and-maintain-dashpot).

**If it fails:** look for
[`dashpot` is not found](installation.md#diagnose-an-installation).

## 2. Configure a Project

A Project is one Git Repository and the Issues declared for it. Choose where its
Issues are kept.

### Issues on GitHub

You need the [GitHub CLI](https://cli.github.com/), 2.100.0 or newer, and an
`origin` remote on GitHub:

```bash
gh auth login
cd /path/to/project
dashpot init
```

Have one open Issue ready for step 5, describing something small.

### Issues in files

Local Issues are Markdown files in the Repository, and need no GitHub account:

```bash
cd /path/to/project
mkdir -p issues
dashpot init --markdown issues
```

For a first Issue, copy the
[example document](../conformance/issue/local-markdown.md#document-structure)
into `issues/first.md`. It works as it stands. Change its title and body to
describe something small, then check it by its number:

```bash
dashpot issue show 16
```

This prints the Issue. If any file in `issues` is wrong, it names the first bad
one and what is wrong with it.

For each new Issue, copy the file and change `id`, `number`, `reference`,
`createdAt` and `updatedAt`. No two Issues may share an `id` or a `number`.

### Either way

Commit `.dashpot/config.json`, which `init` wrote.

**If it fails:** `dashpot init must run inside a Git repository` means that you
are in another directory, or have not run `git init`. `already configured` means
that the Project has its configuration, so carry on after `init`. If that file
keeps the Issues in the other place, [edit it](../README.md#project-configuration):
change `issueSource`, and for GitHub also set `repositoryId` to what
`gh api repos/OWNER/NAME --jq .node_id` prints. Otherwise look for
[GitHub collection fails, or an Issue Source is unavailable](installation.md#diagnose-an-installation).
See also [GitHub authentication](../README.md#github-authentication) and
[how a Local Markdown Project differs](installation.md#how-a-local-markdown-project-differs).

## 3. Integrate your harness

Dashpot sees a session only through hooks, or for OpenCode a plugin, that you
install once per user. For the harness you use:

- **Claude Code:** run `dashpot integrate claude-code`.
- **Codex:** run `dashpot integrate codex`. Then open `/hooks` in Codex and
  approve each of Dashpot's hooks. Codex skips them
  [until you do](installation.md#approve-codexs-hooks).
- **OpenCode:** run `dashpot integrate opencode`. Then run `opencode reload` if
  you have used OpenCode since the machine started, because its service keeps
  running after you quit.

Check the result with `dashpot integrate --status`.

**If it fails:** if Dashpot finds no configuration directory, run the harness
once and try again. Otherwise look for the message that `--status` gives in the
[diagnosis table](installation.md#diagnose-an-installation).

## 4. See your session

Open the dashboard in the Project, and leave it open:

```bash
cd /path/to/project
dashpot
```

The Sessions pane is at the top, and says `no active sessions`. In a second
terminal, start a **new** session of your harness in the same directory, and
send it any message. Trust the directory if the harness asks. Within 15 seconds,
or when you press `r` on the dashboard, the session has a row in the pane. Its
`ISSUE` column says `no active Issue work`.

**If it fails:** `workspace config not found`, or a message that the repository
has no `.dashpot/config.json`, means that you are not in the Project's directory,
or that step 2 is not done there. Otherwise look for
[the Sessions pane says `no integrated harness found`, or sessions are missing](installation.md#diagnose-an-installation).
The Sessions pane message means that step 3 is not done for any harness, or that
the harness uses another configuration directory. The full message is
`no integrated harness found: run dashpot integrate <harness> to see sessions`.

## 5. See an Issue being worked on

Ask the agent in that session to work on your Issue, by its number:

> Use the dashpot-issue-work skill to work on Issue #16 in this directory, without
> a new Worktree.

`#16` is the example Local Issue; on GitHub, use your own Issue's number.

Step 3 installed that skill. It has the agent run `dashpot work start`, which
declares the Issue it is working on. Allow the `dashpot` commands if your harness
asks.

On the dashboard, the session's `ISSUE` column now names the Issue. Press `2` for
the Issues pane, where `●` marks the Issue while the agent is running, and `1` to
go back. The session keeps the Issue until the agent runs `dashpot work stop`,
when the work is finished.

**If it fails:** look for
[Issue opt-in is refused](installation.md#diagnose-an-installation), or read
[Issue work opt-in](agent-sessions.md#issue-work-opt-in). With Codex and GitHub
Issues, the agent may report a bad `gh` login although `gh auth status` works in
your terminal. Its sandbox is then keeping `gh` from the network or your login:
let Codex run the `dashpot` command outside the sandbox, or see
[what the sandbox has to allow](installation.md#risks-in-each-harness).

## 6. Find your way around

Press `?` on any screen for its keys and what its columns and symbols mean. To read
that for every screen at once, press `Ctrl+P` and choose **Legend**.

Looking is safe: only three keys change anything in your Repository.

| Key | What it does |
| --- | --- |
| `f` | Fetches from your Git remotes, and prunes |
| `x` | Removes the selected Worktree or Branch, after a preview you confirm |
| `X` | Removes the Project's finished Worktrees, after a preview you confirm |

## Where to go next

- [All the keys](../README.md#keys)
- [A Worktree for each Issue](../README.md#issue-worktrees)
- [Machine-local settings](installation.md#machine-local-settings), such as how
  often the dashboard refreshes
- [Upgrade and uninstall](installation.md#upgrade-and-uninstall)
