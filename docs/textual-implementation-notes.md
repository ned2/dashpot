---
status: living
date: 2027-01-01
---

# Textual implementation notes for Dashpot

These notes began as research on 2026-08-25 and are now maintained alongside
the interface they describe: they target Textual 8.2.8, the pinned version, and
are updated when the dashboard's shape changes. They are implementation
guidance, not a claim that Textual is permanently locked in.

The [module index](module-index.md) places all Textual rendering and runners under
`ui/`. Query read models and stores live under `observation/`; scheduling
values live in `observation/keys.py`.
The UI consumes these modules, never the reverse. `ui/app.py` loads the package
root stylesheet via `../dashpot.tcss`.

## Recommended shape

Build one `App` with three installed long-lived Peer Screens. `DashboardScreen`
is the default mode; `IssuesPullRequestsScreen` is its direct peer. Each owns
its composition, panes and contextual bindings, while the app keeps the
scheduler, store, shared status facts and mode navigation. These two are
mounted before collection starts so inactive widgets receive accepted results.
The third, `CodeMapScreen`, lists no such result: it is mounted when first shown, and
imports the map's modules, which load parsers and wire models, only then.

```text
DashpotApp
├── DashboardScreen
│   ├── PeerStatusBar
│   ├── body (PeerBody)
│   │   ├── list-row
│   │   │   ├── sessions-pane (ListPane)
│   │   │   ├── worktrees-pane (ListPane / WorktreeTable)
│   │   │   └── branches-pane (ListPane)
│   │   └── alert (layer: readout, dock: bottom)
│   ├── diagnostics
│   └── PeerFooter
├── IssuesPullRequestsScreen
│   ├── PeerStatusBar
│   ├── query-body (PeerBody)
│   │   ├── query-list-row
│   │   │   ├── pull-requests-pane (ListPane / ItemFilterBar)
│   │   │   └── issues-pane
│   │   │       ├── ItemFilterBar
│   │   │       └── IssueTable (#issues)
│   │   └── alert (layer: readout, dock: bottom)
│   ├── diagnostics
│   └── PeerFooter
└── CodeMapScreen (mounted when first shown)
    ├── PeerStatusBar
    ├── code-map-head
    │   ├── code-map-checkout
    │   └── alert
    ├── code-map-body
    │   ├── code-map-said (only where there is no map)
    │   └── CodeMapView
    ├── diagnostics
    └── CodeMapFooter
```

The list panes come from `DASHBOARD_PANE_SPECS` and `QUERY_PANE_SPECS` in
`ui/panes.py`, each a `PaneSpec` composed once; `LIST_PANE_SPECS` is their
combined Legend catalogue. Every `ListPane` also holds the `Static` it shows
while empty. Issue Detail is pushed over the active mode, not composed as a
pane, so dismissing it returns to the Peer Screen that opened it. Peer switches
use `switch_mode`, not `push_screen`, and therefore create no Back history.

Left alone, a switch costs far more than drawing the other screen. Textual
restyles every widget of the screen a mode switch resumes, which also empties each table's
render caches, and rebuilds the `Footer` of both the suspended and the resumed
screen. `ui/peer_screen.py` holds back both: `PeerScreen` restyles on resume
only when the theme, or an application class or pseudo-class, changed while the
screen was inactive, and `PeerFooter` recomposes only when the keys it shows
have changed. A class change or a breakpoint still restyles an inactive
screen's widgets as it happens or as the screen is laid out again
([#957](https://github.com/ned2/dashpot/issues/957)).

Keep the headless `ObservationCoordinator` and its snapshots independent of
Textual. Each pane read model is therefore two modules: the query half
(`issue_list`, `session_list`, `branch_list`, `worktree_list`,
`pull_request_list`) holds the row and result types, the `query_*` and
`query_indexed_*` functions, the sort keys and the text helpers, and imports
nothing from the widget layer; the cells half (`session_cells`,
`branch_cells`, `worktree_cells`, `pull_request_cells`, and for the Issue
table `issue_cells` with the column catalogue and `build_rows` in
`issue_table`) holds the Glyphs, the columns and the `*_cells` renderers, and imports
the query half. `list_rows` carries the widget-free `ListColumn`,
`ListRow` and `ListCell` shapes the cells halves and `list_pane` share
and the one `build_list_rows` every pane's rows go through, and
`ages.relative_age` is the shared age formatter.
The observation store, the CLI and the hook lifecycle import only query
halves, and `tests/test_module_boundaries.py` fails when any of them loads
Textual or reaches into a read model's private names. Inject a scheduler into the app, compose the widget tree once, and update those
widgets in place. `compose()` is Textual's preferred startup mechanism; dynamic
`mount()` is asynchronous and is only guaranteed complete by the next message
handler unless explicitly awaited. The first slice has no need for that extra
lifecycle complexity. [App basics: composing and mounting](https://textual.textualize.io/guide/app/#widgets)

Do not use reactive recomposition for the app body. Recomposing removes and
recreates children, and Textual specifically warns that this resets state in
widgets such as `DataTable`. [Reactivity: recompose](https://textual.textualize.io/guide/reactivity/#recompose)

Use `on_mount()` only for operations which require the table itself to be mounted:
add stable columns and focus it. Start the first refresh and install the timer in
the app's `on_ready()` handler. The implementation tests found that an effectively
initial refresh worker started from the app's mount handler can deliver a row event
before later sibling widgets are queryable; waiting for the ready phase removes
that startup race. Keep construction side-effect free so tests can instantiate the
app without touching GitHub, subprocesses, or the filesystem.

## State ownership and data flow

Use a small amount of app-owned state:

- the `WorkspaceObservationStore` that accepted observations are published into
- `observation_errors`, the latest failure per observation key
- `selected_row_key: str | None`
- a non-reactive, wholesale-replaced `rows_by_key` lookup for rendering details

`var` retains watchers and other reactive behavior but does not automatically
repaint, which is appropriate when a watcher will update specific widgets.
`reactive` repaints by default. Prefer assigning a new immutable snapshot over
mutating collections; Textual cannot detect in-place mutation unless
`mutate_reactive()` is called. [Reactive and `var` API](https://textual.textualize.io/api/reactive/)

Avoid assigning an initial snapshot in `__init__` if its watcher queries the DOM.
Reactive watchers may run before children are mounted; either assign after mount,
declare the state with `init=False`, or use `set_reactive()` during construction
and explicitly render it in `on_mount()`. [Reactivity: setting without
superpowers](https://textual.textualize.io/guide/reactivity/#setting-reactives-without-superpowers)

The desired flow is:

```text
timer / r binding ── keyed tickets
       │
       ▼
one worker per key ── accepted observation / failure message ──▶ App (publish)
                                                                  │
                                         ┌────────────────────────┼──────────┐
                                         ▼                        ▼          ▼
                                    status/diagnostics       DataTable     detail
                                                                  │
                                                      RowHighlighted message
                                                                  │
                                                                  └──▶ selected_row_key
```

Textual messages are queued and processed by each app/widget's asyncio message
pump. Custom messages are the intended mechanism for coordination, and
`post_message()` is thread-safe. That makes a result message a clean boundary
between a blocking collector and the main-thread UI. [Events and messages](https://textual.textualize.io/guide/events/)

## Refresh concurrency

Sources are synchronous and start subprocesses, so dispatch them to an
explicitly owned executor from async workers rather than running them in a
message or timer handler. Textual notes that a
handler doing work longer than a few milliseconds prevents other messages from
being processed. [Workers: concurrency](https://textual.textualize.io/guide/workers/#concurrency)

Each observation key (`issues:<project>`, `targets:<project>`, `agent-runs:*`)
gets its own worker group, created with `run_worker()` so the group name can be
derived from the key:

```python
for ticket in self.scheduler.request(keys):
    self.run_worker(
        self.observe(ticket, trigger),
        group=ticket.key.group,
        exclusive=True,
        exit_on_error=False,
    )
```

Owning the bounded executor gives the app an explicit shutdown point and avoids
coupling test and process shutdown to asyncio's global default executor. Shut it
down from `on_unmount()` with queued work cancelled. Size it for the number of
keys: a superseded observation keeps its thread until the source returns.

`exclusive=True` cancels previous workers in the same group, so manual and timed
refreshes of one key do not compete, while different keys fan out. `exit_on_error=False`
is important for an observer: the Textual default is to exit the app when a
worker raises. [The `work` decorator API](https://textual.textualize.io/api/work/)
and [worker error behavior](https://textual.textualize.io/guide/workers/#worker-errors)

Cancellation is cooperative at the executor boundary. Cancelling the async
worker does not stop a source call already running in a Python thread, so the
worker must inspect `get_current_worker().is_cancelled`. Consequently:

1. `request()` bumps the key's generation in the coordinator before each
   observation starts; a ticket carries that generation.
2. Run only `scheduler.observe(ticket)` in the worker. The coordinator skips a
   ticket that is already superseded before it starts, and discards its result
   after it finishes unless the generation is still current.
3. After observation, check `worker.is_cancelled` before posting a result.
4. Publish accepted observations into the store on the UI thread, in the
   result-message handler, so read models never see a store mutated mid-query.
   Derive follow-up observations (Agent Runs after any Project) from what was
   published, because another key's handler may have published this one's
   pending composition.
5. Keep subprocess timeouts in the sources so shutdown and superseded
   observations are bounded even while a thread is inside a command.

Also serialize calls per key at the stateful source boundary. Cancelling a
Textual worker does not terminate its executor call, so a replacement can
otherwise enter the same source adapter while the cancelled generation is still
updating its in-memory last-good cache. Per-key locks still let independent
Projects and kinds fan out, while the generation check prevents the completed
older result from being accepted.

Set the periodic trigger with `set_interval()` and keep the returned `Timer`.
Timers can be paused, resumed, reset, and stopped. Reset the interval after a
manual refresh if an immediate timer follow-up would be surprising. Textual's
timer defaults to skipping events it could not send on time, while the exclusive
worker and generation guard cover overlap after an event has been delivered.
[Timer API](https://textual.textualize.io/api/timer/) and [`set_interval()`
API](https://textual.textualize.io/api/message_pump/#textual.message_pump.MessagePump.set_interval)

On normal app exit, Textual cancels workers tied to the app/DOM node. Still retain
collector command timeouts and cancellation checks because executor work is not
force-cancellable. [Workers: lifetime](https://textual.textualize.io/guide/workers/#worker-lifetime)

Nor does shutting the executor down release a thread inside a command, and
interpreter exit joins every pool thread, so a `git` or `gh` child in flight at
quit would hold the process open until it finished. What holds the thread is the
child, so `on_unmount()` also interrupts the running observation and query
commands through the app's `RunningCommands` registry in `core/commands.py`,
which both pools' threads adopt as they start, after shutting the pools down;
the registry stays closed, and a confirmed mutation opts out and finishes
([ADR 0049](adr/0049-interrupt-observation-commands-at-dashboard-exit.md)).
A `gh` child is not signalled, since it may be renewing a login: its thread sees
the registry close and lets go of it
([ADR 0224](adr/0224-leave-a-command-that-may-be-renewing-a-gh-login-to-finish.md)).

## Updating the `DataTable`

Encode the row kind and opaque stable identities into every Textual row key.
An Issue row uses globally unique Issue Identity so selection survives a
Project transfer. Only Issues are rows, like an Issue tracker's feed; Projects
and Agent Runs are facts shown in the Issue view rather than rows. Add explicit
stable column keys as well. Textual row keys remain valid when rows move because
of deletion or sorting; coordinates do not.
[DataTable keys](https://textual.textualize.io/widgets/data_table/#keys)

Set `cursor_type="row"`. Arrow navigation then emits `DataTable.RowHighlighted`,
whose message carries both the stable `row_key` and current row coordinate. Drive
the selected row identity from that message.
[DataTable cursors and messages](https://textual.textualize.io/widgets/data_table/#cursors)

On each accepted snapshot:

1. Capture the highlighted row key with
   `coordinate_to_cell_key(table.cursor_coordinate)` and remember its index.
2. Build an ordered mapping of stable row key to rendered cell tuple.
3. Within `with app.batch_update():`, remove absent rows, add new rows, and call
   `update_cell(row_key, column_key, value)` only for changed cells.
4. Restore ordering with the table's `sort()` API when the observer's ordering can
   be expressed through its columns.
5. If the prior row key remains, restore it with
   `get_row_index(key)` and `move_cursor(row=...)`. If it disappeared, select the
   nearest surviving index; if there are no rows, clear the selection.

`batch_update()` suspends repainting until the batch is complete. `DataTable`
provides keyed `update_cell`, `remove_row`, `get_row_index`, and `move_cursor`
operations for this algorithm. [`App.batch_update()`](https://textual.textualize.io/api/app/#textual.app.App.batch_update),
[`DataTable.update_cell()`](https://textual.textualize.io/widgets/data_table/#update_cell),
and [`DataTable.get_row_index()`](https://textual.textualize.io/widgets/data_table/#get_row_index)

`update_cell(..., update_width=False)` is the default. Use `update_width=True` for
values such as a title which may grow, or columns may remain too narrow; in
Textual 8.2.8 a narrower value makes it measure the whole column again, so the
column shrinks too. If arbitrary snapshot order cannot be reproduced by
`sort()`, clear and re-add rows inside `batch_update()`, then restore selection
by stable key. [DataTable update API](https://textual.textualize.io/widgets/data_table/#update_cell)

`DataTable.clear()` also resets the cursor and the scroll offsets to zero, and
the cursor's later `move_cursor` scrolls only far enough to show it, so a
rebuild on every refresh makes the viewport jump even when nothing changed
([#442](https://github.com/ned2/dashpot/issues/442)). The Issue table
therefore rebuilds only when the page's row keys, their order, or the shown
columns differ from the table's. Otherwise it replaces just the cells that
render differently, with `update_width=True`, and leaves the cursor and the
viewport alone. Rich compares `Text` by characters and spans alone, so
[`cells_match`](../src/dashpot/ui/issue_cells.py) compares styles and layout
too, and a theme change still repaints.

`DataTable` sizes a column to its content (`auto_width`) or to a fixed
`width`; there is no `fr`-style column that fills the table. Textual has had
flexible columns "planned" since 2023 ([discussion #2136](https://github.com/Textualize/textual/discussions/2136),
[issue #5455](https://github.com/Textualize/textual/issues/5455)), and the
community workaround is the same in every thread: on resize, set
`auto_width=False` and compute each `column.width` yourself, then `refresh()`
([discussion #1942](https://github.com/Textualize/textual/discussions/1942)).
[`spread_table.py`](../src/dashpot/ui/spread_table.py) is that workaround as a
subclass used by the Issues table (the list panes stay content-sized, which
reads better for their short columns): after the base class measures content
(`_update_dimensions`) and on every resize, each column gets its content width
plus a share of the surplus in proportion to that content — the browsers' rule
for an auto-layout table wider than its content ([CSS Tables 3](https://www.w3.org/TR/css-tables-3/)),
and what Rich's `Table(expand=True)` does — so a title or path column absorbs
most of the room and a chip column stays tight. A column can override its
weight with `spread_weight` on `ColumnSpec`, passed through `SpreadTable.add_column`;
the one-glyph `◉` and `◈` Issue columns use `spread_weight=0` and never grow. The
policy itself is the pure `spread_widths` / `proportional_shares` pair, which
the widget only applies. The columns fall back to content
widths with a horizontal scrollbar when the content alone is wider than the
table. It also resets `content_width` to the label on `clear()`, because
Textual only ever widens a column
([issue #6247](https://github.com/Textualize/textual/issues/6247)) and a
stale width from rows no longer shown would otherwise eat the surplus.

`DataTable` measures new cells while idle. When it draws a frame first, it
can keep showing lines cut to the old widths
([Textualize/textual#6740](https://github.com/Textualize/textual/issues/6740),
open as of Textual 8.2.8). [`focus_table.py`](../src/dashpot/ui/focus_table.py)
therefore remembers the widths it last drew, and redraws after a measurement
only when they differ. Remove that once a Textual release fixes it.

Do not use the prototype's current `work:<project-index>:<item-index>` keys. They
identify presentation positions, so a refresh which inserts or reorders work can
silently move the user's selection to another Issue.

## Responsive layout

Prefer Textual 8.2.8's responsive breakpoint classes over imperative
`on_resize()` code:

```python
HORIZONTAL_BREAKPOINTS = [(0, "-compact"), (100, "-wide")]
```

Textual applies the matching class to the screen based on terminal width, allowing
TCSS rules such as `Screen.-wide #body { layout: horizontal; }` and
`Screen.-compact #body { layout: vertical; }`. It also supports vertical
breakpoints. [App breakpoint API](https://textual.textualize.io/api/app/#textual.app.App.HORIZONTAL_BREAKPOINTS)

For the first slice:

- wide terminals: retain the queue/detail horizontal split;
- compact terminals: stack queue over detail or hide the detail behind a binding;
- keep the table horizontally scrollable rather than dynamically destroying
  columns; and
- use fractional dimensions (`fr`) for the panes and an explicit `1fr` height for
  the body/table.

Textual's horizontal layout does not add a scrollbar to an overflowing container
unless `overflow-x: auto` is set. [Layout guide](https://textual.textualize.io/guide/layout/#horizontal)
If a compact mode hides a pane, `display: none` removes it from layout entirely;
`Widget.display` is the Python shortcut. [Display style](https://textual.textualize.io/styles/display/)

Only handle `Resize` directly if the app needs non-style behavior. The event
contains new cell, virtual, container, and optional pixel sizes.
[Resize event](https://textual.textualize.io/events/resize/)

## Loading, errors, and diagnostics

Preserve the last accepted snapshot during refresh. Do not replace a useful stale
queue with a spinner on every interval. On the cold first load only, setting the
table's `loading` reactive temporarily replaces it with Textual's loading
indicator. [Widget loading state](https://textual.textualize.io/guide/widgets/#loading-indicator)
The Issue table sets `loading` from
[`PageQueryState.loading`](../src/dashpot/queries/page_navigation.py) alone:
true while its first page is in flight, with none shown and none failed.

Treat collection problems as observer data:

- source status and age remain available as lower-level observation data;
- per-project/source diagnostics stay in a persistent diagnostics pane;
- stale last-good data may remain rendered, with its failure recorded in
  diagnostics rather than repeated on every queue row or among normal Project
  facts;
- unexpected worker exceptions preserve the last snapshot and become an explicit
  diagnostic; and
- an error toast may supplement the pane for a failed manual refresh, but must not
  be the only record.

Workspace-level alerts for stale, unavailable, and failed observations belong to
the normally hidden status display tracked by
[#12](https://github.com/ned2/dashpot/issues/12), while Diagnostics remains the
durable source-level record.

Keep refresh chrome out of the layout flow. `#alert` appears and disappears with
every refresh that outlasts the indicator delay, and the Dashboard's panes are
`height: auto` sharing a `1fr` body through `fit_panes`, so a one-row change to
the body re-fits all three and moves the rows a person is reading. `#alert`
therefore sits inside the body, docked bottom on a `readout` layer: Textual
computes dock spacing per layer, so a docked widget on a layer of its own
overlays the last row instead of shrinking the layer the panes are laid out in.
This is the shape Textual's own `ToastRack` uses (`layer:`, `dock: bottom`,
`width: 1fr`), one container down. Three rules make it work:

- `layers` is inherited by every descendant of the widget that declares it, and
  a widget that sets no `layer` of its own reports `default`. Name `default` as
  the first layer — `layers: default readout` — so the panes match a declared
  layer. Any other name leaves them matching none of them and ordered only by
  the compositor's fallback to index 0. Resolution walks self, then parent, up
  to the `App`, assigning at every match, so the *outermost* declaration wins
  rather than the nearest: declaring `layers` on a Screen would override the
  body's and drop the alert back into the flow. `#body` and `#query-body` hold
  the only `layers` rule in `src/`, and `Screen` declares none of its own —
  its `_loading`, `_toastrack` and `_tooltips` come from a property, not CSS.
- A docked widget resolves its own width rather than filling implicitly, so it
  needs an explicit `width: 1fr`.
- The overlaid row must be a frame, never a control or a record. A pane stack
  that overflows its body is clipped, not shrunk, so the body's last visible
  row is whatever the overflow left there: with `#issues-pane { min-height: 6 }`
  that was the Issue filter controls at terminal height 9 and the Issue table
  at 11, still focusable under the alert. Hold a pane's minimum in the
  `fit_panes` arithmetic instead (`ISSUE_PANE_MINIMUM`), where it shrinks the
  other panes first, and leave the `1fr` pane free to shrink when even that is
  not enough. Its bottom border then stays the body's last row at every height
  that holds the panes' frames, and below its minimum it collapses to that
  frame and its count (`pane_layout.keeps_minimum`), hiding the contents its
  frame would clip. Hiding takes them out of Textual's `focus_chain`, but
  `Widget.focus()` checks visibility rather than `display`, so the peer's own
  table cycle (`focus_tables`) must skip a hidden table itself. A body
  shorter than the frames themselves still overflows, onto gutters and frames
  only.

Durable detail stays in the flow: `#diagnostics` sits below the body, because up
to five rows of it overlaying the panes would hide more than it told.

Put a severity's colour behind text, not in it. In the two default themes
`$error` text is drawn at 3.1 (dark) and 3.8 (light) to 1 on `$surface`, and
`$warning` text at 8.5 and 1.4, where WCAG asks for 4.5. `NO_COLOR` makes each
colour a grey of the same brightness, which takes `$error` to 2.4 on the dark
theme. `$text` on `$error-muted` or `$warning-muted` is at least 7.8 in both
themes, with or without `NO_COLOR`, and above 5 in every other theme the palette
offers except the ANSI ones. Those have no muted colours, only the terminal's
own solid ones, so there the text keeps the severity's colour. `$text` on `$error`
itself is drawn at 4.47, so the alert line uses `color: auto` there (5.4).
The removal dialogs' warnings and availability markers follow the same rule,
with `$success-muted` behind `AVAILABLE`: `$success` text is at 1.6 on the light
theme's `$surface`. An ANSI theme also draws a faint colour such as
`$error 15%` as the solid one, so the "Confirming will" box has a rule of its
own there, which leaves its border to set it apart.

A Glyph has one colour for every dark theme and one for every light one, so
choose the pair for the lightest dark `$surface` (`catppuccin-frappe`) and the
darkest light one (`textual-light`, where a focused table is slightly darker
still). The colours in [`glyphs.py`](../src/dashpot/ui/glyphs.py) are at 3.08 or
more on both surfaces. They are GitHub Primer's foreground colours, except the
dark red: Primer's own, `#f85149`, is at 2.8 on `catppuccin-frappe`, so Glyphs
use the next lighter red of its palette. Primer's emphasis colours, made to have
white text on them, are at 1.8 to 2.1 there: keep those for the Issue's state
chip and the ISSUE pane's border.

[`test_readout_contrast.py`](../tests/test_readout_contrast.py) measures what is
drawn.

Code that resolves a theme variable itself, as `theme_colors` in
[`legend.py`](../src/dashpot/ui/legend.py) does, must expect a percentage after
any colour, which `Color.parse` refuses, and the terminal's own colours in the
ANSI themes (`ansi_default 50%`). Do not take the red, green and blue of one of
those: `ansi_default` has zeros there, which is black whatever the terminal
draws.

`App.notify()` supports information, warning, and error severities and is
thread-safe, although posting a result message keeps this app's updates in one
place. [`App.notify()`](https://textual.textualize.io/api/app/#textual.app.App.notify)

Use `panic()` only for an unrecoverable invariant violation; it exits and prints
an error. Use `exit(return_code=..., message=...)` for a graceful startup/config
failure. Normal GitHub, Local Issue Markdown, or process-observation failures are recoverable
source diagnostics and should not terminate the TUI. [`panic()` and
`exit()`](https://textual.textualize.io/api/app/#textual.app.App.panic)

## Confirmed mutations behind a modal

The Cleanup modal (`cleanup_view.py`) is the pattern for a mutation that
needs a selection and a confirmation:

- `ModalScreen[Result | None]` with `push_screen(screen, callback)`: the
  screen `dismiss`es with the value the app acts on, or `None` on `Escape`,
  so the app never reads widget state across the screen boundary.
- Each Cleanup target is a `CleanupTargetView`: a heading carrying only the
  label — a `Static` for the primary subject, a `CleanupChoice`
  (`MarkedCheckbox`) for every other target — with its availability beside
  it, and the target's blockers, summary, and a `Collapsible` of evidence in
  `Static`s beneath it. Give each choice an `id` (`cleanup-target-<index>`)
  when the screen needs to find it. `SelectionList` prompts are one line
  (`Selection` keeps only the first line of a multi-line prompt), so the
  column editor's `MarkedSelectionList` keeps its prompts to a label.
- Stock `SelectionList` and `Checkbox` always draw the `X` and tell the state
  apart by colour only; `MarkedSelectionList` and `MarkedCheckbox`
  (`marked_widgets.py`) blank the mark when off, and the stylesheet gives
  every button state one colour, so presence of the `X` is the state. Use them
  for every boolean toggle.
- Make the dialog a `Vertical` (`height: auto; max-height: 100%; width: 96;
  max-width: 100%`) that holds the scrolling body (`height: auto; max-height:
  1fr`) and, beneath it, a footer with the reason line and the buttons, so those
  stay on screen in a small terminal while the preview scrolls. Two things do
  not work: a body capped in viewport units (`max-height: 35vh`) makes the
  dialog reserve the body's uncapped content height and leaves that much blank
  space under the buttons; and a footer docked over the scrolling part puts a
  focusable widget that starts out scrolled under it after the buttons in the
  `Tab` order, which Textual computes from screen position.
- Gate the destructive `Button` with `disabled` only while the preview is
  busy — a Remote Fetch, the post-fetch observation, and the re-inspection
  of the same Cleanup request — or while that re-inspection has failed
  ([ADR 0036](adr/0036-keep-cleanup-subjects-fixed-and-fetch-in-previews.md)).
  A disabled button still lights up under the mouse and swallows the click
  without a word, and `Tab` skips it, so an idle preview never uses it to
  express an incomplete selection. Keep it pressable, recompute
  the reason in `on_checkbox_changed` and in the `busy`, `preview_valid`, and
  `fetch_status` watchers (`refresh_state`),
  show it beneath the targets, switch the variant to `error` only once a press
  would delete, and answer a premature press with a toast and focus on what is
  missing; deselect what must never stay selected in the same handler.
- Both removal dialogs, the preview and the list of Finished Worktrees, are a
  `RemovalDialog`, which moves the focus for the arrow keys. `Down` from the
  last `CleanupChoice` goes to the first button, which cancels; of the arrows,
  only `Right` from there reaches the one that confirms, so a stray `Enter`
  after moving down removes nothing. Give every tick box of such a dialog the `CleanupChoice`
  class, the sub-agents acknowledgement included, or the arrows skip it. A
  `VerticalScroll` binds all four arrow keys itself, and a key pressed inside it
  reaches its bindings before the screen's, so the body is a `RemovalBody` that
  hands them to the dialog. Move the focus there with `Screen.set_focus`:
  `Widget.focus` only queues the move, so the next key of a quick `Down`, `Enter`
  would act on the widget being left.
- A screen's own bindings could answer while it has no widgets: before it is
  composed, and while `recompose` rebuilds it, as the preview does after a Remote
  Fetch. No key was seen to land there in an app started as `App.run` starts it,
  but as a guard an action bound to the screen looks its widgets up with `query`,
  not `query_one`, and does nothing without them.
- Textual draws every live notification again on each screen that opens, bottom
  right, which is where these dialogs have their buttons, and a click there
  closes the toast instead. The stylesheet docks the `ToastRack` of the removal
  dialogs and their reports at the top and holds it to half the height: a
  dialog is centred, so its buttons are always in the lower half. A screen beneath
  keeps its own copy of each toast, which would then show in a second place, so a
  `PeerScreen` hides its toasts while it is suspended. `SUSPENDED_SCREEN_CLASS`
  would do that from the stylesheet alone, but restyles the whole screen at every
  peer switch.
- Withdraw one toast by keeping its `Notification`, posted in a `Notify` as
  `App.notify` does, and setting its `timeout` to zero: Textual drops an expired
  notification when it next draws them, as it does on a screen that opens.
  `App.clear_notifications` would drop the warnings and errors too, and the
  method that forgets a single notification is private. `CleanupFlow` keeps the
  successes this way and withdraws them as a removal dialog opens.
- Return directly to the dashboard after every successful Cleanup and list its
  target outcomes as concise lines in a toast. Push the detailed report screen
  only for a refused or unknown outcome, where its reason and recovery context
  remain actionable.
- Inspect and perform in `run_worker(partial(...), group=..., exit_on_error=False)`
  over the app's executor, post a message with the result, and let the message
  handler push the next screen; the modal never blocks the event loop.
- One mutation per Project at a time: the app records the Project as
  cleaning or fetching and refuses the other key with a toast naming what is
  in flight, releasing the Project only when the report or failure arrives.

## Test plan

Keep collector/read-model tests synchronous and framework-free. Give app tests a
fake collector or an explicit initial snapshot; never make live `gh` or filesystem
calls in routine UI tests.

Use async pytest with `pytest-asyncio`. `App.run_test()` starts a headless app and
returns a `Pilot`; `Pilot.press()` drives bindings and `Pilot.pause()` waits until
pending messages have been processed. [Textual testing guide](https://textual.textualize.io/guide/testing/)

`App.run_test()` does not start an app as a real start does. It has no terminal,
and it leaves the event loop's task factory alone, while `App.run()` sets
`asyncio.eager_task_factory`, under which a new task runs at once up to its first
wait. Startup order differs with it: a crash on every real start once passed every
`run_test()` test ([#964](https://github.com/ned2/dashpot/issues/964)). So the
`eager_app_tasks` fixture in `tests/conftest.py` makes every `run_test()` in the
suite use eager tasks, and a test needs no setting of its own.
`tests/test_real_terminal.py` covers a real start: it drives the `dashpot` command
in a pseudo-terminal.

Minimum behavioral coverage:

- cold load, populated, empty, stale, and unavailable snapshots;
- up/down selection changes the detail to the highlighted stable key;
- refresh preserves selection when rows are inserted or reordered;
- removal of the selected row chooses the nearest remaining row;
- an older slow refresh cannot overwrite a newer result;
- a worker exception leaves last-good rows visible and adds a diagnostic;
- `r` refreshes and `q` exits;
- timer and manual refresh share the exclusive group;
- an empty table has a useful detail/empty state; and
- clean exit with a refresh in flight does not hang.

Exercise both initial and live resize behavior. `run_test(size=(width, height))`
sets the initial terminal, while `Pilot.resize_terminal(width, height)` changes it
during the same session. Verify breakpoint class/layout, row selection, and detail
identity at approximately 60×20, 80×24, and 120×32.
[`run_test()` options](https://textual.textualize.io/api/app/#textual.app.App.run_test)
and [`Pilot.resize_terminal()`](https://textual.textualize.io/api/pilot/#textual.pilot.Pilot.resize_terminal)

`run_test()` disables notifications by default; pass `notifications=True` if a
test asserts toast behavior. Its `message_hook` callback can record every delivered
message, which is useful for asserting refresh-result ordering without reaching
into worker internals. [The `run_test()` API](https://textual.textualize.io/api/app/#textual.app.App.run_test)

Add a small number of visual snapshots only after the layout stabilizes. Textual's
official pytest snapshot plugin captures SVG output and supports terminal sizes;
behavioral `Pilot` assertions should remain the primary contract.
[Snapshot testing](https://textual.textualize.io/guide/testing/#snapshot-testing)

## Development and logging

Do not debug with ordinary terminal `print()`, which can overwrite the application.
Use `self.log(...)` / `textual.log`, and install `textual-dev` in the development
dependency group. `textual run --dev` connects to the separate console and live
reloads TCSS. The console can filter `EVENT`, `DEBUG`, `INFO`, `WARNING`, `ERROR`,
`PRINT`, `SYSTEM`, `LOGGING`, and `WORKER` groups. [Textual devtools](https://textual.textualize.io/guide/devtools/)

Log refresh generation, trigger, elapsed time, project counts, and worker terminal
state. Do not log command environments, `GH_TOKEN`, hook payload content beyond
the observer's normalized fields, or other credentials.

Use an external `.tcss` file for the implementation rather than a large inline
`CSS` string. Textual supports one or multiple `CSS_PATH` files, and dev mode live
reloads them. [Textual CSS files](https://textual.textualize.io/guide/CSS/#css-files)

## Packaging and version policy

Pin runtime Textual exactly at `textual==8.2.8` for the first implementation and
commit the project lockfile. That is the exact API exercised by the prototype and
the latest PyPI release as of this research date. PyPI publishes a platform-neutral
`py3-none-any` wheel, requires Python 3.9–3.14, classifies the project as typed and
production/stable, and lists Linux and macOS support. [Textual 8.2.8 on
PyPI](https://pypi.org/project/textual/)

Keep `textual-dev`, pytest, `pytest-asyncio`, and any snapshot plugin in a
development dependency group, not the runtime dependency set. The Textual project
describes `textual-dev` as supplying the development console. [Textual project
metadata](https://pypi.org/project/textual/#dev-console)

Expose a console script for the observer instead of asking users to invoke a
module path. On each Textual upgrade, update the exact pin and lock together, then
run collector unit tests, all headless `Pilot` sizes, selection-preservation and
refresh-race tests, visual snapshots if present, and one live env smoke test. This
makes the framework choice and its upgrade cost explicit and reversible.

## First implementation checklist

1. Promote the headless snapshot/workspace modules out of the spike import hacks
   without changing their public snapshot contract.
2. Create the package, console entry point, `pyproject.toml`, exact Textual pin,
   lockfile, and external TCSS.
3. Compose the long-lived queue/detail/status/diagnostic widgets.
4. Give every table row and column a stable domain key.
5. Implement manual refresh through a named exclusive async-worker group and an
   app-owned executor,
   cancellation check, generation guard, and main-thread result message.
6. Add incremental keyed table reconciliation and selection restoration.
7. Add the periodic timer and cold-load-only loading state.
8. Add wide/compact breakpoint TCSS.
9. Add fake-collector `run_test()` coverage, including resize, race, error, and
   shutdown behavior.
10. Dogfood against `~/env`; only then decide whether visual snapshots or further
    widget extraction are justified.
