"""Parse each stylesheet once per test process, and give every app rules of its own."""

from __future__ import annotations

import pickle
from collections.abc import Callable, Iterable
from typing import cast

from textual.css.model import RuleSet
from textual.css.tokenize import Token
from textual.css.types import CSSLocation


class ParsedCss:
    """Textual's ``parse``, answering a parse it has done before from a pickle.

    Textual keeps parsed rules per app, so each test's app would parse the
    same CSS again, which takes several times as long as unpickling the
    rules. A pickle gives each app rules of its own, where sharing them would
    let a change one app made reach the next.

    The arguments are everything the parse reads, the theme's variables
    included. They are named as Textual passes them, so a version that
    passes another fails every app a test starts rather than share too much.
    """

    def __init__(self, parse: Callable[..., Iterable[RuleSet]]) -> None:
        self._parse = parse
        self._pickled: dict[object, bytes] = {}

    def __call__(
        self,
        scope: str,
        css: str,
        read_from: CSSLocation,
        *,
        variable_tokens: dict[str, list[Token]],
        is_default_rules: bool,
        tie_breaker: int,
    ) -> list[RuleSet]:
        """Every rule in the CSS, which the caller alone holds."""
        key = (
            scope,
            css,
            read_from,
            tuple((name, tuple(tokens)) for name, tokens in variable_tokens.items()),
            is_default_rules,
            tie_breaker,
        )
        if (pickled := self._pickled.get(key)) is not None:
            return cast(list[RuleSet], pickle.loads(pickled))
        rules = list(
            self._parse(
                scope,
                css,
                read_from,
                variable_tokens=variable_tokens,
                is_default_rules=is_default_rules,
                tie_breaker=tie_breaker,
            )
        )
        # Invalid CSS is parsed each time, so each app gets its own errors.
        if not any(rule.errors for rule in rules):
            self._pickled[key] = pickle.dumps(rules)
        return rules
