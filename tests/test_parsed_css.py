"""Check that an app given rules parsed before behaves as if it had parsed them."""

from __future__ import annotations

from collections.abc import Iterable
from functools import partial
from typing import Any, override

import pytest
from textual.app import App, ComposeResult
from textual.color import Color
from textual.css import stylesheet
from textual.css.errors import UnresolvedVariableError
from textual.css.model import RuleSet
from textual.css.parse import parse
from textual.css.stylesheet import StylesheetParseError
from textual.css.tokenize import tokenize_values
from textual.layout import Layout
from textual.widgets import Label

from app_harness import (
    SequenceCollector,
    dashboard_app,
    first_load_landed,
    issue,
    workspace_snapshot,
)
from helpers import wait_until
from parsed_css import ParsedCss


class CountedParse:
    """Textual's own parse, keeping the arguments of each call."""

    def __init__(self) -> None:
        self.calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    def __call__(self, *given: Any, **named: Any) -> Iterable[RuleSet]:
        self.calls.append((given, named))
        return parse(*given, **named)


@pytest.fixture
def counted(monkeypatch: pytest.MonkeyPatch) -> CountedParse:
    """Start with nothing parsed, and count what Textual parses from here."""
    parse_counted = CountedParse()
    monkeypatch.setattr(stylesheet, "parse", ParsedCss(parse_counted))
    return parse_counted


class ThemedApp(App[None]):
    """An app whose own CSS reads its theme."""

    CSS = "Label { background: $primary; }"

    def __init__(self, theme: str) -> None:
        super().__init__()
        self.theme = theme

    @override
    def compose(self) -> ComposeResult:
        yield Label("Themed")


def described(rule: RuleSet) -> object:
    """Everything a rule holds, with each layout as its type and its settings."""
    return (
        [(chosen.selectors, chosen.specificity) for chosen in rule.selector_set],
        {
            name: (type(value), vars(value)) if isinstance(value, Layout) else value
            for name, value in rule.styles.get_rules().items()
        },
        rule.styles.important,
        rule.errors,
        rule.is_default_rules,
        rule.tie_breaker,
        rule.selector_names,
        rule.pseudo_classes,
    )


@pytest.mark.asyncio
async def test_a_second_dashboard_parses_nothing_and_gets_the_rules_a_parse_gives(
    counted: CountedParse,
) -> None:
    for _ in range(2):
        first_parses = len(counted.calls)
        app = dashboard_app(
            SequenceCollector(workspace_snapshot(issue("test/repo#1", "First")))
        )
        async with app.run_test():
            await wait_until(partial(first_load_landed, app))

    assert first_parses > 0
    assert len(counted.calls) == first_parses
    for given, named in counted.calls:
        again = stylesheet.parse(*given, **named)
        assert len(counted.calls) == first_parses
        assert [described(rule) for rule in again] == [
            described(rule) for rule in parse(*given, **named)
        ]


@pytest.mark.parametrize(
    "changed",
    [
        {"scope": "Vertical"},
        {"css": "Label { width: 2; }"},
        {"read_from": ("other.tcss", "")},
        {"variable_tokens": tokenize_values({"primary": "red"})},
        {"is_default_rules": True},
        {"tie_breaker": 1},
    ],
    ids=lambda changed: next(iter(changed)),
)
def test_a_parse_that_differs_in_one_argument_is_done_anew(
    changed: dict[str, Any], counted: CountedParse
) -> None:
    given: dict[str, Any] = {
        "scope": "",
        "css": "Label { width: 1; }",
        "read_from": ("app.tcss", ""),
        "variable_tokens": tokenize_values({"primary": "blue"}),
        "is_default_rules": False,
        "tie_breaker": 0,
    }
    for arguments in (given, given | changed, given, given | changed):
        stylesheet.parse(**arguments)

    assert len(counted.calls) == 2


def test_a_change_to_one_apps_rules_does_not_reach_another(
    counted: CountedParse,
) -> None:
    sheets = [stylesheet.Stylesheet() for _ in range(3)]
    for sheet in sheets:
        sheet.add_source("Label { layout: grid; width: 7; }")
        (rule,) = sheet.rules
        assert rule.styles.css_lines == ["layout: grid;", "width: 7;"]
        assert rule.selector_names == {"Label"}

        rule.styles.reset()
        rule.selector_names.clear()

    assert len(counted.calls) == 1


async def label_colour(theme: str) -> Color:
    """The label's colour in a new app of the theme, which then takes another."""
    app = ThemedApp(theme)
    async with app.run_test():
        label = app.query_one(Label)
        colour = label.styles.background
        assert colour.hex == app.theme_variables["primary"]

        app.theme = "dracula"
        await wait_until(lambda: label.styles.background != colour)
        assert label.styles.background.hex == app.theme_variables["primary"]
    return colour


@pytest.mark.asyncio
@pytest.mark.usefixtures("counted")
async def test_each_theme_gets_its_own_colours() -> None:
    nord = await label_colour("nord")

    assert await label_colour("gruvbox") != nord
    assert await label_colour("nord") == nord


@pytest.mark.parametrize(
    ("css", "error"),
    [
        ("Label { width: sideways; }", StylesheetParseError),
        ("Label { background: $no-such-colour; }", UnresolvedVariableError),
    ],
    ids=["declaration", "variable"],
)
def test_invalid_css_fails_for_every_app_that_has_it(
    css: str, error: type[Exception], counted: CountedParse
) -> None:
    for parses in (1, 2):
        sheet = stylesheet.Stylesheet()
        sheet.add_source(css)
        with pytest.raises(error):
            sheet.parse()
        assert len(counted.calls) == parses


def test_an_argument_the_key_does_not_hold_is_refused(counted: CountedParse) -> None:
    sheet = stylesheet.Stylesheet()
    sheet.add_source("Label { width: 1; }")
    sheet.parse()
    ((given, named),) = counted.calls
    named["new_input"] = True

    with pytest.raises(TypeError, match="new_input"):
        stylesheet.parse(*given, **named)
