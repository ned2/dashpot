"""The GitHub gateway: how a failure is read, a cursor followed, a refresh bounded."""

from __future__ import annotations

import json
import unittest
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, override

import pytest

from dashpot.core.commands import (
    CommandError,
    CommandResult,
)
from dashpot.github.github import (
    CursorTrail,
    GitHubGateway,
    GitHubRequestError,
    LatestRateLimit,
    RateLimit,
    RateLimitPause,
    RefreshBudget,
    classify_failure_text,
    pause_diagnostics,
    rate_limit_diagnostics,
)

QUERY = "query { rateLimit { cost limit remaining resetAt } viewer { login } }"
RESET_AT = "2026-09-27T13:00:00Z"
RESET = datetime(2026, 9, 27, 13, 0, tzinfo=UTC)


def rate_limit_block(remaining: int, *, limit: int = 5000) -> dict[str, Any]:
    """The ``rateLimit`` selection as GitHub answers it beside a query's data."""
    return {
        "rateLimit": {
            "cost": 1,
            "limit": limit,
            "remaining": remaining,
            "resetAt": RESET_AT,
        }
    }


def rate_limit_reading(
    remaining: int, *, reset_at: datetime = RESET, read_at: datetime | None = None
) -> RateLimit:
    """A reading taken half an hour before its reset, unless the test says when."""
    return RateLimit(
        cost=2,
        limit=5000,
        remaining=remaining,
        reset_at=reset_at,
        read_at=read_at or reset_at - timedelta(minutes=30),
    )


def completed(stdout: str = "", stderr: str = "", returncode: int = 0) -> CommandResult:
    return CommandResult([], returncode, stdout, stderr)


class RecordingRunner:
    def __init__(self, *results: CommandResult | Exception) -> None:
        self.results = iter(results)
        self.calls: list[tuple[list[str], Path, float]] = []

    def __call__(self, args, cwd, timeout):
        self.calls.append((list(args), cwd, timeout))
        result = next(self.results)
        if isinstance(result, Exception):
            raise result
        return result


def gateway(*results: CommandResult | Exception) -> GitHubGateway:
    return GitHubGateway(Path("/repo"), timeout=7, runner=RecordingRunner(*results))


def graphql_failure(*, type: str, path: list[str | int], message: str) -> CommandResult:
    """The shape a real ``gh api graphql`` failure takes: body first, prose after."""
    body = json.dumps(
        {
            "data": {"node": None},
            "errors": [
                {"type": type, "path": path, "locations": [], "message": message}
            ],
        }
    )
    return completed(stdout=body, stderr=f"gh: {message}", returncode=1)


# GitHub's refusal of a request that carried no token, as ``gh`` 2.108.0 passed
# it on when its stored login could not be read, with a documentation address.
SENT_WITHOUT_TOKEN = (
    "API rate limit exceeded for 192.0.2.7. (But here's the good news: "
    "Authenticated requests get a higher rate limit. Check out the documentation "
    "for more details.)"
)


def error_body(message: str, **fields: str) -> str:
    """The JSON body of a request GitHub refused before running its query."""
    return json.dumps({"message": message, **fields})


class ClassificationTests(unittest.TestCase):
    def test_graphql_error_type_is_read_before_any_prose(self) -> None:
        # The message alone would read as a repository fault; the type wins.
        result = graphql_failure(
            type="FORBIDDEN",
            path=["node"],
            message="Could not resolve to a Repository; bad credentials",
        )

        with self.assertRaises(GitHubRequestError) as caught:
            gateway(result).graphql(QUERY, {})

        self.assertEqual("github-permission", caught.exception.code)
        self.assertEqual(("node",), caught.exception.path)

    def test_a_missing_issue_is_not_found_at_its_path(self) -> None:
        result = graphql_failure(
            type="NOT_FOUND",
            path=["node", "issue"],
            message="Could not resolve to an Issue with the number of 999999.",
        )

        with self.assertRaises(GitHubRequestError) as caught:
            gateway(result).graphql(QUERY, {})

        self.assertEqual("github-not-found", caught.exception.code)
        self.assertEqual(("node", "issue"), caught.exception.path)
        self.assertIn("999999", str(caught.exception))

    def test_rest_failure_reads_the_status_after_the_message(self) -> None:
        body = json.dumps({"message": "Not Found", "status": "404"})
        result = completed(stdout=body, stderr="gh: Not Found (HTTP 404)", returncode=1)

        with self.assertRaises(GitHubRequestError) as caught:
            gateway(result).rest("repos/ned2/missing")

        self.assertEqual("github-not-found", caught.exception.code)
        self.assertEqual("Not Found (HTTP 404)", str(caught.exception))

    def test_prose_without_a_body_is_read_by_status_then_text(self) -> None:
        cases = [
            ("HTTP 401: Bad credentials", "github-authentication"),
            (
                "gh: Resource not accessible by integration (HTTP 403)",
                "github-permission",
            ),
            ("gh: API rate limit exceeded for user (HTTP 403)", "github-rate-limit"),
            ("gh: Not Found (HTTP 404)", "github-not-found"),
            (
                "gh: You have exceeded a secondary rate limit (HTTP 429)",
                "github-rate-limit",
            ),
            ("gh: Server Error (HTTP 502)", "github-unavailable"),
            ("error connecting to api.github.com", "github-network"),
            ("something unexpected", "github-request"),
        ]
        for stderr, expected in cases:
            with self.subTest(stderr=stderr):
                with self.assertRaises(GitHubRequestError) as caught:
                    gateway(completed(stderr=stderr, returncode=1)).graphql(QUERY, {})
                self.assertEqual(expected, caught.exception.code)
                self.assertEqual(stderr, str(caught.exception))

    def test_gh_s_exit_code_for_no_credential_is_read_whatever_its_text(self) -> None:
        # Nothing here is a word the classifier reads as authentication.
        for stderr in ("To get started, please run:  gh auth login", "timed out", ""):
            for request in (
                lambda asked: asked.graphql(QUERY, {}),
                lambda asked: asked.graphql_result(QUERY, {}),
                lambda asked: asked.rest("repos/ned2/dashpot"),
            ):
                with self.subTest(stderr=stderr):
                    with self.assertRaises(GitHubRequestError) as caught:
                        request(gateway(completed(stderr=stderr, returncode=4)))
                    self.assertEqual("github-authentication", caught.exception.code)
                    self.assertEqual("missing", caught.exception.credential)

    def test_only_a_refused_credential_is_named_as_rejected(self) -> None:
        body = json.dumps({"message": "Bad credentials", "status": "401"})
        unauthorized = json.dumps(
            {"errors": [{"type": "UNAUTHORIZED", "message": "no"}]}
        )
        untyped = json.dumps({"errors": [{"message": "Bad credentials"}]})
        proxy = "Proxy Authentication Required"
        forbidden = json.dumps({"errors": [{"type": "FORBIDDEN", "message": "no"}]})
        cases = [
            (body, "", "github-authentication", "rejected"),
            ("", "gh: Expired (HTTP 401)", "github-authentication", "rejected"),
            (unauthorized, "", "github-authentication", "rejected"),
            (untyped, "", "github-authentication", "rejected"),
            ("", proxy, "github-authentication", None),
            (forbidden, "", "github-permission", None),
        ]
        for stdout, stderr, code, credential in cases:
            with self.subTest(stdout=stdout, stderr=stderr):
                result = completed(stdout=stdout, stderr=stderr, returncode=1)
                with self.assertRaises(GitHubRequestError) as caught:
                    gateway(result).graphql(QUERY, {})
                self.assertEqual(code, caught.exception.code)
                self.assertEqual(credential, caught.exception.credential)

    def test_a_request_sent_without_a_token_is_an_authentication_failure(self) -> None:
        ipv6 = SENT_WITHOUT_TOKEN.replace("192.0.2.7", "2001:db8::7")
        typed = json.dumps(
            {"errors": [{"type": "RATE_LIMITED", "message": SENT_WITHOUT_TOKEN}]}
        )
        short = json.dumps(
            {"errors": [{"type": "RATE_LIMIT", "message": SENT_WITHOUT_TOKEN}]}
        )
        untyped = json.dumps({"errors": [{"message": SENT_WITHOUT_TOKEN}]})
        cases = [
            (error_body(SENT_WITHOUT_TOKEN, documentation_url="https://x"), ""),
            (error_body(SENT_WITHOUT_TOKEN, status="403"), ""),
            (error_body(ipv6), ""),
            (error_body(SENT_WITHOUT_TOKEN.replace(" (", "\n(")), ""),
            ("", f"gh: {SENT_WITHOUT_TOKEN} (HTTP 403)"),
            ("", f"gh: {SENT_WITHOUT_TOKEN} (HTTP 429)"),
            (typed, ""),
            (short, ""),
            (untyped, ""),
        ]
        for stdout, stderr in cases:
            for request in (
                lambda asked: asked.graphql(QUERY, {}),
                lambda asked: asked.graphql_result(QUERY, {}),
                lambda asked: asked.rest("repos/ned2/dashpot"),
            ):
                with self.subTest(stdout=stdout, stderr=stderr):
                    asked = gateway(completed(stdout, stderr, returncode=1))
                    with self.assertRaises(GitHubRequestError) as caught:
                        request(asked)
                    self.assertEqual("github-authentication", caught.exception.code)
                    self.assertEqual("unsent", caught.exception.credential)
                    self.assertIsNone(asked.latest_rate_limit.pause)

    def test_a_signed_in_account_s_rate_limit_still_starts_a_pause(self) -> None:
        user = "API rate limit exceeded for user ID 1."
        support = f"{user} If you reach out to GitHub Support for help, please"
        graphql = json.dumps(
            {
                "errors": [
                    {
                        "type": "RATE_LIMIT",
                        "code": "graphql_rate_limit",
                        "message": "API rate limit already exceeded for user ID 1.",
                    }
                ]
            }
        )
        secondary = "You have exceeded a secondary rate limit. Please wait"
        advice = "Authenticated requests get a higher rate limit."
        cases = [
            (error_body(support), "", "primary"),
            (error_body(user, status="429"), "", "primary"),
            (
                error_body("API rate limit exceeded for installation ID 1."),
                "",
                "primary",
            ),
            (graphql, "", "primary"),
            ("", f"gh: {secondary} (HTTP 403)", "secondary"),
            (error_body(secondary), "", "secondary"),
            # Either part of the other refusal alone is not enough.
            (error_body(f"{user} {advice}"), "", "primary"),
            (error_body(f"API rate limit exceeded for 1. {advice}"), "", "primary"),
            (error_body("API rate limit exceeded for 192.0.2.7."), "", "primary"),
        ]
        for stdout, stderr, limit in cases:
            with self.subTest(stdout=stdout, stderr=stderr):
                asked = gateway(completed(stdout, stderr, returncode=1))
                with self.assertRaises(GitHubRequestError) as caught:
                    asked.graphql(QUERY, {})
                self.assertEqual("github-rate-limit", caught.exception.code)
                self.assertIsNone(caught.exception.credential)
                pause = asked.latest_rate_limit.pause
                assert pause is not None
                self.assertEqual(limit, pause.limit)

    def test_a_rate_limit_type_starts_a_pause_whatever_its_message_says(self) -> None:
        # Issue #823: GitHub's errors carry either type.
        for error_type in ("RATE_LIMIT", "RATE_LIMITED"):
            for message in ("Come back later.", "HTTP 401: Bad credentials", None):
                with self.subTest(type=error_type, message=message):
                    body = {"errors": [{"type": error_type, "message": message}]}
                    asked = gateway(completed(json.dumps(body), returncode=1))
                    with self.assertRaises(GitHubRequestError) as caught:
                        asked.graphql(QUERY, {})
                    self.assertEqual("github-rate-limit", caught.exception.code)
                    self.assertIsNotNone(asked.latest_rate_limit.pause)

    def test_permission_prose_is_never_read_as_an_expired_login(self) -> None:
        # Both families of words in one message: the resource, not the login,
        # is what GitHub refused.
        text = "Resource not accessible by integration; check your authentication"

        self.assertEqual("github-permission", classify_failure_text(text))

    def test_runner_failures_keep_their_own_codes(self) -> None:
        cases = [
            (CommandError("command timed out after 7s: gh"), "github-timeout"),
            (CommandError("command not found: gh"), "github-cli-unavailable"),
            (OSError("[Errno 24] Too many open files"), "github-request"),
        ]
        for failure, expected in cases:
            with self.subTest(code=expected):
                with self.assertRaises(GitHubRequestError) as caught:
                    gateway(failure).graphql(QUERY, {})
                self.assertEqual(expected, caught.exception.code)

    def test_errors_beside_data_fail_the_request_even_on_exit_zero(self) -> None:
        body = json.dumps(
            {
                "data": {"viewer": {"login": "ned2"}},
                "errors": [{"message": "Resource not accessible by integration"}],
            }
        )

        with self.assertRaises(GitHubRequestError) as caught:
            gateway(completed(body)).graphql(QUERY, {})

        self.assertEqual("github-permission", caught.exception.code)
        self.assertEqual((), caught.exception.path)

    def test_malformed_answers_are_malformed_response(self) -> None:
        cases = [
            ("not-json", "GitHub returned malformed JSON"),
            # Nested too deeply to decode: ``json`` raises ``RecursionError``.
            ("[" * 200_000, "GitHub returned malformed JSON"),
            ("[]", "GitHub response is not an object"),
            (json.dumps({"errors": "no"}), "malformed GraphQL errors value"),
            (json.dumps({"data": "no"}), "no data object"),
        ]
        for stdout, detail in cases:
            with self.subTest(stdout=stdout):
                with self.assertRaises(GitHubRequestError) as caught:
                    gateway(completed(stdout)).graphql(QUERY, {})
                self.assertEqual("github-malformed-response", caught.exception.code)
                self.assertIn(detail, str(caught.exception))


class RequestTests(unittest.TestCase):
    def test_variables_are_typed_by_their_python_type(self) -> None:
        runner = RecordingRunner(completed(json.dumps({"data": {}})))
        gate = GitHubGateway(Path("/repo"), timeout=7, runner=runner)

        gate.graphql(QUERY, {"id": "R_1", "number": 9})

        args, cwd, timeout = runner.calls[0]
        self.assertEqual(["gh", "api", "graphql", "-f", f"query={QUERY}"], args[:5])
        self.assertEqual(["-f", "id=R_1", "-F", "number=9"], args[5:])
        self.assertEqual((Path("/repo"), 7), (cwd, timeout))

    def test_a_list_variable_is_sent_one_item_per_flag(self) -> None:
        runner = RecordingRunner(completed(json.dumps({"data": {}})))
        gate = GitHubGateway(Path("/repo"), runner=runner)

        gate.graphql(QUERY, {"ids": ["I_1", "I_2"]})

        self.assertEqual(["-f", "ids[]=I_1", "-f", "ids[]=I_2"], runner.calls[0][0][5:])

    def test_a_tolerated_error_leaves_the_answer_usable(self) -> None:
        body = json.dumps(
            {
                "data": {"nodes": [{"id": "I_1"}, None]},
                "errors": [
                    {"type": "NOT_FOUND", "path": ["nodes", 1], "message": "gone"}
                ],
            }
        )
        # gh exits 1 whenever errors are present, whatever the data beside.
        answered = completed(stdout=body, stderr="gh: gone", returncode=1)

        data = gateway(answered).graphql(
            QUERY, {"ids": ["I_1", "I_2"]}, tolerated=frozenset({"NOT_FOUND"})
        )

        self.assertEqual([{"id": "I_1"}, None], data["nodes"])

    def test_an_error_outside_the_tolerated_types_still_fails(self) -> None:
        for errors in (
            [
                {"type": "NOT_FOUND", "path": ["nodes", 0], "message": "gone"},
                {"type": "FORBIDDEN", "path": ["nodes", 1], "message": "no"},
            ],
            [{"path": ["nodes", 0], "message": "untyped"}],
        ):
            with self.subTest(errors=errors):
                body = json.dumps({"data": {"nodes": [None, None]}, "errors": errors})
                answered = completed(stdout=body, stderr="gh: failed", returncode=1)
                with self.assertRaises(GitHubRequestError):
                    gateway(answered).graphql(
                        QUERY,
                        {"ids": ["I_1", "I_2"]},
                        tolerated=frozenset({"NOT_FOUND"}),
                    )

    def test_the_rate_limit_is_read_beside_every_answer(self) -> None:
        answered = json.dumps(
            {
                "data": {
                    "rateLimit": {
                        "cost": 6,
                        "limit": 5000,
                        "remaining": 400,
                        "resetAt": "2026-09-04T01:00:00Z",
                    },
                    "viewer": {"login": "ned2"},
                }
            }
        )
        gate = gateway(
            completed(answered),
            completed(json.dumps({"data": {"rateLimit": {"cost": "x"}}})),
        )

        data = gate.graphql(QUERY, {})
        self.assertEqual({"login": "ned2"}, data["viewer"])
        rate_limit = gate.rate_limit
        assert rate_limit is not None
        self.assertEqual(
            (6, 5000, 400, datetime(2026, 9, 4, 1, 0, tzinfo=UTC)),
            (
                rate_limit.cost,
                rate_limit.limit,
                rate_limit.remaining,
                rate_limit.reset_at,
            ),
        )
        self.assertTrue(rate_limit.low)

        # A malformed block leaves the last well-formed reading in place.
        gate.graphql(QUERY, {})
        self.assertIs(rate_limit, gate.rate_limit)

    def test_a_partial_answer_carries_the_rate_limit_of_its_own_response(
        self,
    ) -> None:
        body = json.dumps(
            {
                "data": {**rate_limit_block(remaining=300), "search": None},
                "errors": [{"type": "FORBIDDEN", "path": ["search"], "message": "no"}],
            }
        )
        gate = gateway(
            completed(stdout=body, stderr="gh: no", returncode=1),
            completed(json.dumps({"data": {"search": None}})),
        )

        answered = gate.graphql_result(QUERY, {})

        self.assertEqual(
            [{"type": "FORBIDDEN", "path": ["search"], "message": "no"}],
            list(answered.errors),
        )
        self.assertIsNone(answered.data["search"])
        assert answered.rate_limit is not None
        self.assertEqual(
            (1, 5000, 300, RESET),
            (
                answered.rate_limit.cost,
                answered.rate_limit.limit,
                answered.rate_limit.remaining,
                answered.rate_limit.reset_at,
            ),
        )
        self.assertEqual(answered.rate_limit, gate.rate_limit)

        # A response without a reading reports none of its own, while the
        # gateway keeps the last one GitHub gave.
        unread = gate.graphql_result(QUERY, {})
        self.assertIsNone(unread.rate_limit)
        self.assertEqual(answered.rate_limit, gate.rate_limit)

    def test_gateways_sharing_a_reading_report_the_latest_any_of_them_read(
        self,
    ) -> None:
        shared = LatestRateLimit()
        first = GitHubGateway(
            Path("/repo"),
            runner=RecordingRunner(
                completed(json.dumps({"data": rate_limit_block(400)}))
            ),
            latest_rate_limit=shared,
        )
        second = GitHubGateway(
            Path("/repo"),
            runner=RecordingRunner(
                completed(json.dumps({"data": rate_limit_block(390)}))
            ),
            latest_rate_limit=shared,
        )
        alone = gateway(completed(json.dumps({"data": rate_limit_block(4000)})))

        first.graphql(QUERY, {})
        second.graphql_result(QUERY, {})
        alone.graphql(QUERY, {})

        for gate in (first, second):
            with self.subTest(gate=gate):
                assert gate.rate_limit is not None
                self.assertEqual(390, gate.rate_limit.remaining)
        assert shared.reading is not None
        self.assertEqual(390, shared.reading.remaining)
        # A gateway given no shared reading keeps its own.
        assert alone.rate_limit is not None
        self.assertEqual(4000, alone.rate_limit.remaining)

    def test_an_older_reading_answered_late_does_not_replace_a_newer_one(
        self,
    ) -> None:
        shared = LatestRateLimit()
        newer = rate_limit_reading(390)
        # The window is the reset's instant, whatever offset names it.
        older = rate_limit_reading(
            400, reset_at=RESET.astimezone(timezone(timedelta(hours=2)))
        )
        next_hour = rate_limit_reading(4999, reset_at=RESET + timedelta(hours=1))

        shared.record(newer)
        shared.record(older)
        self.assertIs(newer, shared.reading)
        # A new hour's window starts with its points restored.
        shared.record(next_hour)
        self.assertIs(next_hour, shared.reading)

    @pytest.mark.usefixtures("local_clock_ten_hours_ahead")
    def test_a_low_rate_limit_is_one_warning_naming_what_remains(self) -> None:
        (warning,) = rate_limit_diagnostics(rate_limit_reading(499), "github")

        self.assertEqual(
            ("github", "github-rate-limit-low", "warning"),
            (warning.source, warning.code, warning.severity),
        )
        # Both times are on the local clock, with the offset that names it.
        self.assertEqual(
            "GitHub GraphQL rate limit low as of 22:30:00 +10:00: 499 of 5000 "
            "points remained; the window was due to reset at 23:00:00 +10:00; "
            "the last request cost 2",
            warning.message,
        )
        self.assertEqual((), rate_limit_diagnostics(rate_limit_reading(500), "github"))
        self.assertEqual((), rate_limit_diagnostics(None, "github"))

    def test_a_reset_that_does_not_read_as_an_instant_leaves_the_reading_unread(
        self,
    ) -> None:
        for reset in (
            "soon",
            "",
            "2026-13-01T00:00:00Z",
            1_790_000_000,
            None,
            # Instants that overflow on a clock on one side of UTC or the other.
            "0001-01-01T00:00:00Z",
            "0001-01-01T00:00:00+10:00",
            "9999-12-31T23:59:59Z",
        ):
            with self.subTest(reset=reset):
                block = rate_limit_block(499)
                block["rateLimit"]["resetAt"] = reset
                gate = gateway(answered(400), completed(json.dumps({"data": block})))
                gate.graphql(QUERY, {})
                held = gate.rate_limit

                self.assertIsNone(gate.graphql_result(QUERY, {}).rate_limit)
                # The last reading GitHub gave whole stays, as for a
                # malformed number.
                assert held is not None
                self.assertIs(held, gate.rate_limit)

    def test_rest_returns_the_object(self) -> None:
        gate = gateway(completed(json.dumps({"node_id": "R_1", "full_name": "a/b"})))

        self.assertEqual({"node_id": "R_1", "full_name": "a/b"}, gate.rest("repos/a/b"))


class Clock:
    """A settable clock, half an hour before ``RESET_AT``."""

    def __init__(self) -> None:
        self.now = datetime(2026, 9, 27, 12, 30, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


def answered(remaining: int = 4000) -> CommandResult:
    return completed(json.dumps({"data": rate_limit_block(remaining)}))


def primary_refusal() -> CommandResult:
    return graphql_failure(
        type="RATE_LIMITED",
        path=[],
        message="API rate limit already exceeded for user ID 1.",
    )


def secondary_refusal() -> CommandResult:
    return completed(
        stderr="gh: You have exceeded a secondary rate limit (HTTP 403)",
        returncode=1,
    )


def test_a_low_warning_stays_true_after_its_reset_passes_with_no_request(
    local_clock_either_side_of_utc: str,
) -> None:
    clock = Clock()
    shared = LatestRateLimit(clock=clock)
    gate = GitHubGateway(
        Path("/repo"), runner=RecordingRunner(answered(100)), latest_rate_limit=shared
    )
    gate.graphql(QUERY, {})
    before = rate_limit_diagnostics(shared.reading, "github")

    clock.advance(hours=8)
    after = rate_limit_diagnostics(shared.reading, "github")

    # It stays, as ADR 0061 accepts, dated by the response rather than now.
    assert after == before
    (warning,) = after
    read, reset = {
        "-08:00": ("04:30:00 -08:00", "05:00:00 -08:00"),
        "+10:00": ("22:30:00 +10:00", "23:00:00 +10:00"),
    }[local_clock_either_side_of_utc]
    assert warning.message == (
        f"GitHub GraphQL rate limit low as of {read}: 100 of 5000 points "
        f"remained; the window was due to reset at {reset}; the last request cost 1"
    )


class RateLimitPauseTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.clock = Clock()
        self.shared = LatestRateLimit(clock=self.clock)

    def sharing(self, *results: CommandResult) -> tuple[GitHubGateway, RecordingRunner]:
        runner = RecordingRunner(*results)
        return (
            GitHubGateway(Path("/repo"), runner=runner, latest_rate_limit=self.shared),
            runner,
        )

    def refuse(self, gate: GitHubGateway) -> None:
        with self.assertRaises(GitHubRequestError) as caught:
            gate.graphql(QUERY, {})
        self.assertEqual("github-rate-limit", caught.exception.code)

    def held(self, gate: GitHubGateway, runner: RecordingRunner) -> str:
        """Ask through ``gate`` while paused: refused without running ``gh``."""
        sent = len(runner.calls)
        with self.assertRaises(GitHubRequestError) as caught:
            gate.graphql_result(QUERY, {})
        self.assertEqual(sent, len(runner.calls))
        self.assertEqual("github-rate-limit", caught.exception.code)
        return str(caught.exception)

    def wait(self) -> timedelta:
        """How long the pause in force holds requests from now."""
        pause = self.shared.pause
        assert pause is not None
        return pause.until - self.clock.now

    @pytest.mark.usefixtures("local_clock_ten_hours_ahead")
    def test_a_refusal_with_the_points_low_holds_every_gateway_until_the_reset(
        self,
    ) -> None:
        first, first_runner = self.sharing(answered(40), primary_refusal(), answered())
        second, second_runner = self.sharing(answered())

        first.graphql(QUERY, {})
        self.refuse(first)

        pause = self.shared.pause
        assert pause is not None
        self.assertEqual(
            ("primary", datetime(2026, 9, 27, 13, tzinfo=UTC)),
            (pause.limit, pause.until),
        )
        self.assertIn(
            "paused until 23:00:00 +10:00 after", self.held(second, second_runner)
        )

        self.clock.advance(minutes=30)
        self.assertIsNone(self.shared.pause)
        second.graphql(QUERY, {})
        first.graphql(QUERY, {})
        self.assertEqual((3, 1), (len(first_runner.calls), len(second_runner.calls)))

    def test_a_refusal_with_the_points_ample_backs_off_doubling_until_one_answers(
        self,
    ) -> None:
        # The reading's reset is ahead, but its points do not explain a refusal.
        gate, runner = self.sharing(
            answered(),
            primary_refusal(),
            primary_refusal(),
            answered(),
            primary_refusal(),
        )
        gate.graphql(QUERY, {})
        waits: list[timedelta] = []
        for _ in range(2):
            self.refuse(gate)
            waits.append(self.wait())
            self.held(gate, runner)
            self.clock.now += waits[-1]

        gate.graphql(QUERY, {})
        self.refuse(gate)
        waits.append(self.wait())

        self.assertEqual(
            [timedelta(minutes=1), timedelta(minutes=2), timedelta(minutes=1)], waits
        )
        self.assertEqual(5, len(runner.calls))

    def test_the_backoff_stops_doubling_at_an_hour(self) -> None:
        waits: list[timedelta] = []
        # Far past the refusals in a row at which doubling a minute would
        # outgrow ``timedelta``.
        for _ in range(100):
            self.shared.refused(self.shared.admit(), "primary")
            waits.append(self.wait())
            self.clock.now += waits[-1]

        self.assertEqual(
            [timedelta(minutes=minutes) for minutes in (1, 2, 4, 8, 16, 32)],
            waits[:6],
        )
        self.assertEqual({timedelta(hours=1)}, set(waits[6:]))

    def test_a_secondary_limit_backs_off_even_with_the_points_low(self) -> None:
        gate, _ = self.sharing(answered(40), secondary_refusal())

        gate.graphql(QUERY, {})
        self.refuse(gate)

        pause = self.shared.pause
        assert pause is not None
        self.assertEqual("secondary", pause.limit)
        self.assertEqual(timedelta(minutes=1), self.wait())

    def test_a_lifted_pause_sends_one_attempt_whose_answer_ends_it(self) -> None:
        gate, runner = self.sharing(
            secondary_refusal(), secondary_refusal(), answered()
        )
        other, other_runner = self.sharing(answered())

        self.refuse(gate)
        self.shared.lift()
        # The attempt is refused too: the pause restarts, still doubling.
        self.refuse(gate)
        self.assertEqual(timedelta(minutes=2), self.wait())
        self.held(other, other_runner)

        self.shared.lift()
        gate.graphql(QUERY, {})
        self.assertIsNone(self.shared.pause)
        other.graphql(QUERY, {})
        self.assertEqual((3, 1), (len(runner.calls), len(other_runner.calls)))

    def test_a_lifted_pause_holds_every_request_but_its_attempt(self) -> None:
        self.shared.refused(self.shared.admit(), "primary")
        started = self.shared.pause

        self.shared.lift()
        self.shared.admit()
        with self.assertRaises(GitHubRequestError):
            self.shared.admit()
        # The attempt failed some other way, so it reported no outcome: the
        # pause stays in force, and holds the next request too.
        self.assertEqual(started, self.shared.pause)
        with self.assertRaises(GitHubRequestError):
            self.shared.admit()

        self.shared.lift()
        attempt = self.shared.admit()
        self.shared.answered(attempt)
        self.assertIsNone(self.shared.pause)

    def test_an_attempt_github_answers_with_another_error_leaves_the_pause(
        self,
    ) -> None:
        gate, runner = self.sharing(
            primary_refusal(),
            graphql_failure(type="FORBIDDEN", path=[], message="denied"),
        )
        self.refuse(gate)

        self.shared.lift()
        with self.assertRaises(GitHubRequestError) as caught:
            gate.graphql(QUERY, {})

        self.assertEqual("github-permission", caught.exception.code)
        self.assertEqual(timedelta(minutes=1), self.wait())
        self.held(gate, runner)
        self.assertEqual(2, len(runner.calls))

    def test_lifting_without_a_pause_changes_nothing(self) -> None:
        self.shared.lift()

        self.assertIsNone(self.shared.pause)
        self.shared.refused(self.shared.admit(), "primary")
        self.assertEqual(timedelta(minutes=1), self.wait())

    def test_a_request_sent_before_a_pause_neither_extends_nor_ends_it(self) -> None:
        earlier = self.shared.admit()
        refused = self.shared.admit()
        self.shared.refused(refused, "primary")
        started = self.shared.pause

        self.shared.refused(earlier, "primary")
        self.assertIs(started, self.shared.pause)
        self.shared.answered(earlier)
        self.assertIs(started, self.shared.pause)
        assert started is not None
        self.clock.now = started.until
        # The earlier answer did not clear the refusals in a row either.
        self.shared.refused(self.shared.admit(), "primary")
        self.assertEqual(timedelta(minutes=2), self.wait())

    def test_another_failure_does_not_pause(self) -> None:
        gate, runner = self.sharing(
            graphql_failure(type="FORBIDDEN", path=[], message="denied"), answered()
        )

        with self.assertRaises(GitHubRequestError):
            gate.graphql(QUERY, {})

        self.assertIsNone(self.shared.pause)
        gate.graphql(QUERY, {})
        self.assertEqual(2, len(runner.calls))

    @pytest.mark.usefixtures("local_clock_ten_hours_ahead")
    def test_a_pause_is_one_warning_naming_when_queries_resume(self) -> None:
        until = datetime(2026, 9, 27, 13, 0, 5, 250_000, tzinfo=UTC)

        (primary,) = pause_diagnostics(RateLimitPause("primary", until), "github")
        (secondary,) = pause_diagnostics(RateLimitPause("secondary", until), "github")

        self.assertEqual(
            ("github", "github-rate-limit-paused", "warning"),
            (primary.source, primary.code, primary.severity),
        )
        self.assertEqual(
            "GitHub queries paused until 23:00:05 +10:00 after GitHub refused "
            "one for its rate limit; a manual refresh tries once",
            primary.message,
        )
        self.assertIn("for its secondary rate limit", secondary.message)
        self.assertEqual((), pause_diagnostics(None, "github"))


class CursorTrailTests(unittest.TestCase):
    def test_a_missing_or_repeated_cursor_is_a_pagination_fault(self) -> None:
        trail = CursorTrail("Issue collection")

        self.assertEqual("c1", trail.follow("c1"))
        self.assertEqual("c2", trail.follow("c2"))
        for bad in (None, "", "c1"):
            with self.subTest(cursor=bad):
                with self.assertRaises(GitHubRequestError) as caught:
                    trail.follow(bad)
                self.assertEqual("github-pagination", caught.exception.code)
                self.assertIn("Issue collection", str(caught.exception))


class RefreshBudgetTests(unittest.TestCase):
    def test_requests_are_spent_until_the_count_is_exhausted(self) -> None:
        meter = RefreshBudget(seconds=60, requests=2).start(lambda: 0.0)

        meter.next_request("0 Issues")
        meter.next_request("100 Issues")
        with self.assertRaises(GitHubRequestError) as caught:
            meter.next_request("200 Issues")

        self.assertEqual("github-refresh-budget", caught.exception.code)
        self.assertEqual(
            "GitHub refresh abandoned after 2 requests in 0.0s with 200 Issues; "
            "the budget is 2 requests or 60s",
            str(caught.exception),
        )

    def test_time_is_checked_before_each_request(self) -> None:
        clock = iter([0.0, 1.0, 61.5])
        meter = RefreshBudget(seconds=60, requests=25).start(lambda: next(clock))

        meter.next_request("0 Issues")
        with self.assertRaises(GitHubRequestError) as caught:
            meter.next_request("100 Issues")

        self.assertIn(
            "after 1 requests in 61.5s with 100 Issues", str(caught.exception)
        )
        self.assertEqual(1, meter.requests)


if __name__ == "__main__":
    unittest.main()
