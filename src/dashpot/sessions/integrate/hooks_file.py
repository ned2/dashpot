"""Install, remove and report Dashpot's handlers in a harness's own hooks file.

Codex reads them from ``hooks.json`` and Claude Code from ``settings.json``.
The file is the user's: only Dashpot's handlers are changed, each where it
stands, and a file reached through a link is written where the link leads
(ADR 0130). Beside it Dashpot keeps a record of the subscriptions it
registered there, which tells one a later release adds from one the person
removed (ADR 0197).
"""

from __future__ import annotations

import json
import os
import re
import shlex
import stat
import tempfile
from collections.abc import Callable, Container, Mapping, Sequence
from functools import partial
from pathlib import Path
from typing import Any, override

from pydantic import Field, ValidationError

from ...core.pydantic import PersistedRecord
from ...core.record_store import replace_atomically
from .codex_hooks import REVIEW, RegisteredHook, approval_report
from .environment import IntegrationEnvironment
from .installer import HookInstaller
from .publisher import publisher_status
from .registry import HOOK_COMMAND_NAMES, BundledSkill, HarnessIntegration, hook_label
from .releases import VersionProbe, release_status
from .writes import IntegrationError, PendingWrite, Planned, file_found

# Dashpot's record of the subscriptions it registered, in the configuration
# directory whose hooks file holds them.
HOOKS_RECORD = Path(".dashpot-hooks.json")
# Inline hook definitions live under ``[hooks]`` or ``[[hooks.<Event>]]``.
# Codex also keeps its hook trust ledger under ``[hooks.state...]``, which is
# not a definition and must not trigger the coexistence note.
CONFIG_HOOKS_TABLE = re.compile(r"^\s*\[+\s*hooks\s*(?:\]|\.(?!state\b))", re.MULTILINE)


class HooksRecord(PersistedRecord):
    """The subscriptions ``integrate`` registered in one configuration directory."""

    # Labels, as ``hook_label`` spells them.
    subscriptions: tuple[str, ...] = Field(min_length=1)


class HooksFile(HookInstaller):
    """Dashpot's handlers in the hooks file the harness reads them from."""

    @property
    @override
    def noun(self) -> str:
        return "hooks"

    @override
    def plan(
        self,
        spec: HarnessIntegration,
        home: Path,
        command: Path,
        *,
        version_probe: VersionProbe,
    ) -> list[Planned]:
        return [_plan_hooks(spec, home, command)]

    @override
    def removals(
        self, spec: HarnessIntegration, home: Path
    ) -> Sequence[Callable[[], str]]:
        return (partial(self._remove, spec, home),)

    @override
    def remains(self, spec: HarnessIntegration, home: Path) -> list[str]:
        return []

    def _remove(self, spec: HarnessIntegration, home: Path) -> str:
        """Remove Dashpot's hooks, and the record kept beside the hooks file."""
        message, moved = _remove_hooks(spec, home)
        record = home / HOOKS_RECORD
        try:
            record.unlink(missing_ok=True)
        except OSError as exc:
            raise IntegrationError(
                f"{message}, but could not remove Dashpot's record of them, "
                f"{record}: {exc}{moved}"
            ) from exc
        return f"{message}{moved}"

    @override
    def missing(self, spec: HarnessIntegration, home: Path) -> tuple[str, ...] | None:
        path = home / spec.hooks_file
        if not _hooks_file_found(spec, path):
            return None
        commands = _installed_commands(load_hooks_document(spec, path))
        if not commands:
            return None
        _added, missing = _lacking(spec, home, commands)
        return missing

    @override
    def has_update(self, spec: HarnessIntegration, home: Path) -> bool:
        # Which publisher a refresh would bind is not known here, so only a
        # subscription to add, or a title, timeout or ``if`` to write, counts.
        document = load_hooks_document(spec, home / spec.hooks_file)
        added, _missing = _lacking(spec, home, _installed_commands(document))
        if added:
            return True
        hooks = document.get("hooks", {})
        conditions = {item.label: item.condition for item in spec.subscriptions}
        return any(
            handler.get("statusMessage") != spec.hook_title
            or handler.get("timeout") != spec.hook_timeout
            or handler.get("if") != conditions.get(hook_label(event, _matcher(group)))
            for event in {item.event for item in spec.subscriptions}
            for group in hooks.get(event) or []
            for handler in _split_dashpot_handlers([group])[1]
        )

    @override
    def status_lines(self, spec: HarnessIntegration, home: Path) -> list[str]:
        path = home / spec.hooks_file
        if not _hooks_file_found(spec, path):
            return [f"not installed: no {path}"]
        commands = _installed_commands(load_hooks_document(spec, path))
        if not commands:
            return [f"not installed: no Dashpot hooks in {path}"]
        events = sorted(commands)
        named = named_with_target(path)
        messages = [f"installed in {named} for: {', '.join(events)}"]
        added, missing = _lacking(spec, home, commands)
        if added:
            messages.append(
                f"hook update available in {named}, adding {', '.join(added)}; run "
                f"'dashpot integrate {spec.harness}' to update"
            )
        elif missing:
            messages.append(
                f"missing hook events (run 'dashpot integrate "
                f"{spec.harness}' to repair): {', '.join(missing)}"
            )
        elif self.has_update(spec, home):
            messages.append(
                f"hook update available in {named}; run 'dashpot integrate "
                f"{spec.harness}' to update"
            )
        for command in sorted({c for cs in commands.values() for c in cs}):
            messages.extend(
                publisher_status(spec.harness, command, _hook_executable(command))
            )
        return messages

    @override
    def approval_lines(
        self,
        spec: HarnessIntegration,
        home: Path,
        environment: IntegrationEnvironment,
        *,
        changed: bool,
    ) -> list[str]:
        if not spec.approves_hooks:
            return []
        path = home / spec.hooks_file
        registered = _registered_hooks(load_hooks_document(spec, path))
        if not registered:
            return []
        return approval_report(
            registered, path, environment.hook_probe(home), changed=changed
        )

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
        # An installation reports before it writes, and registers every event.
        registered: Container[str] = (
            _installed_commands(load_hooks_document(spec, home / spec.hooks_file))
            if status
            else spec.events
        )
        return [
            *release_status(
                spec.harness, environment.version_probe(spec.harness), registered
            ),
            *_config_toml_coexistence_warning(spec, home),
        ]


HOOKS_FILE = HooksFile()


def _lacking(
    spec: HarnessIntegration, home: Path, registered: Container[str]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """This release's subscriptions not registered: those it adds, then those missing.

    One of the two is always empty. They are added while the hooks file
    still registers every subscription Dashpot recorded there. When it lacks
    one, or there is no record to tell, they are missing (ADR 0197).
    """
    lacking = tuple(label for label in spec.hook_labels if label not in registered)
    record = _read_record(home)
    if record is None or any(label not in registered for label in record.subscriptions):
        return (), lacking
    return lacking, ()


def _read_record(home: Path) -> HooksRecord | None:
    """The record of the subscriptions registered, or ``None`` without a valid one."""
    try:
        return HooksRecord.model_validate_json((home / HOOKS_RECORD).read_bytes())
    except (OSError, ValidationError):
        return None


def _updated_record(
    spec: HarnessIntegration, earlier: HooksRecord | None
) -> HooksRecord:
    """The record once this release's subscriptions are registered.

    A newer release's subscription to an event this one does not manage stays
    recorded, since its handler is left as it is: forgetting it would have
    that release restore one the person removed.
    """
    if earlier is None:
        return HooksRecord(subscriptions=spec.hook_labels)
    managed = {subscription.event for subscription in spec.subscriptions}
    newer = tuple(
        label
        for label in earlier.subscriptions
        if label.partition("(")[0] not in managed
    )
    return HooksRecord(subscriptions=(*spec.hook_labels, *newer)).carrying(
        earlier.retained
    )


def _plan_hooks(spec: HarnessIntegration, home: Path, command: Path) -> Planned:
    """The pending write of the hooks bound to ``command``, unless they are current.

    The record of their subscriptions is part of the same write, made once
    the hooks are: a record of hooks that were never written would make the
    next refresh read them as removed. One that cannot be written is
    reported, and never refuses or fails the installation, which works
    without it.
    """
    path = home / spec.hooks_file
    # A hooks path holding anything but a file would be read as absent and
    # then fail only at the write, after the other destinations are written.
    if path.is_symlink() and not path.exists():
        raise IntegrationError(
            f"cannot install the {spec.display} lifecycle hooks in {path}: the "
            f"link leads to nothing at {path.resolve()}; restore what it names "
            "or move it, and retry"
        )
    if os.path.lexists(path) and not path.is_file():
        raise IntegrationError(
            f"cannot install the {spec.display} lifecycle hooks in {path}: the "
            "path is not a file; move it and retry"
        )
    document = load_hooks_document(spec, path)
    original = json.dumps(document, sort_keys=True)
    hooks = document.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise IntegrationError(
            f'{path} has a non-object top-level "hooks" value; fix the file and retry'
        )
    others = _other_hooks(document)
    handler: dict[str, Any] = {
        "type": "command",
        "command": shlex.quote(str(command)),
        "timeout": spec.hook_timeout,
    }
    if spec.hook_title is not None:
        handler["statusMessage"] = spec.hook_title
    # One event may carry several subscriptions (a matcher per relocation
    # tool), so all of them are placed in one pass over its groups.
    handlers_by_event: dict[str, dict[str | None, dict[str, Any]]] = {}
    for subscription in spec.subscriptions:
        condition = subscription.condition
        handlers_by_event.setdefault(subscription.event, {})[subscription.matcher] = (
            handler if condition is None else {**handler, "if": condition}
        )
    for event, handlers in handlers_by_event.items():
        groups = hooks.get(event)
        if not isinstance(groups, list):
            groups = []
        hooks[event] = _place_handlers(groups, handlers)
    moved = _moved_hooks(spec, others, document)
    current = json.dumps(document, sort_keys=True) == original
    named = named_with_target(path)
    message = (
        f"{spec.display} lifecycle hooks already installed in {named}"
        if current
        else f"installed {spec.display} lifecycle hooks in {named}"
    )
    earlier = _read_record(home)
    updated = _updated_record(spec, earlier)
    if current and updated == earlier:
        return message
    record = home / HOOKS_RECORD

    def write() -> str:
        if not current:
            try:
                _write_json(path, document)
            except OSError as exc:
                raise IntegrationError(
                    f"could not install the {spec.display} lifecycle hooks in "
                    f"{path}: {exc}"
                ) from exc
        try:
            replace_atomically(
                record,
                updated.model_dump_json(by_alias=True, indent=2) + "\n",
                temporary_prefix=f"{HOOKS_RECORD}.",
            )
        except OSError as exc:
            return (
                f"{message}, but could not record their events in {record}, so a "
                "later '--installed' cannot tell a new hook event from a removed "
                f"one: {exc}{moved}"
            )
        return f"{message}{moved}"

    # The hooks are written to the file a link names, so the check is of
    # the directory that file is replaced in.
    directories = () if current else (_link_target(path).parent,)
    return PendingWrite(
        subject=f"the {spec.display} lifecycle hooks in {named}",
        directories=directories,
        perform=write,
    )


def _place_handlers(
    groups: list[Any], handlers: Mapping[str | None, dict[str, Any]]
) -> list[Any]:
    """One event's matcher groups, with each matcher's handler in them once.

    A subscription already there gets its handler where its first one stands,
    since Codex keeps the approval of every hook in the file by its position
    (ADR 0175). One that is missing is appended, and any other Dashpot handler dropped.
    """
    unplaced = dict(handlers)

    def place(group: dict[str, Any], _: dict[str, Any]) -> dict[str, Any] | None:
        matcher = group.get("matcher")
        # An empty matcher subscribes the whole event, as none does.
        if matcher == "":
            matcher = None
        if not (matcher is None or isinstance(matcher, str)):
            return None
        handler = unplaced.pop(matcher, None)
        return None if handler is None else dict(handler)

    placed = _rewrite_dashpot_handlers(groups, place)
    for matcher, handler in unplaced.items():
        group: dict[str, Any] = {"hooks": [dict(handler)]}
        if matcher is not None:
            group = {"matcher": matcher, **group}
        placed.append(group)
    return placed


def _other_hooks(document: dict[str, Any]) -> list[tuple[str, int, int]]:
    """Every hook in the file that is not Dashpot's, in file order.

    Each is its subscription's label, then its group's position in the event
    and its own in the group, which are what Codex keeps an approval by.
    """
    return [
        (hook_label(event, _matcher(group)), group_index, index)
        for event, groups in document["hooks"].items()
        if isinstance(groups, list)
        for group_index, group in enumerate(groups)
        if isinstance(group, dict) and isinstance(group.get("hooks"), list)
        for index, handler in enumerate(group["hooks"])
        if not _is_dashpot_handler(handler)
    ]


def _moved_hooks(
    spec: HarnessIntegration,
    before: list[tuple[str, int, int]],
    document: dict[str, Any],
) -> str:
    """What to add to a report of a change that moved another tool's hooks.

    Empty when it moved none, or when the harness approves no hooks.
    """
    if not spec.approves_hooks:
        return ""
    # The change neither adds, drops nor reorders another tool's hook, so the
    # two lists pair up.
    moved = {
        now[0]
        for then, now in zip(before, _other_hooks(document), strict=True)
        if then != now
    }
    if not moved:
        return ""
    return (
        f"; this moved other hooks in that file, which {spec.display} may skip until "
        f"they are approved again: {', '.join(sorted(moved))}; {REVIEW}"
    )


def _remove_hooks(spec: HarnessIntegration, home: Path) -> tuple[str, str]:
    """Remove Dashpot's handlers from the hooks file, and the file if nothing else is left.

    Returns what was done, and what ``_moved_hooks`` adds to the report.

    A hooks file reached through a link is never unlinked: the link is the
    user's, so the file it names is rewritten without the hooks instead.
    Raises ``IntegrationError`` when the file cannot be read or changed.
    """
    path = home / spec.hooks_file
    if not path.is_file():
        return f"{spec.display} integration is not installed: no {path}", ""
    document = load_hooks_document(spec, path)
    hooks = document.get("hooks")
    if not isinstance(hooks, dict):
        return f"{spec.display} integration is not installed: no hooks in {path}", ""
    others = _other_hooks(document)
    removed = False
    for event in list(hooks):
        groups = hooks[event]
        if not isinstance(groups, list):
            continue
        kept, ours = _split_dashpot_handlers(groups)
        if ours:
            removed = True
        if kept:
            hooks[event] = kept
        else:
            del hooks[event]
    if not removed:
        return (
            f"{spec.display} integration is not installed: no Dashpot hooks in {path}",
            "",
        )
    moved = _moved_hooks(spec, others, document)
    keep_file = bool(hooks or set(document) - {"description", "hooks"})
    try:
        # A link is the user's, so its file is rewritten rather than unlinked.
        if keep_file or path.is_symlink():
            if not hooks:
                del document["hooks"]
            _write_json(path, document)
            return f"removed the Dashpot hooks from {named_with_target(path)}", moved
        path.unlink()
    except OSError as exc:
        raise IntegrationError(
            f"could not remove the Dashpot hooks from {path}: {exc}"
        ) from exc
    return f"removed {path}; it contained only the Dashpot hooks", ""


def _hooks_file_found(spec: HarnessIntegration, path: Path) -> bool:
    """Whether a hooks file is at ``path``; ``False`` only when nothing is there.

    Raises ``IntegrationError`` when what is there cannot be read as a file.
    """
    try:
        return file_found(path)
    except OSError as exc:
        raise IntegrationError(
            f"cannot read {spec.display} hooks at {path}: {exc}; fix that and retry"
        ) from exc


def load_hooks_document(spec: HarnessIntegration, path: Path) -> dict[str, Any]:
    """The JSON object in the hooks file at ``path``; one with no hooks where there is none.

    Raises ``IntegrationError`` when the file cannot be read as one.
    """
    if not path.is_file():
        return {"hooks": {}}
    try:
        document: Any = json.loads(path.read_text(encoding="utf-8"))
    # ``ValueError`` holds a file that is not JSON and one that is not UTF-8.
    except (OSError, ValueError) as exc:
        raise IntegrationError(
            f"cannot read {spec.display} hooks at {path}: {exc}; fix or "
            "move the file and retry"
        ) from exc
    if not isinstance(document, dict):
        raise IntegrationError(
            f"{path} must contain a JSON object; fix or move the file and retry"
        )
    return document


def _split_dashpot_handlers(
    groups: list[Any],
) -> tuple[list[Any], list[dict[str, Any]]]:
    """Split one event's matcher groups from the Dashpot handlers inside them."""
    ours: list[dict[str, Any]] = []

    def take(_: dict[str, Any], handler: dict[str, Any]) -> None:
        ours.append(handler)

    return _rewrite_dashpot_handlers(groups, take), ours


def _rewrite_dashpot_handlers(
    groups: list[Any],
    rewrite: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any] | None],
) -> list[Any]:
    """One event's matcher groups, with each Dashpot handler as ``rewrite`` returns it.

    ``rewrite`` is given the group and the handler, and drops the handler by
    returning ``None``. Everything else stays as it is, in the order it was.
    """
    kept: list[Any] = []
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
            kept.append(group)
            continue
        handlers = []
        for handler in group["hooks"]:
            if not _is_dashpot_handler(handler):
                handlers.append(handler)
            elif (rewritten := rewrite(group, handler)) is not None:
                handlers.append(rewritten)
        # A group that held only Dashpot handlers matches nothing once they
        # are gone; its matcher is part of the subscription, not user state.
        # One that was already empty is the user's, and holds its place.
        if handlers or not group["hooks"] or set(group) - {"hooks", "matcher"}:
            kept.append({**group, "hooks": handlers})
    return kept


def _is_dashpot_handler(handler: object) -> bool:
    if not isinstance(handler, dict) or handler.get("type") != "command":
        return False
    command = handler.get("command")
    if isinstance(command, list) and command:
        command = command[0]
    if not isinstance(command, str):
        return False
    # Older installers wrote paths without shell quoting; recognise those
    # whole so rerunning integration can repair their command lines.
    candidates = [command]
    try:
        words = shlex.split(command)
    except ValueError:
        words = command.split()
    if words:
        candidates.append(words[0])
    return any(Path(candidate).name in HOOK_COMMAND_NAMES for candidate in candidates)


def _matcher(group: dict[str, Any]) -> str | None:
    """A group's matcher; ``None`` without one that is text."""
    matcher = group.get("matcher")
    return matcher if isinstance(matcher, str) else None


def _hook_executable(command: str) -> Path:
    """Locate the executable in a current or older installed hook command."""
    raw = Path(command)
    if raw.is_file():
        return raw
    try:
        words = shlex.split(command)
    except ValueError:
        return raw
    return Path(words[0]) if words else raw


def _installed_commands(document: dict[str, Any]) -> dict[str, list[str]]:
    """Map each subscription label to the Dashpot commands registered for it."""
    commands: dict[str, list[str]] = {}
    for hook in _registered_hooks(document):
        commands.setdefault(hook.label, []).append(hook.command)
    return commands


def _registered_hooks(document: dict[str, Any]) -> list[RegisteredHook]:
    """Every Dashpot handler in the hooks file, with the subscription holding it."""
    registered: list[RegisteredHook] = []
    hooks = document.get("hooks")
    if not isinstance(hooks, dict):
        return registered
    for event, groups in hooks.items():
        if not isinstance(groups, list):
            continue
        for group in groups:
            _, ours = _split_dashpot_handlers([group])
            if not ours:
                continue
            matcher = _matcher(group)
            registered.extend(
                RegisteredHook(
                    label=hook_label(event, matcher),
                    event=event,
                    matcher=matcher,
                    command=handler["command"]
                    if isinstance(handler.get("command"), str)
                    else handler["command"][0],
                )
                for handler in ours
            )
    return registered


def _config_toml_coexistence_warning(spec: HarnessIntegration, home: Path) -> list[str]:
    if not spec.checks_config_toml:
        return []
    config = home / "config.toml"
    try:
        text = config.read_text(encoding="utf-8")
    except OSError:
        return []
    if CONFIG_HOOKS_TABLE.search(text):
        return [
            f"note: {config} also defines hooks; {spec.display} merges both "
            "layers and warns at startup"
        ]
    return []


def _link_target(path: Path) -> Path:
    """The file a symbolic link at ``path`` names, through every link; else ``path``."""
    return path.resolve() if path.is_symlink() else path


def named_with_target(path: Path) -> str:
    """How a report names the hooks file at ``path``: for a link, the file it leads to too.

    That file is the one changed, and may be tracked in a dotfiles repository.
    """
    target = _link_target(path)
    return str(path) if target == path else f"{path}, a link to {target}"


def _write_json(path: Path, document: dict[str, Any]) -> None:
    """Replace the user's JSON configuration at ``path``, keeping what it is.

    The file is the user's: one reached through a link, as a dotfiles
    manager leaves it, is replaced where the link leads, so the link stays,
    and a replaced file keeps its mode. Text outside ASCII is written as
    itself, not escaped (ADR 0130).
    """
    target = _link_target(path)
    try:
        mode: int | None = stat.S_IMODE(target.stat().st_mode)
    except FileNotFoundError:
        mode = None
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.name}.", dir=target.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            if mode is not None:
                os.fchmod(stream.fileno(), mode)
            stream.write(json.dumps(document, indent=2, ensure_ascii=False) + "\n")
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
