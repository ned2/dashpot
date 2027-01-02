---
status: accepted
date: 2027-01-02
---

# Open a place in the person's editor, and let an editor move an open map

The map that `dashpot map FILE:LINE` opens
([ADR 0304](0304-hold-one-language-server-while-a-map-is-open.md)) is a program of its
own in a pane of its own. A person who reads code with it goes to their editor and back
all the time ([#1019](https://github.com/ned2/dashpot/issues/1019)). Dashpot is to know
no editor by name, and a checkout that is only looked at is to run nothing.

## Decision

### From the map to an editor

**The person names the editor, and a checkout cannot.** It is `editor_command` in the
machine-local settings, under the rules of `worktree_open_command`
([ADR 0035](0035-open-worktrees-on-explicit-key-press.md)), else `$VISUAL` or `$EDITOR`.
A program on `PATH` that is the project's own is passed over, by the rule that
[ADR 0297](0297-trust-a-repository-before-running-its-own-programs.md) has for a language
server, and trust does not change that.

**A file's name is only ever a file's name.** Commands are argument arrays, which
Dashpot gives to no shell. Paths are absolute, so none looks like an option.
`{path}` has an argument to itself, or shares it with `{line}` alone. Inside other
text, as in `sh -c "ed {path}"`, the name would be read as code. A person who names
a shell or a remote login as the program still has to quote for it.

**The map's terminal is never handed over.** A configured command runs in a session of
its own, without a terminal. `$VISUAL` and `$EDITOR` name editors that mostly need
one, so they get a new tmux window, as a review does
([ADR 0210](0210-review-a-worktrees-changes-on-explicit-key-press.md)). Outside tmux there is
none to give, and the map says which setting to make.

**An editor is never stopped.** A command that fails within ten seconds is told of.
After that it is taken for an editor that stays with its command, which may hold edits
that are not saved.

### From an editor to the map

**`--goto` sends a Place over a Unix socket.** Each open map listens on one, in
`dashpot-map` in the user's runtime directory. Both sides refuse that directory unless
it is the user's own and closed to everyone else, so the socket needs no secret. The
map takes a path and a line and nothing else, and only a regular file of its own
checkout, not through a link.

**A map is found by its checkout, and the one used last answers.** An editor may
have neither a terminal nor a pane. Use is opening the map, a key or a click in it,
or a Place it was sent, and is kept as the time of its socket. Where that map does
not answer, this is an error, and no other map moves in its stead.

**No open map has a status of its own, 3.** An editor can then offer to open one.
Success means that the map has the Place. Reading it can take a language server many
seconds, and an editor is not to wait for that.

**A map ends with its socket, or the next one clears it.** A killed map leaves a socket
that refuses connections. The next map or `--goto` removes it. A map names its
socket only once it listens, so that none is removed as it starts.

**What is on the screen stays until the new map is read.** A Place is read as the file
now is. Where that fails, nothing has moved. What was there is what `Backspace` goes back
to, with the filter it had, which would hide what was asked for now.

**The widget knows neither way.** It says `OpenPlace` and has `go_to`, and the app
around it does the rest, so that the dashboard can hold the same widget.

## Considered and rejected

- **Suspending the map for an editor in the same terminal.** The map would be out of
  sight just when it is wanted, and an editor that ends badly can leave the terminal
  unusable.
- **Waiting for a configured command with a time limit, as for
  `worktree_open_command`.** Stopping it at the limit would close an editor with a
  person's edits in it.
- **Settings of the project as the source of the editor.** They would choose a
  program for whoever looks at the checkout.
- **Starting the editor with the checkout's programs taken off its `PATH`.** A person's
  editor is theirs, and uses the project's tools on purpose.
- **Typing into the map's pane with tmux.** It needs tmux and the right pane, and text
  from a file's name would arrive as keys.
- **A TCP port.** Any user of the machine, and any web page, can connect to one.
- **A file or a named pipe that the map watches.** Neither says whether a map is there,
  nor whether it took the place.
- **A socket in the checkout or in Dashpot's state directory.** The first puts files in
  a checkout that is only read. The path of either can be longer than a socket's may be.
- **Process IDs in place of a connection, to tell whether a map is open.** They are
  given out again.
- **Opening a map where none is open.** `--goto` would need a terminal, which an editor
  has none of.

## Consequences

- An editor started with another `XDG_RUNTIME_DIR` than the map finds no map, and is
  told that none is open. So it is where `/tmp` is cleared while a map is open there.
- `--goto` reads the line in the file on disk. An edit that is not saved shifts it.
- `v` opens the line that a place had when the map was read, and says so where files
  changed since. Refusing would stop a person at every edit, and finding a use again
  takes a whole new reading, which `r` is for.
- An editor that takes no `+12` before the file needs `editor_command`.
- Another program of the same user can move the map. It could do as much to the
  terminal itself.
- A command that fails only after ten seconds is not told of. What it prints goes to a
  file without a name, which takes space until the editor ends.
