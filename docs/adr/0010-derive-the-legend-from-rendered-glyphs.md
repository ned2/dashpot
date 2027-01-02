---
status: amended
date: 2026-08-30
amended-by: 0040-summarize-integration-across-a-branch-rows-refs.md, 0050-describe-every-pane-column-once-for-the-tooltip-and-the-legend.md, 0324-explain-the-screen-that-the-key-is-pressed-on.md
---

# Derive the Legend from the Glyphs the panes render

The panes traded words for Glyphs to keep their columns narrow: the Branches
pane's `SYNC` became `✓`, `↑2 ↓1`, `○` and `✗`; the Issues table gained two
one-glyph header columns, `◉` for Issue state and `◈` for Agent Run state;
and the alert line and Diagnostics box prefix each line with `✖`, `⚠` or
`↻`. Each Glyph reads well once known and not at all the first time, and
nothing in the app explained any of them
([#48](https://github.com/ned2/dashpot/issues/48)). Dashpot is a passive
view, so there is no detail action whose result would teach a Glyph as a
side effect: a Legend is the whole remedy.

The vocabulary had also drifted apart from its explanation. Six Glyphs were
inline literals with no constant behind them, so nothing could enumerate what
the app renders, and `○` meant *unknown* in every `STATE` and `SESSIONS`
column and *unpushed* in `SYNC` a few rows away.

Dashpot now renders every Glyph from a `Glyph` value that pairs the symbol
with its meaning and, where the cell colours it, its light and dark colour
([`glyphs.py`](../../src/dashpot/ui/glyphs.py)). Each pane keeps its own
vocabulary — `STATE_GLYPHS`, `SEVERITY_GLYPH`, `ISSUE_STATE_GLYPHS`,
`AGENT_STATE_GLYPHS`, the `SYNC` constants — keyed by the `Literal` union it
already renders from, and exports the tuple the Legend shows for it. The
Legend ([`legend.py`](../../src/dashpot/ui/legend.py)) concatenates those
tuples into sections that follow the main screen top to bottom and name the
column a Glyph appears in, and a `?` modal renders them with the colour the
cell would use. A test scans every string constant in `src/dashpot/` and
fails on any non-ASCII character that no Legend symbol contains, so a Glyph
cannot be added without appearing in the Legend, and a second test fails when
one symbol is listed with two meanings. `SYNC`'s *unpushed* Glyph became `∅`
so that `○` keeps its one meaning; the Sessions family `● ◐ ○` stays as it
is because its fill is the liveliness.

## Considered options

- **Spell the headers out** (`STATE`, `AGENT`) or pair every Glyph with its
  word in the cell: rejected because the header label is a column's width
  floor, so the change costs eight cells at every terminal width and reverses
  the commits that introduced the Glyphs, while still leaving the per-value
  Glyphs (`■` by colour, `▶ Ⅱ ?`, `↑2 ↓1`, `✖ ⚠ ↻`) unexplained. In-place
  explanation also has no single artefact a test can check for completeness.
- **Tooltips on the `◉` and `◈` headers**: the Issues table paints its
  headers rather than composing widgets, so a tooltip needs a mouse-move
  override that reads the hovered column from the segment meta. It is cheap
  but mouse-only and covers two Glyphs; it remains a possible complement that
  would read from the same `Glyph` values.
- **Textual's `HelpPanel`**: a side panel that takes thirty to sixty columns
  from panes sized to their content, with a closed `compose()` that offers no
  place for a Glyph section. A modal costs nothing while closed and matches
  the column editor.
- **One central Glyph module** owning every constant: rejected because the
  pane modules import one another in a fixed direction (`alerts` and the
  list panes depend on `issue_table`), so a module typed by their `Literal`
  unions would cycle, and because it would split a pane's vocabulary from the
  read model that renders it.

## Consequences

- A new Glyph is a `Glyph` value with a meaning, or the source scan fails;
  a new state in a `Literal` union without a Glyph fails the map-coverage
  test.
- The Legend and the cells cannot disagree, because there is one constant.
- A symbol has one meaning across the app. The Issue state block was the one
  deliberate exception: four states share `■` and differ by colour alone,
  which the Legend shows as four swatches.
- Amended by [ADR 0040](0040-summarize-integration-across-a-branch-rows-refs.md):
  the Branches `INTEGRATED` cell's aggregate `↑` and the Issues header sort
  marker `↑` are the one symbol the Legend lists with two meanings, read on
  surfaces where neither can be mistaken for the other; the single-meaning
  test names that pair as its only exemption.
- Amended by
  [ADR 0050](0050-describe-every-pane-column-once-for-the-tooltip-and-the-legend.md):
  the Legend derives from the panes' column definitions as well as their
  Glyph values, one section per column whether or not it renders a Glyph,
  and an inventory test holds every column of every pane to it.
- Amended 2027-01-03 by
  [ADR 0324](0324-explain-the-screen-that-the-key-is-pressed-on.md): `?` opens the part
  of the Legend that is about the screen it is pressed on. The command palette opens the
  whole.
- The Sessions pane's `STATE_GLYPHS` and the Issue table's
  `AGENT_STATE_GLYPHS` were always one table under two names; since
  [#547](https://github.com/ned2/dashpot/issues/547) every agent-activity
  column renders `SESSION_STATE_GLYPHS` in `glyphs.py` through one
  `activity_glyph_cell`, ranked by one `liveliest`, and shows its Legend
  as `ACTIVITY_LEGEND`.
- Severity Glyphs carry no colour of their own; they name the theme variable
  the alert and Diagnostics stylesheets use, so the Legend's swatch and the
  boxes stay in step without a second hex value.
