"""Present a Project's Finished Worktrees to remove together, then each outcome.

The first dialog lists them, every one selected, and is confirmed once. The
second follows the removals and stays open until the last is reported
([ADR 0214](../../../docs/adr/0214-remove-finished-worktrees-together-after-one-confirmation.md)).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import ClassVar, override

from textual.app import ComposeResult
from textual.binding import BindingType
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, Collapsible, Footer, Static

from ..core.text import counted
from ..repository.cleanup import (
    CleanupTarget,
    FinishedWorktree,
    FinishedWorktreeList,
    WorktreeRemoval,
    describe_removal,
    explain_warning,
    finished_line,
    removal_summary,
    sub_agent_scope,
)
from .cleanup_view import (
    CALLOUT_IGNORED_NAMES,
    CleanupChoice,
    RemovalBody,
    RemovalDialog,
    SubagentBlockerView,
    TargetDetails,
    TargetFact,
    elsewhere_warning,
    ignored_description,
    remote_branch_name,
    target_facts,
    target_ref_label,
)
from .key_actions import (
    DEFAULT_KEYS,
    EffectiveKeys,
    action_binding,
    effective_keys_of,
)


def unfetched_hint(count: int, keys: EffectiveKeys = DEFAULT_KEYS) -> str:
    """Say how the Worktrees whose merge is not fetched yet could be listed."""
    fetch = keys.fill("{dashboard.fetch}")
    return (
        f"{counted(count, 'more Worktree')} "
        f"{'has a merged Pull Request' if count == 1 else 'have merged Pull Requests'}"
        " whose merge is not fetched yet. To list "
        f"{'it' if count == 1 else 'them'}, close this, press {fetch}, and open it again."
    )


def _branch_label(target: CleanupTarget) -> str:
    if target.kind == "remote-branch":
        return f"Branch {remote_branch_name(target)} at {target.remote}"
    return f"local Branch {target_ref_label(target)}"


def consequence_lines(worktree: FinishedWorktree) -> list[str]:
    """What removing one listed Worktree deletes with it, and which Branches it keeps."""
    preview = worktree.preview
    branches = [one for one in preview.targets if one.kind != "worktree"]
    gone = [one for one in branches if one.identity in worktree.selected]
    kept = [one for one in branches if one.identity not in worktree.selected]
    lines: list[str] = []
    if gone:
        lines.append(f"Deletes {' and '.join(map(_branch_label, gone))}.")
    lines.extend(
        f"Push destination: {target.push_destination}"
        for target in gone
        if target.push_destination is not None
    )
    for target in kept:
        reason = f": {target.blockers[0].detail}" if target.blockers else "."
        lines.append(f"Keeps {_branch_label(target)}{reason}")
    if preview.ignored:
        names = ", ".join(preview.ignored[:CALLOUT_IGNORED_NAMES])
        more = ", …" if len(preview.ignored) > CALLOUT_IGNORED_NAMES else ""
        lines.append(f"Deletes {ignored_description(preview)}: {names}{more}")
    return lines


def worktree_facts(worktree: FinishedWorktree, now: datetime) -> list[TargetFact]:
    """What shows one listed Worktree is finished, and all that goes with it."""
    preview = worktree.preview
    facts: list[TargetFact] = []
    merged = finished_line(preview.finished)
    if merged is not None:
        facts.append(("Finished", merged.removeprefix("Finished: ")))
    for target in preview.targets:
        if target.identity in worktree.selected:
            facts.extend(target_facts(target, now))
    if preview.ignored:
        facts.append(("Ignored", "\n".join(preview.ignored)))
    return facts


class FinishedWorktreeView(Vertical):
    """One Finished Worktree: its choice, what goes with it, and its details."""

    def __init__(self, worktree: FinishedWorktree, index: int) -> None:
        super().__init__(classes="cleanup-target")
        self.worktree = worktree
        self.index = index

    @override
    def compose(self) -> ComposeResult:
        yield CleanupChoice(
            # A path is text, never markup.
            Content(self.worktree.path),
            True,
            id=f"finished-choice-{self.index}",
        )
        yield Static(
            "\n".join(consequence_lines(self.worktree)),
            markup=False,
            classes="cleanup-summary",
        )
        for target in self.worktree.preview.targets:
            if target.identity in self.worktree.selected and (
                elsewhere := elsewhere_warning(target)
            ):
                yield Static(elsewhere, markup=False, classes="cleanup-warning")
        with Collapsible(title="Details"):
            yield TargetDetails(worktree_facts(self.worktree, datetime.now(UTC)))

    @property
    def selected(self) -> bool:
        return self.query_one(CleanupChoice).value

    def select(self, value: bool) -> None:
        self.query_one(CleanupChoice).value = value


class FinishedWorktreesScreen(RemovalDialog[tuple[FinishedWorktree, ...] | None]):
    """List a Project's Finished Worktrees, each selected, to confirm once.

    Confirming answers with exactly the Worktrees left selected. The body
    scrolls, and the count and the buttons stay in view beneath it.
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        action_binding("finished.toggle-all", "toggle_all", "All/none"),
        ("escape", "cancel", "Cancel"),
    ]

    def __init__(self, label: str, found: FinishedWorktreeList) -> None:
        super().__init__()
        self.label = label
        self.found = found

    @override
    def compose(self) -> ComposeResult:
        found = self.found
        with Vertical(id="finished-dialog", classes="finished-dialog"):
            # The titles scroll with the body, which leaves it the whole height
            # above the footer in a short terminal.
            with RemovalBody(id="finished-body", classes="finished-body"):
                yield Static("Remove finished Worktrees", classes="finished-title")
                yield Static(self.label, markup=False, classes="finished-subject")
                yield from self.compose_notes()
                for index, worktree in enumerate(found.worktrees):
                    yield FinishedWorktreeView(worktree, index)
                if found.left_out:
                    yield from self.compose_left_out()
            with Vertical(classes="finished-footer"):
                yield Static("", id="finished-count", markup=False)
                with Horizontal(classes="finished-actions"):
                    yield Button(
                        "Cancel" if found.worktrees else "Close", id="finished-cancel"
                    )
                    if found.worktrees:
                        yield Button(
                            "Remove Worktrees", id="finished-confirm", variant="error"
                        )
                yield Footer()

    def compose_notes(self) -> ComposeResult:
        """What holds of the whole list, each said once above it."""
        found = self.found
        if not found.worktrees:
            yield Static(
                "No finished Worktree to remove.",
                id="finished-none",
                classes="finished-note",
            )
        for note in found.notes:
            yield Static(note, markup=False, classes="finished-note -warning")
        if found.unfetched:
            yield Static(
                unfetched_hint(found.unfetched, effective_keys_of(self.app)),
                id="finished-unfetched",
                classes="finished-note",
            )
        if not found.worktrees:
            return
        # A listed sub-agent may work in any Worktree of its Repository, so each
        # is said once. A Project's Repositories can list different ones.
        said: set[tuple[str, str, tuple[str, ...]]] = set()
        for one in found.worktrees:
            for warning in one.preview.sub_agent_warnings:
                listed = (warning.harness, warning.session_id, tuple(warning.agents))
                if listed not in said:
                    said.add(listed)
                    yield SubagentBlockerView(
                        explain_warning(warning, one.path, brief=True)
                    )
        scope = sub_agent_scope(found.worktrees[0].preview)
        if scope is not None:
            yield Static(scope, markup=False, classes="finished-note -muted")

    def compose_left_out(self) -> ComposeResult:
        """The Worktrees that are not listed, each with what keeps it out."""
        found = self.found
        with Collapsible(
            title=f"{counted(len(found.left_out), 'other Worktree')} not listed",
            collapsed=bool(found.worktrees),
            id="finished-left-out",
        ):
            for one in found.left_out:
                yield Static(
                    "\n".join((one.path, *(f"  {reason}" for reason in one.reasons))),
                    markup=False,
                    classes="finished-left-out",
                )

    def on_mount(self) -> None:
        self.refresh_count()
        # Never the confirm button: a stray Enter after the key must not confirm.
        choices = self.query(CleanupChoice)
        if choices:
            choices.first().focus()
        else:
            self.query_one("#finished-cancel", Button).focus()

    @override
    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        return action != "toggle_all" or bool(self.found.worktrees)

    def views(self) -> tuple[FinishedWorktreeView, ...]:
        return tuple(self.query(FinishedWorktreeView))

    def selected(self) -> tuple[FinishedWorktree, ...]:
        return tuple(one.worktree for one in self.views() if one.selected)

    def refresh_count(self) -> None:
        total = len(self.found.worktrees)
        if not total:
            self.query_one("#finished-count", Static).display = False
            return
        selected = self.selected()
        ignored = sum(bool(one.preview.ignored) for one in selected)
        count = f"{len(selected)} of {counted(total, 'Worktree')} selected"
        if ignored:
            count += f", {ignored} with ignored content"
        self.query_one("#finished-count", Static).update(count)
        self.query_one("#finished-confirm", Button).disabled = not selected

    def on_checkbox_changed(self, _event: Checkbox.Changed) -> None:
        self.refresh_count()

    def action_toggle_all(self) -> None:
        """Select every listed Worktree, or none when each is selected already."""
        views = self.views()
        value = not all(one.selected for one in views)
        for one in views:
            one.select(value)

    def action_cancel(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if not self.is_current:
            # A second press that was queued before the first closed the list.
            return
        if event.button.id == "finished-confirm":
            self.dismiss(self.selected())
        else:
            self.dismiss(None)


class FinishedRemovalScreen(ModalScreen[None]):
    """Follow the confirmed removals, and keep every outcome on show at the end.

    It stays open while they run, so that no outcome goes unseen: leaving it
    then asks only for the removals to end after the Worktree in progress.
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        ("escape", "leave", "Stop/Close"),
    ]

    def __init__(
        self, label: str, paths: Sequence[str], stop: Callable[[], None]
    ) -> None:
        super().__init__()
        self.label = label
        self.paths = tuple(paths)
        self.stop = stop
        self.removals: list[WorktreeRemoval] = []
        self.stopping = False
        self.finished = False
        self.failure: str | None = None

    @override
    def compose(self) -> ComposeResult:
        with Vertical(classes="finished-dialog -report"):
            with VerticalScroll(id="finished-report-body", classes="finished-body"):
                yield Static("Removing finished Worktrees", classes="finished-title")
                yield Static(self.label, markup=False, classes="finished-subject")
                # Paths and Git's own words are shown as they are.
                yield Static("", markup=False, id="finished-report")
            with Vertical(classes="finished-footer"):
                yield Static("", markup=False, id="finished-progress")
                with Horizontal(classes="finished-actions"):
                    yield Button("Stop after this one", id="finished-leave")
                yield Footer()

    def on_mount(self) -> None:
        self.refresh_state()
        # Scrolls the outcomes; a stray Enter must not stop the removals.
        self.query_one("#finished-report-body", VerticalScroll).focus()

    def add(self, removal: WorktreeRemoval) -> None:
        """Show what became of one more Worktree."""
        if self.finished:
            return
        self.removals.append(removal)
        self.refresh_state()

    def finish(
        self, removals: Sequence[WorktreeRemoval], failure: str | None = None
    ) -> None:
        """Show every outcome, and let the screen be closed."""
        self.removals = list(removals)
        self.finished = True
        self.failure = failure
        self.refresh_state()

    def refresh_state(self) -> None:
        if not self.query("#finished-report"):
            return
        lines = [line for one in self.removals for line in describe_removal(one)]
        self.query_one("#finished-report", Static).update("\n".join(lines))
        self.query_one("#finished-progress", Static).update(self.progress_text())
        button = self.query_one("#finished-leave", Button)
        button.label = "Close" if self.finished else "Stop after this one"
        button.disabled = self.stopping and not self.finished
        if self.finished:
            button.focus()

    def progress_text(self) -> str:
        if self.finished:
            summary = f"{removal_summary(self.removals)}."
            return summary if self.failure is None else f"{self.failure}\n{summary}"
        # The list can be complete just before the removals say they ended.
        index = min(len(self.removals), len(self.paths) - 1)
        name = Path(self.paths[index]).name
        progress = f"Removing {index + 1} of {len(self.paths)}: {name}"
        return f"{progress}; stopping after it" if self.stopping else f"{progress}…"

    def action_leave(self) -> None:
        """Close once every outcome is in; until then, stop after this Worktree."""
        if not self.is_current:
            # A second press that was queued before the first closed this.
            return
        if self.finished:
            self.dismiss(None)
        elif not self.stopping:
            self.stopping = True
            self.stop()
            self.refresh_state()

    def on_button_pressed(self, _event: Button.Pressed) -> None:
        self.action_leave()
