"""PR-3 regression and cross-engine integration tests for runtime engines and launcher."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from abso.core import background_load as bl
from abso.core import timer_guard_service
from abso.core.backup import BackupRestoreSummary
from abso.core.config import WatchdogRule
from abso.core.cpu_balancer import (
    CpuBalancer,
    CpuBalancerConfig,
    ProcessCpuSample,
    RestrainedProcess,
)
from abso.core.cpu_limiter import CpuLimiter, shrink_mask
from abso.core.cpu_sets import CorePartition
from abso.core.crash_detector import CrashDetector
from abso.core.efficiency_mode import EcoQosHerder
from abso.core.exceptions import LaunchTargetNotFoundError
from abso.core.game_detector import InstalledGame
from abso.core.game_watcher import GameWatcher, ProcessInfo
from abso.core.launcher import launch_profile, resolve_launch_target
from abso.core.multimon_detector import DisplayEnvironment, MultiMonitorDetector
from abso.core.overlay_manager import OverlayManager
from abso.core.partition_steer import PartitionSteerer
from abso.core.proc_actions import (
    BELOW_NORMAL_PRIORITY_CLASS,
    NORMAL_PRIORITY_CLASS,
    PROCESS_QUERY_LIMITED_INFORMATION,
)
from abso.core.process_janitor import ProcessJanitor
from abso.core.watchdog_engine import WatchdogActuator, WatchdogEngine
from abso.settings.timer import TimerResolutionGuard

# ---------------------------------------------------------------------------
# 1. WatchdogEngine + CpuLimiter + Cross-engine CpuBalancer integration
# ---------------------------------------------------------------------------


def test_cpu_limiter_hybrid_preferred_mask_and_highest_bits() -> None:
    """shrink_mask picks E-cores/CCD1 via preferred_mask and defaults to highest bits."""
    # 16 logical CPUs: 0..7 P-cores, 8..15 E-cores
    system_mask = (1 << 16) - 1
    e_cores = 0xFF00  # bits 8..15
    assert shrink_mask(system_mask, 4, preferred_mask=e_cores) == (
        (1 << 15) | (1 << 14) | (1 << 13) | (1 << 12)
    )
    # Without preferred_mask, still selects highest bits (never Core 0..3).
    no_pref = shrink_mask(system_mask, 4)
    assert no_pref == ((1 << 15) | (1 << 14) | (1 << 13) | (1 << 12))
    assert (no_pref & 0x0F) == 0


def test_cpu_limiter_skips_restore_when_pid_reused() -> None:
    """CpuLimiter must not overwrite a recycled PID's affinity mask."""
    written: list[tuple[int, int]] = []
    creation_time = {"t": 1000}

    limiter = CpuLimiter(
        keep_cores=2,
        getter=lambda pid: (0xFFFF, 0xFFFF),
        setter=lambda pid, mask: written.append((pid, mask)) or True,
        preferred_mask=0xFF00,
        creation_time_getter=lambda pid: creation_time["t"],
    )
    assert limiter.limit(4242) is True
    assert len(written) == 1

    # Simulate PID reuse with a newer creation time.
    creation_time["t"] = 2000
    assert limiter.restore(4242) is False
    assert len(written) == 1  # No restore write against the recycled PID!


def test_watchdog_actuator_skips_restore_when_pid_reused() -> None:
    """WatchdogActuator must not restore priority on a recycled PID."""
    writes: list[tuple[int, int]] = []
    ctime = {"t": 500}
    actuator = WatchdogActuator(
        get_priority=lambda pid: NORMAL_PRIORITY_CLASS,
        set_priority=lambda pid, prio: writes.append((pid, prio)) or True,
        get_creation_time=lambda pid: ctime["t"],
    )
    assert actuator.apply("demote", 777) is True
    assert writes == [(777, BELOW_NORMAL_PRIORITY_CLASS)]

    ctime["t"] = 999
    actuator.restore_all()
    # Original priority was NOT written back to the recycled PID.
    assert writes == [(777, BELOW_NORMAL_PRIORITY_CLASS)]


def test_cpu_balancer_poll_once_cross_engine_with_live_watchdog_and_eco_herder(
    tmp_path: Path,
) -> None:
    """CpuBalancer._poll_once() shares 3-tuple snapshots cleanly with WatchdogEngine & EcoQosHerder."""
    demoted: list[tuple[int, int]] = []
    actuator = WatchdogActuator(
        get_priority=lambda pid: NORMAL_PRIORITY_CLASS,
        set_priority=lambda pid, prio: demoted.append((pid, prio)) or True,
        get_creation_time=lambda pid: 100,
    )
    rules = [
        WatchdogRule(match="discord.exe", metric="cpu", threshold=10.0, sustain_s=0.0, action="demote"),
        WatchdogRule(match="gamechild.exe", metric="cpu", threshold=10.0, sustain_s=0.0, action="demote"),
        WatchdogRule(match="vgc.exe", metric="cpu", threshold=10.0, sustain_s=0.0, action="demote"),
        WatchdogRule(match="fgapp.exe", metric="cpu", threshold=10.0, sustain_s=0.0, action="demote"),
    ]
    watchdog = WatchdogEngine(
        rules,
        is_online=True,
        actuator=actuator,
        cpu_sampler=lambda pid: 40.0,
        protected_images=WatchdogEngine._NEVER_WATCHDOG_IMAGES,
        clock=lambda: 10.0,
    )
    eco_seen: list[list[tuple[int, str, int]]] = []
    eco_herder = MagicMock(spec=EcoQosHerder)
    eco_herder.herd.side_effect = lambda **kw: eco_seen.append(kw["processes"]) or 0

    balancer = CpuBalancer(
        game_pid=100,
        config=CpuBalancerConfig(process_cpu_threshold=8),
        steer_journal_path=tmp_path / "steer.journal",
    )
    balancer._eco_herder = eco_herder
    balancer._watchdog_engine = watchdog

    processes = [
        (100, "Overwatch.exe", 1),
        (101, "gamechild.exe", 100),  # descendant of game_pid
        (200, "discord.exe", 1),      # eligible background offender
        (300, "vgc.exe", 1),          # anti-cheat (never watchdog)
        (400, "fgapp.exe", 1),        # foreground window
    ]

    with (
        patch.object(balancer, "_get_system_cpu", return_value=20.0),
        patch.object(balancer, "_enumerate_processes", return_value=processes),
        patch.object(balancer, "_get_foreground_pid", return_value=400) as mock_fg,
    ):
        balancer._poll_once()

    # Foreground PID hoisted once per poll (never called inside per-PID loops).
    mock_fg.assert_called_once()
    # EcoQosHerder received the shared process snapshot directly.
    assert eco_seen == [processes]
    # Watchdog demoted ONLY discord.exe (game child, anti-cheat, foreground all excluded).
    assert demoted == [(200, BELOW_NORMAL_PRIORITY_CLASS)]


# ---------------------------------------------------------------------------
# 2. CpuBalancer & EcoQosHerder fixes
# ---------------------------------------------------------------------------


def test_cpu_balancer_is_game_running_uses_limited_query_and_creation_time() -> None:
    """_is_game_running() opens with PROCESS_QUERY_LIMITED_INFORMATION and rejects recycled PIDs."""
    balancer = CpuBalancer(game_pid=5555)
    fake_k32 = MagicMock()
    fake_k32.OpenProcess.return_value = 99

    def _fake_exit_code(handle, code_ptr):
        code_ptr._obj.value = 259  # STILL_ACTIVE
        return 1

    fake_k32.GetExitCodeProcess.side_effect = _fake_exit_code
    balancer._kernel32 = fake_k32

    # First poll records creation_time 12345 and returns True.
    with patch.object(balancer, "_read_process_times", return_value=(12345, 10, 20)):
        assert balancer._is_game_running() is True
        assert balancer._game_creation_time == 12345
        assert fake_k32.OpenProcess.call_args_list[0].args[0] == PROCESS_QUERY_LIMITED_INFORMATION

    # Subsequent poll with mismatched creation_time (PID recycled) returns False!
    with patch.object(balancer, "_read_process_times", return_value=(99999, 1, 2)):
        assert balancer._is_game_running() is False


def test_cpu_balancer_release_hysteresis_and_dead_pid_pruning() -> None:
    """Release threshold is strictly below restrain threshold; exited PIDs are pruned."""
    balancer = CpuBalancer(game_pid=100, config=CpuBalancerConfig(process_cpu_threshold=8))
    assert balancer._release_threshold() == 6.0
    assert balancer._release_threshold() < balancer._config.process_cpu_threshold

    balancer_high = CpuBalancer(game_pid=100, config=CpuBalancerConfig(process_cpu_threshold=20))
    assert balancer_high._release_threshold() == 15.0

    # Populate tracking dicts with a stale PID 999 not in live snapshot.
    sample = ProcessCpuSample(creation_time=10, kernel_time=100, user_time=200, sampled_at=1.0)
    balancer._last_process_times[999] = sample
    balancer._watchdog_cpu_times[999] = sample
    balancer._auto_steer_cpu_times[999] = sample
    balancer._auto_steer_high_since[999] = 1.0
    balancer._restrained[999] = RestrainedProcess(
        pid=999,
        name="dead.exe",
        original_priority=NORMAL_PRIORITY_CLASS,
        restrained_at=1.0,
        cpu_percent=25.0,
        creation_time=10,
    )

    with (
        patch.object(balancer, "_get_system_cpu", return_value=10.0),
        patch.object(balancer, "_enumerate_processes", return_value=[(100, "game.exe", 1)]),
        patch.object(balancer, "_get_foreground_pid", return_value=100),
    ):
        balancer._poll_once()

    assert 999 not in balancer._last_process_times
    assert 999 not in balancer._watchdog_cpu_times
    assert 999 not in balancer._auto_steer_cpu_times
    assert 999 not in balancer._auto_steer_high_since
    assert 999 not in balancer._restrained


def test_eco_qos_herder_journal_recovery_and_pid_reuse_guard(tmp_path: Path) -> None:
    """EcoQosHerder verifies creation_time before reset and recovers stale journals."""
    journal = tmp_path / "eco-qos.journal"
    toggled: list[tuple[int, str]] = []
    ctimes = {500: 1111}

    herder = EcoQosHerder(
        game_pid=100,
        background_images=("chrome.exe",),
        setter=lambda pid, mode: toggled.append((pid, mode)) or True,
        journal_path=journal,
        creation_time_getter=lambda pid: ctimes.get(pid),
    )
    assert herder.herd(processes=[(500, "chrome.exe", 1)], foreground_pid=None) == 1
    assert journal.exists()

    # Simulate PID reuse before release_all: must NOT reset EcoQoS on new process.
    ctimes[500] = 2222
    herder.release_all()
    assert toggled == [(500, "eco")]
    assert not journal.exists()

    # Simulate crashed session leaving a journal behind.
    journal.write_text(
        json.dumps(
            {
                "game_pid": 100,
                "throttled": [
                    {"pid": 600, "creation_time": 3333},
                    {"pid": 700, "creation_time": 4444},
                ],
            }
        ),
        encoding="utf-8",
    )
    recovered: list[int] = []
    count = EcoQosHerder.recover_stale_journal(
        journal,
        setter=lambda pid, mode: (mode == "reset") and (recovered.append(pid) or True),
        creation_time_getter=lambda pid: {600: 3333, 700: 9999}.get(pid),
    )
    assert count == 1
    assert recovered == [600]  # 700 skipped due to creation_time mismatch!
    assert not journal.exists()


# ---------------------------------------------------------------------------
# 3. GameWatcher & CrashDetector fixes
# ---------------------------------------------------------------------------


def test_game_watcher_wmi_com_init_and_full_name_resolution() -> None:
    """WMI threads initialize COM and resolve >14-char truncated process names."""
    fake_pythoncom = MagicMock()
    fake_wmi = MagicMock()
    started: list[ProcessInfo] = []

    watcher = GameWatcher(
        on_game_start=lambda info: started.append(info),
        on_game_exit=lambda info: None,
    )
    watcher._executable_names = ["rivalsofaether2.exe"]

    # First WMI event delivers kernel-truncated 14-char name, then stops.
    fake_event = MagicMock(ProcessName="RivalsofAether", ProcessID=888)

    def _next_event(*args, **kwargs):
        watcher._stop_event.set()
        return fake_event

    fake_wmi.WMI.return_value.Win32_ProcessStartTrace.watch_for.return_value.side_effect = (
        _next_event
    )

    with (
        patch.dict(sys.modules, {"pythoncom": fake_pythoncom, "wmi": fake_wmi}),
        patch(
            "abso.core.game_watcher.proc_actions.get_process_image_name",
            return_value="RivalsofAether2.exe",
        ),
    ):
        watcher._wmi_start_listener()

    fake_pythoncom.CoInitialize.assert_called_once()
    fake_pythoncom.CoUninitialize.assert_called_once()
    assert len(started) == 1
    assert started[0].pid == 888
    assert started[0].name == "RivalsofAether2.exe"


def test_game_watcher_polling_uses_snapshot_and_skips_none_errors() -> None:
    """Transient poll errors return None and must not fire spurious on_game_exit."""
    exited: list[ProcessInfo] = []
    watcher = GameWatcher(
        on_game_start=lambda info: None,
        on_game_exit=lambda info: exited.append(info),
    )
    watcher._executable_names = ["game.exe"]
    watcher._active[123] = ProcessInfo(pid=123, name="game.exe", start_time=datetime.now())

    with (
        patch(
            "abso.core.game_watcher.proc_actions.snapshot_running_processes",
            return_value=[(123, 1, "game.exe")],
        ),
        patch("abso.core.game_watcher.subprocess.run") as mock_run,
    ):
        running = watcher._poll_running_processes()
        assert running == {123: "game.exe"}
        mock_run.assert_not_called()

    # When both snapshot and tasklist fail, _poll_running_processes returns None.
    with (
        patch("abso.core.game_watcher.proc_actions.snapshot_running_processes", return_value=None),
        patch("abso.core.game_watcher.subprocess.run", side_effect=OSError("transient")),
    ):
        assert watcher._poll_running_processes() is None

    # Pre-running games are marked start_time_known=False on first poll, and a
    # subsequent transient None error must NOT fire a spurious on_game_exit.
    watcher2 = GameWatcher(
        on_game_start=lambda info: None,
        on_game_exit=lambda info: exited.append(info),
    )
    watcher2._executable_names = ["game.exe"]
    poll_calls = iter([{456: "game.exe"}, None])

    def _next_poll() -> dict[int, str] | None:
        val = next(poll_calls)
        if val is None:
            watcher2._stop_event.set()
        return val

    with (
        patch.object(watcher2, "_poll_running_processes", side_effect=_next_poll),
        patch.object(watcher2._stop_event, "wait", side_effect=lambda timeout=None: None),
    ):
        watcher2._polling_loop()
    assert watcher2._active[456].start_time_known is False
    assert exited == []


def test_crash_detector_pre_running_and_non_blocking_rollback(tmp_path: Path) -> None:
    """Pre-running games don't trigger runtime crash inference; non-blocking skips still pass."""
    backup_mgr = MagicMock()
    backup_mgr.restore_backup.return_value = BackupRestoreSummary(
        backup_id="bk-1",
        restored_components=["WindowsSettingsHandler"],
        skipped_components=[
            {"handler": "NvidiaSettingsHandler", "reason": "backup_unavailable", "blocking": False}
        ],
    )
    history_path = tmp_path / "crash_history.json"
    detector = CrashDetector(backup_mgr, history_file=history_path)
    detector.record_profile_apply("overwatch2-gsync", backup_id="bk-1")

    # Pre-running game exiting after 5s with unknown start_time and no non-zero exit code -> NOT crash.
    pre_running = ProcessInfo(
        pid=111,
        name="Overwatch.exe",
        start_time=datetime.now() - timedelta(seconds=5),
        start_time_known=False,
    )
    detector.on_game_exit(pre_running, exit_code=None)
    backup_mgr.restore_backup.assert_not_called()

    # Known-start-time crash triggers rollback and succeeds despite non-blocking NVIDIA skip.
    crashed = ProcessInfo(
        pid=222,
        name="Overwatch.exe",
        start_time=datetime.now() - timedelta(seconds=10),
        start_time_known=True,
    )
    detector.on_game_exit(crashed, exit_code=None)
    backup_mgr.restore_backup.assert_called_once_with("bk-1")
    assert history_path.exists()
    saved = json.loads(history_path.read_text(encoding="utf-8"))
    assert len(saved["records"]) == 1
    assert saved["records"][0]["auto_rolled_back"] is True


# ---------------------------------------------------------------------------
# 4. Launcher multi-variant resolution & fail-fast before apply
# ---------------------------------------------------------------------------


def test_resolve_launch_target_matches_non_first_profile_variants(tmp_path: Path) -> None:
    """Non-first profile variants (e.g. overwatch2-gsync-hdr, rivals2-gsync) resolve properly."""
    ow_dir = tmp_path / "Overwatch"
    ow_dir.mkdir()
    ow_exe = ow_dir / "Overwatch.exe"
    ow_exe.write_bytes(b"")

    r2_dir = tmp_path / "Rivals2"
    r2_dir.mkdir()
    r2_exe = r2_dir / "Rivals2-Win64-Shipping.exe"
    r2_exe.write_bytes(b"")

    installed = [
        InstalledGame(
            name="Overwatch 2",
            platform="battle_net",
            install_path=ow_dir,
            executable="Overwatch.exe",
        ),
        InstalledGame(
            name="Rivals of Aether II",
            platform="steam",
            install_path=r2_dir,
            executable="Rivals2-Win64-Shipping.exe",
        ),
    ]

    ow_target = resolve_launch_target("overwatch2-gsync-hdr", detected_games=installed)
    assert ow_target.profile_id == "overwatch2-gsync-hdr"
    assert ow_target.executable_path == ow_exe

    r2_target = resolve_launch_target("rivals2-gsync", detected_games=installed)
    assert r2_target.profile_id == "rivals2-gsync"
    assert r2_target.executable_path == r2_exe


def test_launch_profile_fails_before_transaction_when_target_missing(tmp_path: Path) -> None:
    """launch_profile must reject missing games BEFORE mutating system settings."""
    manager = MagicMock()
    with (
        patch(
            "abso.core.launcher.resolve_launch_target",
            side_effect=LaunchTargetNotFoundError("No installed game matched this profile"),
        ),
        pytest.raises(LaunchTargetNotFoundError),
    ):
        launch_profile(
            "overwatch2-gsync-hdr",
            tmp_path,
            create_backup=False,
            wait=False,
            transaction_manager=manager,
        )

    manager.execute.assert_not_called()


# ---------------------------------------------------------------------------
# 5. TimerGuardService, PartitionSteerer/BackgroundLoad & Snapshot-first scanners
# ---------------------------------------------------------------------------


def test_timer_guard_stop_sentinel_and_atomic_status(tmp_path: Path, monkeypatch) -> None:
    """TimerResolutionGuard writes status inside app_data_dir and exits cleanly on stop_file."""
    monkeypatch.setattr("abso.settings.timer._STATUS_FILE", tmp_path / "timer_guard_status.json")
    monkeypatch.setattr(timer_guard_service, "STATUS_FILE", tmp_path / "timer_guard_status.json")
    stop_file = tmp_path / "stop.flag"
    stop_file.write_text("stop", encoding="utf-8")

    guard = TimerResolutionGuard(resolution_100ns=5000)
    with (
        patch.object(guard, "_query_resolution", return_value=(156250, 5000, 156250)),
        patch.object(guard, "_set_resolution", return_value=5000) as mock_set,
        patch.object(TimerResolutionGuard, "_is_process_running", return_value=False),
    ):
        guard.hold_for_process("game.exe", poll_interval=0.01, timeout=1.0, stop_file=stop_file)

    # Set on enter, released on stop sentinel.
    assert mock_set.call_count == 2
    assert mock_set.call_args_list[0].kwargs["enable"] is True
    assert mock_set.call_args_list[1].kwargs["enable"] is False
    assert not (tmp_path / "timer_guard_status.json").exists()

    parsed = timer_guard_service._build_parser().parse_args(
        ["--process", "game.exe", "--stop-file", str(stop_file)]
    )
    assert parsed.stop_file == stop_file


def test_steer_journal_creation_time_rejects_recycled_pids(tmp_path: Path) -> None:
    """PartitionSteerer records creation_times and read_steer_journal rejects mismatched PIDs."""
    journal = tmp_path / "partition-steer.journal"
    partition = CorePartition(kind="hybrid", game_ids=(256,), background_ids=(300,))
    ctimes = {100: 1000, 500: 2000, 600: 3000}
    steerer = PartitionSteerer(
        100,
        partition,
        ("chrome.exe", "discord.exe"),
        steer=lambda pid, ids: True,
        clear=lambda pid: True,
        journal_path=journal,
        get_creation_time=lambda pid: ctimes.get(pid),
    )
    steerer.sweep([(100, "game.exe", 1), (500, "chrome.exe", 1), (600, "discord.exe", 1)])

    # Live snapshot: PID 500 matches creation_time 2000; PID 600 was recycled (creation_time 9999).
    processes = {
        100: bl.ProcessReading(100, 1, "game.exe", 1000),
        500: bl.ProcessReading(500, 1, "chrome.exe", 2000),
        600: bl.ProcessReading(600, 1, "discord.exe", 9999),
    }
    game_pid, steered = bl.read_steer_journal(journal, processes, None)
    assert game_pid == 100
    assert steered == {500: "chrome.exe"}

    # If game PID itself was recycled, the whole journal is discarded.
    processes[100] = bl.ProcessReading(100, 1, "game.exe", 7777)
    assert bl.read_steer_journal(journal, processes, None) == (None, {})


def test_janitor_overlay_and_multimon_use_toolhelp_snapshot_without_spawning_tasklist() -> None:
    """ProcessJanitor, OverlayManager, and MultiMonitorDetector avoid tasklist subprocesses."""
    fake_snap = [
        (100, 1, "Medal.exe"),
        (200, 1, "DiscordHookHelper64.exe"),
        (300, 1, "GameBar.exe"),
    ]

    with (
        patch("abso.core.proc_actions.snapshot_running_processes", return_value=fake_snap),
        patch("abso.core.process_janitor.subprocess.run") as mock_janitor_run,
        patch("abso.core.overlay_manager.subprocess.run") as mock_overlay_run,
        patch("abso.core.multimon_detector.subprocess.run") as mock_multimon_run,
    ):
        janitor = ProcessJanitor()
        sweep = janitor.sweep(["Medal.exe", "NotRunning.exe"], dry_run=True)
        assert "Would stop Medal.exe (dry-run)" in sweep.notices
        assert sweep.not_running == ["NotRunning.exe"]
        mock_janitor_run.assert_not_called()

        overlay = OverlayManager()
        assert overlay._is_process_running("DiscordHookHelper64.exe") is True
        assert overlay._is_process_running("NotHere.exe") is False
        mock_overlay_run.assert_not_called()

        detector = MultiMonitorDetector()
        env = DisplayEnvironment()
        detector._detect_overlays(env)
        assert "Discord Overlay" in env.detected_overlays
        assert "Xbox Game Bar" in env.detected_overlays
        assert "Medal Overlay" in env.detected_overlays
        mock_multimon_run.assert_not_called()
