"""Report what else OpenCode's configuration defines a bundled agent as.

OpenCode reads agents and plugins from several configuration directories
beside its global one, and agents from its configuration files too. It merges
every definition of one agent, so another can undo a rule of Dashpot's
(ADR 0241). Nothing here writes: what Dashpot did not install is the user's.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path

from ...core.working_directory import current_directory
from ...core.worktree_paths import same_path
from .agent_copies import is_managed_agent
from .registry import BundledAgent

# Each map of agents in a configuration file, with the key that turns off an
# agent in it. The last two are v1's names, which OpenCode still migrates.
_AGENT_MAPS = (("agents", "disabled"), ("agent", "disable"), ("mode", "disable"))
# Directories OpenCode never looks for an agent file in.
_IGNORED_DIRECTORIES = {"node_modules", ".git", ".venv", "venv", "__pycache__"}
# What JSONC adds to JSON, a comment or a trailing comma. Each pattern matches
# a whole string first, since a string may hold what looks like either.
_COMMENT = re.compile(r'"(?:\\.|[^"\\])*"|//[^\r\n]*|/\*.*?\*/', re.DOTALL)
_TRAILING_COMMA = re.compile(r'"(?:\\.|[^"\\])*"|,(?=\s*[}\]])', re.DOTALL)
_FRONTMATTER = re.compile(r"---[ \t]*\r?\n(.*?)(?:^---|\Z)", re.DOTALL | re.MULTILINE)
# A key only v2 has, which makes OpenCode ignore v1's keys in an agent file.
_NATIVE_KEY = re.compile(
    r"""^["']?(?:permissions|request|system|disabled)["']?[ \t]*:""", re.MULTILINE
)


def flag_enabled(value: str | None) -> bool:
    """Whether an OpenCode flag variable is set to true."""
    return (value or "").lower() in {"1", "true"}


def configuration_directories(
    home: Path, current: Path | None, environ: Mapping[str, str]
) -> list[Path]:
    """Each configuration directory OpenCode reads for a session in ``current``, once.

    The global one, ``home``, comes first. The others are every ``.opencode``
    from the working directory up to the filesystem root, and
    ``$OPENCODE_CONFIG_DIR``.
    """
    directories = [home]
    # The first name wins whenever it is set, even to a false value.
    disabled = environ.get(
        "OPENCODE_CONFIG_PROJECT_DISABLE",
        environ.get("OPENCODE_DISABLE_PROJECT_CONFIG"),
    )
    if not flag_enabled(disabled):
        start = (current or current_directory()).resolve()
        directories.extend(
            directory / ".opencode" for directory in (start, *start.parents)
        )
    configured = environ.get("OPENCODE_CONFIG_DIR")
    if configured:
        directories.append(Path(configured))
    return _distinct(directories)


def other_agent_definitions(
    copies: Sequence[tuple[BundledAgent, Path]],
    directories: Sequence[Path],
    environ: Mapping[str, str],
) -> list[str]:
    """Report each definition of a bundled agent other than Dashpot's own copy.

    ``copies`` pairs each agent with where Dashpot keeps its copy, in the
    first of ``directories``, which are ``configuration_directories``.
    OpenCode appends the permission rules of each definition it reads and
    lets the last rule that matches decide, so only a definition it reads
    after Dashpot's can lift a deny. ``$OPENCODE_CONFIG_DIR`` may keep it from
    reading Dashpot's at all, so with another directory there the report says
    nothing of how the two combine.
    """
    home = directories[0]
    configured = environ.get("OPENCODE_CONFIG_DIR")
    replaced = bool(configured) and not same_path(Path(configured), home)
    messages: list[str] = []
    for path in _configuration_files(directories):
        try:
            defined = _configured_agents(path)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except (OSError, ValueError, RecursionError) as exc:
            messages.append(
                f"warning: could not read OpenCode's configuration file {path}, so "
                f"cannot tell whether it defines an agent of Dashpot's: {exc}"
            )
            continue
        # OpenCode reads a directory's configuration files before its agents.
        messages.extend(
            _describe(
                agent,
                path,
                installed=is_managed_agent(agent, own),
                replaced=replaced,
                later=path.parent != home,
                off=defined[agent.name],
            )
            for agent, own in copies
            if agent.name in defined
        )
    for directory in directories:
        for path, name in _agent_files(directory):
            others = [(agent, own) for agent, own in copies if not same_path(path, own)]
            try:
                text = path.read_text(encoding="utf-8-sig", errors="replace")
            except OSError as exc:
                messages.extend(
                    f"warning: could not read OpenCode's agent file {path}, so "
                    f"cannot tell what it changes in {agent.name}: {exc}"
                    for agent, _ in others
                    if agent.name == name
                )
                continue
            if not text:
                # OpenCode skips an empty file.
                continue
            frontmatter = _FRONTMATTER.match(text)
            fields = frontmatter.group(1) if frontmatter else ""
            own_name = _scalar(fields, "name")
            defined_name = name if own_name is None else own_name
            off_key = "disabled" if _NATIVE_KEY.search(fields) else "disable"
            off = (_scalar(fields, off_key) or "").lower() == "true"
            messages.extend(
                _describe(
                    agent,
                    path,
                    installed=is_managed_agent(agent, own),
                    replaced=replaced,
                    later=directory != home
                    or _reading_order(directory, path) > _reading_order(home, own),
                    off=off,
                )
                for agent, own in others
                if agent.name == defined_name
            )
    return messages


def _describe(
    agent: BundledAgent,
    path: Path,
    *,
    installed: bool,
    replaced: bool,
    later: bool,
    off: bool,
) -> str:
    """The warning about one definition, by when OpenCode reads it and what it does."""
    if not installed:
        effect = "Dashpot's own is not installed, so its denies do not apply"
    elif replaced:
        effect = (
            "with OPENCODE_CONFIG_DIR set, Dashpot cannot tell how it combines "
            "with Dashpot's"
        )
    elif not later:
        effect = (
            "OpenCode reads it before Dashpot's and merges them, so Dashpot's "
            "denies still hold, but whatever else it sets applies too"
        )
    elif off:
        effect = "OpenCode reads it after Dashpot's, and it turns the agent off"
    else:
        effect = (
            "OpenCode reads it after Dashpot's and merges them, so its permission "
            "rules may lift Dashpot's denies"
        )
    return (
        f"warning: another definition of {agent.name} is in {path}; {effect}; "
        "rename or remove it"
    )


def _distinct(paths: Sequence[Path]) -> list[Path]:
    """The paths, without any that names the same place as one before it."""
    distinct: dict[Path, Path] = {}
    for path in paths:
        distinct.setdefault(path.resolve(), path)
    return list(distinct.values())


def _configuration_files(directories: Sequence[Path]) -> list[Path]:
    """Each configuration file OpenCode reads, present or not.

    A project's may be in its ``.opencode`` directory or beside it.
    """
    parents = [
        parent
        for directory in directories
        for parent in (
            (directory, directory.parent)
            if directory.name == ".opencode"
            else (directory,)
        )
    ]
    return _distinct(
        [
            parent / name
            for parent in parents
            for name in ("opencode.json", "opencode.jsonc")
        ]
    )


def _configured_agents(path: Path) -> dict[str, bool]:
    """Each agent a configuration file defines, and whether it turns it off.

    Raises ``OSError`` when the file cannot be read, and ``ValueError`` or
    ``RecursionError`` when it is not the JSONC OpenCode accepts.
    """
    text = path.read_text(encoding="utf-8-sig")
    for pattern in (_COMMENT, _TRAILING_COMMA):
        text = pattern.sub(
            lambda match: match.group() if match.group().startswith('"') else " ",
            text,
        )
    configuration = json.loads(text)
    if not isinstance(configuration, dict):
        raise ValueError("it does not hold a JSON object")
    defined: dict[str, bool] = {}
    for key, off in _AGENT_MAPS:
        agents = configuration.get(key)
        if not isinstance(agents, dict):
            continue
        for name, agent in agents.items():
            if isinstance(agent, dict):
                defined[name] = defined.get(name, False) or agent.get(off) is True
    return defined


def _agent_files(directory: Path) -> Iterator[tuple[Path, str]]:
    """Each agent file OpenCode reads in a configuration directory, with its path's name.

    ``agent/`` and ``agents/`` are searched at any depth, a file's name being
    its path below them, and ``mode/`` and ``modes/`` only at the top.
    """
    for folder in ("agent", "agents", "mode", "modes"):
        top = directory / folder
        visited: set[Path] = set()
        for parent, folders, files in os.walk(top, followlinks=True):
            here = Path(parent)
            # A link back to a directory above would otherwise be followed on.
            visited.add(here.resolve())
            folders[:] = [
                name
                for name in sorted(folders)
                if folder.startswith("agent")
                and name not in _IGNORED_DIRECTORIES
                and (here / name).resolve() not in visited
            ]
            for file in sorted(files):
                if file.endswith(".md"):
                    path = here / file
                    yield path, path.relative_to(top).as_posix().removesuffix(".md")


def _reading_order(directory: Path, path: Path) -> tuple[bool, str]:
    """Where an agent file comes among those OpenCode reads in one directory.

    It reads ``mode/`` and ``modes/`` last, and otherwise goes by path.
    """
    return path.relative_to(directory).parts[0].startswith("mode"), str(path)


def _scalar(frontmatter: str, key: str) -> str | None:
    """A top-level frontmatter field's one-line value; ``None`` without one.

    Dashpot has no YAML parser, so this reads only the plain and quoted
    forms that an agent's name or a true or false is written in.
    """
    match = re.search(
        rf"""^(?P<key>["']?){key}(?P=key)[ \t]*:[ \t]+"""
        r"""(?:"(?P<double>[^"\\\n]*)"|'(?P<single>[^'\n]*)'"""
        r"""|(?P<plain>[^\s"'#](?:(?!\s\#)[^\n])*?))"""
        r"""[ \t]*(?:[ \t]\#[^\n]*)?\r?$""",
        frontmatter,
        re.MULTILINE,
    )
    if match is None or match["plain"] in ("~", "null"):
        return None
    return str(match["double"] or match["single"] or match["plain"] or "")
