"""The observation runner coalesces requests onto the key in flight, without an app."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import get_args, override

import pytest
from textual.message import Message

from app_harness import issue, workspace_snapshot
from dashpot.core.event_log import EventLog, Span, current_span
from dashpot.core.git import GitError
from dashpot.core.runtime_events import (
    KeyOutcome,
    ObservationAttributes,
    ProcessIdentity,
    RefreshAttributes,
    SpanEnded,
)
from dashpot.observation.keys import (
    AGENT_RUNS_KEY,
    ObservationKey,
    ObservationOutcome,
    ObservationTicket,
)
from dashpot.observation.observation_store import StoreChange, WorkspaceObservationStore
from dashpot.observation.paged_store import PagedObservationStore
from dashpot.ui.messages import ObservationFinished, ObservationTrigger
from dashpot.ui.observation_runner import (
    COALESCED_TRIGGERS,
    Acceptance,
    DroppedObservation,
    FailedObservation,
    ObservationRunner,
    PublishedObservation,
    observation_attributes,
    refresh_pool_size,
)
from dashpot.ui.refresh_spans import KeySpan, Refresh
from helpers import reread

ALPHA = ObservationKey("issues", "alpha")
BETA = ObservationKey("issues", "beta")
TARGETS = ObservationKey("targets", "alpha")


@dataclass
class OffLoopCall:
    """One operation the runner asked the host to run, held until landed."""

    name: str
    group: str
    operation: Callable[[], ObservationOutcome]
    on_done: Callable[[ObservationOutcome | None, str | None], Message]

    def land(self, *, error: str | None = None) -> ObservationFinished:
        """Run the operation, or fail it, and build the message it would post."""
        message = (
            self.on_done(None, error)
            if error is not None
            else self.on_done(self.operation(), None)
        )
        assert isinstance(message, ObservationFinished)
        return message


class FakeTimer:
    def __init__(self) -> None:
        self.stopped = False

    def stop(self) -> None:
        self.stopped = True


class FakeHost:
    """Record what the runner asks for; nothing runs until a test lands it."""

    def __init__(self) -> None:
        self.calls: list[OffLoopCall] = []
        self.timers: list[tuple[float, Callable[[], None], FakeTimer]] = []
        self.alerts = 0

    def run_off_loop(
        self,
        name: str,
        group: str,
        operation: Callable[[], ObservationOutcome],
        on_done: Callable[[ObservationOutcome | None, str | None], Message],
        *,
        executor: ThreadPoolExecutor | None = None,
    ) -> None:
        assert executor is not None
        self.calls.append(OffLoopCall(name, group, operation, on_done))

    def set_timer(
        self, delay: float, callback: Callable[[], None], *, name: str | None = None
    ) -> FakeTimer:
        timer = FakeTimer()
        self.timers.append((delay, callback, timer))
        return timer

    def update_alert(self) -> None:
        self.alerts += 1

    def pop_call(self, key: ObservationKey) -> OffLoopCall:
        """Take the one started observation of ``key``."""
        matching = [call for call in self.calls if call.group == key.group]
        assert len(matching) == 1, [call.group for call in self.calls]
        self.calls.remove(matching[0])
        return matching[0]

    def fire_timer(self) -> None:
        _delay, callback, _timer = self.timers.pop(0)
        callback()


@dataclass
class FakeScheduler:
    """Mint one generation per key and script what a publish changes."""

    all_keys: tuple[ObservationKey, ...] = (ALPHA, BETA)
    follow_up_keys: tuple[ObservationKey, ...] = ()
    changes_per_publish: list[StoreChange] = field(default_factory=list)
    generations: dict[ObservationKey, int] = field(default_factory=dict)
    observed: list[ObservationTicket] = field(default_factory=list)
    published: int = 0

    def keys(self, project_id: str | None = None) -> Sequence[ObservationKey]:
        return self.all_keys

    def request(self, keys: Sequence[ObservationKey]) -> list[ObservationTicket]:
        tickets = []
        for key in keys:
            self.generations[key] = self.generations.get(key, 0) + 1
            tickets.append(ObservationTicket(key, self.generations[key]))
        return tickets

    def is_current(self, ticket: ObservationTicket) -> bool:
        return self.generations.get(ticket.key) == ticket.generation

    def observe(self, ticket: ObservationTicket) -> ObservationOutcome:
        self.observed.append(ticket)
        return ObservationOutcome(ticket, accepted=self.is_current(ticket))

    def publish(self, store: WorkspaceObservationStore) -> list[StoreChange]:
        self.published += 1
        return list(self.changes_per_publish)

    def follow_ups(self, changes: Sequence[StoreChange]) -> Sequence[ObservationKey]:
        return self.follow_up_keys if changes else ()


def runner(
    scheduler: FakeScheduler | None = None, host: FakeHost | None = None
) -> tuple[ObservationRunner, FakeScheduler, FakeHost]:
    scheduler = scheduler or FakeScheduler()
    host = host or FakeHost()
    return (
        ObservationRunner(
            scheduler, PagedObservationStore(), host, indicator_seconds=0.5
        ),
        scheduler,
        host,
    )


def pending_triggers(
    observations: ObservationRunner,
) -> dict[ObservationKey, ObservationTrigger]:
    """The trigger each queued rerun will run under, by key."""
    return {key: rerun.trigger for key, rerun in observations.pending_reruns.items()}


def landed(observations: ObservationRunner, message: ObservationFinished) -> Acceptance:
    """Finish ``message`` and return what the runner presented for it."""
    presented: list[Acceptance] = []
    observations.finish(message, presented.append)
    assert len(presented) == 1
    return presented[0]


def test_a_request_during_an_observation_in_flight_reruns_once() -> None:
    observations, scheduler, host = runner()
    observations.schedule([ALPHA], "initial")
    running = host.pop_call(ALPHA)
    assert observations.in_flight == {ALPHA: 1}

    # Two presses while the observation runs: neither mints a new ticket,
    # and together they queue exactly one rerun under the latest trigger.
    observations.schedule([ALPHA], "cleanup")
    observations.schedule([ALPHA], "manual")
    assert host.calls == []
    assert scheduler.generations == {ALPHA: 1}
    assert pending_triggers(observations) == {ALPHA: "manual"}

    assert isinstance(landed(observations, running.land()), PublishedObservation)
    rerun = host.pop_call(ALPHA)
    assert pending_triggers(observations) == {}
    assert observations.in_flight == {ALPHA: 2}
    assert rerun.land().trigger == "manual"


def test_distinct_keys_run_independently() -> None:
    observations, scheduler, host = runner()
    observations.schedule([ALPHA], "initial")
    alpha = host.pop_call(ALPHA)

    # A request for another key runs at once; only Alpha is held.
    observations.schedule([ALPHA, BETA], "manual")
    beta = host.pop_call(BETA)
    assert observations.in_flight == {ALPHA: 1, BETA: 1}
    assert pending_triggers(observations) == {ALPHA: "manual"}

    landed(observations, beta.land())
    assert observations.in_flight == {ALPHA: 1}
    assert host.calls == []
    landed(observations, alpha.land())
    assert scheduler.generations == {ALPHA: 2, BETA: 1}


def test_only_the_first_observation_of_a_key_is_pending() -> None:
    observations, _scheduler, host = runner()
    observations.schedule([TARGETS], "initial")
    first = host.pop_call(TARGETS)
    assert observations.first_observations_in_flight == (TARGETS,)

    landed(observations, first.land())
    observations.schedule([TARGETS], "timer")
    host.pop_call(TARGETS)

    assert observations.first_observations_in_flight == ()


@pytest.mark.parametrize("trigger", sorted(COALESCED_TRIGGERS))
def test_a_coalesced_trigger_queues_no_rerun(trigger: ObservationTrigger) -> None:
    observations, scheduler, host = runner()
    observations.schedule([ALPHA], "initial")
    running = host.pop_call(ALPHA)

    observations.schedule([ALPHA], trigger)
    assert pending_triggers(observations) == {}
    assert not observations.refreshing_visible

    landed(observations, running.land())
    assert host.calls == []
    assert scheduler.generations == {ALPHA: 1}


@pytest.mark.parametrize(
    "trigger",
    [
        t
        for t in ("initial", "manual", "fetch", "cleanup")
        if t not in COALESCED_TRIGGERS
    ],
)
def test_every_other_trigger_reruns_after_the_running_observation(
    trigger: ObservationTrigger,
) -> None:
    observations, _scheduler, host = runner()
    observations.schedule([ALPHA], "timer")
    running = host.pop_call(ALPHA)

    observations.schedule([ALPHA], trigger)
    assert pending_triggers(observations) == {ALPHA: trigger}
    landed(observations, running.land())
    assert host.pop_call(ALPHA).land().trigger == trigger


def test_rerun_in_flight_overrides_the_trigger_rule() -> None:
    observations, _scheduler, host = runner()
    observations.schedule([ALPHA], "initial")
    host.pop_call(ALPHA)

    observations.schedule([ALPHA], "timer", rerun_in_flight=True)
    assert pending_triggers(observations) == {ALPHA: "timer"}
    observations.schedule([BETA], "manual", rerun_in_flight=False)
    host.pop_call(BETA)
    observations.schedule([BETA], "manual", rerun_in_flight=False)
    assert pending_triggers(observations) == {ALPHA: "timer"}


def test_a_coalesced_press_shows_refreshing_at_once() -> None:
    observations, _scheduler, host = runner()
    observations.schedule([ALPHA], "initial")
    host.pop_call(ALPHA)
    # The indicator waits for its delay; nothing has been shown yet.
    assert len(host.timers) == 1
    assert host.timers[0][0] == pytest.approx(0.5)
    assert observations.refreshing == ()
    assert host.alerts == 0

    observations.schedule([ALPHA], "manual")
    assert observations.refreshing == (ALPHA,)
    assert host.alerts == 1
    # A second coalesced press changes nothing already shown.
    observations.schedule([ALPHA], "manual")
    assert host.alerts == 1


def test_the_indicator_shows_the_keys_still_in_flight_after_its_delay() -> None:
    observations, _scheduler, host = runner()
    observations.schedule([ALPHA, BETA], "initial")
    alpha = host.pop_call(ALPHA)
    host.pop_call(BETA)

    landed(observations, alpha.land())
    assert observations.indicator_timer is not None
    host.fire_timer()
    assert reread(lambda: observations.indicator_timer) is None
    assert observations.refreshing == (BETA,)


def test_a_quick_observation_stops_the_indicator_before_it_fires() -> None:
    observations, _scheduler, host = runner()
    observations.schedule([ALPHA], "initial")
    running = host.pop_call(ALPHA)
    _delay, _callback, timer = host.timers[0]

    landed(observations, running.land())
    assert timer.stopped
    assert observations.indicator_timer is None
    assert not observations.refreshing_visible
    # A timer that had already queued its callback shows nothing.
    observations.show_refreshing()
    assert observations.refreshing == ()


def test_a_queued_rerun_keeps_the_indicator_up_between_observations() -> None:
    observations, _scheduler, host = runner()
    observations.schedule([ALPHA], "initial")
    running = host.pop_call(ALPHA)
    observations.schedule([ALPHA], "manual")
    assert observations.refreshing_visible

    landed(observations, running.land())
    # The rerun is in flight now, and the indicator never blinked off.
    assert observations.refreshing == (ALPHA,)
    assert observations.indicator_timer is not None


def test_a_failure_is_recorded_once_and_a_recovery_is_reported() -> None:
    observations, _scheduler, host = runner()
    observations.schedule([ALPHA], "manual")
    failed = landed(observations, host.pop_call(ALPHA).land(error="boom"))
    assert isinstance(failed, FailedObservation)
    assert failed == FailedObservation("manual", "Refresh failed: boom", True)
    assert failed.announced
    assert observations.errors == {ALPHA: "Refresh failed: boom"}

    observations.schedule([ALPHA], "timer")
    repeated = landed(observations, host.pop_call(ALPHA).land(error="boom"))
    assert isinstance(repeated, FailedObservation)
    assert repeated == FailedObservation("timer", "Refresh failed: boom", False)
    assert not repeated.announced

    observations.schedule([ALPHA], "manual")
    recovered = landed(observations, host.pop_call(ALPHA).land())
    assert isinstance(recovered, PublishedObservation)
    assert recovered == PublishedObservation("manual", True, ())
    assert recovered.announced
    assert observations.errors == {}


def test_a_superseded_outcome_is_dropped() -> None:
    observations, scheduler, host = runner()
    observations.schedule([ALPHA], "initial")
    stale = host.pop_call(ALPHA)
    # The scheduler moved on; the old ticket's failure and result are stale.
    scheduler.request([ALPHA])
    assert landed(observations, stale.land(error="late")) == DroppedObservation(
        "initial"
    )
    assert observations.errors == {}
    assert landed(observations, stale.land()) == DroppedObservation("initial")
    assert scheduler.published == 0


def test_a_publish_with_changes_schedules_its_follow_ups_whatever_the_trigger() -> None:
    change = StoreChange(agent_dependency_project_ids=frozenset({"alpha"}))
    scheduler = FakeScheduler(
        all_keys=(ALPHA, TARGETS),
        follow_up_keys=(TARGETS,),
        changes_per_publish=[change],
    )
    observations, _scheduler, host = runner(scheduler)
    observations.schedule([ALPHA, TARGETS], "timer")
    alpha = host.pop_call(ALPHA)
    targets = host.pop_call(TARGETS)

    published = landed(observations, alpha.land())
    assert published == PublishedObservation("timer", False, (change,))
    # The follow-up was already in flight, so a tick still reruns it.
    assert pending_triggers(observations) == {TARGETS: "timer"}
    landed(observations, targets.land())
    assert host.pop_call(TARGETS).land().trigger == "timer"


def test_the_rerun_is_scheduled_even_when_presenting_fails() -> None:
    observations, _scheduler, host = runner()
    observations.schedule([ALPHA], "initial")
    running = host.pop_call(ALPHA)
    observations.schedule([ALPHA], "manual")

    def explode(_landed: Acceptance) -> None:
        raise RuntimeError("render failed")

    with pytest.raises(RuntimeError, match="render failed"):
        observations.finish(running.land(), explode)
    assert pending_triggers(observations) == {}
    assert host.pop_call(ALPHA).land().trigger == "manual"


def project_keys(count: int) -> list[ObservationKey]:
    """The dashboard's keys for ``count`` Projects: one targets key each, then Agent Runs."""
    return [
        *(ObservationKey("targets", f"project-{index}") for index in range(count)),
        AGENT_RUNS_KEY,
    ]


@pytest.mark.parametrize(
    ("keys", "threads"),
    [
        ([], 9),
        (project_keys(0), 10),
        (project_keys(1), 12),
        # Every key, one Remote Fetch or Cleanup per Project, and the nine
        # single flows at once: no cap leaves a key waiting behind a fetch.
        (project_keys(12), 13 + 12 + 9),
        # A Project's several keys still hold only one flow thread for it.
        ([ALPHA, TARGETS, BETA, AGENT_RUNS_KEY], 4 + 2 + 9),
    ],
)
def test_the_pool_is_sized_to_the_keys_and_the_flows(
    keys: list[ObservationKey], threads: int
) -> None:
    assert refresh_pool_size(keys) == threads


def test_refresh_observes_every_key() -> None:
    observations, _scheduler, host = runner()
    observations.refresh("manual")
    assert sorted(call.group for call in host.calls) == [ALPHA.group, BETA.group]


def test_a_real_observation_is_published_into_the_store() -> None:
    # The runner publishes through the scheduler it is given; the harness
    # scheduler moves a whole checkpoint into the store on acceptance.
    from app_harness import SequenceCollector, SnapshotScheduler

    snapshot = workspace_snapshot(issue("test/repo#1", "First"))
    scheduler = SnapshotScheduler(SequenceCollector(snapshot))
    store = PagedObservationStore()
    host = FakeHost()
    observations = ObservationRunner(scheduler, store, host)
    observations.refresh("initial")
    published = landed(observations, host.calls.pop().land())
    assert isinstance(published, PublishedObservation)
    assert store.has_observations
    assert store.checkpoint() == snapshot
    assert store.revision == 1
    assert len(published.changes) == 1
    observations.shutdown()


# --- Refresh spans ---------------------------------------------------------


def span_log() -> EventLog:
    """A dashboard's Event Log that keeps its spans in memory for a test to read."""
    return EventLog(
        None,
        identity=ProcessIdentity(run_id="0" * 32, kind="dashboard"),
        level="full",
        facts=lambda: pytest.fail("no process.start is recorded"),
        keep_recent=1000,
    )


def ended_spans(log: EventLog) -> list[SpanEnded]:
    return [
        event.body for event in log.recent_events() if isinstance(event.body, SpanEnded)
    ]


def refresh_of(log: EventLog, trigger: str) -> SpanEnded:
    (refresh,) = [
        span
        for span in ended_spans(log)
        if isinstance(span.attributes, RefreshAttributes)
        and span.attributes.trigger == trigger
    ]
    return refresh


def keys_of(log: EventLog, refresh: SpanEnded) -> list[tuple[str, str | None]]:
    """Each key span under ``refresh``: its observation kind and what became of it."""
    return [
        (span.attributes.kind, span.attributes.outcome)
        for span in ended_spans(log)
        if span.parent_span_id == refresh.span_id
        and isinstance(span.attributes, ObservationAttributes)
    ]


def spanned_runner(
    scheduler: FakeScheduler | None = None,
) -> tuple[ObservationRunner, FakeHost, EventLog]:
    log = span_log()
    host = FakeHost()
    observations = ObservationRunner(
        scheduler or FakeScheduler(), PagedObservationStore(), host, event_log=log
    )
    return observations, host, log


def test_a_refresh_ends_when_the_last_key_it_asked_for_lands() -> None:
    observations, host, log = spanned_runner()
    observations.refresh("initial")
    alpha, beta = host.pop_call(ALPHA), host.pop_call(BETA)

    landed(observations, alpha.land())
    assert ended_spans(log)[-1].span_name == "observation"
    landed(observations, beta.land())

    refresh = refresh_of(log, "initial")
    assert refresh.parent_span_id is None
    assert keys_of(log, refresh) == [("issues", "landed"), ("issues", "landed")]
    alpha_span = ended_spans(log)[0]
    assert alpha_span.attributes == ObservationAttributes(
        kind="issues", project_id="alpha", outcome="landed"
    )
    # Local observation is written at ``full`` only.
    assert {event.level for event in log.recent_events()} == {"full"}


def test_a_tick_whose_key_is_busy_is_skipped_under_its_own_refresh() -> None:
    observations, host, log = spanned_runner()
    observations.schedule([ALPHA], "manual")
    running = host.pop_call(ALPHA)

    observations.schedule([ALPHA], "timer")

    # The tick asked for nothing it could run, so its refresh is over.
    assert keys_of(log, refresh_of(log, "local")) == [("issues", "skipped")]
    landed(observations, running.land())
    assert keys_of(log, refresh_of(log, "manual")) == [("issues", "landed")]


def test_a_rerun_keeps_the_refresh_that_asked_for_it() -> None:
    observations, host, log = spanned_runner()
    observations.schedule([ALPHA], "initial")
    running = host.pop_call(ALPHA)
    observations.schedule([ALPHA], "fetch")
    observations.schedule([ALPHA], "manual")

    landed(observations, running.land())
    # The initial refresh is over, the manual one waits for its rerun.
    assert keys_of(log, refresh_of(log, "initial")) == [("issues", "landed")]
    # The rerun the fetch asked for was replaced by the press before it ran.
    assert keys_of(log, refresh_of(log, "fetch")) == [("issues", "dropped")]
    assert not [
        span
        for span in ended_spans(log)
        if isinstance(span.attributes, RefreshAttributes)
        and span.attributes.trigger == "manual"
    ]

    landed(observations, host.pop_call(ALPHA).land())
    assert keys_of(log, refresh_of(log, "manual")) == [("issues", "landed")]


def test_a_follow_up_keeps_the_refresh_of_the_observation_that_caused_it() -> None:
    change = StoreChange(agent_dependency_project_ids=frozenset({"alpha"}))
    scheduler = FakeScheduler(
        all_keys=(ALPHA,), follow_up_keys=(TARGETS,), changes_per_publish=[change]
    )
    observations, host, log = spanned_runner(scheduler)
    observations.refresh("manual")

    landed(observations, host.pop_call(ALPHA).land())
    scheduler.changes_per_publish = []
    landed(observations, host.pop_call(TARGETS).land())

    assert keys_of(log, refresh_of(log, "manual")) == [
        ("issues", "landed"),
        ("targets", "landed"),
    ]


def test_a_superseded_observation_is_recorded_as_such() -> None:
    observations, host, log = spanned_runner()
    observations.schedule([ALPHA], "cleanup")
    stale = host.pop_call(ALPHA)
    observations.scheduler.request([ALPHA])

    landed(observations, stale.land())

    assert keys_of(log, refresh_of(log, "cleanup")) == [("issues", "superseded")]


class FailingScheduler(FakeScheduler):
    @override
    def observe(self, ticket: ObservationTicket) -> ObservationOutcome:
        raise GitError(["rev-parse", "HEAD"], Path("/repo"), stderr="fatal: secret")


def test_an_observation_that_raises_fails_its_span_by_class_on_its_thread() -> None:
    observations, host, log = spanned_runner(FailingScheduler(all_keys=(ALPHA,)))
    observations.refresh("manual")
    call = host.pop_call(ALPHA)
    with pytest.raises(GitError) as raised:
        call.operation()
    message = call.on_done(None, str(raised.value))
    assert isinstance(message, ObservationFinished)

    landed(observations, message)

    refresh = refresh_of(log, "manual")
    (key,) = [
        span for span in ended_spans(log) if span.parent_span_id == refresh.span_id
    ]
    assert (key.status, key.error_type) == ("ERROR", "GitError")
    # The refresh that asked for it failed too, naming no more than its key.
    assert (refresh.status, refresh.error_type) == ("ERROR", "GitError")
    assert b"secret" not in b"".join(event.line() for event in log.recent_events())


def failing(key: KeySpan, exc: Exception) -> None:
    """Run the key's work, which raises ``exc``, as its thread does."""

    def work() -> None:
        raise exc

    with pytest.raises(type(exc)):
        key.carrying(work)()


@pytest.mark.parametrize("outcome", get_args(KeyOutcome))
def test_a_key_whose_work_did_not_fail_never_fails_its_refresh(
    outcome: KeyOutcome,
) -> None:
    log = span_log()
    refresh = Refresh(log, "local")
    key = refresh.key("observation", observation_attributes(ALPHA))
    refresh.seal()

    key.end(outcome)

    assert refresh_of(log, "local").status == "OK"


@pytest.mark.parametrize("outcome", get_args(KeyOutcome))
def test_a_key_whose_work_failed_fails_its_refresh_whatever_became_of_it(
    outcome: KeyOutcome,
) -> None:
    log = span_log()
    refresh = Refresh(log, "local")
    key = refresh.key("observation", observation_attributes(ALPHA))
    refresh.seal()
    failing(key, GitError(["rev-parse"], Path("/repo"), stderr="fatal: secret"))

    key.end(outcome)

    ended = refresh_of(log, "local")
    assert (ended.status, ended.error_type) == ("ERROR", "GitError")
    assert b"secret" not in b"".join(event.line() for event in log.recent_events())


@pytest.mark.parametrize("order", [(0, 1, 2), (2, 1, 0)])
def test_a_refresh_names_the_first_code_whichever_key_lands_last(
    order: tuple[int, ...],
) -> None:
    log = span_log()
    refresh = Refresh(log, "manual")
    keys = [
        refresh.key("observation", observation_attributes(key))
        for key in (ALPHA, BETA, TARGETS)
    ]
    refresh.seal()
    failing(keys[0], ValueError("late in the alphabet"))
    failing(keys[1], KeyError("early in the alphabet"))

    for index in order:
        keys[index].end("landed")

    assert refresh_of(log, "manual").error_type == "KeyError"


def test_a_key_that_reruns_and_succeeds_leaves_its_refresh_failed() -> None:
    log = span_log()
    refresh = Refresh(log, "manual")
    first = refresh.key("observation", observation_attributes(ALPHA))
    failing(first, ValueError("once"))
    rerun = refresh.key("observation", observation_attributes(ALPHA))
    refresh.seal()

    first.end("landed")
    rerun.end("landed")

    assert refresh_of(log, "manual").error_type == "ValueError"


def test_the_work_of_a_key_runs_inside_its_span() -> None:
    class Recording(FakeScheduler):
        @override
        def observe(self, ticket: ObservationTicket) -> ObservationOutcome:
            seen.append(current_span())
            return super().observe(ticket)

    seen: list[Span | None] = []
    observations, host, log = spanned_runner(Recording(all_keys=(ALPHA,)))
    observations.refresh("manual")

    landed(observations, host.pop_call(ALPHA).land())

    (span,) = seen
    assert span is not None and span.name == "observation"
    assert span.parent_id == refresh_of(log, "manual").span_id


def test_a_key_ended_twice_counts_once_for_its_refresh() -> None:
    log = span_log()
    refresh = Refresh(log, "manual")
    first, second = (
        refresh.key("observation", observation_attributes(key)) for key in (ALPHA, BETA)
    )
    refresh.seal()

    first.end("landed")
    first.end("dropped")

    assert not refresh.ended
    second.end("landed")
    assert reread(lambda: refresh.ended)
    assert keys_of(log, refresh_of(log, "manual")) == [
        ("issues", "landed"),
        ("issues", "landed"),
    ]
