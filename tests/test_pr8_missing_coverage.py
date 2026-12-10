"""Direct unit tests for previously untested modules (PR-8 coverage)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from abso.builders.obs_scenes import (
    OBSSceneBuilder,
    SceneConfig,
    SceneTemplate,
    SourceConfig,
    create_streaming_scene_collection,
)
from abso.core.benchmark import FrameTimeAnalysis, FrameTimeBenchmark, HistogramBucket
from abso.core.fallback_controller import FailureRecord, FallbackController, FallbackState
from abso.core.report import BenchmarkReportGenerator, _format_delta
from abso.core.timer_guard_service import _build_parser, _write_final_status
from abso.data import hardware_db
from abso.settings.cnm import CNMSettingsHandler
from abso.settings.nvidia_notifications import NvidiaNotificationHandler
from abso.settings.obs import OBSSettingsHandler
from abso.settings.shared_audio import SharedAudioSettingsHandler
from abso.settings.standby_list import MEMORYSTATUSEX, StandbyListHandler
from abso.utils.atomic_io import (
    atomic_rename_dir,
    atomic_write_json,
    atomic_write_text,
    cleanup_partial,
)
from abso.utils.proc import no_window_creationflags


class TestCNMSettingsHandler:
    def test_deprecated_shim_contract(self) -> None:
        h = CNMSettingsHandler()
        detected = h.detect()
        assert detected["deprecated"] is True
        assert detected["installed"] is False
        assert h.audit() == []
        res = h.apply({"enable": True})
        assert res["success"] is True
        assert res["skipped"] is True
        assert h.backup() == detected
        assert h.restore(detected) is True


class TestNvidiaNotificationHandler:
    def test_detect_audit_apply_restore_hermetic(self) -> None:
        h = NvidiaNotificationHandler()
        with patch.object(h, "_get_notifications_disabled", return_value=False):
            assert h.detect() == {"notifications_disabled": False}
            issues = h.audit()
            assert len(issues) == 1
            assert issues[0].category == "nvidia"

        with patch.object(h, "_set_notifications_disabled") as mock_set:
            res = h.apply({"disable_notifications": True})
            assert res["success"] is True
            mock_set.assert_called_once_with(True)

        with patch.object(h, "_set_notifications_disabled") as mock_set:
            assert h.restore({"notifications_disabled": False}) is True
            mock_set.assert_called_once_with(False)


class TestOBSSettingsHandler:
    def test_detect_when_obs_not_installed(self, tmp_path: Path) -> None:
        h = OBSSettingsHandler(obs_path=tmp_path / "missing-obs")
        detected = h.detect()
        assert detected["obs_installed"] is False
        issues = h.audit()
        assert len(issues) == 1
        assert issues[0].severity == "info"

    def test_detect_reads_profile_directory(self, tmp_path: Path) -> None:
        obs_dir = tmp_path / "obs-studio"
        profile_dir = obs_dir / "basic" / "profiles" / "Streaming"
        profile_dir.mkdir(parents=True)
        (profile_dir / "basic.ini").write_text(
            "[Output]\nMode=Advanced\n[Video]\nBaseCX=1920\nBaseCY=1080\n",
            encoding="utf-8",
        )
        h = OBSSettingsHandler(obs_path=obs_dir)
        detected = h.detect()
        assert detected["obs_installed"] is True
        assert any(p["name"] == "Streaming" for p in detected["profiles"])


class TestSharedAudioSettingsHandler:
    def test_detect_only_on_unsupported_build(self) -> None:
        h = SharedAudioSettingsHandler()
        fake_release = MagicMock()
        fake_release.at_least.return_value = False
        fake_release.release_branch = "23H2"
        with patch("abso.settings.shared_audio.detect_os_release", return_value=fake_release):
            det = h.detect()
            assert det["build_supported"] is False
            assert det["shared_audio_enabled"] is None
            assert h.audit() == []
            assert h.backup() == det
        assert h.restore_guarantee == "none"
        assert h.restore({}) is True


class TestStandbyListHandler:
    def test_detect_and_audit_low_memory(self) -> None:
        with patch.object(StandbyListHandler, "_load_apis", return_value=False):
            h = StandbyListHandler()
        mem = MEMORYSTATUSEX()
        mem.ullTotalPhys = 32768 * 1024 * 1024
        mem.ullAvailPhys = 1024 * 1024 * 1024
        mem.dwMemoryLoad = 96
        with patch.object(h, "_get_memory_status", return_value=mem):
            det = h.detect()
            assert det["available_mb"] == 1024.0
            issues = h.audit()
            assert len(issues) == 1
            assert issues[0].severity in {"warning", "info"}


class TestFallbackController:
    def test_round_trip_and_malformed_json_recovery(self, tmp_path: Path) -> None:
        state_file = tmp_path / "fallback.json"
        ctrl = FallbackController(state_file=state_file)
        ctrl.record_failure("Game.exe", "WindowsSettingsHandler.hags", "crash on launch")
        assert ctrl.should_use_fallback("Game.exe", "WindowsSettingsHandler.hags") is True
        assert state_file.is_file()

        reloaded = FallbackController(state_file=state_file)
        assert reloaded.should_use_fallback("Game.exe", "WindowsSettingsHandler.hags") is True

        # Corrupted JSON resets safely rather than crashing
        state_file.write_text("{not valid json", encoding="utf-8")
        corrupt = FallbackController(state_file=state_file)
        assert corrupt.state.failures == {}

        # Invalid schema types raise TypeError inside from_dict
        with pytest.raises(TypeError):
            FallbackState.from_dict(["not", "a", "dict"])  # type: ignore[arg-type]

        rec = FailureRecord("a.exe", "x.y", "err", "2026-01-01T00:00:00Z")
        assert rec.failure_count == 1


class TestBenchmarkReportGenerator:
    def test_summary_and_comparison_report_render_and_save(self, tmp_path: Path) -> None:
        before = FrameTimeAnalysis(
            avg_fps=200.0,
            avg_frame_time_ms=5.0,
            p99_frame_time_ms=9.0,
            p95_frame_time_ms=7.0,
            p1_low_fps=111.1,
            p01_low_fps=90.0,
            frame_time_stdev=1.2,
            dropped_frame_count=5,
            total_frames=1000,
            histogram_buckets=[
                HistogramBucket(4.0, 6.0, 900, 90.0),
                HistogramBucket(6.0, float("inf"), 100, 10.0),
            ],
        )
        after = FrameTimeAnalysis(
            avg_fps=240.0,
            avg_frame_time_ms=4.167,
            p99_frame_time_ms=6.5,
            p95_frame_time_ms=5.2,
            p1_low_fps=153.8,
            p01_low_fps=125.0,
            frame_time_stdev=0.7,
            dropped_frame_count=1,
            total_frames=1200,
            histogram_buckets=[
                HistogramBucket(4.0, 6.0, 1150, 95.8),
                HistogramBucket(6.0, float("inf"), 50, 4.2),
            ],
        )
        comp = FrameTimeBenchmark().compare(before, after)
        gen = BenchmarkReportGenerator()
        summary_text = gen.generate_text_report(before, profile_id="gaming-gsync")
        assert "200.0" in summary_text
        comp_text = gen.generate_comparison_report(comp, profile_id="gaming-gsync")
        assert "Avg FPS" in comp_text
        assert "no change" in _format_delta(0.0, "fps", True)

        out = gen.save_report(comp_text, "bench_report.txt", tmp_path)
        assert out.is_file()
        assert "Avg FPS" in out.read_text(encoding="utf-8")


class TestTimerGuardServiceHelpers:
    def test_parser_and_status_writer(self, tmp_path: Path) -> None:
        parser = _build_parser()
        args = parser.parse_args(["--process", "game.exe", "--resolution", "0.5"])
        assert args.process == "game.exe"
        assert args.resolution == 0.5

        status_path = tmp_path / "timer-guard-status.json"
        with patch("abso.core.timer_guard_service._status_file_path", return_value=status_path):
            _write_final_status("game.exe", "game_exited")
        data = json.loads(status_path.read_text(encoding="utf-8"))
        assert data["status"] == "released"
        assert data["process_name"] == "game.exe"
        assert data["exit_reason"] == "game_exited"


class TestOBSSceneBuilder:
    def test_valid_versioned_ids_unique_names_and_atomic_backup(self, tmp_path: Path) -> None:
        builder = create_streaming_scene_collection(
            collection_name="Test Stream",
            webcam_device="Logitech Brio",
            alert_url="https://example.invalid/alerts",
        )
        built = builder.build()
        sources_by_name = {s["name"]: s for s in built["sources"] if s["id"] != "scene"}

        # Every template background has a unique name (no clobbering across scenes)
        assert "Starting Soon Background" in sources_by_name
        assert "Just Chatting Background" in sources_by_name
        assert "BRB Background" in sources_by_name
        assert "Ending Background" in sources_by_name

        # Versioned IDs match real OBS Studio schemas (never invalid *_v2 for game_capture)
        assert sources_by_name["Game Capture"]["versioned_id"] == "game_capture"
        assert sources_by_name["Starting Soon Background"]["versioned_id"] == "color_source_v3"
        assert sources_by_name["Starting Soon Text"]["versioned_id"] == "text_gdiplus_v3"

        # Colliding custom source names with differing settings are disambiguated
        custom = OBSSceneBuilder("Custom")
        custom.add_scene(SceneConfig("S1", [SourceConfig("Banner", "color_source", {"color": 1})]))
        custom.add_scene(SceneConfig("S2", [SourceConfig("Banner", "color_source", {"color": 2})]))
        custom_built = custom.build()
        custom_names = {s["name"] for s in custom_built["sources"] if s["id"] != "scene"}
        assert "Banner" in custom_names
        assert "S2 - Banner" in custom_names

        # Export writes atomically and backs up pre-existing files
        out_path = tmp_path / "scenes.json"
        out_path.write_text(json.dumps({"old": True}), encoding="utf-8")
        builder.export(out_path)
        assert json.loads(out_path.read_text(encoding="utf-8"))["name"] == "Test Stream"
        backup_path = out_path.with_suffix(".json.bak")
        assert backup_path.is_file()
        assert json.loads(backup_path.read_text(encoding="utf-8")) == {"old": True}

        assert SceneTemplate.GAMING.value == "gaming"


class TestHardwareDbProcAndAtomicIo:
    def test_hardware_db_tables_populated(self) -> None:
        assert isinstance(hardware_db.SMBIOS_CHASSIS_TYPES, dict)
        assert len(hardware_db.SMBIOS_CHASSIS_TYPES) > 0
        assert len(hardware_db.OEM_MANUFACTURERS) > 0

    def test_no_window_creationflags_platform(self) -> None:
        flags = no_window_creationflags()
        if sys.platform == "win32":
            assert flags == 0x08000000
        else:
            assert flags == 0

    def test_atomic_io_round_trip_rename_and_cleanup(self, tmp_path: Path) -> None:
        txt = tmp_path / "sub" / "file.txt"
        atomic_write_text(txt, "hello world")
        assert txt.read_text(encoding="utf-8") == "hello world"

        js = tmp_path / "data.json"
        atomic_write_json(js, {"k": [1, 2, 3]})
        assert json.loads(js.read_text(encoding="utf-8")) == {"k": [1, 2, 3]}

        src = tmp_path / "dir.partial"
        src.mkdir()
        (src / "a.txt").write_text("ok", encoding="utf-8")
        dst = tmp_path / "dir_final"
        atomic_rename_dir(src, dst)
        assert dst.is_dir() and not src.exists()

        stale = tmp_path / "old.partial"
        stale.mkdir()
        old_time = os.path.getmtime(stale) - 600
        os.utime(stale, (old_time, old_time))
        fresh = tmp_path / "fresh.partial"
        fresh.mkdir()

        removed = cleanup_partial(tmp_path, suffix=".partial", min_age_seconds=60.0)
        assert removed == ["old.partial"]
        assert not stale.exists()
        assert fresh.exists()
