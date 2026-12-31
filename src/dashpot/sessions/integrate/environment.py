"""What one ``integrate`` command takes from the process it runs in.

An ``IntegrationEnvironment`` carries the bundled skills and agents the
command installs, the probe of a harness's version on PATH, the probe of the
hooks Codex loads, the process lookup and process list ``--status`` observes
with, and the environment variables every configuration directory and skill
home is resolved from.
``PROCESS_ENVIRONMENT`` is the process's own, which every install, refresh,
remove, status and presence entry point takes by default; a test passes its
own value in its place.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field

from ..processes import (
    OwnProcessList,
    ProcessLookup,
    host_process_lookup,
    own_processes,
)
from .codex_hooks import HookProbe, codex_hooks
from .registry import BUNDLED_AGENTS, BUNDLED_SKILLS, BundledAgent, BundledSkill
from .releases import VersionProbe, harness_version


def _process_variables() -> Mapping[str, str]:
    # The live mapping rather than a copy: the process's own environment is
    # read as it stands when a directory is resolved, not when Dashpot loaded.
    return os.environ


# Compared by identity: the process's own variables are a live mapping,
# which can be neither hashed nor usefully compared.
@dataclass(frozen=True, slots=True, eq=False)
class IntegrationEnvironment:
    """What one ``integrate`` command installs, and what it asks of its host.

    Nothing in ``integrate`` reads these from anywhere else: each harness's
    configuration directory and skill home, the Agent Session Identity
    claimed here, and OpenCode's settings come from ``environ``. The home
    directory (``Path.home()``), the ``PATH`` searched for the harnesses and
    the hook publishers, and the environment a harness is asked in, but for
    its ``CODEX_HOME``, stay the process's own.
    """

    skills: tuple[BundledSkill, ...] = BUNDLED_SKILLS
    agents: tuple[BundledAgent, ...] = BUNDLED_AGENTS
    # What ``--version`` of a harness on PATH prints, which names its release.
    version_probe: VersionProbe = harness_version
    # The hooks Codex loads from a configuration directory, and whether the
    # person approved each (ADR 0175).
    hook_probe: HookProbe = codex_hooks
    lookup: ProcessLookup = host_process_lookup
    # This user's processes, which tell whether one of Codex's shell snapshots
    # outlived what wrote it (ADR 0261).
    own_processes: OwnProcessList = own_processes
    # The variables each harness's configuration directory and skill home
    # are resolved from (ADR 0130), and the Agent Session Identity and
    # OpenCode settings ``--status`` reports; not ``HOME`` or ``PATH``.
    environ: Mapping[str, str] = field(default_factory=_process_variables)


PROCESS_ENVIRONMENT = IntegrationEnvironment()
