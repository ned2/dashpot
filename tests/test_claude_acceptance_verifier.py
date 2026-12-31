"""The Claude Code acceptance verifier passes its retained traces, and no more.

Each altered copy of a trace holds something one of the verifier's claims
rules out, so that claim must fail on it (#989).
"""

from __future__ import annotations

import gzip
import json
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

CHECKOUT = Path(__file__).resolve().parents[1]
VERIFIER = CHECKOUT / "scripts" / "experiments" / "claude-162" / "verify.mjs"
MEASUREMENTS = CHECKOUT / "docs" / "spikes" / "measurements"
LEAD_TRACE = MEASUREMENTS / "issue-937-claude-2.1.358-trace.jsonl.gz"
CLIENTS_TRACE = MEASUREMENTS / "issue-702-claude-2.1.358-trace.jsonl.gz"
SERVER_TRACE = MEASUREMENTS / "issue-697-claude-2.1.358-trace.jsonl"

Record = dict[str, Any]

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None, reason="the verifier needs Node.js"
)


def verify(*traces: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["node", str(VERIFIER), *map(str, traces)],
        capture_output=True,
        text=True,
        timeout=60,
    )


def of_kind(records: list[Record], *kinds: str) -> list[Record]:
    return [record for record in records if record["kind"] in kinds]


def lead_session(records: list[Record], name: str) -> str:
    [started] = [
        record
        for record in of_kind(records, "worker", "background-session")
        if record["name"] == f"fixture-lead-{name}"
    ]
    return str(started["sessionId"])


def hooks_of(records: list[Record], name: str, event: str) -> list[Record]:
    session = lead_session(records, name)
    return [
        record
        for record in of_kind(records, "hook")
        if record["event"] == event and record["payload"]["session_id"] == session
    ]


def insert_after(records: list[Record], earlier: Record, new: Record) -> None:
    """Add one record just after another, as the runner would have numbered it."""
    place = {
        "receipt": earlier["receipt"] + 0.5,
        "receiptTime": earlier["receiptTime"] + 1,
    }
    records.insert(records.index(earlier) + 1, {**new, **place})


def attach_early(records: list[Record]) -> None:
    [end] = [r for r in of_kind(records, "lead.signalled") if r["name"] == "killed"]
    client = {"kind": "attach", "job": end["session"][:8], "label": "another-label"}
    insert_after(records, records[records.index(end) - 1], client)


def open_terminal_early(records: list[Record]) -> None:
    [end] = [r for r in of_kind(records, "lead.signalled") if r["name"] == "killed"]
    client = {"kind": "terminal", "label": "looking"}
    insert_after(records, records[records.index(end) - 1], client)


def attach_after_own_turn(records: list[Record]) -> None:
    client = {"kind": "terminal", "label": "looking"}
    insert_after(records, of_kind(records, "lead.poll")[5], client)


def take_an_extra_turn(records: list[Record]) -> None:
    stop = hooks_of(records, "one", "Stop")[1]
    prompt = hooks_of(records, "one", "UserPromptSubmit")[0]
    insert_after(records, stop, prompt)


def ask_the_model_again(records: list[Record]) -> None:
    request = {
        "kind": "model.request",
        "label": "lead-one",
        "tool": None,
        "available": None,
    }
    insert_after(records, hooks_of(records, "one", "Stop")[1], request)


def fail_the_second_notice(records: list[Record]) -> None:
    woken = [
        record
        for record in of_kind(records, "model.request")
        if record["label"] == "lead-one-woken"
    ]
    woken[-1]["notices"] = ["failed"]


def show_elsewhere(*kinds: str, name: str, at: int) -> Callable[[list[Record]], None]:
    """Move the run one retained listing shows to another Worktree."""

    def alter(records: list[Record]) -> None:
        listings = [
            record["sessions"][name]["runs"] if "sessions" in record else record["runs"]
            for record in of_kind(records, *kinds)
            if "sessions" in record or record["name"] == name
        ]
        [run] = listings[at]
        run["observationTarget"] = "$ROOT/repository.worktrees/sibling"

    return alter


def show_elsewhere_once_back(records: list[Record]) -> None:
    [end] = [r for r in of_kind(records, "lead.signalled") if r["name"] == "killed"]
    back = next(h["at"] for h in end["hooks"] if h["event"] == "SessionStart")
    polls = [
        poll for poll in end["timeline"] if end["actedAt"] + poll["ms"] > back + 5000
    ]
    [run] = polls[0]["runs"]
    run["observationTarget"] = "$ROOT/repository.worktrees/sibling"


def look_at(records: list[Record], label: str) -> Record:
    [look] = [r for r in of_kind(records, "clients") if r["label"] == label]
    return look


def spare_hooks(records: list[Record], event: str) -> list[Record]:
    """The hooks of the sessions that are not the one the clients share."""
    [shared] = of_kind(records, "background-session")
    return [
        record
        for record in of_kind(records, "hook")
        if record["event"] == event
        and record["payload"]["session_id"] != shared["sessionId"]
    ]


def publish_from_a_client(records: list[Record]) -> None:
    client = look_at(records, "b-attached")["clients"]["b"]["process"]
    hook = {**spare_hooks(records, "SessionStart")[0], "ancestry": [client]}
    insert_after(records, look_at(records, "shared-from-b"), hook)


def queue_the_prompt_late(records: list[Record]) -> None:
    [typed] = [r for r in of_kind(records, "typed") if r["turn"] == "shared-queued"]
    prompt = next(
        record
        for record in of_kind(records, "hook")
        if record["event"] == "UserPromptSubmit"
        and record["receipt"] > typed["receipt"]
    )
    prompt["receiptTime"] = typed["receiptTime"] + 6000


def outlive_the_terminal(records: list[Record]) -> None:
    client = look_at(records, "b-attached")["clients"]["b"]["process"]
    look_at(records, "b-gone")["clients"]["b"]["process"] = client


def detach_the_first_client(records: list[Record]) -> None:
    look_at(records, "b-attached")["clients"]["a"]["process"] = None


def end_the_spare_otherwise(records: list[Record]) -> None:
    spare_hooks(records, "SessionEnd")[0]["payload"]["reason"] = "logout"


def give_the_spare_a_turn(records: list[Record]) -> None:
    spare = spare_hooks(records, "SessionStart")[0]
    insert_after(records, look_at(records, "shared-from-b"), {**spare, "event": "Stop"})


def give_the_control_two_clients(records: list[Record]) -> None:
    client = {"kind": "terminal", "label": "client-other"}
    insert_after(records, look_at(records, "only-attached"), client)


def bind_the_spare(records: list[Record]) -> None:
    [seen] = [r for r in of_kind(records, "observation") if r["label"] == "a-left"]
    files = seen["stateFiles"]["$ROOT/repository"]
    files.append("work/claude-code-session-other.json")


def keep_the_server(records: list[Record]) -> None:
    looks = [
        record
        for record in of_kind(records, "language-servers")
        if record["session"] == "closed"
    ]
    before = next(look for look in looks if look["label"] == "main")
    after = next(look for look in looks if look["label"] == "after-1s")
    after["servers"] = before["servers"]


def move_the_server(records: list[Record]) -> None:
    look = next(
        r for r in of_kind(records, "language-servers") if r["label"] == "leave"
    )
    look["servers"][0]["cwd"] = "$ROOT/repository"


@pytest.mark.parametrize(
    "traces",
    [
        (
            "issue-162-claude-2.1.358-trace.jsonl",
            "issue-162-claude-2.1.358-idle-trace.jsonl",
        ),
        ("issue-530-claude-2.1.358-trace.jsonl.gz",),
        (LEAD_TRACE.name,),
        ("issue-989-claude-2.1.358-trace.jsonl.gz",),
        (CLIENTS_TRACE.name,),
        (SERVER_TRACE.name,),
    ],
    ids=lambda traces: traces[0],
)
def test_a_retained_trace_verifies(traces: tuple[str, ...]) -> None:
    result = verify(*(MEASUREMENTS / trace for trace in traces))

    assert result.returncode == 0, result.stderr
    assert result.stdout.endswith(" claims verified\n")


@pytest.mark.parametrize(
    ("trace", "alter", "claim"),
    [
        (LEAD_TRACE, attach_early, "process ends: no client was attached until"),
        (LEAD_TRACE, open_terminal_early, "process ends: no client was attached until"),
        (
            LEAD_TRACE,
            attach_after_own_turn,
            "own turn over: no client was attached to any",
        ),
        (LEAD_TRACE, take_an_extra_turn, "one long command: with no turn running"),
        (LEAD_TRACE, ask_the_model_again, "one long command: with no turn running"),
        (
            LEAD_TRACE,
            fail_the_second_notice,
            "one long command: its end started the same",
        ),
        (
            LEAD_TRACE,
            show_elsewhere("lead.before", name="killed", at=0),
            "process ends: Dashpot shows the run orphaned",
        ),
        (
            LEAD_TRACE,
            show_elsewhere_once_back,
            "process ends: Dashpot shows the run orphaned",
        ),
        (
            LEAD_TRACE,
            show_elsewhere("lead.poll", name="many", at=5),
            "many short commands: Dashpot kept the run",
        ),
        (
            LEAD_TRACE,
            show_elsewhere("lead.poll", name="one", at=100),
            "one long command: Dashpot kept the run throughout",
        ),
        (
            LEAD_TRACE,
            show_elsewhere("lead.poll", name="one", at=-1),
            "one long command: Dashpot kept the run throughout",
        ),
        (CLIENTS_TRACE, publish_from_a_client, "no client published a hook"),
        (CLIENTS_TRACE, queue_the_prompt_late, "a prompt from one client while"),
        (CLIENTS_TRACE, outlive_the_terminal, "no client published a hook"),
        (CLIENTS_TRACE, detach_the_first_client, "two clients were attached at once"),
        (CLIENTS_TRACE, end_the_spare_otherwise, "the one extra session was"),
        (CLIENTS_TRACE, give_the_spare_a_turn, "the one extra session was"),
        (CLIENTS_TRACE, give_the_control_two_clients, "the one extra session was"),
        (CLIENTS_TRACE, bind_the_spare, "Dashpot listed that session"),
        (SERVER_TRACE, keep_the_server, "the server was gone 1 s after"),
        (SERVER_TRACE, move_the_server, "ExitWorktree(keep) neither moved"),
    ],
    ids=[
        "early client under another label",
        "early terminal",
        "client after the own turn",
        "extra turn, by its hook",
        "extra turn, by its model request",
        "second notice not completed",
        "run elsewhere before the process ends",
        "run elsewhere once the session is back",
        "run elsewhere during many commands",
        "run elsewhere during one command",
        "run elsewhere at the last poll",
        "hook from an attached client",
        "queued prompt published late",
        "client outliving its terminal",
        "second client detaching the first",
        "spare ending for another reason",
        "spare taking a turn",
        "second client in the control",
        "Agent Run for the spare",
        "server outliving its session",
        "server moving with its session",
    ],
)
def test_a_claim_fails_on_a_trace_altered_against_it(
    trace: Path, alter: Callable[[list[Record]], None], claim: str, tmp_path: Path
) -> None:
    raw = trace.read_bytes()
    text = (gzip.decompress(raw) if trace.suffix == ".gz" else raw).decode()
    records: list[Record] = [json.loads(line) for line in text.splitlines()]
    alter(records)
    altered = tmp_path / "trace.jsonl"
    altered.write_text("\n".join(map(json.dumps, records)) + "\n")

    result = verify(altered)

    assert result.returncode == 1
    failed = [line for line in result.stderr.splitlines() if line.startswith("not ok")]
    assert len(failed) == 1
    assert failed[0].startswith(f"not ok - {claim}")
