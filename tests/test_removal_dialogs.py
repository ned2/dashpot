"""What both removal dialogs share: their arrow keys, and toasts kept off their buttons.

``x`` opens the Cleanup preview and ``X`` the list of Finished Worktrees (#999).
Each is driven at 80 by 24 and at a wide size, with toasts drawn where one
could cover a button.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest
from textual import events
from textual.pilot import Pilot
from textual.widget import Widget
from textual.widgets import Button, Collapsible

from app_harness import (
    SequenceCollector,
    await_screen,
    current,
    dashboard_app,
    first_load_landed,
    mounted_screen,
    settle_screen,
    toasts,
)
from dashpot.observation.issue_list import row_key
from dashpot.repository.cleanup import CleanupBlocker, CleanupConfirmation
from dashpot.sessions.hook_records import session_directory
from dashpot.ui.app import DashpotApp, current_screen
from dashpot.ui.cleanup_view import (
    CleanupChoice,
    CleanupReportScreen,
    CleanupScreen,
    RemovalBody,
)
from dashpot.ui.finished_view import FinishedRemovalScreen
from helpers import required, reread, settled, table_lookup, wait_until
from test_cleanup import PARENT, publish_subagent, sub_agent_worktrees
from test_dashboard_cleanup import (
    ATTACHED,
    BEFORE,
    PROJECT,
    PUSHED,
    TREE,
    WORKTREE,
    WORKTREE_KEY,
    WORKTREE_REQUEST,
    FakeCleaner,
    InspectingCleaner,
    deleted,
    focus_row,
    local,
    observed,
    preview,
    refused,
    report,
)
from test_finished_cleanup import FakeFinishedCleaner, found, open_list

at_each_size = pytest.mark.parametrize("size", [(80, 24), (160, 50)])

UPSTREAM = PUSHED.model_copy(
    update={"identity": "remote:upstream:refs/heads/feat", "remote": "upstream"}
)
# A Worktree with three optional targets, whose text is longer than 24 rows.
SEVERAL = preview("worktree", WORKTREE, TREE, ATTACHED, PUSHED, UPSTREAM)
BLOCKED = TREE.model_copy(
    update={
        "blockers": tuple(
            CleanupBlocker(kind="dirty", detail=f"change {number}")
            for number in range(20)
        )
    }
)


@pytest.fixture(autouse=True)
def _lasting_toasts(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep a toast until something withdraws it, however slow the machine is."""
    monkeypatch.setattr(DashpotApp, "NOTIFICATION_TIMEOUT", 600)


def focused_id(app: DashpotApp) -> str | None:
    """The ID of what has the focus, or None for a widget without one."""
    identity = app.focused.id if app.focused is not None else None
    return identity if isinstance(identity, str) else None


async def press_and_read(
    app: DashpotApp, pilot: Pilot[None], *keys: str
) -> list[str | None]:
    """Press each key in turn, and say what has the focus after it."""
    reached: list[str | None] = []
    for key in keys:
        await pilot.press(key)
        reached.append(focused_id(app))
    return reached


def ticks(app: DashpotApp) -> list[bool]:
    return [one.value for one in app.screen.query(CleanupChoice)]


def shown_toasts(app: DashpotApp) -> list[Widget]:
    """The toasts drawn on the screen a person can act on."""
    return [one for one in app.screen.query("Toast") if one.region]


async def toasts_drawn(
    app: DashpotApp, pilot: Pilot[None], count: int
) -> Sequence[Widget]:
    """Wait until ``count`` toasts are drawn and the screen has settled."""
    await wait_until(lambda: len(shown_toasts(app)) == count)
    await settle_screen(app, pilot, "the toasts")
    drawn = shown_toasts(app)
    assert len(drawn) == count
    return drawn


def assert_buttons_are_clear(app: DashpotApp) -> None:
    """No toast is drawn over a button, and each button is wholly on screen."""
    buttons = list(app.screen.query(Button))
    assert buttons
    for button in buttons:
        assert button.region.height == 3
        assert app.screen.region.contains_region(button.region), button
        for toast in shown_toasts(app):
            assert not toast.region.overlaps(button.region), (toast.region, button)


async def open_cleanup(app: DashpotApp, pilot: Pilot[None]) -> CleanupScreen:
    """Press ``x`` on the linked Worktree's row and wait for its preview to settle."""
    await focus_row(app, pilot, "worktrees-pane", WORKTREE_KEY)
    await pilot.press("x")
    screen = await await_screen(app, CleanupScreen)
    await settle_screen(app, pilot, "the Cleanup preview")
    return screen


# --- The arrow keys -----------------------------------------------------------


@pytest.mark.asyncio
@at_each_size
async def test_the_arrow_keys_reach_every_control_of_a_cleanup(
    size: tuple[int, int],
) -> None:
    cleaner = FakeCleaner(SEVERAL)
    app = dashboard_app(SequenceCollector(BEFORE), cleaner=cleaner)

    async with app.run_test(size=size) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await open_cleanup(app, pilot)
        before = ticks(app)

        assert focused_id(app) == "cleanup-target-1"
        # Down from the last tick box is Cancel, and stays there.
        assert await press_and_read(app, pilot, *["down"] * 4) == [
            "cleanup-target-2",
            "cleanup-target-3",
            "cleanup-cancel",
            "cleanup-cancel",
        ]
        assert await press_and_read(app, pilot, "left", "right", "right", "down") == [
            "cleanup-cancel",
            "cleanup-confirm",
            "cleanup-confirm",
            "cleanup-confirm",
        ]
        # Up from either button is the last tick box.
        assert await press_and_read(app, pilot, "up", "down", "up", "up") == [
            "cleanup-target-3",
            "cleanup-cancel",
            "cleanup-target-3",
            "cleanup-target-2",
        ]
        # From a tick box, only down leaves for the buttons.
        assert await press_and_read(app, pilot, "left", "right", "up", "up") == [
            "cleanup-target-2",
            "cleanup-target-2",
            "cleanup-target-1",
            "cleanup-target-3",
        ]
        assert ticks(app) == before

        # A stray Enter after moving down removes nothing.
        assert await press_and_read(app, pilot, "down") == ["cleanup-cancel"]
        await pilot.press("enter")
        await wait_until(lambda: current_screen(app) is app.dashboard)
        assert cleaner.confirmations == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("keys", "removed"), [(("down", "enter"), 0), (("down", "right", "enter"), 1)]
)
async def test_keys_pressed_faster_than_the_focus_moves_act_in_order(
    keys: tuple[str, ...], removed: int
) -> None:
    """A terminal can deliver several keys before the first is acted on."""
    shown = preview("worktree", WORKTREE, TREE, ATTACHED)
    app = dashboard_app(SequenceCollector(BEFORE))

    async with app.run_test(size=(80, 24)) as pilot:
        answers: list[CleanupConfirmation | None] = []
        await app.push_screen(
            CleanupScreen(WORKTREE_REQUEST, shown), callback=answers.append
        )
        await settle_screen(app, pilot, "the Cleanup preview")
        assert focused_id(app) == "cleanup-target-1"

        for key in keys:
            app.post_message(events.Key(key, None))
        await wait_until(lambda: len(answers) == 1)
        confirmed = [one.selected for one in answers if one is not None]
        # The tick box was left as it was, too.
        assert confirmed == [(TREE.identity, ATTACHED.identity)] * removed


@pytest.mark.asyncio
@at_each_size
async def test_tab_still_traverses_a_cleanup_both_ways(size: tuple[int, int]) -> None:
    shown = preview("worktree", WORKTREE, TREE, ATTACHED)
    app = dashboard_app(SequenceCollector(BEFORE))

    async with app.run_test(size=size) as pilot:
        await app.push_screen(CleanupScreen(WORKTREE_REQUEST, shown))
        await settle_screen(app, pilot, "the Cleanup preview")

        # The tick box, its Details title, then the two buttons.
        assert (await press_and_read(app, pilot, "tab", "tab", "tab"))[1:] == [
            "cleanup-cancel",
            "cleanup-confirm",
        ]
        assert (await press_and_read(app, pilot, *["shift+tab"] * 3))[::2] == [
            "cleanup-cancel",
            "cleanup-target-1",
        ]


@pytest.mark.asyncio
@at_each_size
async def test_without_a_tick_box_the_arrows_scroll_the_text_and_reach_cancel(
    size: tuple[int, int],
) -> None:
    shown = preview(
        "worktree",
        WORKTREE,
        TREE,
        ignored=tuple(f"ignored-{number}" for number in range(60)),
    )
    app = dashboard_app(SequenceCollector(BEFORE))

    async with app.run_test(size=size) as pilot:
        await app.push_screen(CleanupScreen(WORKTREE_REQUEST, shown))
        screen = current(app, CleanupScreen)
        await settle_screen(app, pilot, "the Cleanup preview")
        body = screen.query_one(RemovalBody)
        assert app.focused is body
        # Opened, the list of ignored paths is longer than either terminal.
        screen.query_one("#cleanup-paths", Collapsible).collapsed = False
        await wait_until(lambda: body.max_scroll_y > 2)
        await settle_screen(app, pilot, "the ignored paths")
        body.scroll_home(animate=False)
        await settle_screen(app, pilot, "the start of the text")

        async def scrolled(key: str) -> float:
            await pilot.press(key)
            return await settled(pilot, lambda: body.scroll_y, "the text")

        assert await scrolled("down") == 1
        assert await scrolled("down") == 2
        assert await scrolled("up") == 1
        assert app.focused is body

        # Either sideways key enters the buttons at Cancel, never past it.
        assert await press_and_read(app, pilot, "right") == ["cleanup-cancel"]
        body.focus()
        assert await press_and_read(app, pilot, "left", "right") == [
            "cleanup-cancel",
            "cleanup-confirm",
        ]
        # The text still scrolls while a button has the focus.
        assert await scrolled("down") == 2
        assert await scrolled("up") == 1
        assert focused_id(app) == "cleanup-confirm"


@pytest.mark.asyncio
@at_each_size
async def test_the_sub_agents_box_is_a_stop_that_is_never_ticked_by_reaching_it(
    size: tuple[int, int], tmp_path: Path
) -> None:
    root, target_path, _sibling = sub_agent_worktrees(tmp_path)
    publish_subagent(session_directory(root), root, "SubagentStart", "a686b12")
    snapshot = observed(
        local("main"), local("feat"), anchor=str(root), worktree=str(target_path)
    )
    app = dashboard_app(
        SequenceCollector(snapshot),
        cleaner=InspectingCleaner(table_lookup({PARENT.pid: PARENT})),
    )

    async with app.run_test(size=size) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(
            app, pilot, "worktrees-pane", row_key("worktree", PROJECT, str(target_path))
        )
        await pilot.press("x")
        screen = await await_screen(app, CleanupScreen)
        await settle_screen(app, pilot, "the Cleanup preview")
        toggle = screen.query_one("#cleanup-despite-subagents", CleanupChoice)

        # What has the focus at the start is still the text, not the box.
        assert focused_id(app) == "cleanup-body"
        assert await press_and_read(app, pilot, "down") == ["cleanup-despite-subagents"]
        # The sessions it vouches for are in view with it.
        await settle_screen(app, pilot, "the sub-agents box")
        body = screen.query_one(RemovalBody)
        assert body.region.contains_region(screen.query_one("#cleanup-despite").region)
        assert await press_and_read(app, pilot, "down", "right", "up", "up") == [
            "cleanup-cancel",
            "cleanup-confirm",
            "cleanup-despite-subagents",
            "cleanup-despite-subagents",
        ]
        assert toggle.value is False

        # The person's own key ticks it, which frees the Branch above it.
        await pilot.press("space")
        await wait_until(lambda: toggle.value)
        await settle_screen(app, pilot, "the freed Branch")
        assert await press_and_read(app, pilot, "up", "up", "down", "up", "down") == [
            "cleanup-target-1",
            "cleanup-despite-subagents",
            "cleanup-cancel",
            "cleanup-despite-subagents",
            "cleanup-cancel",
        ]
        assert reread(lambda: toggle.value) is True
        assert target_path.exists()


@pytest.mark.asyncio
async def test_the_arrows_scroll_the_text_from_a_details_title() -> None:
    app = dashboard_app(SequenceCollector(BEFORE))

    async with app.run_test(size=(80, 24)) as pilot:
        await app.push_screen(CleanupScreen(WORKTREE_REQUEST, SEVERAL))
        screen = current(app, CleanupScreen)
        await settle_screen(app, pilot, "the Cleanup preview")
        body = screen.query_one(RemovalBody)
        title = screen.query_one("#cleanup-evidence-0 CollapsibleTitle")
        title.focus()
        await settle_screen(app, pilot, "the Details title")
        body.scroll_home(animate=False)
        await settle_screen(app, pilot, "the start of the text")

        await pilot.press("down")
        assert await settled(pilot, lambda: body.scroll_y, "the text") == 1
        assert app.focused is title


@pytest.mark.asyncio
async def test_no_arrow_reaches_a_control_that_a_fetch_has_disabled() -> None:
    app = dashboard_app(SequenceCollector(BEFORE))

    async with app.run_test(size=(80, 24)) as pilot:
        await app.push_screen(CleanupScreen(WORKTREE_REQUEST, SEVERAL))
        screen = current(app, CleanupScreen)
        await settle_screen(app, pilot, "the Cleanup preview")
        screen.begin_fetch()
        await settle_screen(app, pilot, "the fetch")

        assert (
            await press_and_read(app, pilot, "right", "right", "up", "down")
            == ["cleanup-cancel"] * 4
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["down", "up", "left", "right"])
async def test_an_arrow_does_nothing_while_a_dialog_has_no_controls(key: str) -> None:
    """A fetch's rebuild removes every control before it adds the new ones."""
    app = dashboard_app(SequenceCollector(BEFORE))

    async with app.run_test(size=(80, 24)) as pilot:
        await app.push_screen(CleanupScreen(WORKTREE_REQUEST, SEVERAL))
        screen = current(app, CleanupScreen)
        await settle_screen(app, pilot, "the Cleanup preview")

        # The gap lasts milliseconds in a rebuild, so this one holds it open.
        await screen.query_one("#cleanup-dialog").remove()
        await pilot.press(key)
        assert current(app, CleanupScreen) is screen
        assert app.focused is None

        await screen.replace_preview(SEVERAL, "Fetched.")
        await settle_screen(app, pilot, "the rebuilt preview")
        assert await press_and_read(app, pilot, "up") == ["cleanup-target-3"]


@pytest.mark.asyncio
async def test_a_preview_with_nothing_to_delete_stays_on_its_one_button() -> None:
    app = dashboard_app(SequenceCollector(BEFORE))

    async with app.run_test(size=(80, 24)) as pilot:
        shown = preview("worktree", WORKTREE, BLOCKED)
        await app.push_screen(CleanupScreen(WORKTREE_REQUEST, shown))
        screen = current(app, CleanupScreen)
        await settle_screen(app, pilot, "the Cleanup preview")
        body = screen.query_one(RemovalBody)

        assert (
            await press_and_read(app, pilot, "right", "left", "down")
            == ["cleanup-cancel"] * 3
        )
        assert await settled(pilot, lambda: body.scroll_y, "the text") == 1


@pytest.mark.asyncio
@at_each_size
async def test_the_arrow_keys_reach_every_control_of_the_finished_list(
    size: tuple[int, int],
) -> None:
    cleaner = FakeFinishedCleaner(found("one", "two", "zed"))
    app = dashboard_app(SequenceCollector(BEFORE), finished_cleaner=cleaner)

    async with app.run_test(size=size) as pilot:
        await open_list(app, pilot)

        assert focused_id(app) == "finished-choice-0"
        assert await press_and_read(app, pilot, *["down"] * 4) == [
            "finished-choice-1",
            "finished-choice-2",
            "finished-cancel",
            "finished-cancel",
        ]
        assert await press_and_read(app, pilot, "right", "right", "up", "down") == [
            "finished-confirm",
            "finished-confirm",
            "finished-choice-2",
            "finished-cancel",
        ]
        assert await press_and_read(app, pilot, "tab", "shift+tab", "right") == [
            "finished-confirm",
            "finished-cancel",
            "finished-confirm",
        ]
        assert ticks(app) == [True] * 3

        # With nothing ticked, no arrow key reaches the disabled button.
        await pilot.press("a")
        await wait_until(lambda: ticks(app) == [False] * 3)
        app.screen.query_one("#finished-choice-2").focus()
        assert (
            await press_and_read(app, pilot, "down", "right") == ["finished-cancel"] * 2
        )
        await pilot.press("enter")
        await wait_until(lambda: current_screen(app) is app.dashboard)
        assert cleaner.confirmed == []


@pytest.mark.asyncio
async def test_an_empty_finished_list_stays_on_its_one_button() -> None:
    app = dashboard_app(
        SequenceCollector(BEFORE), finished_cleaner=FakeFinishedCleaner(found())
    )

    async with app.run_test(size=(80, 24)) as pilot:
        await open_list(app, pilot)
        assert (
            await press_and_read(app, pilot, "up", "down", "left", "right")
            == ["finished-cancel"] * 4
        )


# --- The toasts ---------------------------------------------------------------


@pytest.mark.asyncio
@at_each_size
async def test_removals_in_a_row_each_find_their_buttons_clear(
    size: tuple[int, int],
) -> None:
    """Each click lands while the last removal's toast would still be showing."""
    rounds = 4
    shown = preview("worktree", WORKTREE, TREE, ATTACHED)
    cleaner = FakeCleaner(
        *[shown] * rounds,
        reports=[report(shown, deleted(TREE), deleted(ATTACHED))] * rounds,
    )
    app = dashboard_app(SequenceCollector(*[BEFORE] * (rounds + 1)), cleaner=cleaner)

    async with app.run_test(size=size, notifications=True) as pilot:
        await wait_until(lambda: first_load_landed(app))
        # A warning older than every removal, which none of them withdraws.
        app.notify("something else", severity="warning")
        for done in range(1, rounds + 1):
            await open_cleanup(app, pilot)
            assert toasts(app) == ["something else"]
            (warning,) = await toasts_drawn(app, pilot, 1)
            assert warning.has_class("-warning")
            assert warning.region.bottom <= size[1] // 2
            assert_buttons_are_clear(app)

            # A click presses the button only where no toast is over it.
            await pilot.click("#cleanup-confirm")
            await wait_until(lambda done=done: len(cleaner.confirmations) == done)
            await wait_until(lambda: app.cleanups.cleaning == {})
            await wait_until(lambda: current_screen(app) is app.dashboard)
            drawn = await toasts_drawn(app, pilot, 2)
            assert toasts(app) == [
                "something else",
                "Removed Worktree\nDeleted Local Branch",
            ]
            # On the dashboard a toast stays where Textual puts it.
            assert drawn[-1].region.y > size[1] // 2
            assert drawn[-1].region.bottom == size[1] - 1


@pytest.mark.asyncio
@at_each_size
async def test_the_finished_list_withdraws_a_success_and_shows_the_rest_on_top(
    size: tuple[int, int],
) -> None:
    shown = preview("worktree", WORKTREE, TREE)
    app = dashboard_app(
        SequenceCollector(BEFORE, BEFORE, BEFORE),
        cleaner=FakeCleaner(shown, reports=[report(shown, deleted(TREE))]),
        finished_cleaner=FakeFinishedCleaner(found("one", "two")),
    )

    async with app.run_test(size=size, notifications=True) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await open_cleanup(app, pilot)
        await pilot.click("#cleanup-confirm")
        await wait_until(lambda: toasts(app) == ["Removed Worktree"])

        await open_list(app, pilot)
        assert toasts(app) == [
            "Test Repository: checking which Worktrees are finished…"
        ]
        (checking,) = await toasts_drawn(app, pilot, 1)
        assert checking.region.bottom <= size[1] // 2
        assert_buttons_are_clear(app)
        # The dashboard beneath does not draw its own copies as well.
        beneath = list(app.dashboard.query("Toast"))
        assert beneath
        assert not any(one.visible for one in beneath)

        await pilot.click("#finished-confirm")
        removing = await await_screen(app, FinishedRemovalScreen)
        await wait_until(lambda: removing.finished)
        await toasts_drawn(app, pilot, 1)
        assert_buttons_are_clear(app)

        # Back on the dashboard, what is still live is drawn there again.
        await pilot.press("enter")
        await wait_until(lambda: current_screen(app) is app.dashboard)
        await wait_until(
            lambda: [one.visible for one in app.dashboard.query("Toast")] == [True]
        )


@pytest.mark.asyncio
@at_each_size
async def test_the_toast_of_a_changed_target_is_above_the_revised_buttons(
    size: tuple[int, int],
) -> None:
    shown = preview("worktree", WORKTREE, TREE, ATTACHED)
    changed = report(
        shown,
        changed=True,
        refusals=(
            "the observed state changed since the preview; confirm again "
            "against the revised preview",
        ),
    )
    cleaner = FakeCleaner(shown, reports=[changed, report(shown, deleted(TREE))])
    app = dashboard_app(SequenceCollector(BEFORE, BEFORE), cleaner=cleaner)

    async with app.run_test(size=size, notifications=True) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await open_cleanup(app, pilot)
        await pilot.click("#cleanup-confirm")
        await wait_until(
            lambda: (
                (screen := mounted_screen(app, CleanupScreen)) is not None
                and screen.changed
            )
        )
        (toast,) = await toasts_drawn(app, pilot, 1)
        assert toast.region.y <= 1
        assert_buttons_are_clear(app)

        await pilot.click("#cleanup-confirm")
        await wait_until(lambda: app.cleanups.cleaning == {})
        assert len(cleaner.confirmations) == 2


@pytest.mark.asyncio
@at_each_size
async def test_a_failed_removal_opens_its_report_and_its_toast_is_not_withdrawn(
    size: tuple[int, int],
) -> None:
    failed = report(SEVERAL, *(refused(one) for one in SEVERAL.targets))
    cleaner = FakeCleaner(SEVERAL, SEVERAL, reports=[failed])
    app = dashboard_app(SequenceCollector(BEFORE, BEFORE), cleaner=cleaner)

    async with app.run_test(size=size, notifications=True) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await open_cleanup(app, pilot)
        await pilot.click("#cleanup-confirm")
        await await_screen(app, CleanupReportScreen)
        (error,) = await toasts_drawn(app, pilot, 1)
        assert error.has_class("-error")
        app.screen.query_one("#cleanup-report-close").scroll_visible(animate=False)
        await settle_screen(app, pilot, "the report's button")
        assert_buttons_are_clear(app)
        await pilot.click("#cleanup-report-close")
        await wait_until(lambda: current_screen(app) is app.dashboard)

        await open_cleanup(app, pilot)
        (error,) = await toasts_drawn(app, pilot, 1)
        assert error.has_class("-error")
        assert_buttons_are_clear(app)


@pytest.mark.asyncio
@at_each_size
async def test_many_toasts_together_still_leave_the_buttons_clear(
    size: tuple[int, int],
) -> None:
    app = dashboard_app(SequenceCollector(BEFORE))

    async with app.run_test(size=size, notifications=True) as pilot:
        # The shortest dialog, whose buttons are nearest the middle.
        confirmed: list[CleanupConfirmation | None] = []
        await app.push_screen(
            CleanupScreen(WORKTREE_REQUEST, preview("worktree", WORKTREE, TREE)),
            callback=confirmed.append,
        )
        await settle_screen(app, pilot, "the Cleanup preview")
        for number in range(12):
            app.notify(f"message {number}\nin\nfour\nlines")
        await wait_until(lambda: len(app.screen.query("Toast")) == 12)
        await settle_screen(app, pilot, "the toasts")

        rack = app.screen.query_one("ToastRack")
        assert rack.region.y == 0
        for button in app.screen.query(Button):
            assert not rack.region.overlaps(button.region)
        await pilot.click("#cleanup-confirm")
        await wait_until(lambda: len(confirmed) == 1)
        assert required(confirmed[0]).selected == (TREE.identity,)


@pytest.mark.asyncio
@at_each_size
async def test_a_success_elsewhere_is_shown_on_top_of_an_open_dialog(
    size: tuple[int, int],
) -> None:
    """Another Project's removal can end while a dialog is open."""
    app = dashboard_app(SequenceCollector(BEFORE), cleaner=FakeCleaner(SEVERAL))

    async with app.run_test(size=size, notifications=True) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await open_cleanup(app, pilot)
        app.cleanups.announce_success("Removed Worktree", "Other cleanup")
        (toast,) = await toasts_drawn(app, pilot, 1)
        assert toast.region.bottom <= size[1] // 2
        assert_buttons_are_clear(app)
