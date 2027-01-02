"""The Legend: every column and Glyph the Peer Screens render, explained.

The Legend is generated from the same column definitions the panes build
their tables from and the same Glyph values their cells render with, so it
is never a second list to keep in step. Its sections follow the Peer Screens
in reading order, one per column of each pane whether or not the column
renders a Glyph, because the reader's question is always about the cell in
front of them; each section is the column's Column Description, which its
header tooltip reads too. The Issue table's optional columns are listed
whether or not they are shown.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import ClassVar, Protocol, override, runtime_checkable

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Static

from . import alerts, issue_cells
from .branch_cells import BRANCH_COLUMNS
from .glyphs import (
    ACTIVITY_COLUMN_GLYPH,
    MEANING_GUTTER,
    Glyph,
    LegendSection,
    align_symbols,
    theme_colors,
)
from .issue_table import COLUMN_SPECS, DEFAULT_COLUMNS
from .key_actions import (
    DEFAULT_KEYS,
    EffectiveKeys,
    action_binding,
    effective_keys_of,
)
from .list_pane import (
    BRANCHES_PANE_LABEL,
    ISSUE_PANE_LABEL,
    PULL_REQUESTS_PANE_LABEL,
    SESSIONS_PANE_LABEL,
    WORKTREES_PANE_LABEL,
)
from .list_rows import DescribedColumn
from .map_marks import IMPORT_MARKS
from .pull_request_cells import PULL_REQUEST_COLUMNS
from .session_cells import SESSION_COLUMNS
from .status_bar import TOTALS_FRESHNESS_LEGEND
from .worktree_cells import WORKTREE_COLUMNS

DIAGNOSTICS_LABEL = "ALERT · DIAGNOSTICS"
KEYS_LABEL = "KEYS"
RELATED_ROWS_LABEL = "RELATED ROWS"
STATUS_BAR_LABEL = "STATUS BAR"
# The sections that are not one column: a pane's keys, the Issue table's
# choice of columns, and the emphasis the panes share. A key is named by its
# Key Action ID, which the Legend fills with the key in effect.
SESSION_ACTIONS_SECTION = (
    "{sessions.show-pane} · {dashboard.review-changes} · {dashboard.map-changes} · "
    "{sessions.copy-resume}"
)
WORKTREE_ACTIONS_SECTION = (
    "{dashboard.cleanup} · {worktrees.remove-finished} · {worktrees.open} · "
    "{dashboard.review-changes} · {dashboard.map-changes} · {worktrees.copy-path}"
)
ISSUE_COLUMNS_SECTION = "column headers"
CODE_MAP_LABEL = "CODE MAP"
CODE_MAP_SECTION = "boxes"
# What a box of the Import Map is marked with, which the map itself says too.
CODE_MAP_GLYPHS = tuple(Glyph(one.symbol, one.meaning) for one in IMPORT_MARKS.marks)
CODE_MAP_NOTE = (
    "experimental; each box is a file, or a closed directory with the number of its "
    "files; imports point down and a dotted line is a loop, so a box rests on those "
    "below it, and of two side by side neither imports the other; "
    "{map.go-in} opens a directory or lists what a file defines, {map.go-back} goes "
    "back, {map.search} finds a path, {map.list-imports} lists the imports of the "
    "selection, where Tab selects one, "
    "{map.open-group} opens or closes a directory, or a file in the list of what "
    "changed, and "
    "{map.read-again} reads again what is shown, which no refresh does; there "
    "{app.legend} opens all that is known of the map that is shown, with its keys, and "
    "{map.show-marks} hides what the marks mean or shows it"
)
RELATED_ROWS_SECTION = "emphasis"
RELATED_ROWS_NOTE = (
    "Sessions, Worktrees, and Branches emphasize direct relationships within "
    "the Dashboard peer "
    "from the focused cursor by lighting the related row's ◈ agent-activity "
    "cell and bolding its identifying cells (HARNESS and TARGET for Sessions, "
    "PATH for Worktrees, BRANCH for Branches). Sessions links its location and "
    "Branch, and a Worker's row, whose location is not observed, links nothing; "
    "Worktrees and Branches link checked-out topology and directly located "
    "Sessions. No recursive expansion: Project-scoped "
    "locations and accepted "
    "Agent Run memberships establish links, never Issue Hints or shared backend "
    "processes. Each pane keeps its cursor across focus changes; refresh "
    "preserves surviving cursor keys. Controls and modals clear emphasis; Issues "
    "and Pull Requests are excluded. "
    "Other cursors, filters, scroll positions, activity Glyphs, and counts stay "
    "unchanged; selection performs no observation or mutation"
)
REVIEW_NOTE = (
    "{dashboard.review-changes} reviews everything changed there since it left the Integration Branch, "
    "committed or not, in hunk in a new tmux window or through review_command, and {dashboard.map-changes} "
    "lists the same changes as functions in the Code Map"
)
SESSION_ACTIONS_NOTE = (
    "{sessions.show-pane} shows the tmux pane running the session, or says why it cannot; "
    f"for the session's Worktree, {REVIEW_NOTE}; "
    "on an Orphaned Agent Run's row, {sessions.copy-resume} sends the command that resumes its "
    "session to the terminal clipboard; resuming a Claude Code session there "
    "continues the run, and dashpot worktree check at that Worktree names the "
    "work stop --session command that ends one that will not be resumed"
)
WORKTREE_ACTIONS_NOTE = (
    "{dashboard.cleanup} removes a linked Worktree only when it is clean, unlocked, no Agent "
    "Session or Agent Run is here, and no Agent Session in the "
    "Repository has a sub-agent working, since Dashpot cannot tell where one "
    "works; it retains its Branch unless that is selected too; the primary "
    "Worktree needs no checkbox, and {dashboard.fetch} fetches and "
    "rebuilds the preview before confirmation; {worktrees.remove-finished} lists every Worktree of the "
    "selected row's Project that is finished, with its Pull Request merged and "
    "nothing left in it, and removes those left selected after one "
    "confirmation; {worktrees.open} opens the selected "
    "Worktree in tmux or a custom launcher, "
    f"{REVIEW_NOTE}, and "
    "{worktrees.copy-path} sends its full path to the terminal clipboard"
)


def _issue_columns_note() -> str:
    """What the Issue headers and the Columns key offer, listing the columns by default and on request."""
    default = [
        spec.label
        for spec in COLUMN_SPECS
        if spec.key in DEFAULT_COLUMNS and spec.key != "agent_state"
    ]
    optional = [spec.label for spec in COLUMN_SPECS if spec.key not in DEFAULT_COLUMNS]
    return (
        "a marked header orders the page by its column when selected, and again "
        "reverses it, where the Issue Source can order by that column; "
        "{issues.columns} chooses "
        f"and orders the columns after {ACTIVITY_COLUMN_GLYPH.symbol}, "
        f"which are {', '.join(default)} until chosen otherwise and "
        f"{', '.join(optional)} on request"
    )


ISSUE_COLUMNS_NOTE = _issue_columns_note()


def column_sections(
    pane: str, columns: Iterable[DescribedColumn]
) -> tuple[LegendSection, ...]:
    """One Legend section per column, from the column's own definition.

    The section's Glyph lines and note are the column's Column Description,
    which is also what its header tooltip reads, so neither can drift.
    """
    return tuple(
        LegendSection(pane, column.key, column.label, column.glyphs, column.description)
        for column in columns
    )


LEGEND: tuple[LegendSection, ...] = (
    LegendSection(
        STATUS_BAR_LABEL,
        "freshness",
        "freshness",
        TOTALS_FRESHNESS_LEGEND,
        "one aggregate mark covers both exact open totals; - means a total is "
        "not available",
    ),
    *column_sections(SESSIONS_PANE_LABEL, SESSION_COLUMNS),
    LegendSection(
        SESSIONS_PANE_LABEL,
        "actions",
        SESSION_ACTIONS_SECTION,
        note=SESSION_ACTIONS_NOTE,
    ),
    *column_sections(WORKTREES_PANE_LABEL, WORKTREE_COLUMNS),
    LegendSection(
        WORKTREES_PANE_LABEL,
        "actions",
        WORKTREE_ACTIONS_SECTION,
        note=WORKTREE_ACTIONS_NOTE,
    ),
    *column_sections(BRANCHES_PANE_LABEL, BRANCH_COLUMNS),
    *column_sections(PULL_REQUESTS_PANE_LABEL, PULL_REQUEST_COLUMNS),
    # Every Issue table column, chosen or not: the Legend is where a person
    # learns what a column they have not shown would tell them.
    *column_sections(ISSUE_PANE_LABEL, COLUMN_SPECS),
    LegendSection(
        ISSUE_PANE_LABEL,
        "headers",
        ISSUE_COLUMNS_SECTION,
        issue_cells.LEGEND_SORT,
        ISSUE_COLUMNS_NOTE,
    ),
    LegendSection(
        CODE_MAP_LABEL, "boxes", CODE_MAP_SECTION, CODE_MAP_GLYPHS, CODE_MAP_NOTE
    ),
    LegendSection(
        RELATED_ROWS_LABEL, "emphasis", RELATED_ROWS_SECTION, note=RELATED_ROWS_NOTE
    ),
    LegendSection(DIAGNOSTICS_LABEL, "severity", "severity", alerts.LEGEND),
)


def sections_of(*panes: str) -> tuple[LegendSection, ...]:
    """The sections of some panes, in the order of the Legend."""
    return tuple(section for section in LEGEND if section.pane in panes)


@dataclass(frozen=True, slots=True)
class KeyGroup:
    """The keys one screen or widget binds, named for where they are pressed."""

    label: str
    bindings: tuple[BindingType, ...]
    include_hidden: bool = False

    def listed(self, keys: EffectiveKeys) -> tuple[Binding, ...]:
        """Its bindings on the keys in effect, the hidden ones only on request."""
        return tuple(
            keys.effective(binding)
            for binding in Binding.make_bindings(self.bindings)
            if binding.show or self.include_hidden
        )


@dataclass(frozen=True, slots=True)
class ScreenInformation:
    """What ``?`` explains on one screen: its keys, and the Legend's sections on it.

    The keys are those of the screen, of what can have the focus on it, and of the
    dialogs that open over it, as a dialog has no ``?`` of its own. What every
    screen shares is not in here.
    """

    title: str
    keys: tuple[KeyGroup, ...]
    sections: tuple[LegendSection, ...] = ()


@runtime_checkable
class HasInformation(Protocol):
    """A screen that says what ``?`` explains on it."""

    @classmethod
    def information(cls) -> ScreenInformation: ...


def legend_glyphs() -> tuple[Glyph, ...]:
    """Every Glyph the Legend explains, once each, in Legend order."""
    seen: list[Glyph] = []
    for section in LEGEND:
        seen.extend(glyph for glyph in section.glyphs if glyph not in seen)
    return tuple(seen)


def section_heading(section: LegendSection, keys: EffectiveKeys = DEFAULT_KEYS) -> str:
    """Name the pane and the column, or the keys, a section explains."""
    return f"{section.pane} · {keys.fill(section.column)}"


def section_text(
    section: LegendSection,
    *,
    dark: bool,
    theme: Mapping[str, str] | None = None,
    keys: EffectiveKeys = DEFAULT_KEYS,
) -> Text:
    """One line per Glyph, the symbol in the colour the cell shows it in.

    A column that renders no Glyph, such as BRANCH, is its note alone.
    """
    text = Text()
    for index, (glyph, (symbol, meaning)) in enumerate(
        zip(section.glyphs, align_symbols(section.glyphs), strict=True)
    ):
        if index:
            text.append("\n")
        text.append(symbol, style=glyph.style(dark=dark, theme=theme))
        text.append(f"{MEANING_GUTTER}{meaning}")
    if section.note:
        if section.glyphs:
            text.append("\n")
        text.append(keys.fill(section.note), style="dim italic")
    return text


def part_id(label: str) -> str:
    """A pane's or a screen's label as part of a widget's id."""
    return re.sub(r"[^a-z0-9]+", "-", label.casefold()).strip("-")


class LegendScreen(ModalScreen[None]):
    """Explain every column, Glyph and key binding without leaving the keyboard."""

    BINDINGS: ClassVar[list[BindingType]] = [
        ("escape", "close", "Close"),
        action_binding("app.legend", "close", "Close"),
    ]

    def __init__(self, keys: Sequence[KeyGroup]) -> None:
        # The caller supplies the keys to list: the dashboard's live on the
        # DashboardScreen, which this module must not import.
        super().__init__()
        self.legend_keys = tuple(keys)

    @override
    def compose(self) -> ComposeResult:
        bindings = effective_keys_of(self.app)
        theme = theme_colors(self.app.get_css_variables(), legend_glyphs())
        with VerticalScroll(id="legend-dialog"):
            yield Static("LEGEND", id="legend-title")
            for section in LEGEND:
                name = f"{part_id(section.pane)}-{part_id(section.key)}"
                yield Static(
                    section_heading(section, bindings),
                    markup=False,
                    classes="legend-heading",
                    id=f"legend-heading-{name}",
                )
                yield Static(
                    section_text(
                        section,
                        dark=self.app.current_theme.dark,
                        theme=theme,
                        keys=bindings,
                    ),
                    classes="legend-section",
                    id=f"legend-section-{name}",
                )
            for group in self.legend_keys:
                name = part_id(group.label)
                yield Static(
                    f"{KEYS_LABEL} · {group.label}",
                    classes="legend-heading",
                    id=f"legend-keys-heading-{name}",
                )
                yield Static(
                    self.keys_text(group),
                    classes="legend-section legend-keys",
                    id=f"legend-keys-{name}",
                )

    def keys_text(self, group: KeyGroup) -> Text:
        """The group's documented bindings, including hidden keys when requested."""
        bindings = group.listed(effective_keys_of(self.app))
        width = max(len(self.app.get_key_display(binding)) for binding in bindings)
        text = Text()
        for index, binding in enumerate(bindings):
            if index:
                text.append("\n")
            text.append(self.app.get_key_display(binding).ljust(width), style="bold")
            text.append(f"  {binding.description}")
        return text

    def action_close(self) -> None:
        self.dismiss(None)
