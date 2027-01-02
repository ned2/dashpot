"""What changed in a Worktree, as functions, from a row of the dashboard and back."""

from __future__ import annotations

import asyncio
import shutil
import threading
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path

import pytest
from textual import events

from app_harness import (
    SequenceCollector,
    await_screen,
    dashboard_app,
    first_load_landed,
    footer_showing,
    issue,
    toasts,
    with_first_target,
    workspace_snapshot,
)
from code_server import APP as SERVED
from code_server import CodeServer
from dashpot.codeflow.changes import (
    ChangedSymbol,
    Changes,
    DeletedFile,
    FileChanges,
    read_changes,
)
from dashpot.codeflow.changes_picture import how_compared, not_compared, not_listed
from dashpot.codeflow.channel import send_place
from dashpot.codeflow.import_reader import ImportReader
from dashpot.codeflow.languages import language_of
from dashpot.codeflow.model import CodeMapError, Symbol
from dashpot.codeflow.reader import LinkReader
from dashpot.core.commands import CommandError, run_command
from dashpot.ui import mapped_checkout
from dashpot.ui.changes_view import ChangesView
from dashpot.ui.code_map import CodeMapView
from dashpot.ui.file_functions import FileFunctionsView
from dashpot.ui.function_map import FunctionMapView
from dashpot.ui.import_map import ImportMapView
from dashpot.ui.information_screen import InformationScreen
from dashpot.ui.map_app import MapApp
from dashpot.ui.map_strip import MapStrip
from dashpot.ui.picture_view import PictureView
from dashpot.ui.session_table import SessionTable
from dashpot.ui.worktree_table import WorktreeTable
from factories import agent_run, git
from helpers import gone, information_text, wait_until
from test_code_map_screen import Finder
from test_code_map_screen import Shown as Dashboard
from test_code_map_server import linked_worktree
from test_ui_code_map import Reads, Shown

# A map that is shown listens for the places that are sent to it.
pytestmark = pytest.mark.usefixtures("runtime_directory")

APP = "import lib\n\n\ndef main():\n    return lib.load()\n\n\ndef other():\n    pass\n"


def symbol(path: str, name: str, line: int) -> ChangedSymbol:
    return ChangedSymbol(
        Symbol(name, "function", Path(path), line, line + 1, line, 4), is_new=line == 1
    )


CHANGES = Changes(
    "x since main",
    (
        FileChanges(
            Path("app.py"), False, symbols=(symbol("app.py", "main", 4),), outside=True
        ),
        FileChanges(Path("lib.py"), False, outside=True),
        FileChanges(
            Path("test_app.py"), True, symbols=(symbol("test_app.py", "t", 1),)
        ),
    ),
)


class ChangeReads:
    """What reads the changes: a fake that can be held, can fail, and is counted."""

    def __init__(self) -> None:
        self.found: Changes | Exception = CHANGES
        self.count = 0
        self.instead: Callable[[Callable[[], bool]], None] | None = None
        self.may_start = threading.Event()

    def __call__(
        self, is_wanted: Callable[[], bool], tell: Callable[[int, int], None]
    ) -> Changes:
        assert self.may_start.wait(10)
        self.count += 1
        tell(3, 7)
        if self.instead is not None:
            self.instead(is_wanted)
        if isinstance(self.found, Exception):
            raise self.found
        return self.found


@pytest.fixture
def changes() -> ChangeReads:
    return ChangeReads()


@pytest.fixture
def server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> CodeServer:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    return CodeServer(tmp_path, monkeypatch)


@pytest.fixture
def reads() -> Reads:
    return Reads()


@asynccontextmanager
async def opened(
    root: Path,
    changes: ChangeReads,
    reads: Reads,
    *,
    app: str = APP,
    size: tuple[int, int] = (120, 34),
) -> AsyncGenerator[Shown]:
    (root / "app.py").write_text(app)
    whole = CodeMapView(
        root,
        ImportReader(reads),
        lambda path: LinkReader(root, language_of(path), timeout=10),
        changes=changes,
    )
    alone = MapApp(whole)
    async with alone.run_test(size=size) as pilot:
        # This app gives the keys to the first step a little after it mounts, which a
        # step that has given way by then would not get. The dashboard does so at once.
        await wait_until(lambda: alone.focused is whole.step.keys)
        changes.may_start.set()
        yield Shown(alone, pilot, whole)


@pytest.mark.asyncio
async def test_it_opens_on_what_changed_and_comes_back_to_it_as_it_was(
    tmp_path: Path, changes: ChangeReads, reads: Reads
) -> None:
    async with opened(tmp_path, changes, reads) as shown:
        await shown.at(ChangesView)
        assert "what changed in x since main" in shown.text
        assert shown.selected == "▾ app.py"
        assert shown.app.focused is shown.step.keys
        assert shown.strip["Path"] == "app.py"
        assert shown.strip["Change"] == "1 changed · code outside"
        await shown.press("down", "down", "down", "space", "down", "down")
        assert shown.selected == "  t"
        assert (shown.strip["Path"], shown.strip["Change"]) == (
            "test_app.py:1",
            "new function",
        )
        await shown.press("up", "up", "up", "up")
        assert shown.selected == "  main"
        before = shown.rows

        await shown.press("up", "enter")
        await shown.at(FileFunctionsView)
        assert shown.selected == "main"
        await shown.press("backspace")
        await shown.until(lambda: changes.count == 2)
        await shown.press("down")
        assert shown.rows == before

        # Every import is a key away, and Backspace comes back from there too.
        await shown.press("m")
        await shown.at(ImportMapView)
        await shown.press("backspace")
        await shown.at(ChangesView)
        assert shown.selected == "  main"
        await shown.press("backspace")
        assert "nothing to go back to; m shows every import" in shown.message
        await shown.press("i")
        await shown.at(ImportMapView)
        assert shown.selected == "app.py"
        assert reads.count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [(170, 48), (120, 40), (100, 30), (80, 24)])
async def test_nothing_that_is_said_changes_the_size_of_the_list(
    tmp_path: Path, changes: ChangeReads, reads: Reads, size: tuple[int, int]
) -> None:
    async with opened(tmp_path, changes, reads, size=size) as shown:
        await shown.at(ChangesView)
        before = shown.step.keys.region
        assert before.y == 1
        strip = shown.step.query_one(MapStrip)
        under = strip.region
        assert (under.y, under.height) == (size[1] - 4, 3)
        for key in ("down", "l", "v"):
            await shown.press(key)
            assert shown.step.keys.region == before
            assert strip.region == under
        shown.step.say("the tool said why " * 30, is_failure=True)
        await shown.rest()
        assert shown.title.endswith((" ?", "? has all of it"))
        assert shown.step.title.region.height == 1
        assert shown.step.keys.region == before


@pytest.mark.asyncio
async def test_all_that_was_said_under_the_changes_is_counted_and_in_full_on_one_key(
    tmp_path: Path, changes: ChangeReads, reads: Reads
) -> None:
    (one, *_) = CHANGES.files
    changes.found = found = Changes(
        "x since main",
        (replace(one, deleted=2),),
        deleted=(DeletedFile(Path("gone.py"), 1),),
        unread=((Path("bad.py"), "it is no text"),),
        others=(Path("a.toml"), Path("b.toml")),
        warnings=("git warned",),
    )
    async with opened(tmp_path, changes, reads, size=(200, 48)) as shown:
        await shown.at(ChangesView)
        strip = shown.strip
        assert strip["Path"] == one.path.as_posix()
        assert strip["Change"] == "1 changed, 2 deleted · code outside"
        assert strip["Left out"] == "3 names deleted + 2 more · ?"
        assert strip["In doubt"] == "1 file not compared"
        assert strip["Notes"] == "1 · press ?"
        said = (*not_listed(found), *not_compared(found), *found.warnings)
        assert len(said) == 5
        assert not any(line in shown.text for line in said)
        await shown.pilot.press("question_mark")
        told = information_text(await await_screen(shown.app, InformationScreen))
        for line in (*said, *how_compared(found)):
            assert line in told


@pytest.mark.asyncio
async def test_what_was_said_before_the_changes_were_asked_for_is_not_said_after(
    tmp_path: Path, changes: ChangeReads, reads: Reads
) -> None:
    async with opened(tmp_path, changes, reads) as shown:
        await shown.at(ChangesView)
        await shown.press("m")
        await shown.at(ImportMapView)
        shown.step.say("it is old")
        # Without a key of this map, as from a row of the dashboard.
        shown.whole.show_changes(changes)
        await shown.at(ChangesView)
        await shown.press("backspace")
        await shown.at(ImportMapView)
        assert shown.step.message is None


@pytest.mark.asyncio
async def test_what_the_list_leaves_out_or_could_not_tell_is_on_one_key(
    tmp_path: Path, changes: ChangeReads, reads: Reads
) -> None:
    changes.found = replace(
        CHANGES,
        unread=((Path("bad.py"), "it is no text"),),
        others=(Path("a.toml"),),
        warnings=("git warned",),
    )
    async with opened(tmp_path, changes, reads, size=(80, 24)) as shown:
        await shown.at(ChangesView)
        await shown.pilot.press("question_mark")
        screen = await await_screen(shown.app, InformationScreen)
        told = information_text(screen).splitlines()
        left, doubt, notes, marks = (
            told.index(one) for one in ("Left out", "In doubt", "Notes", "MARKS")
        )
        assert any("a.toml" in one for one in told[left:doubt])
        assert any("bad.py (it is no text)" in one for one in told[doubt:notes])
        assert "· git warned" in told[notes:marks]
        assert told[marks + 1].startswith("On the lists of")


@pytest.mark.asyncio
async def test_space_closes_what_holds_the_selection(
    tmp_path: Path, changes: ChangeReads, reads: Reads
) -> None:
    async with opened(tmp_path, changes, reads) as shown:
        await shown.at(ChangesView)
        await shown.press("down", "space")
        assert shown.selected == "▸ app.py"
        assert "changed function" not in shown.text
        await shown.press("down", "space")
        assert "no function, class or value is new or changed in it" in shown.message
        await shown.press("down", "v")
        assert "the tests are in no one place" in shown.message
        # Enter opens the tests, which no map of a file is of.
        await shown.press("enter")
        assert shown.selected == "▾ tests"
        await shown.press("down", "down", "v")
        assert "asked for test_app.py:1 in an editor" in shown.message
        await shown.press("pageup")
        assert shown.selected == "▸ app.py"
        await shown.press("pagedown", "pagedown")
        assert shown.selected == "  t"


@pytest.mark.asyncio
async def test_where_nothing_changed_every_import_is_shown_and_it_says_so(
    tmp_path: Path, changes: ChangeReads, reads: Reads
) -> None:
    changes.found = Changes("main, uncommitted only")
    async with opened(tmp_path, changes, reads) as shown:
        await shown.at(ImportMapView)
        assert shown.message.startswith(
            "nothing changed in main, uncommitted only; every import is shown instead"
        )
        assert shown.app.focused is shown.step.keys
        assert len(shown.whole._steps) == 1


@pytest.mark.asyncio
async def test_why_it_could_not_be_told_is_said_over_the_imports(
    tmp_path: Path, changes: ChangeReads, reads: Reads
) -> None:
    changes.found = CodeMapError("no [base]")
    async with opened(tmp_path, changes, reads) as shown:
        await shown.at(ImportMapView)
        assert shown.message.startswith("could not tell what changed: no [base]; every")
        # What was there stays where a later read fails.
        changes.found = CHANGES
        shown.whole.show_changes(changes)
        await shown.at(ChangesView)
        changes.found = CodeMapError("gone")
        await shown.press("r")
        await shown.until(lambda: "could not tell what changed: gone" in shown.message)
        assert shown.selected == "▾ app.py"
        # One that succeeds says no more of it.
        changes.found = CHANGES
        before = changes.count
        shown.whole.show_changes(changes)
        await shown.until(lambda: changes.count > before and "app.py" in shown.status)
        await shown.until(lambda: "reading" not in shown.message)
        assert "could not tell" not in shown.message
        # And once nothing is left, the map it was come to from is there again.
        changes.found = Changes("x")
        shown.whole.show_changes(changes)
        await shown.at(ImportMapView)
        assert len(shown.whole._steps) == 1
        assert reads.count == 1


@pytest.mark.asyncio
async def test_what_was_nothing_out_of_sight_is_not_said_of_a_later_list(
    tmp_path: Path, changes: ChangeReads, reads: Reads
) -> None:
    async with opened(tmp_path, changes, reads) as shown:
        await shown.at(ChangesView)
        may_answer = threading.Event()

        def waits(_: Callable[[], bool]) -> None:
            may_answer.wait(10)

        changes.instead = waits
        changes.found = Changes("x")
        left = shown.step
        assert isinstance(left, ChangesView)
        await shown.press("r")
        await shown.until(lambda: changes.count == 2)
        await shown.press("m")
        await shown.at(ImportMapView)
        may_answer.set()
        await wait_until(lambda: left._commands is None)
        changes.found = CHANGES
        await shown.press("backspace")
        await shown.until(lambda: shown.step is left and "reading" not in shown.message)
        assert "nothing changed" not in shown.message
        assert shown.strip["Change"] == "1 changed · code outside"


@pytest.mark.asyncio
async def test_backspace_gives_up_the_read_and_stops_what_it_runs(
    tmp_path: Path, changes: ChangeReads, reads: Reads
) -> None:
    started, stopped = threading.Event(), threading.Event()
    wanted: list[bool] = []

    def sleeps(is_wanted: Callable[[], bool]) -> None:
        started.set()
        try:
            run_command(["sleep", "60"], tmp_path, 60)
        except CommandError:
            wanted.append(is_wanted())
            stopped.set()
            raise

    changes.instead = sleeps
    async with opened(tmp_path, changes, reads) as shown:
        await wait_until(started.is_set)
        await shown.until(lambda: "3 of 7 files" in shown.message)
        assert "reading what changed…" in shown.message
        # No key does anything to a list that is not there.
        await shown.press("down", "pagedown", "enter", "space")
        assert isinstance(shown.step, ChangesView)
        await shown.press("backspace")
        await shown.at(ImportMapView)
        assert "no longer reading what changed" in shown.message
        assert stopped.wait(10)
        assert wanted == [False]


@pytest.mark.asyncio
async def test_a_place_that_was_sent_outlasts_a_list_of_nothing(
    tmp_path: Path, server: CodeServer, changes: ChangeReads, reads: Reads
) -> None:
    may_answer = threading.Event()

    def waits(_: Callable[[], bool]) -> None:
        may_answer.wait(10)

    changes.instead, changes.found = waits, Changes("x")
    async with opened(server.root, changes, reads, app=SERVED) as shown:
        await shown.until(lambda: changes.count == 1)
        server.behave("wait")
        shown.whole.go_to(Path("app.py"), 10)
        await wait_until(lambda: server.has_met, timeout=15)
        may_answer.set()
        await shown.at(ImportMapView)
        assert "about app.py:10…" in shown.message
        assert "nothing changed in x" in shown.message
        server.behave("")
        await shown.at(FunctionMapView)
        await shown.press("backspace")
        await shown.at(ImportMapView)
    server.assert_nothing_is_left()


@pytest.mark.asyncio
async def test_closing_the_map_stops_the_read(
    tmp_path: Path, changes: ChangeReads, reads: Reads
) -> None:
    started, stopped = threading.Event(), threading.Event()

    def sleeps(_: Callable[[], bool]) -> None:
        started.set()
        try:
            run_command(["sleep", "60"], tmp_path, 60)
        finally:
            stopped.set()

    changes.instead = sleeps
    async with opened(tmp_path, changes, reads):
        await wait_until(started.is_set)
    assert stopped.wait(10)


@pytest.mark.asyncio
async def test_changes_asked_for_again_go_on_as_they_were_over_what_was_opened(
    tmp_path: Path, changes: ChangeReads, reads: Reads
) -> None:
    async with opened(tmp_path, changes, reads) as shown:
        await shown.at(ChangesView)
        await shown.press("space", "enter")
        await shown.at(FileFunctionsView)
        file = shown.step
        shown.whole.show_changes(changes)
        await shown.at(ChangesView)
        assert shown.selected == "▸ app.py"
        await shown.press("backspace")
        assert shown.step is file


# --- From the dashboard ----------------------------------------------------------


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path.resolve() / "project"
    root.mkdir()
    (root / "app.py").write_text(APP)
    git(root, "init", "-q")
    git(root, "add", "-A")
    person = ("-c", "user.name=Test", "-c", "user.email=test@example.com")
    git(root, *person, "-c", "commit.gpgsign=false", "commit", "-q", "-m", "one")
    return root


@asynccontextmanager
async def dashboard(
    find: Finder, worktree: Path, *, project: str | None = None
) -> AsyncGenerator[Dashboard]:
    runs = (
        []
        if project is None
        else [
            agent_run("work:one", project, harness="codex", target_path=str(worktree))
        ]
    )
    snapshot = workspace_snapshot(issue("test/repo#1", "Issue"), runs=runs)
    app = dashboard_app(
        SequenceCollector(with_first_target(snapshot, path=str(worktree))),
        find_checkout=find,
    )
    async with app.run_test(size=(140, 45)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        yield Dashboard(app, pilot)


async def changes_shown(shown: Dashboard) -> None:
    await shown.until(
        lambda: (
            shown.is_shown
            and bool(shown.screen.query(CodeMapView))
            and isinstance(shown.map.step, ChangesView)
            and shown.map.step.selected_path is not None
        )
    )


@pytest.mark.asyncio
async def test_m_on_a_row_shows_what_changed_in_its_worktree(project: Path) -> None:
    (project / "app.py").write_text(APP.replace("pass", "return 1"))
    finder = Finder(project)
    async with dashboard(finder, project) as shown:
        shown.app.query_one(WorktreeTable).focus()
        footer = await footer_showing(shown.app, {"m", "d"})
        assert footer["m"] == "Map changes"
        await shown.pilot.press("m")
        await changes_shown(shown)
        # No other checkout was looked for on the way.
        assert finder.asked == [project]
        assert finder.reads[0].count == 0
        assert shown.map.step.keys.has_focus
        assert shown.strip["Change"] == "1 changed"

        # Once more, from the row: as it now is, over what was opened.
        await shown.press("enter")
        file = shown.map.step
        assert isinstance(file, FileFunctionsView)
        (project / "new.py").write_text("def fresh(): ...\n\n\ndef two(): ...\n")
        await shown.leave()
        await shown.pilot.press("m")
        await changes_shown(shown)
        assert finder.asked == [project]
        view = shown.map.step.keys
        assert isinstance(view, PictureView)
        assert "fresh" in "".join(view.render_line(row).text for row in range(20))
        await shown.press("backspace")
        assert shown.map.step is file


@pytest.mark.asyncio
async def test_m_on_an_unchanged_worktree_shows_the_imports(project: Path) -> None:
    async with dashboard(Finder(project), project) as shown:
        shown.app.query_one(WorktreeTable).focus()
        await shown.pilot.press("m")
        await shown.until(
            lambda: bool(shown.screen.query(CodeMapView)) and "nothing" in shown.message
        )
        assert isinstance(shown.map.step, ImportMapView)
        assert "uncommitted only; every import is shown instead" in shown.message


@pytest.mark.asyncio
async def test_what_is_left_of_a_removed_worktree_is_not_the_checkout_around_it(
    project: Path,
) -> None:
    (project / "app.py").write_text(APP + "\n\ndef more(): ...\n")
    left = project / "trees" / "gone"
    left.mkdir(parents=True)
    async with dashboard(Finder(project), left) as shown:
        # As the finder would find the checkout around it.
        await shown.screen.show_checkout(project)
        await shown.read()
        await shown.leave()
        shown.app.query_one(WorktreeTable).focus()
        await shown.pilot.press("m")
        await shown.until(lambda: shown.is_shown and "could not tell" in shown.message)
        assert "no Worktree is checked out at" in shown.message
        assert isinstance(shown.map.step, ImportMapView)


@pytest.mark.asyncio
@pytest.mark.parametrize("is_left", [True, False])
async def test_changes_of_the_checkout_around_a_removed_worktree_do_not_stay(
    project: Path, is_left: bool
) -> None:
    (project / "app.py").write_text(APP + "\n\ndef more(): ...\n")
    gone = project / "trees" / "gone"
    if is_left:
        gone.mkdir(parents=True)
    async with dashboard(Finder(project), gone) as shown:
        # As `m` on the row of the checkout around it does.
        shown.app.map_changes(project)
        await changes_shown(shown)
        await shown.leave()
        shown.app.query_one(WorktreeTable).focus()
        await shown.pilot.press("m")
        await shown.until(lambda: shown.is_shown and "could not tell" in shown.message)
        assert "no Worktree is checked out at" in shown.message
        assert isinstance(shown.map.step, ImportMapView)


@pytest.mark.asyncio
async def test_what_was_listed_of_a_worktree_stays_once_that_is_gone(
    project: Path,
) -> None:
    (project / "app.py").write_text(APP.replace("pass", "return 1"))
    async with dashboard(Finder(project), project) as shown:
        await changes_by_key(shown)
        changes = shown.map.step
        await shown.leave()
        project.rename(project.with_name("kept"))
        shown.app.query_one(WorktreeTable).focus()
        await shown.pilot.press("m")
        await shown.until(
            lambda: shown.is_shown and "the checkout is gone" in shown.message
        )
        assert shown.map.step is changes
        assert changes.selected_path == Path("app.py")
        await shown.press("down", "up")
        await shown.until(lambda: shown.strip["In doubt"] == "checkout is gone")


@pytest.mark.asyncio
async def test_a_worktree_that_is_gone_says_so(project: Path) -> None:
    finder = Finder(project)
    finder.problem = CodeMapError("the directory is gone")
    async with dashboard(finder, project) as shown:
        shown.app.query_one(WorktreeTable).focus()
        await shown.pilot.press("m")
        await shown.until(lambda: shown.is_shown and "is gone" in shown.said)
        finder.problem = None
        (project / "app.py").write_text("")
        await shown.pilot.press("r")
        # What was asked for is still what is shown.
        await changes_shown(shown)


@pytest.mark.asyncio
async def test_without_a_base_it_says_so_over_the_imports(project: Path) -> None:
    shutil.rmtree(project / ".git")
    git(project, "init", "-q")
    async with dashboard(Finder(project), project) as shown:
        shown.app.query_one(WorktreeTable).focus()
        await shown.pilot.press("m")
        await shown.until(
            lambda: bool(shown.screen.query(CodeMapView)) and "no com" in shown.message
        )
        assert "has no commits yet; every import is shown instead" in shown.message


@pytest.mark.asyncio
async def test_a_session_outside_the_project_has_no_worktree_to_map(
    project: Path,
) -> None:
    finder = Finder(project)
    async with dashboard(finder, project, project="project:elsewhere") as shown:
        shown.app.query_one(SessionTable).focus()
        await shown.pilot.press("m")
        await wait_until(lambda: bool(toasts(shown.app)))
        assert (
            "outside the Project, so there is no Worktree to map"
            in (toasts(shown.app)[-1])
        )
        assert finder.asked == []
        assert not shown.is_shown


async def changes_by_key(shown: Dashboard) -> None:
    """Press `m` on the Worktree's row, and wait for what changed there."""
    shown.app.query_one(WorktreeTable).focus()
    await shown.pilot.press("m")
    await changes_shown(shown)


@pytest.mark.asyncio
@pytest.mark.parametrize("is_changed", [True, False])
@pytest.mark.parametrize("is_mapped", [True, False])
async def test_what_m_shows_has_the_keys_after_the_terminal_was_left(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    is_changed: bool,
    is_mapped: bool,
) -> None:
    if is_changed:
        (project / "app.py").write_text(APP.replace("pass", "return 1"))
    may_answer = threading.Event()
    monkeypatch.setattr(
        mapped_checkout,
        "read_changes",
        lambda *args, **options: may_answer.wait(10) and read_changes(*args, **options),
    )
    async with dashboard(Finder(project), project) as shown:
        if is_mapped:
            # A file's list, which what is read then takes the place of.
            await shown.read()
            await shown.press("enter")
            await shown.until(lambda: isinstance(shown.map.step, FileFunctionsView))
            await shown.leave()
        shown.app.query_one(WorktreeTable).focus()
        await shown.pilot.press("m")
        await shown.until(
            lambda: (
                shown.is_shown
                and bool(shown.screen.query(CodeMapView))
                and isinstance(shown.map.step, ChangesView)
            )
        )
        shown.app.post_message(events.AppBlur())
        await shown.until(lambda: shown.app.focused is None)
        may_answer.set()
        said = "1 changed" if is_changed else "nothing changed"
        await shown.until(lambda: said in f"{shown.status} {shown.message}")
        step = shown.map.step
        assert isinstance(step, ChangesView if is_changed else ImportMapView)
        shown.app.post_message(events.AppFocus())
        await shown.until(lambda: shown.app.focused is step.keys)


@pytest.mark.asyncio
async def test_a_changed_function_is_gone_into_and_come_back_from(
    server: CodeServer,
) -> None:
    linked = linked_worktree(server)
    (linked / "app.py").write_text(SERVED.replace("    load()", "    return load()"))
    async with dashboard(Finder(server.root), linked) as shown:
        await changes_by_key(shown)
        await shown.press("down")
        changes = shown.map.step
        assert shown.strip["Change"] == "changed function"
        # The list itself asks no language server.
        assert server.starts == 0
        await shown.press("enter")
        await shown.until(lambda: isinstance(shown.map.step, FunctionMapView))
        assert server.starts == 1
        assert shown.map.step.selected_path == Path("app.py")
        await shown.press("backspace")
        assert shown.map.step is changes
        assert changes.keys.has_focus
        await shown.until(lambda: shown.strip["Change"] == "changed function")
    server.assert_nothing_is_left()


@pytest.mark.asyncio
async def test_a_place_sent_while_changes_are_shown_is_gone_into(
    server: CodeServer,
) -> None:
    linked = linked_worktree(server)
    (linked / "app.py").write_text(SERVED.replace("return 1", "return 2"))
    async with dashboard(Finder(server.root), linked) as shown:

        async def send(line: int) -> None:
            assert await shown.app.off_loop(
                lambda: send_place(linked, Path("app.py"), line)
            )

        await changes_by_key(shown)
        changes = shown.map.step
        await wait_until(lambda: shown.screen._listener is not None)
        await send(4)
        await shown.until(lambda: isinstance(shown.map.step, FunctionMapView))
        await shown.press("backspace")
        assert shown.map.step is changes

        # From another Peer Screen too, over the changes that the map was left at.
        await shown.leave()
        await send(9)
        await shown.until(
            lambda: shown.is_shown and isinstance(shown.map.step, FunctionMapView)
        )
        # And `m` on the row comes after it, as the last thing asked for.
        await shown.leave()
        await changes_by_key(shown)
        await shown.press("backspace")
        assert isinstance(shown.map.step, FunctionMapView)
        await shown.press("backspace")
        assert shown.map.step is changes
    server.assert_nothing_is_left()


@pytest.mark.asyncio
async def test_a_place_sent_after_m_is_gone_into_though_no_changes_were_shown_yet(
    server: CodeServer,
) -> None:
    async with dashboard(Finder(server.root), server.root) as shown:
        await shown.read()
        await wait_until(lambda: shown.screen._listener is not None)
        imports = shown.map.step
        await shown.leave()
        # As `m` does where another screen's key comes before the map is shown.
        await shown.screen.show_changes(server.root)
        assert await shown.app.off_loop(
            lambda: send_place(server.root, Path("app.py"), 4)
        )
        await shown.until(lambda: isinstance(shown.map.step, FunctionMapView))
        await shown.press("backspace")
        assert shown.map.step is imports
    server.assert_nothing_is_left()


@pytest.mark.asyncio
async def test_m_on_another_worktrees_row_ends_the_former_server_first(
    server: CodeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    linked = linked_worktree(server)
    (linked / "app.py").write_text(SERVED.replace("return 1", "return 2"))
    finder = Finder(server.root)
    may_end = threading.Event()
    async with dashboard(finder, linked) as shown:
        await shown.read()
        shown.map.go_to(Path("app.py"), 4)
        await shown.until(lambda: isinstance(shown.map.step, FunctionMapView))
        former, running = shown.map, set(server.pids)
        close = former.close

        def slowly() -> None:
            assert may_end.wait(10)
            close()

        monkeypatch.setattr(former, "close", slowly)
        await shown.leave()
        shown.app.query_one(WorktreeTable).focus()
        # The pilot returns from a key only once the former map has been removed.
        pressing = asyncio.create_task(shown.pilot.press("m"))
        await wait_until(lambda: shown.screen._former is former)
        await asyncio.sleep(0.3)
        assert finder.asked == [None]
        may_end.set()
        await pressing
        await changes_shown(shown)
        assert shown.map.root == linked
        assert all(gone(one) for one in running)
        assert server.starts == 1
        await shown.press("down", "enter")
        await shown.until(lambda: isinstance(shown.map.step, FunctionMapView))
        assert server.starts == 2
    server.assert_nothing_is_left()
