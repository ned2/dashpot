"""The interface each hook installer implements: the hooks file, or OpenCode's plugin."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Protocol

from .environment import IntegrationEnvironment
from .registry import BundledSkill, HarnessIntegration
from .releases import VersionProbe
from .writes import Planned


class HookInstaller(Protocol):
    """How Dashpot's lifecycle hooks are installed, removed and reported for a harness.

    One installer serves every harness whose integration has its kind
    (``HarnessIntegration.installer``). Each method takes the harness's
    integration and the configuration directory it works in.
    """

    @property
    def noun(self) -> str:
        """What the installed hooks are called, such as ``hooks`` or ``plugin``."""
        ...

    def plan(
        self,
        spec: HarnessIntegration,
        home: Path,
        command: Path,
        *,
        version_probe: VersionProbe,
    ) -> list[Planned]:
        """The hooks bound to ``command``: a pending write, unless they are current.

        Raises ``IntegrationError`` when the installation is refused.
        """
        ...

    def removals(
        self, spec: HarnessIntegration, home: Path
    ) -> Sequence[Callable[[], str]]:
        """The steps that remove exactly Dashpot's hooks, each whatever the others do.

        A step raises ``IntegrationError`` when it cannot.
        """
        ...

    def remains(self, spec: HarnessIntegration, home: Path) -> list[str]:
        """What of Dashpot's hooks is installed although ``missing`` finds none."""
        ...

    def missing(self, spec: HarnessIntegration, home: Path) -> tuple[str, ...] | None:
        """Each subscription missing; ``None`` when no Dashpot hook is registered.

        One this release adds to an integration that is otherwise whole is
        not missing: it is an update, which ``has_update`` reports (ADR 0197).
        Raises ``IntegrationError`` when what holds them cannot be read.
        """
        ...

    def has_update(self, spec: HarnessIntegration, home: Path) -> bool:
        """Whether refreshing the integrated harness would rewrite its hooks."""
        ...

    def status_lines(self, spec: HarnessIntegration, home: Path) -> list[str]:
        """Report the hooks and the publisher they run.

        Raises ``IntegrationError`` when nothing more of the harness's report
        can be trusted.
        """
        ...

    def approval_lines(
        self,
        spec: HarnessIntegration,
        home: Path,
        environment: IntegrationEnvironment,
        *,
        changed: bool,
    ) -> list[str]:
        """Report whether the harness runs the registered hooks, where it needs approval.

        ``changed`` says the command has just changed the hooks. Nothing is
        reported for a harness that asks for no approval, or while no hook is
        registered.
        """
        ...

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
        """Advice that follows an installation, or with ``status``, a ``--status`` report.

        ``current`` is the directory ``--status`` runs in; ``None`` reads
        the working directory.
        """
        ...
