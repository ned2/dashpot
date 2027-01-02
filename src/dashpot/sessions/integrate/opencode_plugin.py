"""Install, remove and report OpenCode's managed plugins, and the OpenCode they run under.

OpenCode's server loads one plugin in place of hook definitions (ADR 0079),
and each of its terminal clients loads another, the terminal plugin, which
records the session on its screen (ADR 0220). The report also names the
OpenCode releases on PATH and in the shared service, other copies of the
plugin OpenCode would load, other definitions of a bundled agent it would
merge (ADR 0241), and the other harnesses' skill copies OpenCode also
discovers (ADR 0090).
"""

from __future__ import annotations

import contextlib
import os
import re
import stat
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import override

from pydantic import Field, ValidationError

from ...core.harness_names import Harness
from ...core.pydantic import PublishedModel, describe_validation_error
from ...core.record_store import replace_atomically
from ...core.worktree_paths import same_path
from ..harnesses import is_opencode_host_process
from ..processes import (
    ProcessAbsent,
    ProcessLookup,
    ProcessPresent,
    ProcessUnobservable,
)
from .agent_copies import agent_copies
from .environment import IntegrationEnvironment
from .installer import HookInstaller
from .opencode_configuration import (
    configuration_sources,
    flag_enabled,
    other_agent_definitions,
)
from .publisher import bind_helper, bound_helper, publisher_status
from .registry import (
    BundledSkill,
    HarnessIntegration,
    configuration_directory,
    integration,
    user_skills_directory,
)
from .releases import (
    RELEASE_PATTERN,
    RUNNING_ELSEWHERE,
    VersionProbe,
    VersionUnreadable,
    release_line,
)
from .skill_copies import SKILL_FILE, is_current, is_managed
from .writes import IntegrationError, PendingWrite, Planned, file_found, file_mode

# ``opencode --version`` prints ``opencode v2.0.22`` from v2 and a bare
# ``1.18.30`` from v1; the service's registration names a bare release.
OPENCODE_RELEASE = re.compile(rf"(?:opencode )?v?{RELEASE_PATTERN}", re.IGNORECASE)
PLUGIN_MARKER = "// dashpot-managed-plugin: opencode"
TERMINAL_PLUGIN_MARKER = "// dashpot-managed-tui-plugin: opencode"
# A terminal client reads a plugin only from a directory of its own, and finds
# its entry point by this name.
TERMINAL_PLUGIN_FILE = Path("plugins", "dashpot-tui", "tui.js")


class OpenCodePlugin(HookInstaller):
    """The managed plugins OpenCode loads from its configuration directory.

    The server's plugin publishes every lifecycle event, so it alone decides
    whether OpenCode is integrated. The terminal plugin serves only ``Enter``
    in the Sessions pane: an integration without it has an update waiting.
    """

    @property
    @override
    def noun(self) -> str:
        return "plugin"

    @override
    def plan(
        self,
        spec: HarnessIntegration,
        home: Path,
        command: Path,
        *,
        version_probe: VersionProbe,
    ) -> list[Planned]:
        """Both plugins, after the release on PATH they would run under.

        The server's is bound to ``command``. Both are refused while the
        ``opencode`` on PATH, which ``version_probe`` asks, is a v1 release
        (ADR 0090).
        """
        reported = version_probe(spec.harness)
        release = opencode_release(reported) if isinstance(reported, str) else None
        if release is not None and _major(release) == 1:
            raise IntegrationError(
                f"the opencode on PATH is OpenCode {release}, and Dashpot observes "
                "OpenCode v2 only; install OpenCode 2.x and retry"
            )
        return [
            *_path_release_status(reported),
            _plan_plugin(_server_plugin(spec, home), render_plugin(command)),
            _plan_plugin(_terminal_plugin(spec, home), render_terminal_plugin()),
        ]

    @override
    def removals(
        self, spec: HarnessIntegration, home: Path
    ) -> Sequence[Callable[[], str]]:
        return (
            partial(_remove_plugin, _server_plugin(spec, home)),
            partial(_remove_terminal_plugin, _terminal_plugin(spec, home)),
        )

    @override
    def remains(self, spec: HarnessIntegration, home: Path) -> list[str]:
        """The terminal plugin, when the server's is not there."""
        terminal = _terminal_plugin(spec, home)
        try:
            installed = terminal.installed() is not None
        except IntegrationError:
            return []
        return [f"the {terminal.name} at {terminal.path}"] if installed else []

    @override
    def missing(self, spec: HarnessIntegration, home: Path) -> tuple[str, ...] | None:
        """None of the plugin's events, or all: it registers every one at once."""
        path = home / spec.hooks_file
        try:
            if not file_found(path):
                return None
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise IntegrationError(
                f"cannot tell whether {spec.display} is integrated: cannot read "
                f"{path}: {exc}; fix or move it and retry"
            ) from exc
        return () if text.startswith(PLUGIN_MARKER) else None

    @override
    def has_update(self, spec: HarnessIntegration, home: Path) -> bool:
        try:
            plugin = _server_plugin(spec, home).installed()
        # Asked only of an integrated harness, whose plugin
        # ``integration_presence`` has just read as Dashpot's.
        except IntegrationError:  # pragma: no cover
            return False
        helper = None if plugin is None else bound_helper(plugin)
        if helper is not None and plugin != render_plugin(helper):
            return True
        try:
            terminal = _terminal_plugin(spec, home).installed()
        # A file Dashpot does not manage is no update: refreshing refuses it.
        except IntegrationError:
            return False
        return terminal != render_terminal_plugin()

    @override
    def status_lines(self, spec: HarnessIntegration, home: Path) -> list[str]:
        return [*_plugin_status(spec, home), *_terminal_plugin_status(spec, home)]

    @override
    def approval_lines(
        self,
        spec: HarnessIntegration,
        home: Path,
        environment: IntegrationEnvironment,
        *,
        changed: bool,
    ) -> list[str]:
        return []

    @override
    def notes(
        self,
        spec: HarnessIntegration,
        home: Path,
        skills: Sequence[tuple[BundledSkill, Path]],
        environment: IntegrationEnvironment,
        *,
        status: bool,
        current: Path | None = None,
    ) -> list[str]:
        messages = [
            *_configured_directory_note(spec, home, environment.environ),
            *_opencode_skill_copies(skills, environment.environ),
        ]
        if status:
            sources = configuration_sources(home, current, environment.environ)
            messages.extend(
                _opencode_plugin_copies(home / spec.hooks_file, sources.directories)
            )
            messages.extend(
                other_agent_definitions(
                    agent_copies(spec, home, environment.agents), sources
                )
            )
            messages.extend(_opencode_runtime_status(environment))
        return messages


OPENCODE_PLUGIN = OpenCodePlugin()


def _bundled_plugin(name: str) -> str:
    source = Path(__file__).parents[2] / "plugins" / name
    return source.read_text(encoding="utf-8")


def render_plugin(command: Path) -> str:
    """The managed server plugin, bound to the helper at ``command``."""
    return bind_helper(_bundled_plugin("opencode.js"), command)


def render_terminal_plugin() -> str:
    """The managed terminal plugin, which runs no helper and so is bound to none."""
    return _bundled_plugin("opencode-tui.js")


@dataclass(frozen=True, slots=True)
class _ManagedPlugin:
    """One plugin file Dashpot owns while it opens with the plugin's marker."""

    # What ``integrate``'s messages call it, such as "OpenCode plugin".
    name: str
    path: Path
    marker: str

    def installed(self) -> str | None:
        """The managed plugin's text; ``None`` when nothing is at its path.

        Anything there that is not Dashpot's is refused rather than
        overwritten or removed: it is the user's plugin of the same name.
        """
        try:
            if not file_found(self.path):
                return None
            text = self.path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise IntegrationError(
                f"cannot read the plugin at {self.path}: {exc}; fix or move it and "
                "retry"
            ) from exc
        if not text.startswith(self.marker):
            raise IntegrationError(
                f"{self.path} is not a plugin Dashpot manages; move it and retry"
            )
        return text


def _server_plugin(spec: HarnessIntegration, home: Path) -> _ManagedPlugin:
    return _ManagedPlugin(
        f"{spec.display} plugin", home / spec.hooks_file, PLUGIN_MARKER
    )


def _terminal_plugin(spec: HarnessIntegration, home: Path) -> _ManagedPlugin:
    return _ManagedPlugin(
        f"{spec.display} terminal plugin",
        home / TERMINAL_PLUGIN_FILE,
        TERMINAL_PLUGIN_MARKER,
    )


def _plan_plugin(plugin: _ManagedPlugin, rendered: str) -> Planned:
    """The pending write of a plugin's shipped text, unless it is current."""
    path = plugin.path
    current = plugin.installed()
    if current == rendered:
        return f"{plugin.name} already installed in {path}"
    action = "install" if current is None else "update"

    def write() -> str:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            replace_atomically(path, rendered, temporary_prefix=f".{path.name}.")
        except OSError as exc:
            raise IntegrationError(
                f"could not {action} the {plugin.name} in {path}: {exc}"
            ) from exc
        verb = "installed" if current is None else "updated"
        return f"{verb} the {plugin.name} in {path}"

    return PendingWrite(
        subject=f"the {plugin.name} at {path}",
        directories=(path.parent,),
        perform=write,
    )


def _remove_plugin(plugin: _ManagedPlugin) -> str:
    """Remove a managed plugin, leaving any other file at its path alone.

    Raises ``IntegrationError`` when the managed plugin cannot be unlinked.
    """
    path = plugin.path
    try:
        current = plugin.installed()
    except IntegrationError as exc:
        return f"left {path} unchanged: {exc}"
    if current is None:
        return f"{plugin.name} is not installed: no {path}"
    try:
        path.unlink()
    except OSError as exc:
        raise IntegrationError(
            f"could not remove the {plugin.name} {path}: {exc}"
        ) from exc
    return f"removed the {plugin.name} {path}"


def _remove_terminal_plugin(plugin: _ManagedPlugin) -> str:
    """Remove the managed terminal plugin, and its directory once that is empty."""
    installed = os.path.lexists(plugin.path)
    message = _remove_plugin(plugin)
    # Whatever else is in the directory is the user's, so it stays.
    if installed and not os.path.lexists(plugin.path):
        with contextlib.suppress(OSError):
            plugin.path.parent.rmdir()
    return message


def _plugin_status(spec: HarnessIntegration, home: Path) -> list[str]:
    """Report whether the managed plugin is installed, current, and bound to a helper."""
    plugin = _server_plugin(spec, home)
    path = plugin.path
    try:
        current = plugin.installed()
    except IntegrationError as exc:
        return [f"plugin conflict: {exc}"]
    if current is None:
        return [f"not installed: no {path}"]
    helper = bound_helper(current)
    if helper is None:
        return [
            f"plugin at {path} names no hook publisher; run 'dashpot integrate "
            f"{spec.harness}' to repair"
        ]
    messages = [f"plugin installed in {path}"]
    if current != render_plugin(helper):
        messages.append(
            f"plugin update available at {path}; run 'dashpot integrate "
            f"{spec.harness}' to repair"
        )
    messages.extend(publisher_status(spec.harness, str(helper), helper))
    return messages


def _terminal_plugin_status(spec: HarnessIntegration, home: Path) -> list[str]:
    """Report whether the managed terminal plugin is installed and current."""
    plugin = _terminal_plugin(spec, home)
    try:
        current = plugin.installed()
    except IntegrationError as exc:
        return [f"terminal plugin conflict: {exc}"]
    if current is None:
        return [f"terminal plugin not installed: no {plugin.path}"]
    if current != render_terminal_plugin():
        return [
            f"terminal plugin update available at {plugin.path}; run 'dashpot "
            f"integrate {spec.harness}' to repair"
        ]
    return [f"terminal plugin installed in {plugin.path}"]


def _configured_directory_note(
    spec: HarnessIntegration, home: Path, environ: Mapping[str, str]
) -> list[str]:
    """Say who loads what is in a directory that ``$OPENCODE_CONFIG_DIR`` names.

    A service keeps the environment it was started with, which Dashpot does
    not know, so this says what decides rather than what is running (ADR 0250).
    A variable that names the default directory decides nothing.
    """
    configuration = configuration_directory(spec, environ)
    if configuration.variable is None or configuration.path != home:
        return []
    unset = {
        name: value for name, value in environ.items() if name != configuration.variable
    }
    if same_path(home, configuration_directory(spec, unset).path):
        return []
    return [
        f"{configuration.variable} is set here; an OpenCode service or terminal "
        f"started without the same value does not load what is installed in {home}"
    ]


# The skill directories in the home directory that OpenCode also reads, and
# the harness whose integration writes there by default. OpenCode reads them
# from the home directory whatever ``CLAUDE_CONFIG_DIR`` names.
_OPENCODE_DISCOVERED_SKILLS: tuple[tuple[Harness, Path], ...] = (
    ("claude-code", Path(".claude/skills")),
    ("codex", Path(".agents/skills")),
)


def _opencode_skill_copies(
    destinations: Sequence[tuple[BundledSkill, Path]], environ: Mapping[str, str]
) -> list[str]:
    """Report the other copies of each bundled skill OpenCode also discovers.

    OpenCode reads skills from Claude Code's ``~/.claude`` and the shared
    ``~/.agents`` directories too, and when two share a name it uses either.
    Each harness's integration owns only its own copy, so a copy that
    differs from the one this Dashpot ships is reported for its own harness
    to repair, or to be moved when that harness's integration writes
    elsewhere.
    """
    messages: list[str] = []
    for skill, own in destinations:
        for owner, discovered in _OPENCODE_DISCOVERED_SKILLS:
            directory = Path.home() / discovered / skill.name
            if same_path(directory, own) or not _may_hold_a_skill(directory):
                continue
            if not (is_managed(skill, directory) and is_current(skill, directory)):
                # The owner's integration repairs only the copy it writes,
                # which its configuration variable may put elsewhere.
                spec = integration(owner)
                repair = (
                    f"run 'dashpot integrate {owner}' or move it"
                    if same_path(
                        directory, user_skills_directory(spec, environ) / skill.name
                    )
                    else "move it"
                )
                messages.append(
                    f"warning: OpenCode also discovers the {skill.label} at "
                    f"{directory}, which differs from this Dashpot's, and may use "
                    f"either; {repair}"
                )
    return messages


def _may_hold_a_skill(directory: Path) -> bool:
    """Whether a directory has a ``SKILL.md``, or cannot be inspected to say."""
    try:
        mode = file_mode(directory / SKILL_FILE)
    except OSError:
        return True
    return mode is not None and stat.S_ISREG(mode)


def _opencode_plugin_copies(own: Path, directories: Sequence[Path]) -> list[str]:
    """Report other copies of the managed plugin that OpenCode would also load.

    OpenCode loads every ``{plugin,plugins}/*.{js,ts}`` of each configuration
    directory it reads. A second copy, under any name, is another plugin in
    the same server: it shares the first's registry, but may be bound to
    another helper, which then writes whichever events its instances admit
    first (ADR 0090).
    """
    messages: list[str] = []
    for directory in directories:
        for candidate in sorted(
            path
            for folder in ("plugin", "plugins")
            for pattern in ("*.js", "*.ts")
            for path in (directory / folder).glob(pattern)
        ):
            try:
                managed = candidate.read_text(encoding="utf-8").startswith(
                    PLUGIN_MARKER
                )
            except (OSError, UnicodeDecodeError):
                managed = False
            if managed and not same_path(candidate, own):
                messages.append(
                    f"warning: OpenCode also loads a copy of the Dashpot plugin "
                    f"at {candidate}; each copy may publish through its own "
                    f"helper, so remove it"
                )
    return messages


def opencode_release(reported: str) -> str | None:
    """The OpenCode release that ``reported`` names; ``None`` when it names none."""
    match = OPENCODE_RELEASE.fullmatch(reported.strip())
    return None if match is None else str(match.group("release"))


def _major(release: str) -> int:
    return int(release.split(".", 1)[0])


def _path_release_status(reported: str | VersionUnreadable | None) -> list[str]:
    """Report the OpenCode release on PATH, which a running session need not use."""
    return _opencode_release_status(
        "OpenCode release on PATH", reported, observed_note=RUNNING_ELSEWHERE
    )


def _opencode_release_status(
    label: str, reported: str | VersionUnreadable | None, *, observed_note: str = ""
) -> list[str]:
    """Report one OpenCode release: a v2, refused v1, another major, or unknown.

    A v2 release is only compared with the last verified one, whichever it is,
    since a newer one is expected to work (ADR 0245). ``observed_note`` ends
    that line.
    """
    if reported is None:
        return [f"{label}: none found"]
    if isinstance(reported, VersionUnreadable):
        return [
            f"{label}: unreadable: {reported.reason}",
            "warning: Dashpot cannot read that OpenCode's release, so cannot tell "
            "whether the plugin observes it",
        ]
    release = opencode_release(reported)
    if release is None:
        return [
            f"{label}: unreadable",
            f"warning: Dashpot cannot read an OpenCode release in {reported!r}, "
            "so cannot tell whether the plugin observes it",
        ]
    if _major(release) == 1:
        return [
            f"{label}: {release}, refused",
            f"warning: Dashpot observes OpenCode v2 only: under {release} the "
            "plugin publishes nothing and no command can opt in; install "
            "OpenCode 2.x and run 'dashpot integrate opencode'",
        ]
    if _major(release) == 2:
        return [f"{release_line(label, 'opencode', release)}{observed_note}"]
    return [
        f"{label}: {release}",
        f"warning: OpenCode {release} is not v2, so the plugin observes nothing "
        "under it; install OpenCode 2.x",
    ]


class OpenCodeServiceRegistration(PublishedModel):
    """The shared OpenCode service's registration, as far as Dashpot reads it."""

    version: str
    pid: int = Field(gt=0)


def _opencode_service_file(environ: Mapping[str, str]) -> Path | None:
    """Where OpenCode registers its service; ``None`` when that cannot be known.

    OpenCode takes ``XDG_STATE_HOME`` as it finds it, so a relative value
    names a directory relative to whichever process wrote the registration.
    """
    configured = environ.get("XDG_STATE_HOME")
    if not configured:
        return Path.home() / ".local" / "state" / "opencode" / "service.json"
    if not Path(configured).is_absolute():
        return None
    return Path(configured) / "opencode" / "service.json"


def _opencode_service_status(
    environ: Mapping[str, str], lookup: ProcessLookup
) -> list[str]:
    """Report the running shared service's release, which a client may replace.

    A client of another release replaces the service when it connects, so
    the service can run another release than the one on PATH (ADR 0090). A
    killed service leaves its registration behind, so its pid must still
    be an OpenCode server's.
    """
    path = _opencode_service_file(environ)
    if path is None:
        return [
            "OpenCode service: unknown; XDG_STATE_HOME is relative, so where "
            "OpenCode registers its service depends on the process that wrote it"
        ]
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return [f"OpenCode service: none registered in {path}"]
    except (OSError, UnicodeDecodeError) as exc:
        return [f"OpenCode service: cannot read {path}: {exc}"]
    try:
        registration = OpenCodeServiceRegistration.model_validate_json(raw)
    except ValidationError as exc:
        return [
            f"OpenCode service: cannot read {path}: {describe_validation_error(exc)}"
        ]
    observed = lookup(registration.pid)
    if isinstance(observed, ProcessAbsent):
        return [
            f"OpenCode service: none running; {path} names pid "
            f"{registration.pid}, which has exited"
        ]
    if isinstance(observed, ProcessPresent) and not is_opencode_host_process(
        observed.identity
    ):
        return [
            f"OpenCode service: none running; {path} names pid "
            f"{registration.pid}, which is now another process"
        ]
    if isinstance(observed, ProcessUnobservable):
        running = (
            f"OpenCode service: pid {registration.pid}, registered in {path}, "
            f"could not be observed ({observed.reason})"
        )
    else:
        running = f"OpenCode service: pid {registration.pid}, registered in {path}"
    return [
        running,
        *_opencode_release_status("OpenCode service release", registration.version),
    ]


def _opencode_runtime_status(environment: IntegrationEnvironment) -> list[str]:
    """Report the OpenCode releases and the settings that keep the plugin out."""
    messages = [
        *_path_release_status(environment.version_probe("opencode")),
        *_opencode_service_status(environment.environ, environment.lookup),
    ]
    if flag_enabled(environment.environ.get("OPENCODE_PURE")):
        messages.append(
            "warning: OPENCODE_PURE is set here; OpenCode started with it, or "
            "with --pure, loads no plugin and publishes nothing"
        )
    return messages
