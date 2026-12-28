"""Name a key as the terminal delivers it, and as a person reads it.

A Key Override is written by hand, so ``?``, ``Esc`` and ``Shift+a`` are all
accepted; what Textual matches is the one name it gives the key press.
"""

from __future__ import annotations

import string

from textual.binding import Binding
from textual.keys import Keys, key_to_character

# The names of keys that type nothing, and of Space, which are not derived
# from a character. Textual spells its markers ``<any>`` and combinations
# with a plus or a hyphen.
NAMED_KEYS = frozenset(
    str(key.value) for key in Keys if not set("+-<") & set(key.value)
)
NAME_ALIASES = {
    "return": "enter",
    "esc": "escape",
    "del": "delete",
    "ins": "insert",
    "pgup": "pageup",
    "page_up": "pageup",
    "pgdn": "pagedown",
    "page_down": "pagedown",
    "spacebar": "space",
    # Unicode has a hyphen of its own, which no keyboard types.
    "hyphen": "minus",
}
MODIFIER_ALIASES = {"control": "ctrl", "option": "alt"}
MODIFIERS = frozenset({"alt", "ctrl", "hyper", "meta", "shift", "super"})
# Combinations a terminal may send as the very bytes of another key, so a
# press could never be told from it.
SAME_AS = {
    "ctrl+at": "ctrl+space",
    "ctrl+space": "ctrl+at",
    "ctrl+h": "backspace",
    "ctrl+i": "tab",
    "ctrl+m": "enter",
    "ctrl+left_square_bracket": "escape",
}


def _character_name(character: str) -> str:
    """Textual's name for the key that types ``character``."""
    if character == ",":
        # A comma separates keys where Textual reads a binding.
        return "comma"
    (binding,) = Binding.make_bindings([Binding(character, "")])
    return binding.key


# Textual shortens a few names, such as ``slash``, that it cannot turn back
# into their characters.
_TYPED = {
    _character_name(character): character
    for character in string.printable
    if character.isprintable() and not character.isspace()
}


class UnknownKeyError(ValueError):
    """Text that does not name one key a terminal can deliver."""


def canonical_key(text: str) -> str:
    """The name Textual gives the one key ``text`` names, or raise why it names none."""
    written = text.strip()
    if "," in written[:-1]:
        raise UnknownKeyError(f'"{text}" names more than one key')
    # The last plus separates the key, unless the key is the plus itself.
    prefix, separator, base = written.rpartition("+")
    if separator and not base:
        base = "+"
        prefix = prefix.removesuffix("+")
    modifiers = set[str]()
    for part in prefix.split("+") if prefix else ():
        name = part.strip().lower()
        modifier = MODIFIER_ALIASES.get(name, name)
        if modifier not in MODIFIERS:
            raise UnknownKeyError(f'"{text}" is not a key: "{part}" is no modifier')
        modifiers.add(modifier)
    key = _base_key(base.strip(), text)
    if "shift" in modifiers and len(key) == 1:
        if not key.isalpha():
            raise UnknownKeyError(
                f'"{text}" depends on the keyboard: write the character it types'
            )
        if modifiers == {"shift"}:
            return key.upper()
        key = key.lower()
    elif "shift" in modifiers and key not in NAMED_KEYS:
        raise UnknownKeyError(
            f'"{text}" depends on the keyboard: write the character it types'
        )
    elif modifiers and key != key.lower():
        written_out = "+".join((*sorted({*modifiers, "shift"}), key.lower()))
        raise UnknownKeyError(
            f'"{text}" is ambiguous: write {"+".join((*sorted(modifiers), key.lower()))}'
            f" or {written_out}"
        )
    canonical = "+".join((*sorted(modifiers), key))
    if canonical in SAME_AS:
        raise UnknownKeyError(
            f'"{text}" cannot be told from {key_text(SAME_AS[canonical])} in a terminal'
        )
    return canonical


def _base_key(base: str, text: str) -> str:
    """The canonical name of a key without its modifiers."""
    if len(base) > 1:
        name = base.lower().replace("-", "_").replace(" ", "_")
        name = NAME_ALIASES.get(name, name)
        if name in NAMED_KEYS:
            return name
        character = key_character(name)
        if character is None:
            raise UnknownKeyError(f'"{text}" is not a key')
        base = character
    if not base.isprintable() or not base.strip():
        raise UnknownKeyError(f'"{text}" is not a key')
    return _character_name(base)


def key_character(key: str) -> str | None:
    """The character a key press types, if it types one."""
    return _TYPED.get(key) or key_to_character(key)


def key_text(key: str) -> str:
    """A key as prose names it: ``x``, ``?``, ``Enter``, ``Ctrl+Up``."""
    *modifiers, base = key.split("+")
    typed = None if base in NAMED_KEYS else key_character(base)
    names = (name.capitalize() for name in modifiers)
    return "+".join((*names, typed or base.capitalize()))
