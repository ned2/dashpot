"""How a map that stays open reads its links, and what becomes of its server."""

from __future__ import annotations

from collections.abc import Collection, Generator, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

import pytest

from code_server import APP, LIB, CodeServer, wait_for
from dashpot.codeflow import checkout, reader
from dashpot.codeflow.language import Language
from dashpot.codeflow.model import CodeMapError, FunctionMap
from dashpot.codeflow.programs import Choice
from dashpot.codeflow.python.language import Python
from dashpot.codeflow.reader import LinkReader, PutOffError


@pytest.fixture
def server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> CodeServer:
    return CodeServer(tmp_path.resolve(), monkeypatch)


@pytest.fixture
def links(server: CodeServer) -> Generator[LinkReader]:
    found = server.reader()
    yield found
    found.close()


@pytest.fixture
def threads() -> Generator[ThreadPoolExecutor]:
    with ThreadPoolExecutor() as pool:
        yield pool


def ends(found: FunctionMap) -> tuple[list[str], list[str]]:
    """The names of what uses the Focus, and of what it uses."""
    return (
        [one.source.name for one in found.incoming],
        [one.target.name for one in found.outgoing],
    )


def test_one_server_answers_for_every_map(
    server: CodeServer, links: LinkReader
) -> None:
    start = links.at(Path("app.py"), 10)

    assert ends(start) == (["main"], ["load"])
    load = links.of(start.outgoing[0].target)
    assert ends(load) == (["start", "parse"], ["parse"])
    asked = len(server.questions)
    assert links.of(load.focus) is load
    assert links.ahead_of(start.focus) is start
    assert len(server.questions) == asked
    assert (server.starts, links.changes) == (1, 0)

    links.close()
    server.assert_nothing_is_left()
    with pytest.raises(CodeMapError, match="the map was closed"):
        links.of(load.focus)
    assert server.starts == 1


def test_every_server_is_started_with_what_keeps_it_from_running_others(
    server: CodeServer, links: LinkReader, monkeypatch: pytest.MonkeyPatch
) -> None:
    # What a person has set for themselves does not undo it.
    monkeypatch.setenv("TY_UV", "on")

    start = links.at(Path("app.py"), 10)
    server.write("more.py", "")
    links.of(start.focus)

    kept = {"TY_UV": "off", "options": {"untrustedWorkspace": True}}
    assert server.started_with == [kept, kept]


def test_trust_is_looked_at_again_each_time_a_server_starts(
    server: CodeServer, links: LinkReader
) -> None:
    own = server.give_project(is_trusted=True)
    others = server.program
    started: list[str] = []
    for program, name in ((own, "own"), (others, "person's")):
        # Each says which it is before it is the server it was.
        text = program.read_text()
        first, rest = text.split("\n", 1)
        said = (
            f"open({str(server.root.parent / 'which')!r}, 'a').write({name!r} + '\\n')"
        )
        program.write_text(f"{first}\n{said}\n{rest}")

    def read() -> FunctionMap:
        # Any edit ends the server, so that the next read starts one.
        server.write("more.py", "#" * len(started))
        found = links.at(Path("app.py"), 10)
        started[:] = (server.root.parent / "which").read_text().split("\n")[:-1]
        return found

    assert read().checked.passed_over is None
    server.trust(False)
    passed_over = read().checked.passed_over
    assert passed_over is not None
    assert passed_over.programs == (".venv/bin/ty",)
    assert passed_over.reason == "you said not to trust it"
    server.trust(True)
    assert read().checked.passed_over is None
    assert started == ["own", "person's", "own"]

    server.trust(None)
    others.unlink()
    with pytest.raises(CodeMapError, match="dashpot trust add"):
        read()
    assert server.starts == 3


def test_a_server_is_given_no_place_of_a_checkout_that_is_not_trusted(
    server: CodeServer, links: LinkReader, monkeypatch: pytest.MonkeyPatch
) -> None:
    own = str(server.give_project(is_trusted=False).parent)
    monkeypatch.setenv("PATH", own, prepend=":")

    links.at(Path("app.py"), 10)
    server.trust(True)
    server.write("more.py", "")
    links.at(Path("app.py"), 10)

    untrusted, trusted = server.search_paths
    assert str(server.program.parent) in untrusted
    assert own not in untrusted
    assert own in trusted


def test_the_server_that_was_chosen_is_named_and_set_up_as_itself(
    server: CodeServer, links: LinkReader, monkeypatch: pytest.MonkeyPatch
) -> None:
    own = server.give_project(is_trusted=True)
    own.rename(own.with_name("basedpyright-langserver"))
    server.program.rename(server.root.parent / "ty")
    set_up: list[str] = []
    usual = Python.settings

    def settings(
        self: Python, server: str, directories: Collection[Path]
    ) -> Mapping[str, object]:
        set_up.append(server)
        return usual(self, server, directories)

    monkeypatch.setattr(Python, "settings", settings)
    assert links.server_name == "ty"
    links.check(Path("app.py"), 10, server.choose)
    assert links.server_name == "basedpyright"

    # A reader that was not asked first learns of it as it starts one.
    other = server.reader()
    try:
        assert ends(other.at(Path("app.py"), 10))[1] == ["load"]
        assert (other.server_name, set_up) == ("basedpyright", ["basedpyright"])
    finally:
        other.close()


def test_a_changed_file_is_read_again_and_its_symbols_found_where_they_moved(
    server: CodeServer, links: LinkReader
) -> None:
    start = links.at(Path("app.py"), 10)
    server.write("app.py", "import os\n" + APP.replace("    load()", "    save()"))

    found = links.of(start.focus)

    assert ends(found) == (["main"], ["save"])
    assert found.focus.name_line == start.focus.name_line + 1
    assert (server.starts, links.changes) == (2, 1)

    # So is one that is new, and so are the project's settings.
    server.write("more.py", "def more():\n    start()\n")
    assert ends(links.of(start.focus))[0] == ["main", "more"]
    server.write(
        "pyproject.toml", "[tool.pytest.ini_options]\ntestpaths = ['checks']\n"
    )
    links.of(start.focus)
    assert links.changes == 3

    server.write("app.py", "")
    with pytest.raises(CodeMapError, match=r"start is no longer in app\.py"):
        links.of(start.focus)


def test_a_file_that_git_ignores_is_read_where_it_is_asked_about(
    server: CodeServer, links: LinkReader
) -> None:
    server.write(".gitignore", "made.py\n")
    server.write("made.py", "def made():\n    save()\n")

    made = links.at(Path("made.py"), 1)
    save = links.of(made.outgoing[0].target)

    assert ends(save) == (["main", "made"], [])
    server.write("made.py", "def made():\n    load()\n")
    assert ends(links.of(made.focus))[1] == ["load"]


@pytest.mark.parametrize(
    ("place", "said"),
    [
        (("app.py", 2), r"no function, class or value at app\.py:2"),
        (("gone.py", 1), r"gone\.py"),
    ],
)
def test_a_place_with_no_map_is_refused_before_a_server_starts(
    server: CodeServer, links: LinkReader, place: tuple[str, int], said: str
) -> None:
    path, line = Path(place[0]), place[1]
    asked: list[Language] = []

    def choose(language: Language) -> Choice:
        asked.append(language)
        return server.choose(language)

    with pytest.raises(CodeMapError, match=said):
        links.check(path, line, choose)
    # No one is asked about trust for a place that has no map.
    assert not asked
    with pytest.raises(CodeMapError, match=said):
        links.at(path, line)

    links.check(Path("app.py"), 4, choose)
    server.program.unlink()
    with pytest.raises(CodeMapError, match="no ty or basedpyright was found"):
        links.check(Path("app.py"), 4, choose)
    assert server.starts == 0


@pytest.mark.parametrize(
    ("mode", "said"),
    [
        ("die load", "ty stopped before answering"),
        ("silent load", "ty did not answer .* within 1s"),
        ("die initialize", "ty stopped before answering initialize"),
    ],
)
def test_a_server_that_fails_is_replaced_at_the_next_read(
    server: CodeServer, mode: str, said: str
) -> None:
    links = server.reader(timeout=1)
    server.behave(mode)
    with pytest.raises(CodeMapError, match=said):
        links.at(Path("app.py"), 10)
    server.assert_nothing_is_left()

    server.behave("")
    assert ends(links.at(Path("app.py"), 10)) == (["main"], ["load"])
    # No file changed, so what was read before still holds.
    assert (server.starts, links.changes) == (2, 0)
    links.close()
    server.assert_nothing_is_left()


@pytest.mark.parametrize("mode", ["silent load", "silent initialize"])
def test_closing_ends_a_read_that_waits_for_an_answer(
    server: CodeServer, threads: ThreadPoolExecutor, mode: str
) -> None:
    links = server.reader(timeout=60)
    server.behave(mode)
    waiting = threads.submit(links.at, Path("app.py"), 10)
    wait_for(lambda: server.has_met, "it was never asked")

    links.close()

    with pytest.raises(CodeMapError, match="ty stopped before answering"):
        waiting.result(timeout=10)
    server.assert_nothing_is_left()
    # Closing it again does nothing.
    links.close()


def met(server: CodeServer, waiting: Future[FunctionMap]) -> None:
    wait_for(lambda: server.has_met or waiting.done(), "it was never asked")


@pytest.mark.parametrize("is_ahead", [True, False])
def test_a_read_gives_way_to_a_later_one(
    server: CodeServer, links: LinkReader, threads: ThreadPoolExecutor, is_ahead: bool
) -> None:
    start = links.at(Path("app.py"), 10)
    load = start.outgoing[0].target
    server.behave("wait load")
    first = threads.submit(links.ahead_of if is_ahead else links.of, load)
    met(server, first)

    later = threads.submit(links.at, Path("app.py"), 14)
    wait_for(lambda: links._asked == (2 if is_ahead else 3), "it was never asked for")
    server.behave("")

    with pytest.raises(PutOffError, match="something else was asked for"):
        first.result(timeout=10)
    assert later.result(timeout=10).focus.name == "unused"
    assert server.starts == 1


def test_a_read_stuck_on_one_answer_does_not_hold_up_a_later_one(
    server: CodeServer,
    links: LinkReader,
    threads: ThreadPoolExecutor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(reader, "_PATIENCE", 0.1)
    start = links.at(Path("app.py"), 10)
    server.behave("silent parse")
    first = threads.submit(links.ahead_of, start.outgoing[0].target)
    met(server, first)

    found = links.at(Path("app.py"), 14)

    assert found.focus.name == "unused"
    with pytest.raises(PutOffError):
        first.result(timeout=10)
    assert server.starts == 2


def test_a_read_that_is_out_of_date_leaves_the_server_to_the_later_one(
    server: CodeServer,
    links: LinkReader,
    threads: ThreadPoolExecutor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(reader, "_PATIENCE", 0.5)
    start = links.at(Path("app.py"), 10)
    server.behave("wait load")
    first = threads.submit(links.ahead_of, start.outgoing[0].target)
    met(server, first)
    waiting = threads.submit(links.at, Path("app.py"), 14)
    wait_for(lambda: links._asked == 2, "it was never asked for")
    links.give_up()

    with pytest.raises(PutOffError, match="something else was asked for"):
        waiting.result(timeout=10)
    # It did not stop what somebody else is waiting for.
    assert not first.done()
    server.behave("")
    with pytest.raises(PutOffError):
        first.result(timeout=10)
    assert links.of(start.focus) is start
    assert server.starts == 1


def test_what_was_given_up_stops_before_its_next_question(
    server: CodeServer, links: LinkReader, threads: ThreadPoolExecutor
) -> None:
    server.behave("wait start")
    waiting = threads.submit(links.at, Path("app.py"), 10)
    met(server, waiting)

    links.give_up()
    server.behave("")

    with pytest.raises(PutOffError):
        waiting.result(timeout=10)


@pytest.mark.parametrize("is_ahead", [True, False])
def test_links_of_two_states_of_the_files_are_never_mixed(
    server: CodeServer, links: LinkReader, threads: ThreadPoolExecutor, is_ahead: bool
) -> None:
    start = links.at(Path("app.py"), 10)
    load = start.outgoing[0].target
    server.behave("wait parse")
    waiting = threads.submit(links.ahead_of if is_ahead else links.of, load)
    met(server, waiting)

    server.write("lib.py", LIB.replace("    parse()", "    save()"))
    server.behave("")

    if is_ahead:
        with pytest.raises(PutOffError, match="files of the checkout changed"):
            waiting.result(timeout=10)
    else:
        assert ends(waiting.result(timeout=10))[1] == ["save"]
        assert links.changes == 1


def test_files_that_keep_changing_are_told_of(
    server: CodeServer, links: LinkReader, monkeypatch: pytest.MonkeyPatch
) -> None:
    read = reader.links_around

    def edited_meanwhile(*asked: object) -> FunctionMap:
        found = read(*asked)  # ty: ignore[invalid-argument-type]  # As it is called.
        server.write("lib.py", (server.root / "lib.py").read_text() + "\n")
        return found

    monkeypatch.setattr(reader, "links_around", edited_meanwhile)

    with pytest.raises(CodeMapError, match="files of the checkout changed while"):
        links.at(Path("app.py"), 10)
    assert server.starts == 3


def test_what_is_kept_in_memory_has_a_limit(
    server: CodeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(reader, "MAX_MAPS", 2)
    monkeypatch.setattr(checkout, "MAX_SOURCES", 1)
    links = server.reader()
    start = links.at(Path("app.py"), 10)
    main = links.of(start.incoming[0].source)
    # Asked for again, it is the one kept when a third comes.
    assert links.of(start.focus) is start
    links.at(Path("app.py"), 14)

    assert links._held is not None
    assert [one.name for one in links._held.maps] == ["start", "unused"]
    assert links._held.checkout._parsed.cache_info().currsize == 1
    assert links.of(main.focus) == main
    links.close()
