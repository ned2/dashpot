"""The imports ``dashpot map`` draws, read by the real ruff in the dev group."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from dashpot.cli import main
from dashpot.codeflow import imports
from dashpot.codeflow.import_map import FileImport, ImportMap
from dashpot.codeflow.imports import read_import_lines, read_import_map
from dashpot.codeflow.model import CodeMapError
from dashpot.codeflow.python import imports as python_imports
from dashpot.codeflow.python.tests_setting import configured_path, configured_tests
from factories import git

type Checkout = Callable[..., Path]

GUESSED = "where imports start is guessed"


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Checkout:
    """Makes a Repository of the files it is given, with the dev group's ruff on ``PATH``."""
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent), prepend=":")
    root = tmp_path.resolve() / "project"

    def make(files: dict[str, str | bytes]) -> Path:
        for name, text in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            held = text if isinstance(text, bytes) else text.encode()
            (root / name).write_bytes(held)
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        return root

    return make


def read(root: Path) -> ImportMap:
    return read_import_map(root, timeout=30)


def links(found: ImportMap) -> dict[str, list[str]]:
    """What each file that imports anything imports."""
    return {
        one.as_posix(): sorted(to.as_posix() for to in imported)
        for one, imported in found.imports.files.items()
        if imported
    }


def test_imports_are_followed_from_every_kind_of_directory(checkout: Checkout) -> None:
    root = checkout(
        {
            "src/app/__init__.py": "",
            "src/app/core.py": "def go():\n    from . import util\n",
            "src/app/util.py": "",
            "scripts/tool.py": "import other\nfrom scripts import third\n",
            "scripts/other.py": "",
            "scripts/third.py": "from .other import z\n",
            "tests/conftest.py": "",
            "tests/helpers.py": "",
            "tests/sub/test_b.py": "import helpers\nfrom app.core import go\n",
            "libs/one/pyproject.toml": "",
            "libs/one/src/one/__init__.py": "",
            "libs/two/src/two/__init__.py": "from typing import Any\nimport one\n",
            "we*[i]rd/a.py": "import b_odd\n",
            "we*[i]rd/b_odd.py": "",
        }
    )

    found = read(root)

    assert links(found) == {
        "src/app/core.py": ["src/app/util.py"],
        "scripts/tool.py": ["scripts/other.py", "scripts/third.py"],
        "scripts/third.py": ["scripts/other.py"],
        "tests/sub/test_b.py": ["src/app/core.py", "tests/helpers.py"],
        "libs/two/src/two/__init__.py": ["libs/one/src/one/__init__.py"],
        "we*[i]rd/a.py": ["we*[i]rd/b_odd.py"],
    }
    assert found.tests == {
        Path("tests/conftest.py"),
        Path("tests/helpers.py"),
        Path("tests/sub/test_b.py"),
    }
    assert not found.imports.unread
    (installed, guess) = found.imports.notes
    assert installed.endswith(
        ": libs/one/src/one/__init__.py by libs/two/src/two/__init__.py"
    )
    assert guess.startswith(GUESSED)


def test_a_loose_file_is_no_import_of_a_library_by_its_name(checkout: Checkout) -> None:
    root = checkout(
        {
            "examples/logging.py": "",
            "examples/requests.py": "",
            "examples/run.py": "import logging, requests\n",
            "src/app/__init__.py": "",
            "src/app/core.py": "import logging\nimport requests\n",
            "src/app/named.py": "from examples.logging import a\nimport logging\n",
        }
    )

    found = read(root)

    # Python looks beside a script, so ``run`` does import both.
    assert links(found) == {
        "examples/run.py": ["examples/logging.py", "examples/requests.py"],
        "src/app/named.py": ["examples/logging.py"],
    }
    # The standard library's name needs no doubt, and the other is told of.
    (passed_over, _) = found.imports.notes
    assert passed_over.startswith("not drawn as imported")
    assert passed_over.endswith(": examples/requests.py")


def test_the_root_and_src_count_for_every_file(checkout: Checkout) -> None:
    root = checkout(
        {
            "settings.py": "",
            "logging.py": "",
            "src/wiring.py": "",
            "src/app/__init__.py": "",
            "src/app/core.py": "import logging, settings, wiring\n",
            "main.py": "import logging\n",
        }
    )

    found = read(root)

    assert links(found) == {
        "src/app/core.py": ["settings.py", "src/wiring.py"],
        "main.py": ["logging.py"],
    }
    assert len(found.imports.notes) == 1


def test_a_directory_named_as_a_library_is_found_from_above_it_alone(
    checkout: Checkout,
) -> None:
    root = checkout(
        {
            "tests/requests/adapters.py": "",
            "tests/json/decoder.py": "",
            "tests/test_a.py": "import requests.adapters\nimport json.decoder\n",
            "src/app/__init__.py": "",
            "src/app/core.py": "from requests.adapters import A\n",
            "src/app/odd.py": "import sys\nsys.path\nimport requests.adapters\n",
            "services/a/lib/x.py": "",
            "services/a/app/main.py": "from lib.x import y\n",
        }
    )

    found = read(root)

    assert links(found) == {
        "tests/test_a.py": ["tests/requests/adapters.py"],
        "src/app/odd.py": ["tests/requests/adapters.py"],
        "services/a/app/main.py": ["services/a/lib/x.py"],
    }
    assert found.imports.notes[0].endswith(": tests/requests/adapters.py")


def test_a_src_that_is_a_package_does_not_hide_the_standard_library(
    checkout: Checkout,
) -> None:
    root = checkout(
        {
            "src/__init__.py": "",
            "src/logging.py": "",
            "src/util.py": "",
            "src/a.py": "import logging\nimport util\n",
            "src/b.py": "from . import logging\n",
            "src/c.py": "import src.logging\n",
        }
    )

    found = read(root)

    assert links(found) == {
        "src/a.py": ["src/util.py"],
        "src/b.py": ["src/logging.py"],
        "src/c.py": ["src/logging.py"],
    }
    assert len(found.imports.notes) == 1


@pytest.mark.parametrize("built", [True, False])
@pytest.mark.parametrize("place", ["app", "src/app"])
def test_each_project_of_a_checkout_has_its_own_package(
    checkout: Checkout, place: str, built: bool
) -> None:
    files: dict[str, str | bytes] = {}
    for one in ("s/a", "s/b"):
        files |= {f"{one}/pyproject.toml": ""} if built else {}
        files |= {
            f"{one}/{place}/__init__.py": "",
            f"{one}/{place}/models.py": "",
            f"{one}/scripts/run.py": "import app.models\n",
            # A script of the name hides neither from a file elsewhere.
            f"{one}/tests/app.py": "",
            f"{one}/tests/unit/test_n.py": "from app.models import A\n",
        }

    found = read(checkout(files))

    assert links(found) == {
        f"{one}/{user}": [f"{one}/{place}/models.py"]
        for one in ("s/a", "s/b")
        for user in ("tests/unit/test_n.py", "scripts/run.py")
    }
    # Where the project can install it too, nothing else need be supposed.
    assert len(found.imports.notes) == (1 if built else 2)


def test_a_package_in_a_directory_that_is_none_is_found_by_its_whole_name(
    checkout: Checkout,
) -> None:
    root = checkout(
        {
            "libs/one/pyproject.toml": "",
            "libs/one/src/ns/one/__init__.py": "",
            "libs/one/src/ns/one/m.py": "",
            "libs/one/tests/t.py": "import ns.one.m\n",
            "libs/two/src/two/__init__.py": "",
            "libs/two/src/two/c.py": "import ns.one.m\n",
        }
    )

    found = read(root)

    assert links(found) == {"libs/one/tests/t.py": ["libs/one/src/ns/one/m.py"]}
    (passed_over, supposed, _) = found.imports.notes
    assert passed_over.endswith(": libs/one/src/ns/one/m.py")
    assert supposed.endswith(": libs/one/src/ns/one/m.py by libs/one/tests/t.py")
    for one in found.imports.doubts.values():
        assert all("drawn" in said or "taken" in said for said in one)
    assert set(found.imports.doubts) == {
        Path("libs/one/src/ns/one/m.py"),
        Path("libs/one/tests/t.py"),
    }


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        # The standard library has the whole of ``json``, whatever is beside the file.
        ({"json/b.py": "", "json/x.py": "import json.b\n"}, {}),
        # A file or a package found sooner hides the directory of its name.
        (
            {"src/a.py": "", "a/b.py": "", "a/x.py": "import a.b\n"},
            {"a/x.py": ["src/a.py"]},
        ),
        (
            {"src/b/__init__.py": "", "b/a.py": "", "b/x.py": "import b.a\n"},
            {"b/x.py": ["src/b/__init__.py"]},
        ),
    ],
)
def test_a_neighbour_is_not_imported_by_a_name_that_leads_elsewhere(
    checkout: Checkout, files: dict[str, str | bytes], expected: dict[str, list[str]]
) -> None:
    assert links(read(checkout(files))) == expected


def test_the_first_of_two_directories_with_a_module_is_imported(
    checkout: Checkout,
) -> None:
    root = checkout(
        {
            "a/x.py": "",
            "tests/a/x.py": "",
            "tests/a/util.py": "import a.x\n",
        }
    )

    assert links(read(root)) == {"tests/a/util.py": ["a/x.py"]}


def test_an_import_that_depends_on_how_a_file_is_run_is_told_of(
    checkout: Checkout,
) -> None:
    root = checkout(
        {
            "b/a/x.py": "",
            "b/a/run.py": "import a.x\n",
            "lib/far.py": "",
            "src/odd.py": "import sys\nsys.path.append('lib')\nimport far\n",
        }
    )

    found = read(root)

    assert links(found) == {"b/a/run.py": ["b/a/x.py"], "src/odd.py": ["lib/far.py"]}
    (supposed, _) = found.imports.notes
    assert supposed.startswith("drawn as imported, though")
    assert supposed.endswith(": b/a/x.py by b/a/run.py, lib/far.py by src/odd.py")
    # Each file at either end of such a link has it said of itself.
    doubts = found.imports.doubts
    assert set(doubts) == {
        Path(one) for one in ("b/a/x.py", "b/a/run.py", "lib/far.py", "src/odd.py")
    }
    (imports,), (imported,) = doubts[Path("src/odd.py")], doubts[Path("lib/far.py")]
    assert imports.startswith("it is taken to import lib/far.py: Python finds it only")
    assert imported.startswith("src/odd.py is taken to import it: Python finds it only")


def test_a_package_is_imported_from_afar_where_a_project_installs_it(
    checkout: Checkout,
) -> None:
    root = checkout(
        {
            "libs/one/setup.py": "",
            "libs/one/one/__init__.py": "",
            "tests/stubs/requests/__init__.py": "",
            "src/app/__init__.py": "",
            "src/app/core.py": "import one, requests\n",
        }
    )

    found = read(root)

    assert links(found) == {"src/app/core.py": ["libs/one/one/__init__.py"]}
    (passed_over, installed, _) = found.imports.notes
    assert passed_over.endswith(": tests/stubs/requests/__init__.py")
    assert installed.endswith(": libs/one/one/__init__.py by src/app/core.py")


def test_no_package_is_chosen_of_several_that_projects_install(
    checkout: Checkout,
) -> None:
    root = checkout(
        {
            "s/a/pyproject.toml": "",
            "s/a/app/__init__.py": "",
            "s/a/app/models.py": "",
            "s/b/setup.cfg": "",
            "s/b/src/app/__init__.py": "",
            "s/b/src/app/models.py": "",
            "s/one/setup.py": "",
            "s/one/one/__init__.py": "",
            "scripts/run.py": "import app.models\nimport s.one.one\nimport one.one\n",
            "scripts/odd.py": "import sys\nsys.path\nimport app.models\n",
        }
    )

    found = read(root)

    # ``one.one`` is no name of the package, as its project is not one itself.
    assert links(found) == {"scripts/run.py": ["s/one/one/__init__.py"]}
    assert found.imports.notes[0].endswith(": s/a/app/models.py, s/b/src/app/models.py")


def test_a_file_beside_an_installed_package_is_only_supposed(
    checkout: Checkout,
) -> None:
    root = checkout(
        {
            "libs/one/pyproject.toml": "",
            "libs/one/x.py": "",
            "libs/one/one/__init__.py": "",
            "libs/one/one/x.py": "",
            "libs/two/tests/t.py": "import one.x\n",
        }
    )

    found = read(root)

    # Run from ``libs``, Python finds this one, and the package's if it is installed.
    assert links(found) == {"libs/two/tests/t.py": ["libs/one/x.py"]}
    (supposed, _) = found.imports.notes
    assert supposed.endswith(": libs/one/x.py by libs/two/tests/t.py")


def test_a_named_import_can_be_passed_over_by_one_file_alone(
    checkout: Checkout,
) -> None:
    root = checkout(
        {
            "app/pyproject.toml": "",
            "app/__init__.py": "",
            "app/requests.py": "",
            "app/core.py": "import requests\nfrom app.requests import x\n",
        }
    )

    found = read(root)

    assert links(found) == {"app/core.py": ["app/requests.py"]}
    assert len(found.imports.notes) == 1


def test_many_doubtful_imports_are_counted(checkout: Checkout) -> None:
    root = checkout(
        {f"s/p{one}/lib/x.py": "" for one in range(25)}
        | {
            f"s/p{one}/run/r{two}.py": "import lib.x\n"
            for one in range(25)
            for two in range(2)
        }
    )

    (supposed, _) = read(root).imports.notes

    assert ": s/p0/lib/x.py by 2 files, " in supposed
    assert supposed.endswith(" by 2 files and 5 more")
    assert supposed.count(" by ") == 20


def test_a_file_can_import_two_of_one_name(checkout: Checkout) -> None:
    root = checkout(
        {
            "a/b/requests.py": "",
            "a/c/requests.py": "",
            "a/c/run.py": "import requests\nfrom ..b import requests as r\n",
        }
    )

    assert links(read(root)) == {
        "a/c/run.py": ["a/b/requests.py", "a/c/requests.py"],
    }


def test_no_import_starts_in_a_package_with_a_directory_that_is_none(
    checkout: Checkout,
) -> None:
    root = checkout(
        {
            "b/__init__.py": "",
            "b/json.py": "",
            "b/util.py": "",
            "b/data/x.py": "",
            "src/use.py": "import json, util\n",
        }
    )

    found = read(root)

    assert links(found) == {}
    assert len(found.imports.notes) == 1


def test_no_import_starts_in_a_package_with_a_project_file(checkout: Checkout) -> None:
    root = checkout(
        {
            "app/pyproject.toml": "",
            "app/__init__.py": "",
            "app/requests.py": "",
            "app/json.py": "",
            "app/core.py": "import json, requests\n",
            "app/both.py": "import requests\nimport app.requests\n",
            "app/sub/__init__.py": "",
            "app/sub/far.py": "import requests\nfrom app import json\n",
        }
    )

    found = read(root)

    assert links(found) == {
        "app/both.py": ["app/requests.py"],
        "app/sub/far.py": ["app/json.py"],
    }
    (passed_over, _) = found.imports.notes
    assert passed_over.endswith(": app/requests.py")


def test_a_library_can_have_the_name_of_a_file_imported_beside_it(
    checkout: Checkout,
) -> None:
    root = checkout(
        {
            "a/b/requests.py": "",
            "a/c/run.py": "import requests\nfrom ..b import requests as r\n",
        }
    )

    found = read(root)

    assert links(found) == {"a/c/run.py": ["a/b/requests.py"]}
    assert len(found.imports.notes) == 1


def test_a_name_is_known_in_any_of_its_forms(checkout: Checkout) -> None:
    root = checkout(
        {
            "tools/file.py": "",
            "src/app/__init__.py": "",
            "src/app/core.py": "import \ufb01le\n",
        }
    )

    assert links(read(root)) == {}


def test_a_file_beside_one_in_a_package_is_not_an_absolute_import(
    checkout: Checkout,
) -> None:
    root = checkout(
        {
            "examples/requests.py": "",
            "src/app/__init__.py": "",
            "src/app/requests.py": "import requests\n",
            "src/app/core.py": "import requests\n",
        }
    )

    found = read(root)

    assert links(found) == {}
    assert found.imports.notes[0].endswith(": examples/requests.py")


def test_a_loose_script_above_a_file_is_not_found(checkout: Checkout) -> None:
    root = checkout({"a/run.py": "", "a/b/x.py": "import run\nfrom run import y\n"})

    found = read(root)

    assert links(found) == {}
    assert found.imports.notes[0].endswith(": a/run.py")


def test_pytests_path_counts_for_other_files_too(checkout: Checkout) -> None:
    root = checkout(
        {
            "pytest.ini": "[pytest]\npythonpath = lib\n",
            "lib/foo.py": "",
            "x/y.py": "import foo\n",
        }
    )

    assert links(read(root)) == {"x/y.py": ["lib/foo.py"]}


def test_a_part_of_a_package_is_not_taken_for_its_own_name(checkout: Checkout) -> None:
    root = checkout(
        {
            "p/json/__init__.py": "",
            "p/json/util.py": "",
            "s/x.py": "import json.util\nimport util\n",
        }
    )

    found = read(root)

    assert links(found) == {}
    assert len(found.imports.notes) == 1


def test_a_file_too_deep_to_look_into_names_all_it_may_import(
    checkout: Checkout,
) -> None:
    deep = f"import utils\nx = {'(' * 400}1{')' * 400}\n"
    root = checkout({"a/utils.py": "", "b/utils.py": "", "b/main.py": deep})

    found = read(root)

    assert links(found) == {}
    assert found.imports.notes[0].endswith(
        ": b/main.py of a/utils.py, b/main.py of b/utils.py"
    )


def test_a_conftest_counts_for_tests_alone(checkout: Checkout) -> None:
    used = "import logging, platform\n"
    root = checkout(
        {
            "conftest.py": "",
            "pytest.ini": "[pytest]\npythonpath = lib\n",
            "platform/__init__.py": "",
            "lib/logging.py": "",
            "src/app/__init__.py": "",
            "src/app/core.py": used,
            "scripts/run.py": used,
            "tests/test_a.py": used,
        }
    )

    assert links(read(root)) == {
        "tests/test_a.py": ["lib/logging.py", "platform/__init__.py"]
    }


def test_the_nearest_of_two_directories_that_are_no_packages_is_found(
    checkout: Checkout,
) -> None:
    root = checkout(
        {
            "helpers/db.py": "",
            "tests/helpers/db.py": "",
            "tests/test_a.py": "from helpers.db import x\n",
        }
    )

    assert links(read(root)) == {"tests/test_a.py": ["tests/helpers/db.py"]}


@pytest.mark.parametrize("far", ["from a.utils import x", "import a.utils"])
def test_two_modules_of_a_name_can_both_be_imported(
    checkout: Checkout, far: str
) -> None:
    root = checkout(
        {"a/utils.py": "", "b/utils.py": "", "b/main.py": f"import utils\n{far}\n"}
    )

    assert links(read(root)) == {"b/main.py": ["a/utils.py", "b/utils.py"]}


def test_a_nearer_module_hides_all_of_a_package_of_its_name(
    checkout: Checkout,
) -> None:
    root = checkout(
        {
            "config/__init__.py": "",
            "config/settings.py": "",
            "b/config.py": "",
            "b/main.py": "from config import settings\n",
            "c/config.py": "",
            "c/config/settings.py": "",
            "c/main.py": "from config import settings\n",
        }
    )

    assert links(read(root)) == {
        "b/main.py": ["b/config.py"],
        "c/main.py": ["c/config.py"],
    }


def test_a_relative_import_is_followed_past_a_file_of_its_name(
    checkout: Checkout,
) -> None:
    root = checkout(
        {
            "tools/json.py": "",
            "tools/run.py": "from . import json\n",
            "a/b/requests.py": "",
            "a/c/run.py": "import requests\nfrom ..b import requests as r\n",
        }
    )

    assert links(read(root)) == {
        "tools/run.py": ["tools/json.py"],
        "a/c/run.py": ["a/b/requests.py"],
    }


@pytest.mark.parametrize("name", ["a$name", "${HOME}", "$", "~", "~root", "a[bc]*?"])
def test_a_directory_may_have_any_name(checkout: Checkout, name: str) -> None:
    root = checkout(
        {
            f"{name}/run.py": "import beside\n",
            f"{name}/beside.py": "",
            "ab/beside.py": "",
        }
    )

    assert links(read(root)) == {f"{name}/run.py": [f"{name}/beside.py"]}


@pytest.mark.parametrize("name", ["a$name", "a[bc]*?", "~"])
def test_a_checkout_may_have_any_name(
    checkout: Checkout, tmp_path: Path, name: str
) -> None:
    files = {"src/in/run.py": "import beside\nfrom lib import near\n"}
    root = checkout({**files, "src/in/beside.py": "", "lib/near.py": ""})
    root = root.rename(tmp_path.resolve() / name)

    assert links(read(root)) == {"src/in/run.py": ["lib/near.py", "src/in/beside.py"]}


def test_settings_that_cannot_be_written_are_an_error(
    checkout: Checkout, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = checkout({"a.py": ""})
    with monkeypatch.context() as patched:
        patched.setattr("tempfile.tempdir", str(tmp_path / "gone"))
        with pytest.raises(CodeMapError, match="cannot write ruff's settings"):
            read(root)

    def full(*_: object, **__: object) -> int:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Path, "write_text", full)
    with pytest.raises(CodeMapError, match="No space left"):
        read(root)


def test_what_only_ruff_can_read_is_taken_from_it(checkout: Checkout) -> None:
    deep = f"import run\nx = {'(' * 400}1{')' * 400}\n"
    root = checkout(
        {"src/run.py": "", "src/deep.py": deep, "__init__.py": "", "top.py": ""}
        | {"tools/far.py": "", "tools/deep.py": deep.replace("run", "run, far")}
        | {"lib/deep.py": deep.replace("run", "far")}
        | {"sub/up.py": "from .. import top\nfrom ..__init__ import y\n"}
    )

    found = read(root)

    assert found.imports.unread == set()
    assert links(found) == {
        "src/deep.py": ["src/run.py"],
        "tools/deep.py": ["src/run.py", "tools/far.py"],
        "sub/up.py": ["__init__.py", "top.py"],
    }
    # ``lib/deep.py`` may not find this one, and is nested too deeply to look into.
    assert found.imports.notes[0].startswith("may be imports, and are not drawn")
    assert found.imports.notes[0].endswith(": lib/deep.py of tools/far.py")


def test_a_file_that_only_ruff_could_open_is_told_of(
    checkout: Checkout, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = checkout({"tools/far.py": "", "lib/use.py": "import far\n"})

    def gone(path: Path) -> bytes:
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(Path, "read_bytes", gone)
    found = read(root)

    assert links(found) == {}
    assert found.imports.notes[0].startswith("may be imports, and are not drawn")
    assert found.imports.notes[0].endswith(": lib/use.py of tools/far.py")


def test_a_package_named_as_the_standard_library_is_not_taken_for_it(
    checkout: Checkout,
) -> None:
    root = checkout(
        {
            "libs/types/__init__.py": "",
            "src/app/__init__.py": "",
            "src/app/core.py": "import types\n",
            "src/app/odd.py": "from libs.types import a\n",
        }
    )

    assert links(read(root)) == {"src/app/odd.py": ["libs/types/__init__.py"]}


def test_a_name_in_several_directories_is_the_nearest_ones(checkout: Checkout) -> None:
    root = checkout(
        {
            "a/utils.py": "",
            "b/utils.py": "",
            "b/main.py": "import utils\n",
            "c/utils/__init__.py": "",
            "c/utils.py": "",
            "c/main.py": "from utils import x\n",
            "c/far.py": "from a.utils import x\n",
        }
    )

    assert links(read(root)) == {
        "b/main.py": ["b/utils.py"],
        "c/main.py": ["c/utils/__init__.py"],
        "c/far.py": ["a/utils.py"],
    }


@pytest.mark.parametrize(
    ("files", "is_linked"),
    [
        ({}, False),
        ({"pytest.ini": "[pytest]\npythonpath = tools/. other\n"}, True),
        (
            {"pyproject.toml": '[tool.pytest.ini_options]\npythonpath = ["tools"]\n'},
            True,
        ),
    ],
)
def test_where_imports_start_can_be_set(
    checkout: Checkout, files: dict[str, str | bytes], is_linked: bool
) -> None:
    root = checkout({"tools/run.py": "", "tests/test_run.py": "import run\n", **files})

    assert links(read(root)) == (
        {"tests/test_run.py": ["tools/run.py"]} if is_linked else {}
    )


def test_a_file_that_changes_where_it_looks_may_import_any(checkout: Checkout) -> None:
    root = checkout(
        {
            "tools/run.py": "",
            "tools/json.py": "",
            "tests/test_run.py": 'import json, sys\nsys.path.insert(0, "x")\nimport run\n',
        }
    )

    assert links(read(root)) == {"tests/test_run.py": ["tools/run.py"]}


def test_every_file_that_cannot_be_read_is_named(checkout: Checkout) -> None:
    root = checkout(
        {
            "main.py": "import bad, half\n",
            "bad.py": "def (\n",
            "half.py": "import main\ndef (\n",
            "odd: name.py": "def (\n",
            "latin.py": b'# coding: latin-1\nimport main\nx = "\xe9"\n',
            "empty.py": "",
        }
    )

    found = read(root)

    unread = {"bad.py", "half.py", "latin.py", "odd: name.py"}
    assert found.imports.unread == {Path(one) for one in unread}
    # They are on the map, since others can import them.
    assert set(found.imports.files) == {
        Path(one) for one in unread | {"main.py", "empty.py"}
    }
    assert links(found) == {"main.py": ["bad.py", "half.py"]}


@pytest.mark.skipif(os.geteuid() == 0, reason="root opens any file")
def test_a_file_that_cannot_be_opened_is_on_the_map(checkout: Checkout) -> None:
    root = checkout({"shut.py": "import main\n", "main.py": "import shut\n"})
    (root / "shut.py").chmod(0)
    try:
        found = read(root)
    finally:
        (root / "shut.py").chmod(0o600)

    assert found.imports.unread == {Path("shut.py")}
    assert links(found) == {"main.py": ["shut.py"]}


@pytest.mark.skipif(sys.platform == "darwin", reason="macOS refuses such a name")
def test_a_file_whose_name_is_not_text_is_named(checkout: Checkout) -> None:
    root = checkout({"a.py": ""})
    (root / os.fsdecode(b"d\xff.py")).write_text("import a\n")

    found = read(root)

    assert found.imports.unread == {Path("d\N{REPLACEMENT CHARACTER}.py")}


def test_an_imported_file_that_is_not_read_is_told_of(checkout: Checkout) -> None:
    root = checkout(
        {
            ".gitignore": "version.py\n",
            "version.py": "",
            "fast.pyi": "",
            "both.pyi": "",
            "both.py": "",
            "main.py": "import version, fast, both\n",
        }
    )

    found = read(root)

    assert links(found) == {"main.py": ["both.py"]}
    assert found.imports.unlisted == {Path("version.py"), Path("fast.pyi")}


def test_the_projects_own_settings_change_nothing_and_nothing_is_written(
    checkout: Checkout,
) -> None:
    root = checkout(
        {
            # Either would have ruff leave files out, or stop.
            "pyproject.toml": '[tool.ruff]\nexclude = ["a.py"]\ncache-dir = "made"\n',
            "sub/ruff.toml": 'required-version = ">=99"\n',
            "sub/c.py": "import a\n",
            "a.py": "import b\n",
            "b.py": "",
            "-dash.py": "import a\n",
        }
    )
    before = sorted(root.rglob("*"))

    assert links(read(root)) == {
        "a.py": ["b.py"],
        "sub/c.py": ["a.py"],
        "-dash.py": ["a.py"],
    }
    assert sorted(root.rglob("*")) == before


def test_files_are_named_to_ruff_in_parts_that_fit(
    checkout: Checkout, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = checkout({f"m{n}.py": f"import m{n + 1}\n" for n in range(9)})
    monkeypatch.setattr(python_imports, "MAX_NAMED", 20)

    assert len(links(read(root))) == 8


@pytest.mark.skipif(os.geteuid() == 0, reason="root opens any directory")
def test_what_git_complains_of_is_passed_on(checkout: Checkout) -> None:
    root = checkout({"a.py": "", "shut/b.py": ""})
    (root / "shut").chmod(0)
    try:
        found = read(root)
    finally:
        (root / "shut").chmod(0o700)

    assert found.imports.notes[0].startswith("git said while listing the files: ")
    assert "shut" in found.imports.notes[0]


def stand_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: str) -> None:
    """Put a made-up ruff first on ``PATH``."""
    program = tmp_path / "bin" / "ruff"
    program.parent.mkdir()
    program.write_text(f"#!/bin/sh\n{script}\n")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", str(program.parent), prepend=":")


def test_what_ruff_complains_of_is_passed_on(
    checkout: Checkout, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = checkout({"a.py": "", "b.py": ""})
    stand_in(tmp_path, monkeypatch, """echo 'an odd thing' >&2; echo '{"a.py": []}'""")

    found = read(root)

    assert found.imports.notes[0] == "ruff said: an odd thing"
    # ruff said nothing of it at all.
    assert found.imports.unread == {Path("b.py")}


def test_a_link_no_import_statement_explains_is_kept(
    checkout: Checkout, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = checkout({"a.py": "", "tools/b.py": ""})
    stand_in(tmp_path, monkeypatch, """echo '{"a.py": ["tools/b.py"]}'""")

    assert links(read(root)) == {"a.py": ["tools/b.py"]}


@pytest.mark.parametrize(
    ("script", "said"),
    [
        (
            "echo no such command >&2; exit 2",
            "ruff could not read the imports: no such",
        ),
        ("exit 3", "ended with status 3"),
        ("echo '[]'", "ruff's answer could not be read"),
    ],
)
def test_a_ruff_that_fails_is_an_error(
    checkout: Checkout,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    script: str,
    said: str,
) -> None:
    root = checkout({"a.py": ""})
    stand_in(tmp_path, monkeypatch, script)

    with pytest.raises(CodeMapError, match=said):
        read(root)


def planted(path: Path, ran: Path) -> None:
    """A program that leaves a file behind when it is run."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\n: > {ran}\n")
    path.chmod(0o755)


@pytest.mark.parametrize("place", ["project", "linked"])
def test_a_ruff_of_any_worktree_is_never_run(
    checkout: Checkout, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, place: str
) -> None:
    root = checkout({"a.py": "", "b.py": "import a\n"})
    git(root, "add", ".")
    git(root, "commit", "-qm", "one")
    linked = tmp_path.resolve() / "linked"
    git(root, "worktree", "add", "-q", str(linked))
    holder = {"project": root, "linked": linked}[place]
    own, ran = holder / ".venv/bin/ruff", tmp_path / "ran"
    planted(own, ran)
    monkeypatch.setenv("PATH", str(own.parent), prepend=":")

    found = read(root)

    shown = ".venv/bin/ruff" if holder == root else str(own)
    assert links(found) == {"b.py": ["a.py"]}
    assert found.imports.notes[0] == (
        f"the project's own ruff, {shown}, is not used to read imports; yours was"
    )

    # One that is not on ``PATH`` is told of too, where it is the checkout's.
    monkeypatch.setenv("PATH", os.environ["PATH"].removeprefix(f"{own.parent}:"))
    told = [note for note in read(root).imports.notes if "project's own" in note]
    assert len(told) == (holder == root)

    # Nor is it run where there is no other.
    alone = tmp_path / "alone"
    alone.mkdir()
    (alone / "git").symlink_to(shutil.which("git") or "")
    monkeypatch.setenv("PATH", f"{own.parent}:{alone}")
    with pytest.raises(CodeMapError, match=r"no other is on PATH; .*uv tool install"):
        read(root)
    monkeypatch.setenv("PATH", str(alone))
    own.unlink()
    with pytest.raises(CodeMapError, match=r"ruff is not on PATH; .*uv tool install"):
        read(root)
    assert not ran.exists()


def test_imports_are_drawn_for_an_untrusted_project_and_run_nothing_of_its(
    checkout: Checkout,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    ran = tmp_path / "ran"
    settings = (
        '[tool.ruff]\nrequired-version = "==0.0.1"\nextend = "gone.toml"\n'
        '[tool.uv]\npython-preference = "only-system"\n'
    )
    root = checkout(
        {"a.py": "", "b.py": "import a\n", "pyproject.toml": settings}
        | {"sub/ruff.toml": "not settings ][", "sub/c.py": "import a\n"}
    )
    for directory in (".venv/bin", "tools"):
        for name in ("ruff", "git", "ty", "uv", "python", "python3", "sh"):
            planted(root / directory / name, ran)
    (root / ".venv/pyvenv.cfg").write_text(f"home = {root}/tools\n")
    git(root, "config", "core.fsmonitor", str(root / "tools/git"))
    # A ruff of the person's that looks for others on ``PATH``, as a wrapper may.
    real = shutil.which("ruff")
    mine = tmp_path / "mine" / "ruff"
    planted(mine, ran)
    mine.write_text(f'#!/bin/sh\nuv > /dev/null 2>&1\nexec {real} "$@"\n')
    usual = os.environ["PATH"]
    monkeypatch.setenv("PATH", f"{root}/.venv/bin:tools::{mine.parent}:{usual}")
    monkeypatch.chdir(root)

    told = "\n".join(drawn(capsys))

    assert "a.py" in told
    assert "b.py" in told
    assert "the project's own ruff, .venv/bin/ruff, is not used" in told
    assert links(read(root)) == {"b.py": ["a.py"], "sub/c.py": ["a.py"]}
    assert not ran.exists()


def test_a_passed_over_ruff_is_shown_on_one_line(
    checkout: Checkout, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = checkout({"a.py": ""})
    planted(root / "t\x1b[1m\n" / "ruff", root / "ran")
    monkeypatch.setenv("PATH", f"{root}/t\x1b[1m\n", prepend=":")

    assert "ruff, t\\x1b[1m\\n/ruff, is not" in read(root).imports.notes[0]
    assert not (root / "ran").exists()


def test_a_persons_ruff_that_the_project_links_to_is_not_said_to_be_passed_over(
    checkout: Checkout, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = checkout({"a.py": ""})
    shared = tmp_path / "shared"
    (shared / "bin").mkdir(parents=True)
    (shared / "bin/ruff").symlink_to(shutil.which("ruff") or "")
    (root / ".venv").symlink_to(shared)
    monkeypatch.setenv("PATH", f"{shared}/bin", prepend=":")

    assert "project's own" not in " ".join(read(root).imports.notes)


@pytest.mark.parametrize("named", ["../secret", "src/../../secret", "link", "a\\u0000"])
def test_imports_start_nowhere_outside_the_checkout(
    checkout: Checkout, tmp_path: Path, named: str
) -> None:
    settings = f'[tool.pytest.ini_options]\npythonpath = ["{named}", "lib"]\n'
    root = checkout(
        {"pyproject.toml": settings, "uses.py": "import x, y\n", "lib/y.py": ""}
    )
    (tmp_path / "secret").mkdir()
    (tmp_path / "secret/x.py").touch()
    (root / "link").symlink_to(tmp_path / "secret")

    found = read(root)

    assert configured_path(root) == (Path("lib"),)
    assert links(found) == {"uses.py": ["lib/y.py"]}
    assert found.imports.unlisted == set()


def test_the_projects_test_settings_are_followed(checkout: Checkout) -> None:
    root = checkout(
        {"pytest.ini": "[pytest]\ntestpaths = checks\npythonpath = /opt lib/../src\n"}
    )
    named = [Path("checks/test_a.py"), Path("checks/test_b.py"), Path("checks/data.py")]

    assert configured_tests(root, [*named, Path("app.py")]) == set(named)
    assert configured_path(root) == (Path("src"),)


# What the command prints.


PROJECT: dict[str, str | bytes] = {
    "src/app/__init__.py": "",
    "src/app/cli.py": "from app import core\n",
    "src/app/core.py": "",
    "tools/run.py": "import app.cli\n",
    "tests/test_core.py": "import app.core\n",
}


def drawn(capsys: pytest.CaptureFixture[str], *arguments: str) -> list[str]:
    assert main(["map", *arguments, "--draw"]) == 0
    told = capsys.readouterr()
    assert told.err == ""
    return told.out.splitlines()


def test_the_command_draws_every_import_and_leaves_tests_out(
    checkout: Checkout,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = checkout(PROJECT)
    monkeypatch.chdir(root / "src")

    lines = drawn(capsys)

    at = [
        next(n for n, one in enumerate(lines) if name in one)
        for name in ("run.py ◆", "cli.py", "core.py", "these import nothing else")
    ]
    assert at == sorted(at)
    assert not any("tests/" in one for one in lines)
    assert "left out: 1 test file, and what they import" in lines
    assert any(GUESSED in one for one in lines)


def test_a_directory_is_drawn_with_its_lines(
    checkout: Checkout,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = checkout(PROJECT)
    monkeypatch.chdir(root)

    lines = drawn(capsys, "src/app", "--size", "60", "20")

    assert any("← run.py" in one for one in lines)
    assert any("app/ 3" in one for one in lines)
    assert any("┐" in one or "┘" in one for one in lines)
    assert max(map(len, lines)) <= 60
    # A directory of tests alone is drawn with them.
    lines = drawn(capsys, str(root / "tests"))
    assert any("tests/ 1" in one for one in lines)
    assert not any("left out" in one for one in lines)


@pytest.mark.parametrize(
    ("arguments", "said"),
    [
        ([], "the map opens in a terminal; without one, add --draw"),
        (["docs"], "the map opens in a terminal; without one, add --draw"),
        (["--print"], "--print is for a place, as FILE:LINE; imports can be drawn"),
        (["--json"], "--json is for a place, as FILE:LINE; imports can be drawn"),
        (["--print", "--draw"], "--print and --draw cannot be given together"),
        (["--size", "9", "9"], "--size is for --draw"),
        (["docs", "--draw"], "reads no file in docs"),
        (["--goto"], "--goto needs a place, as FILE:LINE"),
        (["gone", "--draw"], "gone names no line; give it as FILE:LINE"),
        (["x" * 300, "--draw"], "names no line"),
    ],
)
def test_what_cannot_be_drawn_is_refused(
    checkout: Checkout,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    arguments: list[str],
    said: str,
) -> None:
    root = checkout({"a.py": "", "docs/a.md": ""})
    monkeypatch.chdir(root)

    assert main(["map", *arguments]) == 2

    assert said in capsys.readouterr().err


def test_a_checkout_without_code_and_a_directory_outside_one_are_refused(
    checkout: Checkout, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = checkout({"a.md": ""})

    assert main(["map", str(root), "--draw"]) == 2
    assert "no files in" in capsys.readouterr().err
    assert main(["map", str(tmp_path), "--draw"]) == 2
    assert "is not in a Git checkout" in capsys.readouterr().err


def test_a_picture_is_refused_where_it_cannot_be_shown(
    checkout: Checkout,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = checkout(PROJECT)
    monkeypatch.setattr(type(sys.stdout), "encoding", "ascii", raising=False)

    assert main(["map", str(root), "--draw"]) == 2

    assert "PYTHONIOENCODING" in capsys.readouterr().err


@pytest.mark.parametrize(
    "files",
    [
        {"pytest.ini": "[other]\n", "tox.ini": "[pytest]\npythonpath = a\n"},
        {"pytest.ini": "[pytest]\npythonpath = 'a\n"},
        {"pyproject.toml": "[tool.pytest.ini_options]\npythonpath = 3\n"},
        {"pyproject.toml": "[tool\n"},
    ],
)
def test_test_settings_that_cannot_be_read_say_nothing(
    checkout: Checkout, files: dict[str, str | bytes]
) -> None:
    assert configured_path(checkout(files)) == ()


# --- The line of each import -----------------------------------------------------


def lines(root: Path, found: ImportMap) -> dict[tuple[str, str], tuple[int, ...]]:
    """The lines of every import of a map."""
    asked = [
        FileImport(one, to) for one, held in found.imports.files.items() for to in held
    ]
    told = read_import_lines(root, found, asked)
    return {
        (one.importer.as_posix(), one.imported.as_posix()): at
        for one, at in told.items()
    }


def test_each_import_has_the_lines_of_its_statements(checkout: Checkout) -> None:
    root = checkout(
        {
            "src/app/__init__.py": "",
            "src/app/core.py": (
                "from typing import TYPE_CHECKING\n"
                "from . import util, other\n"
                "from .util import (\n    one,\n    two,\n)\n"
                "if TYPE_CHECKING:\n    from app.deep import leaf\n"
                "def go():\n    import app.util\n"
            ),
            "src/app/util.py": "from app import VERSION\n",
            "src/app/other.py": "",
            "src/app/deep/__init__.py": "",
            "src/app/deep/leaf.py": "from ..util import one; from .. import other\n",
        }
    )
    found = read(root)

    told = lines(root, found)

    core = "src/app/core.py"
    assert told[core, "src/app/util.py"] == (2, 3, 10)
    assert told[core, "src/app/other.py"] == (2,)
    assert told[core, "src/app/deep/leaf.py"] == (8,)
    assert told["src/app/util.py", "src/app/__init__.py"] == (1,)
    leaf = "src/app/deep/leaf.py"
    assert told[leaf, "src/app/util.py"] == told[leaf, "src/app/other.py"] == (1,)
    assert all(told.values())


def test_lines_of_files_of_one_name_are_each_files_own(checkout: Checkout) -> None:
    root = checkout(
        {
            "a/run.py": "import helpers\n",
            "a/helpers.py": "",
            "b/run.py": "\nimport helpers\n",
            "b/helpers.py": "",
        }
    )

    assert lines(root, read(root)) == {
        ("a/run.py", "a/helpers.py"): (1,),
        ("b/run.py", "b/helpers.py"): (2,),
    }


def test_lines_are_those_of_the_files_as_they_are_now(checkout: Checkout) -> None:
    root = checkout(
        {"a.py": "import c\n", "b.py": "import c\n", "c.py": "", "d.py": "import c\n"}
    )
    found = read(root)
    (root / "a.py").write_text("import os\n\nimport c\n")
    (root / "b.py").write_text("")
    (root / "d.py").write_text("import c as\n")

    told = lines(root, found)

    # One that is gone has no line, and that of a broken file is not known.
    assert told == {("a.py", "c.py"): (3,), ("b.py", "c.py"): ()}

    (root / "d.py").unlink()
    assert ("d.py", "c.py") not in lines(root, found)
    asked = [FileImport(Path("a.py"), Path("c.py"))]
    assert read_import_lines(root, found, asked, lambda: False) == {}


def test_an_import_that_python_may_not_find_is_told_as_supposed(
    checkout: Checkout,
) -> None:
    root = checkout(
        {
            "libs/one/pyproject.toml": "",
            "libs/one/x.py": "",
            "libs/one/one/__init__.py": "",
            "libs/one/one/x.py": "",
            "libs/two/tests/t.py": "import one.x\n",
        }
    )

    found = read(root)

    (only,) = found.imports.supposed.items()
    assert only[0] == FileImport(Path("libs/two/tests/t.py"), Path("libs/one/x.py"))
    assert only[1].startswith(
        "Python finds it only if it is run from a directory above"
    )
    assert lines(root, found) == {("libs/two/tests/t.py", "libs/one/x.py"): (1,)}


def test_the_line_of_a_librarys_import_is_not_given_to_a_file_of_its_name(
    checkout: Checkout,
) -> None:
    root = checkout(
        {
            "app/main.py": (
                "import types\nimport json\nimport click\n"
                "from lib import types as t\nfrom lib import json as j\n"
                "from fakes import click as c\n"
            ),
            "lib/types.py": "",
            "lib/json.py": "",
            "fakes/click.py": "",
        }
    )

    assert lines(root, read(root)) == {
        ("app/main.py", "lib/types.py"): (4,),
        ("app/main.py", "lib/json.py"): (5,),
        ("app/main.py", "fakes/click.py"): (6,),
    }


def test_a_package_that_only_an_installation_leads_to_has_its_lines(
    checkout: Checkout,
) -> None:
    root = checkout(
        {
            "libs/one/pyproject.toml": "",
            "libs/one/src/one/__init__.py": "",
            "libs/one/src/one/x.py": "",
            "libs/two/main.py": "import os\nimport one.x\nfrom one import x\n",
        }
    )

    assert lines(root, read(root)) == {
        ("libs/two/main.py", "libs/one/src/one/x.py"): (2, 3)
    }


def test_a_directory_git_cannot_look_in_leaves_the_map_in_part(
    checkout: Checkout, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = checkout({"a.py": ""})
    assert not read(root).imports.is_partial
    listed = imports.source_files

    def warned(*given: Any) -> Any:
        return replace(listed(*given), warnings=("could not open directory",))

    monkeypatch.setattr(imports, "source_files", warned)
    assert read(root).imports.is_partial
