"""Hermetic tests for the read-only background-load snapshot (``computa load``).

No test reads the live process list: readings are built by hand, the sampler
gets a fake kernel32, and the CLI test swaps the sampler class out.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from click.testing import CliRunner

from abso.core import background_load as bl
from abso.core.background_load import LoadReading, ProcessReading

SECOND = 10_000_000  # 100 ns units


def _reading(
    taken_at: float,
    processes: list[ProcessReading],
    *,
    idle: int = 0,
    busy: int = 0,
) -> LoadReading:
    """A reading whose system times say ``busy`` of ``idle + busy`` was in use."""
    return LoadReading(
        taken_at=taken_at,
        system_times=(idle, idle + busy, 0),
        ram_total=32 * 1024**3,
        ram_available=4 * 1024**3,
        processes={proc.pid: proc for proc in processes},
    )


def _proc(
    pid: int,
    image: str,
    *,
    parent: int = 1,
    created: int | None = 1_000,
    cpu: int = 0,
    ram: int = 0,
    io: int = 0,
) -> ProcessReading:
    return ProcessReading(pid, parent, image, created, cpu, ram, io)


class TestParentChain:
    def test_parent_created_after_child_is_not_trusted(self) -> None:
        """A recycled parent PID belongs to a newer process; it is not the starter."""
        processes = {
            p.pid: p
            for p in (
                _proc(100, "claude.exe", created=500),
                _proc(200, "python.exe", parent=100, created=900),
                _proc(300, "python.exe", parent=400, created=900),
                _proc(400, "newcomer.exe", created=950),
            )
        }
        parents = bl.trusted_parents(processes)
        assert parents == {200: 100}

    def test_unreadable_process_has_no_trusted_parent(self) -> None:
        processes = {
            p.pid: p
            for p in (_proc(100, "claude.exe", created=500), _proc(200, "python.exe", parent=100, created=None))
        }
        assert bl.trusted_parents(processes) == {}

    def test_started_by_skips_same_image_and_generic_hosts(self) -> None:
        processes = {
            p.pid: p
            for p in (
                _proc(10, "claude.exe", created=100),
                _proc(20, "bash.exe", parent=10, created=200),
                _proc(30, "python.exe", parent=20, created=300),
                _proc(40, "python.exe", parent=30, created=400),
            )
        }
        parents = bl.trusted_parents(processes)
        assert bl.started_by(40, processes, parents) == "claude.exe"
        assert bl.started_by(10, processes, parents) is None


class TestSteerJournal:
    def _write(self, path: Path, payload: object) -> Path:
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def test_trusted_journal_names_game_and_moved_processes(self, tmp_path: Path) -> None:
        journal = self._write(tmp_path / "partition-steer.journal", {
            "game_pid": 50,
            "background": {"60": "chrome.exe", "70": "Discord.exe"},
        })
        processes = {
            p.pid: p for p in (_proc(50, "Game.exe"), _proc(60, "chrome.exe"), _proc(70, "notepad.exe"))
        }
        game, steered = bl.read_steer_journal(journal, processes, None)
        assert game == 50
        # PID 70 now runs another image: the journal entry is stale for it.
        assert steered == {60: "chrome.exe"}

    def test_journal_of_a_finished_game_is_ignored(self, tmp_path: Path) -> None:
        journal = self._write(tmp_path / "j", {"game_pid": 50, "background": {"60": "chrome.exe"}})
        processes = {60: _proc(60, "chrome.exe")}
        assert bl.read_steer_journal(journal, processes, None) == (None, {})

    def test_journal_of_another_game_is_ignored(self, tmp_path: Path) -> None:
        journal = self._write(tmp_path / "j", {"game_pid": 50, "background": {"60": "chrome.exe"}})
        processes = {p.pid: p for p in (_proc(50, "Game.exe"), _proc(60, "chrome.exe"), _proc(80, "Other.exe"))}
        assert bl.read_steer_journal(journal, processes, 80) == (None, {})

    @pytest.mark.parametrize("content", ["not json", "[1, 2]", '{"game_pid": "50"}'])
    def test_malformed_or_missing_journal_is_ignored(self, tmp_path: Path, content: str) -> None:
        journal = tmp_path / "j"
        journal.write_text(content, encoding="utf-8")
        processes = {50: _proc(50, "Game.exe")}
        assert bl.read_steer_journal(journal, processes, None) == (None, {})
        assert bl.read_steer_journal(tmp_path / "missing", processes, None) == (None, {})


class TestSummarize:
    def _busy_pair(self) -> tuple[LoadReading, LoadReading]:
        """Two readings 2 s apart on 32 logical CPUs, 90% busy.

        A protected agent tool runs 20 python.exe workers using 22 CPUs; the
        game and its child use about 3.
        """
        workers_before = [
            _proc(1000 + i, "python.exe", parent=900, created=2_000, cpu=0) for i in range(20)
        ]
        workers_after = [
            _proc(1000 + i, "python.exe", parent=900, created=2_000, cpu=int(2.2 * SECOND))
            for i in range(20)
        ]
        common = [
            _proc(0, "System Idle Process", parent=0, created=None),
            _proc(900, "agent.exe", created=1_000),
            _proc(500, "Game.exe", created=1_500),
        ]
        before = _reading(
            10.0,
            common + workers_before + [_proc(510, "GameHelper.exe", parent=500, created=1_600)],
            idle=0, busy=0,
        )
        after = _reading(
            12.0,
            [
                _proc(0, "System Idle Process", parent=0, created=None),
                _proc(900, "agent.exe", created=1_000),
                _proc(500, "Game.exe", created=1_500, cpu=int(4 * SECOND), ram=8 * 1024**3),
                _proc(510, "GameHelper.exe", parent=500, created=1_600, cpu=int(2 * SECOND)),
                _proc(520, "chrome.exe", created=1_700),
                _proc(530, "locked.exe", created=None),
            ] + workers_after,
            idle=int(6.4 * SECOND), busy=int(57.6 * SECOND),
        )
        return before, after

    def test_groups_by_program_with_cores_tags_and_starter(self) -> None:
        before, after = self._busy_pair()
        payload = bl.summarize(
            before, after, logical_cpus=32, protected={"python.exe"}, game_pid=500,
            steered={520: "chrome.exe"},
        )

        assert payload["logical_cpus"] == 32
        assert payload["cpu_percent"] == 90.0
        assert payload["cores_in_use"] == 28.8
        # The idle process is not a program.
        assert payload["process_count"] == 25
        assert payload["unreadable_processes"] == 1
        assert payload["game"] == {"pid": 500, "image": "Game.exe", "processes": 2}

        python = payload["groups"][0]
        assert python["image"] == "python.exe"
        assert python["processes"] == 20
        assert python["cores"] == 22.0
        assert python["cpu_percent"] == 68.8
        assert python["tag"] == "protected"
        assert python["started_by"] == "agent.exe"
        assert python["started_by_processes"] == 20

        by_image = {group["image"]: group for group in payload["groups"]}
        assert by_image["Game.exe"]["tag"] == "game"
        assert by_image["Game.exe"]["cores"] == 2.0
        assert by_image["GameHelper.exe"]["tag"] == "game"
        assert by_image["chrome.exe"]["tag"] == "moved"
        assert by_image["locked.exe"]["unreadable"] == 1
        assert by_image["locked.exe"]["tag"] is None

    def test_cue_counts_protected_programs_and_never_the_game(self) -> None:
        """The case the governor could not see: the offender is on its never-touch list."""
        before, after = self._busy_pair()
        payload = bl.summarize(
            before, after, logical_cpus=32, protected={"python.exe"}, game_pid=500,
        )
        cue = payload["cue"]
        assert cue["notable"] is True
        assert cue["image"] == "python.exe"
        assert cue["tag"] == "protected"
        assert cue["text"] == "CPU 90% - python.exe x20 using 22 of 32 CPUs"
        assert cue["detail"] == "python.exe x20 using 22 of 32 CPUs"
        assert payload["thresholds"] == {"system_cpu_percent": 55, "group_cpu_percent": 8}

    def test_top_limits_rows_but_not_the_cue(self) -> None:
        before, after = self._busy_pair()
        payload = bl.summarize(
            before, after, logical_cpus=32, protected=set(), game_pid=500, top=1,
        )
        assert len(payload["groups"]) == 1
        assert payload["group_count"] == 6
        assert payload["cue"]["image"] == "python.exe"

    def test_quiet_machine_is_not_notable(self) -> None:
        before = _reading(0.0, [_proc(700, "editor.exe", created=1)], idle=0, busy=0)
        after = _reading(
            1.5, [_proc(700, "editor.exe", created=1, cpu=int(0.3 * SECOND))],
            idle=int(44 * SECOND), busy=int(4 * SECOND),
        )
        payload = bl.summarize(before, after, logical_cpus=32, protected=set())
        assert payload["cue"]["notable"] is False
        assert payload["cue"]["text"] == "CPU 8% - editor.exe using 0.2 of 32 CPUs"
        assert payload["game"] is None

    def test_busy_machine_without_one_heavy_program_is_not_notable(self) -> None:
        """High total CPU spread thin over small programs does not name an offender."""
        many = [f"tool{i}.exe" for i in range(40)]
        before = _reading(0.0, [_proc(100 + i, name, created=1) for i, name in enumerate(many)])
        after = _reading(
            1.0,
            [_proc(100 + i, name, created=1, cpu=int(0.5 * SECOND)) for i, name in enumerate(many)],
            idle=int(12 * SECOND), busy=int(20 * SECOND),
        )
        payload = bl.summarize(before, after, logical_cpus=32, protected=set())
        assert payload["cpu_percent"] == 62.5
        assert payload["cue"]["notable"] is False

    def test_recycled_pid_does_not_get_the_old_process_cpu(self) -> None:
        before = _reading(0.0, [_proc(700, "old.exe", created=1, cpu=0)])
        after = _reading(1.0, [_proc(700, "new.exe", created=2, cpu=int(30 * SECOND))])
        payload = bl.summarize(before, after, logical_cpus=32, protected=set())
        assert payload["groups"][0]["cores"] == 0.0


class TestStream:
    class _FakeSampler:
        def __init__(self) -> None:
            self.taken = 0.0

        def read(self) -> LoadReading:
            self.taken += 5.0
            return _reading(self.taken, [])

    def _run(self, notable: list[bool], *, samples: int, stop_after: int | None = None) -> list[dict]:
        clock = {"now": 0.0}
        flags = iter(notable)
        written: list[dict] = []

        def build(before: LoadReading, after: LoadReading) -> dict:
            return {"cue": {"notable": next(flags), "sustained_s": 0.0}}

        def sleep(seconds: float) -> None:
            clock["now"] += max(seconds, 0.1)

        def should_stop() -> bool:
            return stop_after is not None and len(written) >= stop_after

        bl.stream_snapshots(
            self._FakeSampler(), build, written.append,
            interval_s=5.0, samples=samples, should_stop=should_stop,
            clock=lambda: clock["now"], sleep=sleep,
        )
        return written

    def test_sustained_seconds_grow_while_notable_and_reset_after(self) -> None:
        written = self._run([True, True, True, True, True, False, True], samples=7)
        assert [s["cue"]["sustained_s"] for s in written] == [0.0, 5.0, 10.0, 15.0, 20.0, 0.0, 0.0]

    def test_stop_condition_ends_the_stream(self) -> None:
        written = self._run([False] * 10, samples=0, stop_after=3)
        assert len(written) == 3


class TestSampler:
    def test_unopenable_processes_are_counted_not_errors(self, monkeypatch) -> None:
        kernel32 = MagicMock()
        kernel32.OpenProcess.side_effect = lambda access, inherit, pid: 0 if pid == 66 else 1000 + pid
        kernel32.K32GetProcessMemoryInfo.return_value = 0
        kernel32.GetProcessIoCounters.return_value = 0
        kernel32.GlobalMemoryStatusEx.return_value = 0
        monkeypatch.setattr(
            bl, "enumerate_processes",
            lambda k: [(0, "System Idle Process", 0), (55, "app.exe", 4), (66, "locked.exe", 4)],
        )
        monkeypatch.setattr(bl, "read_system_times", lambda k: (1, 2, 3))
        monkeypatch.setattr(bl, "read_process_times", lambda k, handle: (9, 4, 6))

        reading = bl.LoadSampler(kernel32=kernel32).read()

        assert reading.system_times == (1, 2, 3)
        assert reading.processes[55] == ProcessReading(55, 4, "app.exe", 9, 10, 0, 0)
        assert reading.processes[66].creation_time is None
        assert reading.processes[0].creation_time is None
        # Only query rights are ever asked for, and every opened handle is closed.
        assert {call.args[0] for call in kernel32.OpenProcess.call_args_list} == {
            bl.PROCESS_QUERY_LIMITED_INFORMATION
        }
        assert kernel32.CloseHandle.call_count == 1


class TestCli:
    @pytest.fixture()
    def cli_env(self, monkeypatch, tmp_path: Path):
        import abso.core.config as config_mod
        import abso.core.partition_steer as partition_steer

        cfg = SimpleNamespace(
            cpu_balancer=SimpleNamespace(excluded_processes=["dwm.exe"]),
            process_overrides=SimpleNamespace(protect=["mytool.exe"]),
        )
        monkeypatch.setattr(config_mod, "get_config", lambda: cfg)
        monkeypatch.setattr(partition_steer, "default_journal_path", lambda: tmp_path / "none.journal")
        readings = iter([
            _reading(0.0, [_proc(40, "mytool.exe", created=1)]),
            _reading(1.5, [_proc(40, "mytool.exe", created=1, cpu=int(0.75 * SECOND))],
                     idle=int(40 * SECOND), busy=int(8 * SECOND)),
            _reading(3.0, [_proc(40, "mytool.exe", created=1, cpu=int(1.5 * SECOND))],
                     idle=int(80 * SECOND), busy=int(16 * SECOND)),
        ])

        class _Sampler:
            def read(self) -> LoadReading:
                return next(readings)

            def open_owner(self, pid: int) -> int:
                return 1

            def owner_exited(self, handle: int) -> bool:
                return False

        monkeypatch.setattr(bl, "LoadSampler", _Sampler)
        return tmp_path

    def test_json_output(self, cli_env: Path) -> None:
        from abso.main import cli

        result = CliRunner().invoke(cli, ["load", "--json", "--interval-ms", "500"])
        assert result.exit_code == 0, result.output
        payload = json.loads(result.output)
        assert payload["success"] is True
        group = payload["data"]["groups"][0]
        assert group["image"] == "mytool.exe"
        assert group["tag"] == "protected"

    def test_stream_rewrites_the_file_until_the_sample_limit(self, cli_env: Path) -> None:
        from abso.main import cli

        target = cli_env / "snapshot.json"
        result = CliRunner().invoke(
            cli, ["load", "--stream-to", str(target), "--samples", "2", "--interval-ms", "500"],
        )
        assert result.exit_code == 0, result.output
        payload = json.loads(target.read_text(encoding="utf-8"))
        assert payload["success"] is True
        assert payload["data"]["groups"][0]["image"] == "mytool.exe"

    def test_stream_without_an_end_is_refused(self, cli_env: Path) -> None:
        from abso.main import cli

        result = CliRunner().invoke(cli, ["load", "--stream-to", str(cli_env / "s.json")])
        assert result.exit_code == 2
        assert "needs --samples, --stop-file or --owner-pid" in result.output
