---
status: amended
date: 2027-01-02
amended-by: 0299-run-one-language-server-from-the-dashboard-and-see-it-end.md, 0323-name-the-marks-of-the-code-map-in-a-title-row-and-explain-the-rest-on-one-key.md, 0325-count-what-a-map-leaves-out-and-doubts-in-a-strip-that-never-moves.md
---

# Give the Code Map a Peer Screen of its own

`dashpot map` shows how the code of a checkout fits together
([#1019](https://github.com/ned2/dashpot/issues/1019)), and ends when a person goes back
to the dashboard. There they see which Agent Session works where, and want to look at
the code without leaving. [ADR 0051](0051-adopt-long-lived-peer-dashboard-screens.md)
gave the dashboard two Peer Screens.

## Decision

**The Code Map is the third Peer Screen**, on `3`, in the status bar and in the cycle
of `Ctrl+Shift+Left` and `Ctrl+Shift+Right`. It is for exploring, so it needs no
starting place: it opens on every import, and `Enter` goes on from there. It is the
widget of [ADR 0306](0306-go-from-the-imports-to-a-function-and-back-in-one-widget.md),
which `dashpot map` shows too, and has one focus and one history while the dashboard
runs.

**It maps one checkout at a time, and names it.** At first that is the one the
dashboard was started in. `CodeMapScreen.show_checkout` changes it, and returns once
all that was held of the former one is closed. A directory of the same checkout changes
nothing. The name matters because a dashboard shows many Worktrees, and a map of
another one looks much the same.

**It costs nothing until it is shown.** The dashboard's start loads no module of the
map, runs no Git command or ruff for it, and does not mount the screen. Key Overrides
are the exception: to check them, the start loads the map's widgets, which declare the
keys. The first visit finds the checkout and reads its imports, off the event loop.

**Nothing but a person reads it again.** The dashboard's refresh, by the timer or from
another screen, leaves the map alone, since a picture that changes by itself loses a
person's place. On this screen `r` reads the map again and refreshes nothing else, as
`r` in the Runtime screen's files reads only those. Where a Key Override gives the map's
read another key, `r` is the dashboard's refresh here too. An import read that is under
way as a person leaves the screen ends by itself, and quitting stops it.

**It runs only what `dashpot map` would.** ruff and Git are never the checkout's own
([ADR 0297](0297-trust-a-repository-before-running-its-own-programs.md)), and the
dashboard asks no question at the terminal.

**No function is mapped here yet.** `Enter` on a function says the `dashpot map`
command that maps it, and the dashboard starts no language server. The widget takes
what opens a reader of functions as an option, and this screen gives none. Amended by
[ADR 0299](0299-run-one-language-server-from-the-dashboard-and-see-it-end.md)
([#1019](https://github.com/ned2/dashpot/issues/1019)): `Enter` maps the function here,
with one language server that the dashboard starts then and stops.

**The checkout can go away.** A Cleanup may remove the mapped Worktree: the screen keeps
no process in it. A person who comes back to the screen or presses `r` is told that the
checkout is gone and that the map is as it was last read. Note of 2027-01-03: the strip
under the map says that it is gone, and the information screen has the rest
([ADR 0325](0325-count-what-a-map-leaves-out-and-doubts-in-a-strip-that-never-moves.md)).

## Considered and rejected

- **A temporary screen over the others.** `Escape` would close it and with it a
  person's place, and it could not be gone to and from with one key.
- **Starting `dashpot map` in another terminal.** That needs tmux or a like program,
  and a second window to find again.
- **Reading the imports at the start,** so that the map is there at once. Most runs of
  the dashboard never show it, and each would pay for ruff.
- **Reading again with each refresh.** It would run ruff over the whole checkout every
  15 seconds for a picture that hardly changes.
- **`r` doing both.** It spends GitHub's allowance on a person who is reading code.

## Consequences

- The alert shares the row that names the checkout, not the last row of the body, where
  it would cover what the map says that it leaves out. Note of 2027-01-03: that row is now
  the map's title row, and has the meaning of its marks or a message beside the name. The
  checkout's path is on the information screen
  ([ADR 0323](0323-name-the-marks-of-the-code-map-in-a-title-row-and-explain-the-rest-on-one-key.md)).
- The map has more keys than the other Peer Screens, and a Footer that shared its row
  out among all of them cut their labels. Here each key is shown whole, and the least
  used are left out where there is no room: first the palette and the Runtime screen's,
  then the map's own from the last declared. The Legend has them all. Note of 2027-01-03:
  on this screen `?` opens an information screen instead, which has them all
  ([ADR 0323](0323-name-the-marks-of-the-code-map-in-a-title-row-and-explain-the-rest-on-one-key.md)).
- The Legend has the glyphs of a box, so `◆` is there twice: in the status bar for
  fresh totals, and in a box for a file that nothing imports.
- Opening the Legend loads the map's widgets for their keys.
- `dashpot map FILE:LINE --goto` reaches a map in a terminal, and not this one. Amended
  by [ADR 0299](0299-run-one-language-server-from-the-dashboard-and-see-it-end.md):
  it reaches this one too, once it was shown.
- A checkout that goes away while the screen is shown is noticed at the next read, or
  when the screen is come back to.
