"""The Code Map as the dashboard's third Peer Screen."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import threading
import time
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from textual import events
from textual.containers import Horizontal
from textual.pilot import Pilot
from textual.widgets import Input, Static
from textual.widgets._footer import FooterKey

from app_harness import (
    SequenceCollector,
    await_screen,
    dashboard_app,
    first_load_landed,
    footer_showing,
    issue,
    legend_keys_text,
    open_legend,
    settle_screen,
    workspace_snapshot,
)
from dashpot.codeflow.import_map import ImportMap
from dashpot.codeflow.import_reader import ImportReader
from dashpot.codeflow.languages import language_of
from dashpot.codeflow.model import CodeMapError
from dashpot.codeflow.reader import LinkReader
from dashpot.core.commands import CommandError, run_command
from dashpot.ui.app import DashpotApp, current_screen
from dashpot.ui.code_map import CodeMapView
from dashpot.ui.code_map_screen import CodeMapFooter, CodeMapScreen
from dashpot.ui.file_functions import FileFunctionsView
from dashpot.ui.import_map import ImportMapView
from dashpot.ui.information_screen import InformationScreen
from dashpot.ui.key_actions import EffectiveKeys
from dashpot.ui.key_settings import check_key_overrides
from dashpot.ui.launch import checkout_finder
from dashpot.ui.layers_view import LayersView
from dashpot.ui.map_strip import MapStrip
from dashpot.ui.map_title import MapTitle
from dashpot.ui.mapped_checkout import MappedCheckout
from dashpot.ui.status_bar import PEER_ORDER, PeerStatusBar
from factories import git
from helpers import gone, information_text, required, reread, settled, wait_until
from strip_reader import strip_rows, strip_values
from test_ui_code_map import FOUND, Reads, leave_steps_untold

# A map that is shown listens for the places that are sent to it.
pytestmark = pytest.mark.usefixtures("runtime_directory")

APP = "import lib\n\n\ndef main():\n    return lib.load()\n"
LIB = "def load():\n    return 1\n"


def repository(root: Path, files: dict[str, str]) -> Path:
    """A Repository of the files it is given, with nothing committed."""
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return root.resolve()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return repository(tmp_path / "project", {"app.py": APP, "lib.py": LIB})


class Finder:
    """What finds checkouts: a fake that counts, and can be held or fail."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.asked: list[Path | None] = []
        self.reads: list[Reads] = []
        self.readers: list[ImportReader] = []
        self.opened: list[tuple[Path, Path, int]] = []
        self.problem: Exception | None = None
        self.may_end = threading.Event()
        self.may_end.set()

    def __call__(self, place: Path | None) -> MappedCheckout:
        self.asked.append(place)
        assert self.may_end.wait(10)
        if self.problem is not None:
            raise self.problem
        self.reads.append(Reads())

        def open_place(
            root: Path, path: Path, line: int, _is_wanted: Callable[[], bool]
        ) -> None:
            self.opened.append((root, path, line))
            raise CodeMapError("no [editor]")

        root = self.root if place is None else place
        self.readers.append(ImportReader(self.reads[-1]))
        return MappedCheckout(
            root,
            self.readers[-1],
            open_place,
            lambda path: LinkReader(root, language_of(path), timeout=10),
        )


class Shown:
    """The dashboard under test, and what a person sees of its Code Map."""

    def __init__(self, app: DashpotApp, pilot: Pilot[None]) -> None:
        self.app = app
        self.pilot = pilot

    @property
    def screen(self) -> CodeMapScreen:
        return self.app.code_map_screen

    @property
    def is_shown(self) -> bool:
        return current_screen(self.app) is self.screen

    @property
    def map(self) -> CodeMapView:
        return self.screen.query_one(CodeMapView)

    @property
    def head(self) -> str:
        """The title row as it is on the screen, of the map or for want of one."""
        bare = self.screen.query_one("#code-map-title", MapTitle)
        title = bare if bare.display else self.map.step.title
        return title.text.rstrip()

    @property
    def said(self) -> str:
        """What is said in place of a map."""
        line = self.screen.query_one("#code-map-said", Static)
        return str(line.render()) if line.display else ""

    @property
    def status(self) -> str:
        """The rows of the strip, one after the other."""
        return " ".join(strip_rows(self.map.step.query_one(MapStrip)))

    @property
    def text(self) -> str:
        """What is in view of the map itself."""
        view = self.map.step.keys
        rows = range(view.size.height)
        return "\n".join(view.render_line(row).text.rstrip() for row in rows)

    @property
    def strip(self) -> dict[str, str]:
        return strip_values(self.map.step.query_one(MapStrip))

    @property
    def message(self) -> str:
        """What the title row says of what goes on, or what stands for a map, whole."""
        said = self.map.step.message
        return " ".join(
            filter(None, (self.map.step.problem, said.text if said else ""))
        )

    async def rest(self) -> None:
        await settle_screen(self.app, self.pilot, "the Code Map")

    async def until(self, holds: Callable[[], bool]) -> None:
        await wait_until(holds, timeout=15)
        await self.rest()

    async def press(self, *keys: str) -> None:
        for key in keys:
            await self.pilot.press(key)
            await self.rest()

    async def show(self) -> None:
        await self.pilot.press("3")
        await self.until(lambda: self.is_shown)

    async def read(self) -> None:
        """Show the Code Map, and wait for its imports."""
        await self.show()
        await self.read_from(lambda: None)

    async def read_from(self, show: Callable[[], object]) -> None:
        """Show the Code Map in another way than by its key, and wait for its imports."""
        show()
        await self.until(lambda: self.is_shown)
        await self.until(lambda: bool(self.screen.query(CodeMapView)))
        await self.until(lambda: self.map.step.selected_path is not None)

    async def leave(self) -> None:
        await self.pilot.press("1")
        await self.until(lambda: current_screen(self.app) is self.app.dashboard)


async def informed(shown: Shown) -> str:
    """All that the information screen says, as ``?`` opens it."""
    await shown.pilot.press("question_mark")
    screen = await await_screen(shown.app, InformationScreen)
    await settle_screen(shown.app, shown.pilot, "the information screen")
    return information_text(screen)


@asynccontextmanager
async def dashboard(
    find_checkout: Callable[[Path | None], MappedCheckout],
    *,
    size: tuple[int, int] = (120, 34),
    release: threading.Event | None = None,
    **options: Any,
) -> AsyncGenerator[Shown]:
    """The dashboard, whose one refresh is held until ``release`` is set."""
    snapshot = workspace_snapshot(issue("test/repo#1", "Issue"))
    app = dashboard_app(
        SequenceCollector(snapshot, snapshot, release=release),
        find_checkout=find_checkout,
        **options,
    )
    async with app.run_test(size=size) as pilot:
        await wait_until(lambda: first_load_landed(app))
        yield Shown(app, pilot)


@pytest.fixture
def finder(project: Path) -> Finder:
    return Finder(project)


# --- What the dashboard pays for it ----------------------------------------------


def test_the_dashboard_starts_without_anything_of_the_code_map() -> None:
    probe = """
import asyncio, sys
from app_harness import SequenceCollector, dashboard_app, first_load_landed
from app_harness import issue, workspace_snapshot
from dashpot.ui import launch
from dashpot.ui.key_settings import configure_keys
from helpers import wait_until

def loaded():
    heavy = ("dashpot.codeflow", "tree_sitter", "dashpot.repository.editor_launcher")
    own = (
        "dashpot.ui.changes_view", "dashpot.ui.code_map", "dashpot.ui.import_map",
        "dashpot.ui.map_app",
    )
    return sorted(
        one for one in sys.modules
        if one in own or any(one == name or one.startswith(name + ".") for name in heavy)
    )

async def main():
    configure_keys()
    app = dashboard_app(
        SequenceCollector(workspace_snapshot(issue("test/repo#1", "Issue"))),
        find_checkout=launch.checkout_finder(10),
    )
    async with app.run_test() as pilot:
        await wait_until(lambda: first_load_landed(app))
        await pilot.press("2")
        await pilot.press("1")
        await pilot.pause()
        print(loaded())
        await pilot.press("3")
        await wait_until(lambda: "dashpot.codeflow.imports" in sys.modules, 30)
        print("loaded")

asyncio.run(main())
"""
    here = Path(__file__).parent
    printed = subprocess.check_output(
        [sys.executable, "-c", probe],
        text=True,
        env={**os.environ, "PYTHONPATH": str(here)},
        timeout=60,
    )

    assert printed.splitlines() == ["[]", "loaded"]


@pytest.mark.asyncio
async def test_nothing_is_found_or_read_before_it_is_shown(finder: Finder) -> None:
    async with dashboard(finder) as shown:
        await shown.pilot.press("2")
        await shown.until(lambda: current_screen(shown.app) is shown.app.query_screen)
        assert finder.asked == []
        assert not shown.screen.is_mounted

        await shown.read()
        # The checkout is the one the dashboard was started in.
        assert finder.asked == [None]
        assert [one.count for one in finder.reads] == [1]


@pytest.mark.asyncio
async def test_a_refresh_of_the_dashboards_does_not_reach_the_map(
    finder: Finder,
) -> None:
    async with dashboard(finder) as shown:
        await shown.read()
        for _ in range(3):
            shown.app.timer_refresh()
            await shown.rest()
        await shown.leave()
        shown.app.request_refresh("manual")
        await shown.rest()
        assert [one.count for one in finder.reads] == [1]


# --- One screen among the others -------------------------------------------------


@pytest.mark.asyncio
async def test_it_opens_on_every_import_and_names_the_checkout(
    finder: Finder,
) -> None:
    async with dashboard(finder) as shown:
        await shown.read()
        assert isinstance(shown.map.step, ImportMapView)
        assert shown.head.startswith("project ")
        assert shown.head.endswith("! partly read")
        assert shown.said == ""
        assert shown.map.step.keys.has_focus
        assert shown.screen.status_bar().active == "code-map"


@pytest.mark.asyncio
async def test_it_is_come_back_to_as_it_was_left(finder: Finder) -> None:
    async with dashboard(finder) as shown:
        await shown.read()
        await shown.press("right", "right")
        imports = shown.map.step
        selected = required(imports.selected_path)
        await shown.press("question_mark", "escape", "e", "escape")
        await shown.leave()
        await shown.show()
        assert shown.map.step is imports
        assert imports.selected_path == selected
        assert imports.keys.has_focus
        assert len(finder.asked) == 1
        assert [one.count for one in finder.reads] == [1]


@pytest.mark.asyncio
async def test_the_keys_of_every_peer_screen_work_on_it(finder: Finder) -> None:
    async with dashboard(finder) as shown:
        await shown.read()
        app, other = shown.app, shown.app.query_screen
        for key, screen in (
            ("ctrl+shift+right", app.dashboard),
            ("ctrl+shift+left", shown.screen),
            ("ctrl+shift+left", other),
            ("ctrl+shift+right", shown.screen),
            ("2", other),
            ("3", shown.screen),
            ("1", app.dashboard),
        ):
            await shown.pilot.press(key)
            await shown.until(lambda to=screen: current_screen(app) is to)
        await shown.show()
        for key in ("e", "s", "question_mark", "ctrl+p"):
            await shown.pilot.press(key)
            await shown.until(lambda: not shown.is_shown)
            await shown.pilot.press("escape")
            await shown.until(lambda: shown.is_shown)
        await shown.press("tab", "shift+tab")
        assert shown.map.step.keys.has_focus
        await shown.pilot.press("q")
        await wait_until(lambda: not app.is_running)


@pytest.mark.parametrize("width", [80, 100, 120])
@pytest.mark.asyncio
async def test_the_status_bar_has_room_for_three_names(
    finder: Finder, width: int
) -> None:
    async with dashboard(finder, size=(width, 30)) as shown:
        for peer in reversed(PEER_ORDER):
            assert await shown.pilot.click(f"#peer-{peer}")
            await shown.until(lambda to=peer: shown.app.current_mode == to)
            bar = shown.app.screen.query_one(PeerStatusBar)
            names = bar.query("PeerSelector")
            assert len(names) == 3
            for name in names:
                assert name.region.width == len(str(name.render())) + 2
                assert bar.region.contains_region(name.region)
            summary = bar.query_one("#peer-summary", Static)
            assert summary.size.width > len(str(summary.render())) + 1
            assert bar.size.height == (1 if width >= 100 else 2)
            assert not summary.region.overlaps(bar.query_one(Horizontal).region)


@pytest.mark.asyncio
async def test_the_alert_covers_nothing_that_the_map_says(finder: Finder) -> None:
    release = threading.Event()
    release.set()
    async with dashboard(
        finder,
        size=(80, 24),
        release=release,
        refresh_seconds=0,
        refresh_indicator_seconds=0.01,
    ) as shown:
        await shown.read()
        alert = shown.screen.query_one("#alert", Static)
        assert not alert.display
        before = shown.map.region
        title = shown.map.step.title
        release.clear()
        await shown.app.run_action("refresh")
        await shown.until(lambda: alert.display and bool(title.heading.covered))
        assert alert.size.width > 0
        assert alert.region.y == title.region.y
        assert shown.map.region == before
        # What the row says keeps clear of it, and the name can still be read.
        assert shown.head.startswith("project")
        assert title.region.x + 1 + len(shown.head) <= alert.region.x
        # So does a message, which says where the rest of it is.
        shown.map.step.say("it broke " * 20, is_failure=True)
        await shown.rest()
        assert title.region.x + 1 + len(shown.head) <= alert.region.x
        assert shown.head.endswith((" ?", "? has all of it"))
        shown.map.step.say("")
        release.set()
        await shown.until(lambda: not alert.display and not title.heading.covered)
        assert "→ [it] imports" in shown.head


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [(170, 48), (120, 40), (100, 30), (80, 24)])
async def test_nothing_that_is_said_or_typed_changes_the_size_of_its_map(
    finder: Finder, size: tuple[int, int]
) -> None:
    async with dashboard(finder, size=size) as shown:
        await shown.read()
        held = set[object]()
        long = "the tool said why " * 30
        for act in (
            lambda: None,
            lambda: shown.press("down", "right"),
            lambda: shown.press("l"),
            lambda: shown.press("slash", "a"),
            lambda: shown.press("escape"),
            lambda: shown.map.step.say(long, is_failure=True),
        ):
            if (done := act()) is not None:
                await done
            await shown.rest()
            title = shown.map.step.title
            assert title.region.height == 1
            strip = shown.map.step.query_one(MapStrip)
            # On the three rows over the key bar, as in every other view.
            assert (strip.region.y, strip.region.height) == (size[1] - 4, 3)
            held.add((title.region, shown.map.step.keys.region, strip.region))
        assert shown.head.endswith((" ?", "? has all of it"))
        assert len(held) == 1
        # The map has every row between, of which a status bar that wraps takes one.
        held_by_map = shown.map.step.keys.region
        assert held_by_map.y == shown.map.step.title.region.bottom
        assert held_by_map.bottom == size[1] - 4


@pytest.mark.asyncio
async def test_the_information_screen_and_the_footer_have_its_keys(
    finder: Finder,
) -> None:
    async with dashboard(finder, size=(200, 40)) as shown:
        await shown.read()
        footer = await footer_showing(shown.app, {"enter", "r", "v", "a", "q"})
        # It is the map's own read, and not the dashboard's refresh.
        assert footer["r"] == "Read"
        assert footer["question_mark"] == "Info"
        told = await informed(shown)
        assert "find a file or directory by a part of its path" in told
        # The app's own keys work here too.
        assert "Runtime Events" in told
        await shown.pilot.press("question_mark")
        await shown.until(lambda: shown.is_shown)
        # The whole Legend, which the command palette opens, explains a box too.
        await shown.leave()
        await open_legend(shown.app)
        keys = legend_keys_text(shown.app)
        for said in ("Code Map", "Only", "Deep", "Search"):
            assert said in keys
        whole = "\n".join(str(one.render()) for one in shown.app.screen.query(Static))
        assert "CODE MAP · boxes" in whole
        assert "nothing on the map imports it; tests that are left out may" in whole


@pytest.mark.asyncio
async def test_without_a_map_the_information_screen_says_why(finder: Finder) -> None:
    finder.may_end.clear()
    finder.problem = CodeMapError("git said [no]")
    async with dashboard(finder) as shown:
        await shown.show()
        assert "finding the checkout…" in await informed(shown)
        await shown.pilot.press("escape")
        finder.may_end.set()
        await shown.until(lambda: "no Code Map here" in shown.said)
        told = await informed(shown)
        assert "no Code Map here: git said [no]; r tries again" in told
        assert "nothing on the map imports it" in told


@pytest.mark.asyncio
async def test_marks_that_are_hidden_stay_so_in_another_checkout(
    finder: Finder, tmp_path: Path
) -> None:
    async with dashboard(finder) as shown:
        await shown.read()
        await shown.press("l")
        assert shown.head == "project"
        await shown.screen.show_checkout(tmp_path / "other")
        await shown.until(lambda: shown.head == "other")
        await shown.press("l")
        assert shown.head.endswith("! partly read")


# --- Who has the keys ------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("comes_back_to", ["the Code Map", "the Dashboard"])
async def test_the_step_that_is_shown_has_the_keys_after_the_terminal_was_left(
    finder: Finder, comes_back_to: str
) -> None:
    async with dashboard(finder) as shown:
        await shown.read()
        await shown.press("enter")
        await shown.until(lambda: isinstance(shown.map.step, FileFunctionsView))
        shown.app.post_message(events.AppBlur())
        await shown.until(lambda: shown.app.focused is None)
        # As a place that an editor sends does, and a map that was being read.
        shown.map.action_show_all_imports()
        await shown.until(lambda: isinstance(shown.map.step, ImportMapView))
        if comes_back_to == "the Dashboard":
            shown.app.show_peer("dashboard")
            await shown.until(lambda: not shown.is_shown)
        shown.app.post_message(events.AppFocus())
        await shown.until(lambda: shown.app.app_focus)
        if comes_back_to == "the Dashboard":
            await shown.show()
        await shown.until(lambda: shown.app.focused is shown.map.step.keys)
        await shown.press("backspace")
        assert isinstance(shown.map.step, FileFunctionsView)
        assert shown.app.focused is shown.map.step.keys


@pytest.mark.asyncio
async def test_a_map_that_changes_out_of_sight_takes_no_keys_from_another_screen(
    finder: Finder,
) -> None:
    async with dashboard(finder) as shown:
        await shown.pilot.press("2")
        await shown.until(lambda: current_screen(shown.app) is shown.app.query_screen)
        await shown.pilot.press("slash")
        field = required(shown.app.query_screen.focused)
        assert isinstance(field, Input)
        await shown.read_from(lambda: shown.app.show_peer("code-map"))
        await shown.press("enter")
        await shown.until(lambda: isinstance(shown.map.step, FileFunctionsView))

        shown.app.show_peer("issues-pull-requests")
        await shown.until(lambda: shown.app.focused is field)
        shown.map.action_show_all_imports()
        await shown.until(lambda: isinstance(shown.map.step, ImportMapView))
        assert reread(lambda: shown.app.focused) is field
        shown.app.post_message(events.AppBlur())
        await shown.until(lambda: shown.app.focused is None)
        await shown.map.step.run_action("go_back")
        shown.app.post_message(events.AppFocus())
        await shown.until(lambda: shown.app.focused is field)
        await shown.press("m")
        assert field.value == "m"

        shown.app.show_peer("code-map")
        await shown.until(lambda: shown.is_shown)
        assert isinstance(shown.map.step, FileFunctionsView)
        assert shown.app.focused is shown.map.step.keys


@pytest.mark.asyncio
async def test_a_map_that_was_left_before_its_first_layout_is_read_when_shown_again(
    finder: Finder, monkeypatch: pytest.MonkeyPatch
) -> None:
    leave_steps_untold(monkeypatch)
    opened = CodeMapScreen._open

    async def open_as_it_is_left(screen: CodeMapScreen, code_map: CodeMapView) -> None:
        shown.app.show_peer("dashboard")
        await opened(screen, code_map)

    monkeypatch.setattr(CodeMapScreen, "_open", open_as_it_is_left)
    async with dashboard(finder) as shown:
        await shown.pilot.press("3")
        await shown.until(lambda: bool(shown.screen.query(CodeMapView)))
        await shown.until(lambda: not shown.is_shown)
        for _ in range(5):
            await shown.pilot.pause()
        await shown.read()
        assert finder.reads[0].count == 1


@pytest.mark.asyncio
async def test_what_was_scrolled_to_is_still_there_after_another_screen(
    finder: Finder,
) -> None:
    async with dashboard(finder, size=(80, 14)) as shown:
        await shown.read()
        await shown.press("pagedown")
        keys = shown.map.step.keys
        place = keys.scroll_offset
        assert place.y > 0
        await shown.leave()
        await shown.show()
        for _ in range(5):
            await shown.rest()
        assert reread(lambda: keys.scroll_offset) == place
        await shown.pilot.press("question_mark")
        await await_screen(shown.app, InformationScreen)
        await shown.pilot.press("escape")
        await shown.until(lambda: shown.is_shown)
        for _ in range(5):
            await shown.rest()
        assert reread(lambda: keys.scroll_offset) == place


@pytest.mark.asyncio
async def test_a_step_that_came_out_of_sight_is_drawn_when_it_is_shown(
    finder: Finder, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with dashboard(finder) as shown:
        await shown.read()
        await shown.press("enter")
        await shown.until(lambda: isinstance(shown.map.step, FileFunctionsView))
        await shown.leave()
        leave_steps_untold(monkeypatch)
        shown.map.action_show_all_imports()
        for _ in range(5):
            await shown.pilot.pause()
        await shown.show()
        await shown.until(lambda: shown.map.step.selected_path is not None)
        layers = shown.map.step.query_one(LayersView)
        assert any(layers.render_line(row).text.strip() for row in range(4))


# --- Reading again ---------------------------------------------------------------


def foot(app: DashpotApp) -> str:
    """The last row of the screen, as it is drawn."""
    strips = app.screen._compositor.render_strips()
    return "".join(segment.text for segment in strips[app.size.height - 1])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("width", "left_out"),
    [
        (80, {"r", "e", "s", "ctrl+p"}),
        (100, {"e", "s", "ctrl+p"}),
        (120, {"ctrl+p"}),
        (160, set()),
    ],
)
async def test_the_footer_cuts_no_key_and_leaves_out_the_least_used(
    finder: Finder, width: int, left_out: set[str]
) -> None:
    every = {*"/cvfatrq?es", "enter", "backspace", "space", "ctrl+p"}
    wanted = {{"/": "slash", "?": "question_mark"}.get(one, one) for one in every}
    wanted -= left_out
    async with dashboard(finder, size=(width, 30)) as shown:
        await shown.read()
        await footer_showing(shown.app, wanted, without=left_out)
        await shown.rest()
        footer = shown.screen.query_one(CodeMapFooter)
        entries = [one for one in footer.query(FooterKey) if one.display]
        assert {one.key for one in entries} == wanted
        for one in entries:
            assert footer.region.contains_region(one.region)
            assert f"{one.key_display} {one.description}" in foot(shown.app)
        # A changed width shows what it has room for.
        await shown.pilot.resize_terminal(160, 30)
        await footer_showing(shown.app, {"e", "s", "ctrl+p", "t", "r"})
        await shown.pilot.resize_terminal(width, 30)
        await footer_showing(shown.app, wanted, without=left_out)
        await shown.pilot.resize_terminal(20, 30)
        await footer_showing(shown.app, {"q", "question_mark"}, without={"e", "t"})


@pytest.mark.asyncio
async def test_a_key_set_to_another_keeps_its_rank_in_the_footer(
    finder: Finder,
) -> None:
    keys = check_key_overrides({"map.go-back": "ctrl+b"}, Path("config.toml"))
    async with dashboard(finder, size=(81, 30), effective_keys=keys) as shown:
        await shown.read()
        await footer_showing(shown.app, {"ctrl+b", "a"}, without={"r", "e"})
        assert "^b Out" in foot(shown.app)


@pytest.mark.asyncio
async def test_the_footer_uses_the_last_column(finder: Finder) -> None:
    async with dashboard(finder, size=(160, 30)) as shown:
        await shown.read()
        await footer_showing(shown.app, {"t", "r"})
        await shown.rest()
        footer = shown.screen.query_one(CodeMapFooter)
        entries = [one for one in footer.query(FooterKey) if one.display]
        # Each has a space behind it, which the last can do without.
        needed = sum(one.region.width + 1 for one in entries) - 1
        await shown.pilot.resize_terminal(needed, 30)
        await shown.rest()
        assert all(one.display for one in entries)
        await shown.pilot.resize_terminal(needed - 1, 30)
        await footer_showing(shown.app, {"s"}, without={"ctrl+p"})


@pytest.mark.asyncio
async def test_a_search_takes_every_character_and_escape_ends_it(
    finder: Finder,
) -> None:
    async with dashboard(finder, size=(80, 24)) as shown:
        await shown.read()
        before = shown.map.step.selected_path
        await shown.press("slash")
        field = shown.map.step.query_one("#import-search", Input)
        await shown.until(lambda: shown.app.focused is field)
        typed = ("1", "2", "3", "q", "e", "s", "r", "question_mark", "slash")
        await shown.press(*typed)
        assert field.value == "123qesr?/"
        assert shown.is_shown
        await footer_showing(shown.app, {"escape"}, without={"q", "question_mark"})
        assert "esc Cancel" in foot(shown.app)
        await shown.press("escape")
        assert shown.app.focused is shown.map.step.keys
        assert shown.map.step.selected_path == before
        assert not field.display
        await shown.leave()


@pytest.mark.asyncio
async def test_r_reads_the_map_again_and_refreshes_nothing_else(
    finder: Finder, monkeypatch: pytest.MonkeyPatch
) -> None:
    refreshes: list[str] = []
    async with dashboard(finder) as shown:
        monkeypatch.setattr(shown.app, "request_refresh", refreshes.append)
        await shown.read()
        await shown.press("r")
        await shown.until(lambda: finder.reads[0].count == 2)
        # Nothing of the map need have the focus.
        shown.screen.set_focus(None)
        await shown.press("r")
        await shown.until(lambda: finder.reads[0].count == 3)
        assert refreshes == []
        await shown.leave()
        await shown.press("r")
        assert refreshes == ["manual"]


@pytest.mark.asyncio
async def test_with_its_read_on_another_key_r_is_the_dashboards_refresh(
    finder: Finder, monkeypatch: pytest.MonkeyPatch
) -> None:
    keys = check_key_overrides({"map.read-again": "f5"}, Path("config.toml"))
    assert keys.diagnostics == ()
    refreshes: list[str] = []
    async with dashboard(finder, effective_keys=keys) as shown:
        monkeypatch.setattr(shown.app, "request_refresh", refreshes.append)
        await shown.read()
        await shown.press("r")
        assert (refreshes, finder.reads[0].count) == (["manual"], 1)
        await shown.press("f5")
        await shown.until(lambda: finder.reads[0].count == 2)


@pytest.mark.parametrize(
    ("action_id", "key", "other"),
    [
        ("app.refresh", "a", "map.mark-all-levels"),
        ("app.show-code-map", "v", "map.open-in-editor"),
        ("map.go-in", "1", "app.show-dashboard"),
        ("map.show-tests", "s", "app.runtime-stats"),
    ],
)
def test_an_override_that_collides_on_it_is_refused(
    action_id: str, key: str, other: str
) -> None:
    (said,) = check_key_overrides({action_id: key}, Path("c.toml")).diagnostics
    assert action_id in said.message
    assert f"{other} " in said.message
    assert f"both {key} in Code Map, " in said.message


def test_the_keys_of_other_peer_screens_may_be_the_maps_too() -> None:
    keys = check_key_overrides({"dashboard.fetch": "t"}, Path("config.toml"))
    assert keys == EffectiveKeys({"dashboard.fetch": "t"})


# --- No map to show --------------------------------------------------------------


@pytest.mark.asyncio
async def test_why_there_is_no_map_is_said_and_r_looks_again(finder: Finder) -> None:
    finder.problem = CodeMapError("git said [no]\x1b]52;c;all")
    async with dashboard(finder) as shown:
        await shown.show()
        await shown.until(lambda: "no Code Map here" in shown.said)
        assert "git said [no]�]52;c;all; r tries again" in shown.said
        assert shown.head == "Code Map"
        finder.problem = None
        await shown.pilot.press("r")
        await shown.until(lambda: bool(shown.screen.query(CodeMapView)))
        assert shown.said == ""
        assert len(finder.asked) == 2


@pytest.mark.asyncio
async def test_a_dashboard_without_a_finder_says_so() -> None:
    from dashpot.ui.code_map_screen import find_nothing

    async with dashboard(find_nothing) as shown:
        await shown.show()
        await shown.until(lambda: "was given no checkout to map" in shown.said)


@pytest.mark.asyncio
async def test_what_is_found_after_it_was_left_waits_to_be_shown(
    finder: Finder,
) -> None:
    finder.may_end.clear()
    async with dashboard(finder) as shown:
        await shown.show()
        assert shown.said == "finding the checkout…"
        # It is looked for once, however often the screen is come back to.
        await shown.leave()
        await shown.show()
        await shown.leave()
        assert len(finder.asked) == 1
        finder.may_end.set()
        await shown.until(lambda: bool(finder.reads))
        for _ in range(5):
            await shown.pilot.pause()
        assert not shown.screen.query(CodeMapView)
        assert finder.reads[0].count == 0
        await shown.read()
        assert (len(finder.asked), finder.reads[0].count) == (1, 1)


# --- Another checkout ------------------------------------------------------------


@pytest.mark.asyncio
async def test_another_checkout_closes_all_of_the_former_one(
    finder: Finder, tmp_path: Path
) -> None:
    other = repository(tmp_path / "other", {"a.py": ""})
    started, stopped = threading.Event(), threading.Event()

    def sleeps() -> ImportMap:
        started.set()
        try:
            run_command(["sleep", "60"], tmp_path, 60)
        finally:
            stopped.set()
        return FOUND

    async with dashboard(finder) as shown:
        await shown.read()
        former = shown.map
        finder.reads[0].instead = sleeps
        await shown.pilot.press("r")
        await wait_until(started.is_set)

        await shown.screen.show_checkout(other)
        assert not former.is_attached
        # What it was reading was stopped, and it can start nothing more.
        assert stopped.wait(10)
        with pytest.raises(CommandError):
            finder.readers[0].newer_than(finder.readers[0].found)
        await shown.until(lambda: shown.head.startswith("other "))
        await shown.until(lambda: bool(shown.screen.query(CodeMapView)))
        assert shown.map is not former
        assert shown.map.root == other
        assert shown.map.step.keys.has_focus
        assert finder.asked == [None, other]


@pytest.mark.asyncio
async def test_the_same_checkout_again_keeps_its_focus_and_history(
    finder: Finder, project: Path
) -> None:
    async with dashboard(finder) as shown:
        await shown.read()
        kept = shown.map
        # It was found for the directory the dashboard was started in.
        await shown.screen.show_checkout(project)
        await shown.rest()
        (project / "pkg").mkdir()
        await shown.screen.show_checkout(project / "pkg")
        await shown.rest()
        assert shown.map is kept
        assert finder.asked == [None]
        # A checkout inside it is another one.
        inner = repository(project / "inner", {"a.py": ""})
        await shown.screen.show_checkout(inner)
        await shown.until(lambda: shown.head.startswith("inner "))


@pytest.mark.asyncio
async def test_the_same_checkout_is_looked_for_again_after_a_failure(
    finder: Finder, tmp_path: Path
) -> None:
    finder.problem = CodeMapError("not now")
    async with dashboard(finder) as shown:
        await shown.screen.show_checkout(tmp_path)
        await shown.show()
        await shown.until(lambda: "not now" in shown.said)
        finder.problem = None
        await shown.screen.show_checkout(tmp_path)
        await shown.until(lambda: bool(shown.screen.query(CodeMapView)))


@pytest.mark.parametrize("turns", range(0, 40, 4))
@pytest.mark.asyncio
async def test_one_map_is_left_however_fast_checkouts_follow_each_other(
    finder: Finder, tmp_path: Path, turns: int
) -> None:
    async with dashboard(finder) as shown:
        await shown.read()
        changes: list[asyncio.Task[None]] = []
        for name in ("one", "two", "three"):
            place = tmp_path / name
            changes.append(asyncio.create_task(shown.screen.show_checkout(place)))
            for _ in range(turns):
                await asyncio.sleep(0)
        await asyncio.gather(*changes)
        await shown.until(lambda: shown.head.startswith("three "))
        await shown.until(lambda: len(shown.screen.query(CodeMapView)) == 1)
        assert shown.map.root == tmp_path / "three"


@pytest.mark.parametrize("turns", range(20))
@pytest.mark.asyncio
async def test_the_dashboard_can_quit_at_any_moment_of_opening_a_map(
    finder: Finder, tmp_path: Path, turns: int
) -> None:
    async with dashboard(finder) as shown:
        await shown.read()
        former = shown.map
        change = asyncio.create_task(shown.screen.show_checkout(tmp_path))
        # From where the former map begins to go, or else the new one to come.
        await wait_until(
            lambda: not former.is_attached if turns % 2 else len(finder.reads) == 2
        )
        for _ in range(turns):
            await asyncio.sleep(0)
        shown.app.exit()
    await change
    assert shown.app.return_code == 0


@pytest.mark.parametrize("turns", range(5))
@pytest.mark.asyncio
async def test_the_dashboard_can_quit_as_its_map_is_come_back_to(
    finder: Finder, turns: int
) -> None:
    finder.may_end.clear()
    async with dashboard(finder) as shown:
        await shown.show()
        await shown.leave()
        finder.may_end.set()
        await shown.until(lambda: bool(finder.reads))
        shown.app.action_show_code_map()
        for _ in range(turns):
            await asyncio.sleep(0)
        shown.app.exit()
    assert shown.app.return_code == 0


@pytest.mark.asyncio
async def test_imports_read_while_it_is_hidden_are_there_to_come_back_to(
    finder: Finder,
) -> None:
    may_end = threading.Event()

    def slow() -> ImportMap:
        assert may_end.wait(10)
        return FOUND

    async with dashboard(finder) as shown:
        await shown.read()
        finder.reads[0].instead = slow
        await shown.pilot.press("r")
        await wait_until(lambda: finder.reads[0].count == 2)
        await shown.leave()
        may_end.set()
        for _ in range(5):
            await shown.pilot.pause()
        await shown.show()
        await shown.until(
            lambda: shown.strip["Imports"].endswith(("file", "files", "none"))
        )
        assert finder.reads[0].count == 2
        assert shown.map.step.keys.has_focus


@pytest.mark.asyncio
async def test_a_theme_change_repaints_its_status_bar(finder: Finder) -> None:
    async with dashboard(finder) as shown:
        await shown.read()

        def summary() -> str:
            line = shown.screen.query_one("#peer-summary", Static)
            return repr(line.content)

        before = summary()
        shown.app.theme = "textual-light"
        await shown.until(lambda: summary() != before)


@pytest.mark.asyncio
async def test_a_checkout_can_be_chosen_before_the_screen_is_shown(
    finder: Finder, tmp_path: Path
) -> None:
    async with dashboard(finder) as shown:
        await shown.screen.show_checkout(tmp_path)
        assert finder.asked == []
        await shown.read()
        assert finder.asked == [tmp_path]


@pytest.mark.asyncio
async def test_what_is_found_for_a_former_choice_is_dropped(
    finder: Finder, tmp_path: Path
) -> None:
    finder.may_end.clear()
    other = tmp_path / "other"
    async with dashboard(finder) as shown:
        await shown.show()
        await wait_until(lambda: finder.asked == [None])
        await shown.screen.show_checkout(other)
        await wait_until(lambda: finder.asked == [None, other])
        finder.may_end.set()
        await shown.until(lambda: bool(shown.screen.query(CodeMapView)))
        for _ in range(5):
            await shown.pilot.pause()
        assert shown.map.root == other
        assert shown.head.startswith("other ")


@pytest.mark.asyncio
async def test_a_checkout_that_is_gone_is_said_to_be(
    finder: Finder, project: Path
) -> None:
    async with dashboard(finder) as shown:
        await shown.read()
        await shown.leave()
        kept = project.rename(project.with_name("kept"))
        await shown.show()
        await shown.until(lambda: "checkout is gone" in shown.strip["In doubt"])
        assert "the map is as last read" in shown.map.heading.standing
        # What was read of it can still be looked at.
        assert isinstance(shown.map.step, ImportMapView)
        await shown.leave()
        kept.rename(project)
        await shown.show()
        await shown.until(lambda: "gone" not in shown.strip["In doubt"])


@pytest.mark.asyncio
async def test_reading_again_sees_whether_the_checkout_is_there(
    finder: Finder, project: Path
) -> None:
    async with dashboard(finder, size=(80, 24)) as shown:
        await shown.read()
        kept = project.rename(project.with_name("kept"))
        await shown.press("r")
        # In fewer words, as the number in doubt has its place beside it.
        await shown.until(lambda: "checkout gone · " in shown.strip["In doubt"])
        kept.rename(project)
        await shown.press("r")
        await shown.until(lambda: "gone" not in shown.strip["In doubt"])
        # From the list of a file too, which reads only that file.
        while required(shown.map.step.selected_path).suffix != ".py":
            await shown.press("right")
        await shown.press("enter")
        await shown.until(lambda: isinstance(shown.map.step, FileFunctionsView))
        project.rename(project.with_name("kept"))
        await shown.press("r")
        # That it could not be read is said until the next key, and this beside it.
        await shown.until(lambda: "could not read" in shown.head)
        assert "checkout is gone" in shown.strip["In doubt"]
        await shown.press("down")
        assert "could not read" not in shown.head
        assert "checkout is gone" in shown.strip["In doubt"]


# --- With a real checkout --------------------------------------------------------


@pytest.fixture
def started_in(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> Callable[[Path | None], MappedCheckout]:
    """What ``dashpot`` finds checkouts with, started in a directory of the project."""
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent), prepend=":")
    # Or the programs beside this Python could be taken for the project's own.
    monkeypatch.delenv("UV_PROJECT_ENVIRONMENT", raising=False)
    (project / "sub").mkdir()
    monkeypatch.chdir(project / "sub")
    return checkout_finder(30)


def program(directory: Path, name: str, script: str) -> Path:
    """A program of a person's own, outside every checkout."""
    directory.mkdir(exist_ok=True)
    made = directory / name
    made.write_text(f"#!/bin/sh\n{script}\n")
    made.chmod(0o755)
    return made


@pytest.mark.asyncio
async def test_a_removed_checkout_cannot_be_read_again(
    started_in: Callable[[Path | None], MappedCheckout],
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    git(project, "add", ".")
    git(project, "-c", "user.name=a", "-c", "user.email=a", "commit", "-qm", "All")
    linked = tmp_path / "linked"
    git(project, "worktree", "add", "-q", "--detach", str(linked))
    async with dashboard(started_in) as shown:
        await shown.screen.show_checkout(linked)
        await shown.read()
        assert shown.map.root == linked.resolve()
        # The command that a Cleanup removes it with.
        git(project, "worktree", "remove", "--", str(linked))
        await shown.press("r")
        await shown.until(
            lambda: "could not read the imports: the checkout is gone" in shown.message
        )


@pytest.mark.parametrize("is_there", [True, False])
@pytest.mark.asyncio
async def test_a_directory_that_is_in_no_checkout_is_told_of(
    tmp_path: Path, is_there: bool
) -> None:
    place = tmp_path / "plain"
    if is_there:
        place.mkdir()
    async with dashboard(checkout_finder(30)) as shown:
        await shown.screen.show_checkout(place)
        await shown.show()
        why = "is not in a Git checkout" if is_there else "is gone"
        await shown.until(lambda: f"{place} {why}; r tries again" in shown.said)


@pytest.mark.asyncio
async def test_a_project_without_python_is_told_of(
    started_in: Callable[[Path | None], MappedCheckout], project: Path
) -> None:
    for name in ("app.py", "lib.py"):
        (project / name).unlink()
    async with dashboard(started_in) as shown:
        await shown.show()
        await shown.until(lambda: bool(shown.screen.query(CodeMapView)))
        await shown.until(lambda: "that the Code Map reads" in shown.message)
        assert "no files in" in shown.message


@pytest.mark.asyncio
async def test_a_ruff_that_is_missing_or_the_projects_own_is_told_of(
    started_in: Callable[[Path | None], MappedCheckout],
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ran = tmp_path / "ran"
    bin_ = project / ".venv" / "bin"
    bin_.mkdir(parents=True)
    program(bin_, "ruff", f"touch {ran}")
    program(bin_, "git", f"touch {ran}")
    monkeypatch.setenv("PATH", f"{bin_}:/usr/bin:/bin")
    async with dashboard(started_in) as shown:
        await shown.show()
        await shown.until(lambda: bool(shown.screen.query(CodeMapView)))
        await shown.until(lambda: "install it with" in shown.message)
        assert "the project's own ruff" in shown.message
    assert not ran.exists()


@pytest.mark.parametrize("is_left", [True, False])
@pytest.mark.asyncio
async def test_quitting_while_imports_are_read_leaves_no_process(
    started_in: Callable[[Path | None], MappedCheckout],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    is_left: bool,
) -> None:
    pids = tmp_path / "pids"
    program(tmp_path / "bin", "ruff", f"echo $$ >> {pids}\nexec sleep 60")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"), prepend=":")
    async with dashboard(started_in) as shown:
        await shown.show()
        await wait_until(lambda: pids.exists() and pids.read_text() != "", timeout=15)
        if is_left:
            await shown.leave()
        before = time.monotonic()
    (pid,) = (int(one) for one in pids.read_text().split())
    await wait_until(lambda: gone(pid))
    assert time.monotonic() - before < 20


# --- To the editor ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_v_opens_the_selection_and_says_why_it_did_not(
    finder: Finder, project: Path
) -> None:
    async with dashboard(finder) as shown:
        await shown.read()
        step = shown.map.step
        for _ in range(20):
            if required(step.selected_path).suffix:
                break
            await shown.press("right")
        path = required(step.selected_path)
        await shown.press("v")
        await shown.until(lambda: bool(finder.opened))
        assert finder.opened == [(project, path, 1)]
        await shown.until(
            lambda: any(
                one.message == f"{path.as_posix()}:1 did not open: no [editor]"
                for one in shown.app._notifications
            )
        )
        assert shown.is_shown


@pytest.mark.asyncio
async def test_the_map_keeps_its_place_as_the_size_changes(finder: Finder) -> None:
    async with dashboard(finder, size=(80, 24)) as shown:
        await shown.read()
        await shown.pilot.resize_terminal(120, 40)
        await settled(shown.pilot, lambda: shown.map.region, "the map")
        assert shown.map.region.width == 120
        assert shown.map.region.bottom == 39
