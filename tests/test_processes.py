from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, override
from unittest import mock

from dashpot.sessions.processes import (
    AgentAncestry,
    ProcessAbsent,
    ProcessIdentity,
    ProcessPresent,
    ProcessUnobservable,
    boot_time,
    host_process_identities,
    host_process_lookup,
    local_process_lookup,
    lock_holder_probe,
    namespace_is_isolated,
    observe_agent_ancestry,
    one_process_observation,
    pid_namespace,
    process_started_at,
)
from helpers import absent, present, table_lookup, unobservable


class ProcessLookupTests(unittest.TestCase):
    def test_an_unfiltered_walk_locates_the_nearest_harness(self) -> None:
        shell = ProcessIdentity(10, 20, "bash", "Tue Aug 25 01:00:00 2026")
        claude = ProcessIdentity(20, 30, "claude", "Tue Aug 25 00:59:00 2026")
        codex = ProcessIdentity(30, 1, "codex", "Tue Aug 25 00:58:00 2026")
        chain = {10: shell, 20: claude, 30: codex}

        with mock.patch("dashpot.sessions.processes.os.getppid", return_value=10):
            result = observe_agent_ancestry(table_lookup(chain))

        self.assertEqual(AgentAncestry(("claude-code", claude)), result)

    def test_a_walk_remembers_a_shell_daemon_nearer_than_any_harness(self) -> None:
        daemon = ProcessIdentity(
            10, 20, "opencode-pty", "Tue Aug 25 01:00:00 2026", "opencode-pty daemon"
        )
        claude = ProcessIdentity(20, 1, "claude", "Tue Aug 25 00:59:00 2026")
        beneath = replace(claude, pid=10, parent_pid=20)
        above = replace(daemon, pid=20, parent_pid=1)

        def walk(chain: dict[int, ProcessIdentity], **options: Any) -> AgentAncestry:
            with mock.patch("dashpot.sessions.processes.os.getppid", return_value=10):
                return observe_agent_ancestry(table_lookup(chain), **options)

        passed = walk({10: daemon, 20: claude})
        self.assertEqual(("claude-code", claude), passed.located)
        self.assertEqual("opencode", passed.nearest_harness)
        # The harness itself is nearer, so the walk never reaches the daemon.
        nearer = walk({10: beneath, 20: above})
        self.assertEqual("claude-code", nearer.nearest_harness)
        # A walk for one harness knows only that harness's daemon.
        filtered = walk({10: daemon, 20: claude}, harness="claude-code")
        self.assertEqual("claude-code", filtered.nearest_harness)
        # An ancestor that cannot be observed takes nothing from the daemon.
        with mock.patch("dashpot.sessions.processes.os.getppid", return_value=10):
            stopped = observe_agent_ancestry(
                lambda pid: (
                    ProcessPresent(daemon)
                    if pid == 10
                    else ProcessUnobservable(pid, "ps-failed")
                )
            )
        self.assertEqual("ps-failed", stopped.unobservable_reason)
        self.assertEqual("opencode", stopped.nearest_harness)

    def test_a_codex_walk_skips_the_sandbox_helper(self) -> None:
        sandbox = ProcessIdentity(
            10,
            20,
            "codex",
            "Tue Aug 25 01:00:00 2026",
            "codex-linux-sandbox --sandbox-policy-cwd /repo",
        )
        host = ProcessIdentity(
            20,
            1,
            "codex",
            "Tue Aug 25 00:59:00 2026",
            "/usr/bin/codex",
        )

        with mock.patch("dashpot.sessions.processes.os.getppid", return_value=10):
            result = observe_agent_ancestry(
                table_lookup({10: sandbox, 20: host}), harness="codex"
            )

        self.assertEqual(AgentAncestry(("codex", host)), result)

    def test_host_process_lookup_parses_portable_ps_fields_and_arguments(
        self,
    ) -> None:
        probes = [
            mock.Mock(returncode=0, stdout="42 1 Tue Aug 25 01:00:00 2026 codex\n"),
            mock.Mock(
                returncode=0, stdout="/opt/codex exec --sandbox workspace-write\n"
            ),
        ]

        with (
            mock.patch(
                "dashpot.sessions.processes.process_namespace_is_isolated",
                return_value=False,
            ),
            mock.patch("dashpot.sessions.processes.os.kill") as kill,
            mock.patch(
                "dashpot.sessions.processes.subprocess.run", side_effect=probes
            ) as run,
        ):
            result = host_process_lookup(42)

        self.assertEqual(
            ProcessPresent(
                ProcessIdentity(
                    42,
                    1,
                    "codex",
                    "Tue Aug 25 01:00:00 2026",
                    "/opt/codex exec --sandbox workspace-write",
                    pid_namespace(),
                )
            ),
            result,
        )
        kill.assert_called_once_with(42, 0)
        identity_probe, arguments_probe = run.call_args_list
        self.assertEqual(
            [
                "-ww",
                "-p",
                "42",
                "-o",
                "pid=",
                "-o",
                "ppid=",
                "-o",
                "lstart=",
                "-o",
                "comm=",
            ],
            identity_probe.args[0][1:],
        )
        self.assertEqual(
            ["-ww", "-p", "42", "-o", "args="], arguments_probe.args[0][1:]
        )
        self.assertEqual("C", identity_probe.kwargs["env"]["LC_ALL"])
        self.assertEqual("UTC", identity_probe.kwargs["env"]["TZ"])

    def test_host_process_lookup_reads_arguments_past_an_inherited_width(
        self,
    ) -> None:
        # A Host Process started from a terminal can pass ``COLUMNS`` to its
        # hooks; the probe must still read a managed daemon's trailing flags,
        # past BSD's 132 columns for a single ``-w`` too.
        flag = "--managed-daemon"
        host = subprocess.Popen(
            [sys.executable, "-c", "import sys; sys.stdin.read()", "x" * 160, flag],
            stdin=subprocess.PIPE,
        )
        try:
            with (
                mock.patch(
                    "dashpot.sessions.processes.process_namespace_is_isolated",
                    return_value=False,
                ),
                mock.patch.dict(os.environ, {"COLUMNS": "10"}),
            ):
                observed = host_process_lookup(host.pid)
        finally:
            host.communicate()

        assert isinstance(observed, ProcessPresent)
        assert observed.identity.arguments is not None
        self.assertTrue(observed.identity.arguments.endswith(f" {flag}"))

    def test_host_process_lookup_reads_a_spaced_macos_comm_intact(self) -> None:
        # macOS renders ``comm`` as the executable's full path, which may
        # contain spaces; the start time must not shift when it does.
        helper = (
            "/Applications/Visual Studio Code.app/Contents/Resources/app/bin/claude"
        )
        probes = [
            mock.Mock(returncode=0, stdout=f"42 1 Tue Aug 25 01:00:00 2026 {helper}\n"),
            mock.Mock(returncode=0, stdout=f"{helper} --continue\n"),
        ]

        with (
            mock.patch(
                "dashpot.sessions.processes.process_namespace_is_isolated",
                return_value=False,
            ),
            mock.patch("dashpot.sessions.processes.os.kill"),
            mock.patch("dashpot.sessions.processes.subprocess.run", side_effect=probes),
        ):
            result = host_process_lookup(42)

        self.assertEqual(
            ProcessPresent(
                ProcessIdentity(
                    42,
                    1,
                    helper,
                    "Tue Aug 25 01:00:00 2026",
                    f"{helper} --continue",
                    pid_namespace(),
                )
            ),
            result,
        )

    def test_host_process_lookup_reports_a_missing_pid_as_absent(self) -> None:
        with (
            mock.patch(
                "dashpot.sessions.processes.process_namespace_is_isolated",
                return_value=False,
            ),
            mock.patch(
                "dashpot.sessions.processes.os.kill", side_effect=ProcessLookupError
            ),
            mock.patch("dashpot.sessions.processes.subprocess.run") as run,
        ):
            result = host_process_lookup(42)

        self.assertEqual(ProcessAbsent(42), result)
        run.assert_not_called()

    def test_host_process_lookup_treats_another_users_process_as_present(
        self,
    ) -> None:
        probes = [
            mock.Mock(returncode=0, stdout="42 1 Tue Aug 25 01:00:00 2026 codex\n"),
            mock.Mock(returncode=0, stdout="\n"),
        ]

        with (
            mock.patch(
                "dashpot.sessions.processes.process_namespace_is_isolated",
                return_value=False,
            ),
            mock.patch(
                "dashpot.sessions.processes.os.kill", side_effect=PermissionError
            ),
            mock.patch("dashpot.sessions.processes.subprocess.run", side_effect=probes),
        ):
            result = host_process_lookup(42)

        self.assertEqual(
            ProcessPresent(
                ProcessIdentity(
                    42,
                    1,
                    "codex",
                    "Tue Aug 25 01:00:00 2026",
                    pid_namespace=pid_namespace(),
                )
            ),
            result,
        )

    def test_host_process_lookup_reports_every_probe_failure_as_unobservable(
        self,
    ) -> None:
        cases: list[tuple[str, Any]] = [
            ("ps-unavailable", FileNotFoundError("ps")),
            ("ps-timeout", subprocess.TimeoutExpired(["ps"], 2)),
            ("ps-failed", mock.Mock(returncode=1, stdout="")),
            ("ps-unparseable", mock.Mock(returncode=0, stdout="garbage\n")),
            ("ps-unparseable", mock.Mock(returncode=0, stdout="x y z a b c d e f\n")),
        ]
        for reason, outcome in cases:
            with self.subTest(reason=reason, outcome=outcome):
                run_kwargs = (
                    {"side_effect": outcome}
                    if isinstance(outcome, BaseException)
                    else {"return_value": outcome}
                )
                with (
                    mock.patch(
                        "dashpot.sessions.processes.process_namespace_is_isolated",
                        return_value=False,
                    ),
                    mock.patch("dashpot.sessions.processes.os.kill"),
                    mock.patch(
                        "dashpot.sessions.processes.subprocess.run", **run_kwargs
                    ),
                ):
                    result = host_process_lookup(42)

                self.assertEqual(ProcessUnobservable(42, reason), result)

    def test_host_process_lookup_reports_a_failing_arguments_probe(self) -> None:
        probes = [
            mock.Mock(returncode=0, stdout="42 1 Tue Aug 25 01:00:00 2026 codex\n"),
            mock.Mock(returncode=1, stdout=""),
        ]

        with (
            mock.patch(
                "dashpot.sessions.processes.process_namespace_is_isolated",
                return_value=False,
            ),
            mock.patch("dashpot.sessions.processes.os.kill"),
            mock.patch("dashpot.sessions.processes.subprocess.run", side_effect=probes),
        ):
            result = host_process_lookup(42)

        self.assertEqual(ProcessUnobservable(42, "ps-failed"), result)

    def test_host_process_lookup_reports_a_kill_probe_failure(self) -> None:
        with (
            mock.patch(
                "dashpot.sessions.processes.process_namespace_is_isolated",
                return_value=False,
            ),
            mock.patch(
                "dashpot.sessions.processes.os.kill", side_effect=OSError("EINVAL")
            ),
            mock.patch("dashpot.sessions.processes.subprocess.run") as run,
        ):
            self.assertEqual(
                ProcessUnobservable(42, "kill-failed"), host_process_lookup(42)
            )
        run.assert_not_called()

    def test_host_process_lookup_never_probes_an_isolated_namespace(self) -> None:
        with (
            mock.patch(
                "dashpot.sessions.processes.process_namespace_is_isolated",
                return_value=True,
            ),
            mock.patch("dashpot.sessions.processes.os.kill") as kill,
            mock.patch("dashpot.sessions.processes.subprocess.run") as run,
        ):
            result = host_process_lookup(42)

        self.assertEqual(ProcessUnobservable(42, "isolated-namespace"), result)
        kill.assert_not_called()
        run.assert_not_called()


class AgentAncestryTests(unittest.TestCase):
    def test_a_harness_filter_walks_past_other_harnesses(self) -> None:
        shell = ProcessIdentity(10, 20, "bash", "Tue Aug 25 01:00:00 2026")
        claude = ProcessIdentity(20, 30, "claude", "Tue Aug 25 00:59:00 2026")
        codex = ProcessIdentity(30, 1, "codex", "Tue Aug 25 00:58:00 2026")
        chain = {10: shell, 20: claude, 30: codex}

        with mock.patch("dashpot.sessions.processes.os.getppid", return_value=10):
            result = observe_agent_ancestry(table_lookup(chain), harness="codex")

        self.assertEqual(("codex", codex), result.located)

    def test_a_filtered_walk_keeps_the_unobservable_reason(self) -> None:
        # One walk serves the filtered and unfiltered questions, so being
        # sandboxed is never read as "no harness here" (issue #77 O-N1).
        with mock.patch("dashpot.sessions.processes.os.getppid", return_value=10):
            filtered = observe_agent_ancestry(
                unobservable("isolated-namespace"), harness="codex"
            )

        self.assertEqual(AgentAncestry(None, "isolated-namespace"), filtered)

    def test_ancestry_reports_why_the_walk_stopped_short(self) -> None:
        with mock.patch("dashpot.sessions.processes.os.getppid", return_value=10):
            isolated = observe_agent_ancestry(unobservable("isolated-namespace"))
            gone = observe_agent_ancestry(absent())
            helper = ProcessIdentity(10, 1, "bwrap", "x", "bwrap --unshare-pid sh")
            sandboxed = observe_agent_ancestry(table_lookup({10: helper}))

        self.assertEqual(AgentAncestry(None, "isolated-namespace"), isolated)
        self.assertEqual(AgentAncestry(None), gone)
        self.assertEqual(AgentAncestry(None), sandboxed)


class NamespaceIsolationTests(unittest.TestCase):
    def namespace_root(
        self,
        init: bytes = b"/sbin/init\0splash\0",
        cgroup: str = "0::/init.scope\n",
        markers: tuple[str, ...] = (),
    ) -> Path:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(root, ignore_errors=True))
        (root / "proc" / "1").mkdir(parents=True)
        (root / "proc" / "1" / "cmdline").write_bytes(init)
        (root / "proc" / "1" / "cgroup").write_text(cgroup)
        for marker in markers:
            (root / marker).parent.mkdir(parents=True, exist_ok=True)
            (root / marker).touch()
        return root

    def test_isolation_is_recognized_for_each_sandbox_helper(self) -> None:
        for init in (
            b"codex-linux-sandbox\0--sandbox-policy-cwd\0/repo\0",
            b"bwrap\0--unshare-pid\0sh\0",
            b"/usr/bin/bwrap\0--ro-bind\0/\0/\0",
        ):
            with self.subTest(init=init):
                self.assertTrue(namespace_is_isolated(self.namespace_root(init)))

    def test_a_host_init_reads_as_not_isolated(self) -> None:
        for init, cgroup in (
            (b"/sbin/init\0splash\0", "0::/init.scope\n"),
            (b"/usr/lib/systemd/systemd\0", "1:name=systemd:/init.scope\n"),
        ):
            with self.subTest(init=init, cgroup=cgroup):
                self.assertFalse(
                    namespace_is_isolated(self.namespace_root(init, cgroup))
                )

    def test_isolation_is_recognized_for_each_container_shape(self) -> None:
        # A container's PID 1 is its entrypoint, so the engines are recognized
        # by their marker files and cgroup names, not by the init command.
        entrypoint = b"/entrypoint.sh\0serve\0"
        for markers in ((".dockerenv",), ("run/.containerenv",)):
            with self.subTest(markers=markers):
                self.assertTrue(
                    namespace_is_isolated(
                        self.namespace_root(entrypoint, "0::/\n", markers)
                    )
                )
        for cgroup in (
            "12:pids:/docker/0123abc\n",
            "3:cpu:/machine.slice/libpod-abc.scope\n",
            "2:memory:/kubepods/besteffort/pod9/abc\n",
            "5:pids:/lxc/mycontainer\n",
            "4:cpu:/system.slice/containerd.service/abc\n",
        ):
            with self.subTest(cgroup=cgroup):
                self.assertTrue(
                    namespace_is_isolated(self.namespace_root(entrypoint, cgroup))
                )

    def test_an_unreadable_proc_reads_as_not_isolated(self) -> None:
        root = self.namespace_root()
        shutil.rmtree(root / "proc")
        self.assertFalse(namespace_is_isolated(root))

    def test_an_unreadable_cmdline_still_reads_the_cgroup(self) -> None:
        root = self.namespace_root(cgroup="12:pids:/docker/0123abc\n")
        (root / "proc" / "1" / "cmdline").unlink()
        self.assertTrue(namespace_is_isolated(root))


class LockHolderProbeTests(unittest.TestCase):
    def test_the_probe_reads_the_host_observation_as_live_gone_or_unknown(
        self,
    ) -> None:
        identity = ProcessIdentity(42, 1, "codex", "Tue Aug 25 01:00:00 2026")
        for lookup, expected in (
            (present(identity), "live"),
            (absent(), "gone"),
            (unobservable("ps-unavailable"), "unknown"),
        ):
            with (
                self.subTest(expected=expected),
                mock.patch("dashpot.sessions.processes.host_process_lookup", lookup),
            ):
                self.assertEqual(expected, lock_holder_probe(42))


class BootTimeTests(unittest.TestCase):
    """When the host booted, which dates a restart against a process start."""

    BOOTED = datetime(2026, 9, 22, 8, 0, tzinfo=UTC)

    @override
    def setUp(self) -> None:
        self.directory = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.directory)

    def sysctl(self, stdout: str, returncode: int = 0) -> Any:
        completed = subprocess.CompletedProcess([], returncode, stdout, "")
        return mock.patch(
            "dashpot.sessions.processes.subprocess.run", return_value=completed
        )

    def test_a_recorded_start_time_is_an_exact_instant(self) -> None:
        self.assertEqual(
            datetime(2026, 9, 22, 8, 12, 33, tzinfo=UTC),
            process_started_at("Tue Sep 22 08:12:33 2026"),
        )
        self.assertIsNone(process_started_at("yesterday"))

    def test_linux_reads_btime_from_its_stat_file(self) -> None:
        stat = self.directory / "stat"
        stat.write_text(f"cpu  1 2 3\nbtime {int(self.BOOTED.timestamp())}\n")
        self.assertEqual(self.BOOTED, boot_time(stat))

    def test_macos_reads_the_seconds_sysctl_reports(self) -> None:
        seconds = int(self.BOOTED.timestamp())
        with self.sysctl(f"{{ sec = {seconds}, usec = 0 }} Tue Sep 22 08:00:00 2026"):
            self.assertEqual(self.BOOTED, boot_time(self.directory / "missing"))

    def test_a_host_that_cannot_say_has_no_boot_time(self) -> None:
        missing = self.directory / "missing"
        with self.sysctl("", returncode=1):
            self.assertIsNone(boot_time(missing))
        with self.sysctl("kern.boottime: unknown"):
            self.assertIsNone(boot_time(missing))
        with mock.patch(
            "dashpot.sessions.processes.subprocess.run", side_effect=OSError
        ):
            self.assertIsNone(boot_time(missing))


def test_a_host_without_a_pid_namespace_link_names_none() -> None:
    with mock.patch(
        "dashpot.sessions.processes.os.readlink",
        side_effect=FileNotFoundError("/proc/self/ns/pid"),
    ):
        # The cached answer is this process's; the uncached read is the probe.
        assert pid_namespace.__wrapped__() is None


def test_one_question_observes_each_process_once() -> None:
    pid = os.getpid()
    with mock.patch(
        "dashpot.sessions.processes.subprocess.run", wraps=subprocess.run
    ) as run:
        with one_process_observation():
            first = local_process_lookup(pid)
            with one_process_observation():
                again = local_process_lookup(pid)
            assert again is first
            assert isinstance(first, ProcessPresent)
            assert run.call_count == 2
        local_process_lookup(pid)

    assert run.call_count == 4


def test_one_question_batches_only_the_processes_it_has_not_observed() -> None:
    pid, parent = os.getpid(), os.getppid()
    with (
        mock.patch(
            "dashpot.sessions.processes.subprocess.run", wraps=subprocess.run
        ) as run,
        one_process_observation(),
    ):
        whole = local_process_lookup(pid)
        both = host_process_identities([pid, parent])
        again = host_process_identities([parent, pid])

    assert isinstance(whole, ProcessPresent)
    assert whole.identity.arguments is not None
    assert both[pid] == ProcessPresent(replace(whole.identity, arguments=None))
    assert isinstance(both[parent], ProcessPresent)
    assert again == both
    # Two for the first process, and one for the batch that adds its parent.
    assert [call.args[0][3] for call in run.call_args_list] == [
        str(pid),
        str(pid),
        str(parent),
    ]


def test_a_question_that_failed_does_not_answer_the_next() -> None:
    with (
        mock.patch(
            "dashpot.sessions.processes.subprocess.run", side_effect=FileNotFoundError
        ),
        one_process_observation(),
    ):
        assert local_process_lookup(os.getpid()) == ProcessUnobservable(
            os.getpid(), "ps-unavailable"
        )
        # A batch in the same question repeats that answer.
        assert host_process_identities([os.getpid()]) == {
            os.getpid(): ProcessUnobservable(os.getpid(), "ps-unavailable")
        }

    assert isinstance(local_process_lookup(os.getpid()), ProcessPresent)
