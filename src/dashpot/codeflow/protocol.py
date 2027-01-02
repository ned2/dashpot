"""What a language server answers, as the Language Server Protocol shapes it.

Lines and characters are 0-based here, and a character is a UTF-16 unit.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import ConfigDict, Field, TypeAdapter

from ..core.pydantic import PublishedModel

_Count = Annotated[int, Field(ge=0)]


class ServerValue(PublishedModel):
    """One value of a server's answer, with the fields Dashpot does not read kept.

    The protocol grows, and an item has to go back to its server whole.
    """

    model_config = ConfigDict(extra="allow")


class Position(ServerValue):
    """A place in a file."""

    line: _Count
    character: _Count


class Range(ServerValue):
    """From one place in a file up to another."""

    start: Position
    end: Position


class Location(ServerValue):
    """A range of a file, by the file's URI."""

    uri: str
    range: Range


class CallHierarchyItem(ServerValue):
    """A function or class a server can give the calls of."""

    name: str
    uri: str
    range: Range
    # Where its name is.
    selection_range: Range


class IncomingCall(ServerValue):
    """What calls an item, with each place in it that does."""

    caller: CallHierarchyItem = Field(alias="from")
    from_ranges: list[Range]


class OutgoingCall(ServerValue):
    """What an item calls, with each place in the item that does."""

    to: CallHierarchyItem
    from_ranges: list[Range]


class TypeHierarchyItem(ServerValue):
    """A class a server can say what builds on."""

    uri: str
    # Where its name is.
    selection_range: Range


class Said(ServerValue):
    """What a server has its client show to a person; a lower type is graver."""

    type: int
    message: str


class Capabilities(ServerValue):
    """What a server can do; a provider is ``true`` or its own options."""

    call_hierarchy_provider: object = None
    type_hierarchy_provider: object = None


class Initialized(ServerValue):
    """What a server says of itself as it starts."""

    capabilities: Capabilities


class SettingsItem(ServerValue):
    """One section of its settings that a server asks for."""

    section: str | None = None


class SettingsRequest(ServerValue):
    """The sections of its settings that a server asks for."""

    items: list[SettingsItem]


# The ``type`` of a warning; an error's is lower.
WARNING = 2

MESSAGE = TypeAdapter(dict[str, object])
INITIALIZED = TypeAdapter(Initialized)
# A server answers null, not an empty list, where it finds nothing.
ITEMS = TypeAdapter(list[CallHierarchyItem] | None)
INCOMING = TypeAdapter(list[IncomingCall] | None)
OUTGOING = TypeAdapter(list[OutgoingCall] | None)
TYPES = TypeAdapter(list[TypeHierarchyItem] | None)
LOCATIONS = TypeAdapter(list[Location] | Location | None)
