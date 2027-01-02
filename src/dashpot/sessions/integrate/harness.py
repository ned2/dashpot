"""Install, remove, check and describe one harness's integration.

Each step is its hook installer's, the hooks file, Claude Code's mod beside it,
or OpenCode's plugin, followed by each bundled skill's copy and agent's copy.
"""

from __future__ import annotations

import stat
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Literal

from ...core.harness_names import Harness
from .agent_copies import (
    agent_copies,
    agent_has_update,
    agent_refusal,
    agent_status,
    is_managed_agent,
    plan_agent,
    remove_agent,
)
from .claude_code_mod import CLAUDE_CODE_HOOKS
from .codex_snapshots import shell_snapshot_status
from .diagnostics import (
    FailedHookRun,
    claimed_identity_status,
    failed_hook_run_status,
    failed_hook_runs,
    record_store_status,
)
from .environment import PROCESS_ENVIRONMENT, IntegrationEnvironment
from .hooks_file import HOOKS_FILE
from .installer import HookInstaller
from .opencode_plugin import OPENCODE_PLUGIN
from .publisher import linked_worktree_binding, linked_worktree_consequence
from .registry import (
    BundledAgent,
    BundledSkill,
    ConfigurationDirectory,
    HarnessIntegration,
    HookInstallerKind,
    configuration_in_use,
    integration,
    resolve_hook_command,
)
from .skill_copies import (
    is_managed,
    plan_skill,
    remove_skill,
    skill_copies,
    skill_has_update,
    skill_refusal,
    skill_status,
)
from .writes import (
    IncompleteIntegrationError,
    IncompleteRemovalError,
    IntegrationError,
    Planned,
    found_mode,
    write_planned,
)

_INSTALLERS: Mapping[HookInstallerKind, HookInstaller] = {
    "hooks file": HOOKS_FILE,
    "hooks file and mod": CLAUDE_CODE_HOOKS,
    "plugin": OPENCODE_PLUGIN,
}


def hook_installer(spec: HarnessIntegration) -> HookInstaller:
    """The hook installer of a harness's integration."""
    return _INSTALLERS[spec.installer]


def _skill_copies(
    spec: HarnessIntegration, home: Path, environment: IntegrationEnvironment
) -> list[tuple[BundledSkill, Path]]:
    """Each of the environment's bundled skills, paired with this harness's copy."""
    return skill_copies(spec, home, environment.skills, environment.environ)


def install_integration(
    harness: Harness,
    home: Path | None = None,
    *,
    command_path: Path | None = None,
    environment: IntegrationEnvironment = PROCESS_ENVIRONMENT,
) -> list[str]:
    """Idempotently register one harness's lifecycle hooks, bundled skills and agents.

    OpenCode's plugin is refused while the ``opencode`` on PATH, which the
    environment's version probe asks, is a v1 release (ADR 0090). OpenCode
    also gets the bundled agent definitions (ADR 0093). Every destination is
    checked before anything is written: a directory of a bundled skill's
    name, or a file of a bundled agent's, that Dashpot does not manage, and
    a destination that needs writing where Dashpot cannot write, refuse the
    whole installation. A write that fails once the checks have passed does
    not stop the others, and raises ``IncompleteIntegrationError`` naming
    every failure once they are done (ADR 0110). Either way Codex is then
    asked whether the person has approved the hooks it now has; the answer is
    reported, and never refuses the installation (ADR 0175).
    """
    spec = integration(harness)
    configuration = configuration_in_use(spec, home, environment.environ)
    home = configuration.path
    if not home.is_dir():
        raise IntegrationError(
            f"no {spec.display} configuration directory at {configuration}; "
            f"install and run {spec.display} once before integrating"
        )
    destinations = _skill_copies(spec, home, environment)
    agent_destinations = agent_copies(spec, home, environment.agents)
    _validate_destinations(destinations, agent_destinations)
    command = command_path or resolve_hook_command(spec)
    # Refuse before anything is loaded or written: the binding would outlive
    # the environment it names, so the file is left exactly as it was.
    binding = linked_worktree_binding(command)
    if binding is not None:
        raise IntegrationError(
            f"cannot bind the {spec.display} hooks to {command}: "
            f"{linked_worktree_consequence(spec.harness, binding)}"
        )
    hooks = hook_installer(spec)
    planned: list[Planned] = [
        *hooks.plan(spec, home, command, version_probe=environment.version_probe),
        f"hook publisher: {command}",
        *(plan_skill(skill, target) for skill, target in destinations),
        *(plan_agent(agent, target) for agent, target in agent_destinations),
        *hooks.notes(spec, home, destinations, environment, status=False),
    ]
    hooks_path = home / spec.hooks_file
    before = _contents(hooks_path)

    def approval() -> list[str]:
        changed = _contents(hooks_path) != before
        return hooks.approval_lines(spec, home, environment, changed=changed)

    try:
        messages = write_planned(harness, planned)
    except IncompleteIntegrationError as exc:
        exc.messages = (*exc.messages, *approval())
        raise
    return [*messages, *approval()]


def _contents(path: Path) -> bytes | None:
    """A file's bytes, or ``None`` when no file is there."""
    return path.read_bytes() if path.is_file() else None


def _validate_destinations(
    destinations: list[tuple[BundledSkill, Path]],
    agent_destinations: list[tuple[BundledAgent, Path]],
) -> None:
    """Refuse when any skill or agent destination holds what Dashpot does not manage."""
    refusals = [
        *(skill_refusal(skill, target) for skill, target in destinations),
        *(agent_refusal(agent, target) for agent, target in agent_destinations),
    ]
    named = [refusal for refusal in refusals if refusal is not None]
    if named:
        raise IntegrationError("; ".join(named))


def remove_integration(
    harness: Harness,
    home: Path | None = None,
    *,
    environment: IntegrationEnvironment = PROCESS_ENVIRONMENT,
) -> list[str]:
    """Remove exactly Dashpot's hooks, managed skills and agents for one harness.

    The record kept beside a hooks file goes with the hooks (ADR 0197).

    A step that fails, such as a hooks file that cannot be read or a file
    that cannot be unlinked, does not stop the others: every other step
    runs, and ``IncompleteRemovalError`` names each failure once they are
    done (ADR 0130).
    """
    spec = integration(harness)
    home = configuration_in_use(spec, home, environment.environ).path
    skills = _skill_copies(spec, home, environment)
    agents = agent_copies(spec, home, environment.agents)
    steps: list[Callable[[], str]] = [
        *hook_installer(spec).removals(spec, home),
        *(partial(remove_skill, *copy) for copy in skills),
        *(partial(remove_agent, *copy) for copy in agents),
    ]
    messages: list[str] = []
    failures: list[str] = []
    for step in steps:
        try:
            messages.append(step())
        except IntegrationError as exc:
            failures.append(str(exc))
    if failures:
        raise IncompleteRemovalError(harness, failures, messages)
    return messages


def _directory_found(
    spec: HarnessIntegration, configuration: ConfigurationDirectory
) -> bool:
    """Whether a harness's configuration directory is there.

    Raises ``IntegrationError`` when it cannot be inspected to tell, or a link
    to it leads to nothing.
    """
    try:
        mode = found_mode(configuration.path)
    except OSError as exc:
        raise IntegrationError(
            f"cannot read the {spec.display} configuration directory at "
            f"{configuration}: {exc}; fix that and retry"
        ) from exc
    return mode is not None and stat.S_ISDIR(mode)


def integration_status(
    harness: Harness,
    home: Path | None = None,
    *,
    state_dir: Path | None = None,
    current: Path | None = None,
    environment: IntegrationEnvironment = PROCESS_ENVIRONMENT,
    records: bool = True,
    failed_runs: Sequence[FailedHookRun] | None = None,
) -> list[str]:
    """Report the observable state of one harness's integration.

    ``records`` adds the session record stores, which every harness shares,
    so a report across harnesses states them once rather than per harness.
    ``failed_runs`` are every harness's failed hook runs, which such a report
    reads once; ``None`` reads them here. They are reported even where what
    is installed cannot be read, since the Event Log says them on its own, and
    so is a credential that Codex's shell snapshots expose (ADR 0261).
    """
    spec = integration(harness)
    failed = failed_hook_run_status(
        harness, failed_hook_runs(current) if failed_runs is None else failed_runs
    )
    hooks = hook_installer(spec)
    try:
        configuration = configuration_in_use(spec, home, environment.environ)
    except IntegrationError as exc:
        return [str(exc), *failed]
    home = configuration.path
    exposed = (
        []
        if spec.shell_snapshots is None
        else shell_snapshot_status(
            home / spec.shell_snapshots, environment.own_processes
        )
    )
    messages: list[str] = []
    if configuration.variable is not None:
        messages.append(f"{spec.display} configuration directory: {configuration}")
    try:
        if _directory_found(spec, configuration):
            messages.extend(hooks.status_lines(spec, home))
            messages.extend(
                hooks.approval_lines(spec, home, environment, changed=False)
            )
        else:
            messages.append(
                f"{spec.display} configuration directory not found: {configuration}"
            )
    except IntegrationError as exc:
        return [*messages, str(exc), *failed, *exposed]
    destinations = _skill_copies(spec, home, environment)
    messages.extend(
        skill_status(skill, target, harness=spec.harness)
        for skill, target in destinations
    )
    messages.extend(
        agent_status(agent, target, harness=spec.harness)
        for agent, target in agent_copies(spec, home, environment.agents)
    )
    messages.extend(
        hooks.notes(spec, home, destinations, environment, status=True, current=current)
    )
    messages.extend(failed)
    messages.extend(exposed)
    if records:
        messages.extend(record_store_status(state_dir, current, environment.lookup))
    messages.extend(
        claimed_identity_status(spec, current, environment.lookup, environment.environ)
    )
    return messages


# How far one harness's integration is installed. Integrated means every
# lifecycle hook is registered, or every one but those this release adds,
# however stale its skills or agents; partial means some of Dashpot's
# integration is there without them.
IntegrationState = Literal["integrated", "partial", "not integrated"]


@dataclass(frozen=True, slots=True)
class IntegrationPresence:
    """How far one harness's integration is installed, and what shows it."""

    state: IntegrationState
    # What was found, such as "missing hook events: Stop".
    detail: str


def integration_presence(
    harness: Harness,
    home: Path | None = None,
    *,
    environment: IntegrationEnvironment = PROCESS_ENVIRONMENT,
) -> IntegrationPresence:
    """Tell whether one harness is integrated: no lifecycle hook missing.

    A stale integration, every hook registered but a skill or agent behind
    or missing, or a hook event this release adds not yet registered, is
    integrated, and refreshing it is what ``--installed`` does (ADR 0197).
    Some hooks without the others, or a managed skill or agent left
    with no hook, is partial: the person's opt-in incomplete or half
    removed. Only a hooks file or plugin that is absent is not installed:
    raises ``IntegrationError`` when what holds the hooks, or the harness's
    configuration directory, cannot be read to tell, or that directory cannot
    be used.
    """
    spec = integration(harness)
    hooks = hook_installer(spec)
    configuration = configuration_in_use(spec, home, environment.environ)
    home = configuration.path
    if not _directory_found(spec, configuration):
        return IntegrationPresence(
            "not integrated",
            f"no {spec.display} configuration directory at {configuration}",
        )
    path = home / spec.hooks_file
    missing = hooks.missing(spec, home)
    if missing is not None and not missing:
        return IntegrationPresence(
            "integrated", f"every hook Dashpot installed is registered in {path}"
        )
    if missing is not None:
        return IntegrationPresence(
            "partial", f"missing hook events in {path}: {', '.join(missing)}"
        )
    left = [
        *hooks.remains(spec, home),
        *(
            f"the Dashpot {skill.label} at {target}"
            for skill, target in _skill_copies(spec, home, environment)
            if is_managed(skill, target)
        ),
        *(
            f"the Dashpot {agent.label} at {target}"
            for agent, target in agent_copies(spec, home, environment.agents)
            if is_managed_agent(agent, target)
        ),
    ]
    # The variable that moved the directory is named, as ``--status`` names
    # it, so a shell without it is seen looking in the default directory.
    where = (
        f" ({configuration.variable} names {home})" if configuration.variable else ""
    )
    if left:
        return IntegrationPresence(
            "partial",
            f"no Dashpot {hooks.noun} at {path}{where}, but {', '.join(left)}",
        )
    return IntegrationPresence(
        "not integrated", f"no Dashpot {hooks.noun} at {path}{where}"
    )


def has_update(
    spec: HarnessIntegration, home: Path, environment: IntegrationEnvironment
) -> bool:
    """Whether refreshing an integrated harness would update its skills, agents or hooks.

    A skill or agent this release adds counts, as one behind does; one held
    by what Dashpot does not manage does not, since refreshing refuses it.
    """
    return (
        any(
            skill_has_update(skill, target)
            for skill, target in _skill_copies(spec, home, environment)
        )
        or any(
            agent_has_update(agent, target)
            for agent, target in agent_copies(spec, home, environment.agents)
        )
        or hook_installer(spec).has_update(spec, home)
    )
