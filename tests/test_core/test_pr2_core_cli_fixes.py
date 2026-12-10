"""Regression tests for PR-2: core transactions, state, backup security, utils, and CLI."""

from __future__ import annotations

import ctypes
import json
import math
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

import abso.main as abso_main
from abso.core.applier import ApplyResult, ProfileApplier
from abso.core.auditor import ConfigurationAuditor
from abso.core.backup import BackupManager, BackupRestoreSummary
from abso.core.benchmark import ComparisonResult, FrameTimeAnalysis, MetricDelta
from abso.core.compliance import ComplianceEngine, ComplianceSeverity
from abso.core.config import ConfigManager, ProfileOverrides
from abso.core.config_safety import (
    apply_ini_key_patch,
    parse_ini_assignments,
    restore_managed_key_lines,
)
from abso.core.exceptions import (
    BackupCorruptedError,
    ConfigValidationError,
    RegistryWriteError,
)
from abso.core.fallback_controller import FallbackController
from abso.core.health import build_health_report, write_health_bundle
from abso.core.pending_apply import apply_pending_profile_settings
from abso.core.profile_status import summarize_profile_verification
from abso.core.report import BenchmarkReportGenerator
from abso.core.rollback_guard import RollbackGuard
from abso.core.setup_flow import UnattendedOptions, run_unattended_setup
from abso.core.stability_gate import StabilityGate
from abso.core.state_reconcile import (
    get_system_boot_time,
    reconcile_reboot_pending_after_verified_boot,
)
from abso.core.state_store import read_state_snapshot
from abso.core.transaction import ProfileTransactionManager
from abso.utils.admin import ensure_admin
from abso.utils.atomic_io import atomic_write_text, cleanup_partial
from abso.utils.display_reset import _run_driver_hotkey
from abso.utils.os_release import _read_int, _read_str
from abso.utils.validation import (
    ValidationError,
    validate_dword_value,
    validate_executable_path,
    validate_priority_value,
)

# ---------------------------------------------------------------------------
# Batch 1: State reconciliation, atomic I/O, backup security, config safety
# ---------------------------------------------------------------------------


def test_get_system_boot_time_uses_uint64_without_32bit_wrap() -> None:
    """Uptimes > 24.85 days (> 2^31 ms) must not wrap to negative int32."""
    thirty_days_ms = 30 * 24 * 60 * 60 * 1000
    fake_fn = MagicMock(return_value=thirty_days_ms)
    fake_k32 = MagicMock()
    fake_k32.GetTickCount64 = fake_fn

    with patch("ctypes.WinDLL", return_value=fake_k32):
        boot = get_system_boot_time()

    assert boot is not None
    assert fake_fn.restype is ctypes.c_uint64
    assert fake_fn.argtypes == []
    delta = datetime.now() - boot
    assert timedelta(days=29, hours=23) < delta < timedelta(days=30, hours=1)


def test_reconciled_state_beats_stale_mirror_with_reboot_required_at(tmp_path: Path) -> None:
    """Reconciled primary stamps updated_at so a stale mirror cannot resurrect reboot_pending."""
    stale_snapshot = {
        "current_profile": "overwatch2-gsync-hdr-capture",
        "applied_at": "2026-06-01T10:00:00",
        "reboot_required_at": "2026-06-02T10:00:00",
        "reboot_pending": True,
        "reboot_reasons": ["GraphicsSettingsHandler"],
    }
    updated, changed = reconcile_reboot_pending_after_verified_boot(
        stale_snapshot,
        {"all_active": True, "pending_apply_settings": []},
        boot_time=datetime(2026, 6, 3, 12, 0),
    )
    assert changed is True
    assert "updated_at" in updated

    primary = tmp_path / "primary.json"
    mirror = tmp_path / "mirror.json"
    primary.write_text(json.dumps(updated), encoding="utf-8")
    mirror.write_text(json.dumps(stale_snapshot), encoding="utf-8")

    chosen = read_state_snapshot([mirror, primary])
    assert chosen["reboot_pending"] is False
    assert chosen["reboot_reasons"] == []


def test_atomic_write_text_retries_transient_permission_error(tmp_path: Path) -> None:
    target = tmp_path / "data.txt"
    real_replace = os.replace
    attempts = 0

    def flaky_replace(src: Path, dst: Path) -> None:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise PermissionError("AV scanner lock")
        real_replace(src, dst)

    with (
        patch("abso.utils.atomic_io.os.replace", side_effect=flaky_replace),
        patch("abso.utils.atomic_io.time.sleep", return_value=None),
    ):
        atomic_write_text(target, "hello")

    assert attempts == 3
    assert target.read_text(encoding="utf-8") == "hello"


def test_cleanup_partial_honors_min_age_and_verifies_removal(tmp_path: Path) -> None:
    fresh = tmp_path / "fresh.partial"
    stale = tmp_path / "stale.partial"
    locked = tmp_path / "locked.partial"
    for p in (fresh, stale, locked):
        p.mkdir()
    old_mtime = time.time() - 3600
    os.utime(stale, (old_mtime, old_mtime))
    os.utime(locked, (old_mtime, old_mtime))

    real_rmtree = __import__("shutil").rmtree

    def selective_rmtree(path: Path, ignore_errors: bool = False) -> None:
        if Path(path).name == "locked.partial":
            return  # simulate locked directory surviving ignore_errors=True
        real_rmtree(path, ignore_errors=ignore_errors)

    with patch("abso.utils.atomic_io.shutil.rmtree", side_effect=selective_rmtree):
        removed = cleanup_partial(tmp_path, min_age_seconds=60.0)

    assert removed == ["stale.partial"]
    assert fresh.exists()
    assert not stale.exists()
    assert locked.exists()


@pytest.mark.parametrize("bad_id", ["../escape", "..", ".", "", "a/b", r"a\b", "C:evil", "foo."])
def test_backup_rejects_path_traversal_ids(tmp_path: Path, bad_id: str) -> None:
    manager = BackupManager(tmp_path)
    with pytest.raises(ValueError, match="Invalid backup ID"):
        manager.delete_backup(bad_id)
    with pytest.raises(ValueError, match="Invalid backup ID"):
        manager.restore_backup(bad_id)


def test_restore_backup_blocks_manifest_component_traversal(tmp_path: Path) -> None:
    outside = tmp_path / "outside.json"
    outside.write_text('{"secret": 1}', encoding="utf-8")
    bdir = tmp_path / "backups" / "2026-01-01_000000"
    bdir.mkdir(parents=True)
    (bdir / "manifest.json").write_text(
        json.dumps(
            {
                "timestamp": "2026-01-01_000000",
                "components": {
                    "TestHandler": {"file": "../../outside.json", "success": True}
                },
            }
        ),
        encoding="utf-8",
    )
    handler = MagicMock()
    handler.__class__.__name__ = "TestHandler"

    with patch("abso.core.backup._get_backup_handlers", return_value=[handler]):
        manager = BackupManager(tmp_path / "backups")
        with pytest.raises(BackupCorruptedError, match="escapes backup directory"):
            manager.restore_backup("2026-01-01_000000")
    handler.restore.assert_not_called()


def test_restore_backup_isolates_abso_error_so_other_handlers_restore(tmp_path: Path) -> None:
    h1 = MagicMock()
    h1.__class__.__name__ = "BrokenHandler"
    h1.backup.return_value = {"x": 1}
    h1.restore.side_effect = RegistryWriteError("locked key")

    h2 = MagicMock()
    h2.__class__.__name__ = "HealthyHandler"
    h2.backup.return_value = {"y": 2}
    h2.restore.return_value = True

    with patch("abso.core.backup._get_backup_handlers", return_value=[h1, h2]):
        manager = BackupManager(tmp_path)
        bid = manager.create_backup()
        summary = manager.restore_backup(bid)

    assert "HealthyHandler" in summary.restored_components
    assert any(item["handler"] == "BrokenHandler" for item in summary.failed_components)


def test_delete_backup_protects_baseline_unless_allowed(tmp_path: Path) -> None:
    with patch("abso.core.backup._get_backup_handlers", return_value=[]):
        manager = BackupManager(tmp_path)
        bid = manager.create_backup(backup_type="baseline")

        with pytest.raises(ValueError, match="baseline"):
            manager.delete_backup(bid)
        assert (tmp_path / bid).exists()

        manager.delete_backup(bid, allow_baseline=True)
        assert not (tmp_path / bid).exists()


def test_list_backups_skips_partial_and_sorts_collision_suffix_numerically(tmp_path: Path) -> None:
    for name in (
        "2026-05-26_010101",
        "2026-05-26_010101-2",
        "2026-05-26_010101-10",
        "2026-05-26_010102.partial",
    ):
        d = tmp_path / name
        d.mkdir()
        (d / "manifest.json").write_text(
            json.dumps({"timestamp": name, "created_at": "now", "components": {}}),
            encoding="utf-8",
        )

    listed = [b["id"] for b in BackupManager(tmp_path).list_backups()]
    assert listed == ["2026-05-26_010101-10", "2026-05-26_010101-2", "2026-05-26_010101"]


def test_prune_validates_limit_and_honors_protected_ids(tmp_path: Path) -> None:
    for day in range(1, 5):
        bid = f"2026-01-0{day}_000000"
        d = tmp_path / bid
        d.mkdir()
        (d / "manifest.json").write_text(
            json.dumps({"timestamp": bid, "backup_type": "pre_apply", "components": {}}),
            encoding="utf-8",
        )

    manager = BackupManager(tmp_path)
    with pytest.raises(ValueError, match="at least 1"):
        manager.prune(max_backups=0)
    with pytest.raises(ValueError, match="at least 1"):
        manager.prune(max_backups=True)

    deleted = manager.prune(max_backups=2, protected_ids={"2026-01-01_000000"})
    assert deleted == ["2026-01-02_000000"]
    assert (tmp_path / "2026-01-01_000000").exists()


def test_config_safety_strict_sections_and_bom_restore() -> None:
    lines = ["[Other]", "FullscreenMode=2"]
    assert parse_ini_assignments(lines, section_name="Target") == {}

    noop = apply_ini_key_patch(lines, {"FullscreenMode": "0"}, append_missing=False, section_name="Target")
    assert noop.changed is False
    assert noop.lines == lines

    created = apply_ini_key_patch(lines, {"FullscreenMode": "0"}, append_missing=True, section_name="Target")
    assert created.lines == ["[Other]", "FullscreenMode=2", "[Target]", "FullscreenMode=0"]

    restored = restore_managed_key_lines(
        current_content="\ufeff[Target]\nFullscreenMode=1\n",
        backup_content="\ufeff[Target]\nFullscreenMode=0\n",
        managed_keys={"FullscreenMode"},
        section_name="Target",
    )
    assert restored == "\ufeff[Target]\nFullscreenMode=0\n"


# ---------------------------------------------------------------------------
# Batch 2: Transactions, applier, gates, compliance, config, auditor, pending
# ---------------------------------------------------------------------------


def test_transaction_prunes_after_commit_with_protected_ids_and_rolls_back_on_crash(tmp_path: Path) -> None:
    applier = MagicMock()
    applier.PROFILES = {"test-profile": object()}
    applier.validate_profile_prerequisites.return_value = None
    applier.apply_profile.side_effect = RuntimeError("unexpected crash")
    applier.verify_profile.return_value = {"all_active": False, "handlers": {}}

    rollback_mgr = MagicMock()
    rollback_mgr.create_backup.return_value = "rollback-1"
    rollback_mgr.restore_backup.return_value = BackupRestoreSummary(backup_id="rollback-1")
    restore_mgr = MagicMock()
    restore_mgr.get_baseline_backup.return_value = None
    backup_mgr = MagicMock()
    backup_mgr.create_backup.return_value = "pre-apply-1"

    with patch("abso.core.transaction.BackupManager", side_effect=[rollback_mgr, restore_mgr, backup_mgr]):
        tx = ProfileTransactionManager(
            tmp_path, applier=applier, auto_rollback_on_critical=False
        ).execute("test-profile", create_backup=True)

    # Crashed apply must trigger partial-apply rollback AND must NOT prune
    rollback_mgr.restore_backup.assert_called_once_with("rollback-1")
    backup_mgr.prune.assert_not_called()
    assert tx.state == "rolled_back"

    # Successful apply prunes AFTER commit with protected_ids
    applier.apply_profile.side_effect = None
    applier.apply_profile.return_value = ApplyResult(success=True, applied_settings=["H"])
    applier.verify_profile.return_value = {"all_active": True, "handlers": {}}
    rollback_mgr2 = MagicMock()
    rollback_mgr2.create_backup.return_value = "rollback-2"
    restore_mgr2 = MagicMock()
    restore_mgr2.get_baseline_backup.return_value = None
    backup_mgr2 = MagicMock()
    backup_mgr2.create_backup.return_value = "pre-apply-2"
    backup_mgr2.prune.return_value = []

    with (
        patch("abso.core.transaction.BackupManager", side_effect=[rollback_mgr2, restore_mgr2, backup_mgr2]),
        patch("abso.core.transaction.get_config") as mock_cfg,
    ):
        mock_cfg.return_value.max_backups = 5
        tx2 = ProfileTransactionManager(tmp_path, applier=applier).execute("test-profile", create_backup=True)

    assert tx2.state == "committed"
    backup_mgr2.prune.assert_called_once_with(
        max_backups=5, protected_ids={"rollback-2", "pre-apply-2"}
    )


def test_applier_preserves_partial_handler_changes_and_gates_config_overrides() -> None:
    handler = MagicMock()
    handler.__class__.__name__ = "GraphicsSettingsHandler"
    handler.preflight.return_value = {"success": True}
    handler.apply.return_value = {
        "success": False,
        "error": "second write denied",
        "changed_keys": ["disable_mpo"],
        "requires_reboot": True,
        "reboot_reasons": ["GraphicsSettingsHandler"],
    }
    mock_profile = MagicMock()
    mock_profile.is_online_profile = False
    mock_profile.requires_confirmed_vrr_support = False
    mock_profile.get_handlers.return_value = [handler]
    mock_profile.get_settings.return_value = {"disable_mpo": True}
    mock_profile.has_in_game_settings.return_value = False
    mock_profile.validate_settings.return_value = []
    mock_profile.executable_hints = []

    applier = ProfileApplier(
        skip_linting=True,
        skip_rollback_guard=True,
        skip_stability_gate=True,
        skip_network_scope=True,
        skip_multimon_detection=True,
        skip_capability_checks=True,
    )
    applier._profiles["p-partial"] = mock_profile
    ProfileApplier.PROFILES["p-partial"] = type(mock_profile)
    try:
        with patch("abso.core.applier.ConfigManager") as mock_cfg:
            mock_cfg.return_value.is_handler_disabled.return_value = False
            mock_cfg.return_value.get_profile_overrides.return_value = None
            res = applier.apply_profile("p-partial")
    finally:
        del ProfileApplier.PROFILES["p-partial"]

    assert res.success is False
    assert res.changed_settings == ["GraphicsSettingsHandler.disable_mpo"]
    assert res.requires_reboot is True
    assert res.reboot_reasons == ["GraphicsSettingsHandler"]

    # Now verify abso.yaml overrides cannot bypass RollbackGuard on an online profile
    online_profile = MagicMock()
    online_profile.profile_id = "rivals2-gsync"
    online_profile.is_online_profile = True
    online_profile.optimization_target = "stable_online"
    online_profile.get_handlers.return_value = [MagicMock(__class__=type("NvidiaSettingsHandler", (), {}))]
    online_profile.get_settings.return_value = {"low_latency_mode": "on"}
    online_profile.has_in_game_settings.return_value = False
    online_profile.validate_settings.return_value = []

    applier2 = ProfileApplier(
        skip_linting=True,
        skip_stability_gate=True,
        skip_network_scope=True,
        skip_multimon_detection=True,
        skip_capability_checks=True,
        rollback_guard_mode="block",
    )
    applier2._profiles["p-online"] = online_profile
    ProfileApplier.PROFILES["p-online"] = type(online_profile)
    try:
        with patch("abso.core.applier.ConfigManager") as mock_cfg:
            mock_cfg.return_value.is_handler_disabled.return_value = False
            mock_cfg.return_value.get_profile_overrides.return_value = ProfileOverrides(
                nvidia={"low_latency_mode": " Ultra "}
            )
            err = applier2.validate_profile_prerequisites("p-online")
    finally:
        del ProfileApplier.PROFILES["p-online"]

    assert err is not None
    assert "Rollback violations" in err


def test_rollback_guard_and_stability_gate_normalization_presets_and_ram() -> None:
    online = MagicMock(
        profile_id="rivals2-online",
        display_name="Online",
        optimization_target="stable_online",
        is_online_profile=True,
        executable_hints=[],
    )
    res = RollbackGuard(mode="block").check(
        online, {"NvidiaSettingsHandler": {"low_latency_mode": " ULTRA ", "vsync": " Fast"}}
    )
    assert res.passed is False
    assert len(res.violations) == 2

    balanced = MagicMock(
        profile_id="test-balanced",
        optimization_target="balanced",
        executable_hints=[],
    )
    gate = StabilityGate(system_ram_gb=16)
    modified, gate_res = gate.process(
        balanced,
        {
            "NvidiaSettingsHandler": {"preset": "minimum_latency"},
            "MemorySettingsHandler": {"disable_paging_executive": 1},
        },
    )
    assert modified["NvidiaSettingsHandler"]["low_latency_mode"] == "on"
    assert modified["MemorySettingsHandler"]["disable_paging_executive"] == 0
    assert gate_res.blocked_count == 2


def test_compliance_and_profile_status_surface_top_level_verify_error() -> None:
    report = ComplianceEngine().evaluate(
        "test-profile",
        ApplyResult(success=True),
        {"all_active": False, "handlers": {}, "error": "verifier crashed"},
    )
    assert report.passed is False
    assert report.has_critical is True
    assert any(
        i.code == "VERIFY_ERROR" and i.severity == ComplianceSeverity.CRITICAL
        for i in report.issues
    )

    summary = summarize_profile_verification(
        "test-profile",
        {"all_active": True, "handlers": {}, "error": "WMI exploded"},
    )
    assert summary["status"] == "error"
    assert summary["all_active"] is False
    assert summary["error"] == "WMI exploded"


def test_config_dynamic_handlers_and_range_validation(tmp_path: Path) -> None:
    cfg_path = tmp_path / "abso.yaml"
    cfg_path.write_text(
        "\ufeffdisabled_handlers:\n  - AmdSettingsHandler\n  - InterruptModeHandler\n",
        encoding="utf-8",
    )
    manager = ConfigManager(cfg_path)
    warnings = manager.validate()
    assert warnings == []

    for bad_yaml in (
        "max_backups: 0\n",
        "color:\n  digital_vibrance: 150\n",
        "process_overrides:\n  protect: not-a-list\n",
        "cpu_limiter:\n  keep_cores: 0\n",
    ):
        cfg_path.write_text(bad_yaml, encoding="utf-8")
        with pytest.raises(ConfigValidationError):
            ConfigManager(cfg_path).load()


def test_auditor_isolates_unexpected_error_and_fallback_handles_bad_schema(tmp_path: Path) -> None:
    bad_handler = MagicMock()
    bad_handler.__class__.__name__ = "ExplodingHandler"
    bad_handler.audit.side_effect = RuntimeError("kaboom")
    with (
        patch("abso.core.auditor._get_handlers", return_value=[bad_handler]),
        patch("abso.core.kb_checker.check_problematic_kbs", return_value=[]),
        patch("abso.core.kb_checker.is_review_stale", return_value=False),
    ):
        issues = ConfigurationAuditor().audit_all()
    assert any("ExplodingHandler" in i.title for i in issues)

    fb_file = tmp_path / "fallback.json"
    fb_file.write_text(json.dumps({"version": 1, "failures": "corrupted"}), encoding="utf-8")
    fc = FallbackController(state_file=fb_file)
    assert fc.state.failures == {}


def test_pending_apply_hkcu_no_admin_and_preserves_prior_reboot_on_exception() -> None:
    applier = MagicMock()
    applier.verify_profile.side_effect = [
        {
            "all_active": False,
            "pending_apply_settings": ["WindowsSettingsHandler.game_mode"],
            "handlers": {
                "WindowsSettingsHandler": {
                    "all_active": False,
                    "settings": {"game_mode": {"target": True, "current": False}},
                }
            },
        },
        {"all_active": True, "pending_apply_settings": [], "handlers": {}},
    ]
    win_handler = MagicMock()
    win_handler.apply.return_value = {"success": True, "changed_keys": ["game_mode"]}

    res = apply_pending_profile_settings(
        "overwatch2-gsync-hdr-capture",
        applier=applier,
        is_admin_func=lambda: False,
        windows_handler_factory=lambda: win_handler,
    )
    assert res["success"] is True

    # Prior handler sets requires_reboot=True, later handler raises: reboot must still persist
    applier2 = MagicMock()
    applier2.verify_profile.return_value = {
        "all_active": False,
        "pending_apply_settings": [
            "GraphicsSettingsHandler.mpo_disabled",
            "WindowsSettingsHandler.game_mode",
        ],
        "handlers": {
            "GraphicsSettingsHandler": {"settings": {"mpo_disabled": {"target": True}}},
            "WindowsSettingsHandler": {"settings": {"game_mode": {"target": True}}},
        },
    }
    gfx = MagicMock()
    gfx.apply.return_value = {
        "success": True,
        "changed_keys": ["disable_mpo"],
        "requires_reboot": True,
    }
    win_crash = MagicMock()
    win_crash.apply.side_effect = RuntimeError("unexpected")
    persist = MagicMock()

    res2 = apply_pending_profile_settings(
        "overwatch2-gsync-hdr-capture",
        applier=applier2,
        is_admin_func=lambda: True,
        set_current_profile_func=persist,
        graphics_handler_factory=lambda: gfx,
        windows_handler_factory=lambda: win_crash,
    )
    assert res2["success"] is False
    assert res2["requires_reboot"] is True
    persist.assert_called_once()


# ---------------------------------------------------------------------------
# Batch 3: Health, setup flow, report, utils
# ---------------------------------------------------------------------------


def test_health_handles_bom_state_verify_exception_and_clean_bundle(tmp_path: Path) -> None:
    state_file = tmp_path / ".abso_state.json"
    state_file.write_text(
        "\ufeff" + json.dumps({"current_profile": "overwatch2"}), encoding="utf-8"
    )
    with (
        patch("abso.core.health.get_startup_status", return_value={"installed": True}),
        patch("abso.core.health.ensure_tray_running", return_value={"running_after": True}),
        patch("abso.core.health.BackupManager") as bm,
        patch("abso.core.health.ConfigManager") as cm,
        patch("abso.core.health.FallbackController") as fc,
        patch("abso.core.applier.ProfileApplier") as pa,
        patch("abso.core.health.collect_recent_display_events", return_value={"count": 0}),
        patch("abso.core.health.collect_display_stability_snapshot", return_value={"risk_level": "low"}),
    ):
        bm.return_value.list_backups.return_value = []
        cm.return_value.validate.return_value = []
        fc.return_value.list_all.return_value = []
        pa.return_value.verify_profile.side_effect = RuntimeError("verify exploded")

        report = build_health_report(tmp_path, tmp_path / "backups", state_file)

    assert report["checks"]["state_file"]["status"] == "ok"
    assert report["checks"]["profile_verify"]["status"] == "error"

    out_dir = tmp_path / "bundles"
    z1 = write_health_bundle(report, out_dir)
    z2 = write_health_bundle(report, out_dir)
    assert z1.exists() and z2.exists() and z1 != z2
    assert [p for p in out_dir.iterdir() if p.is_dir()] == []


def test_setup_flow_persists_display_survey_without_games(tmp_path: Path, monkeypatch) -> None:
    appdata = tmp_path / "roaming"
    monkeypatch.setenv("APPDATA", str(appdata))
    events: list[dict] = []
    res = run_unattended_setup(
        UnattendedOptions(baseline=False, create_config=False, tray_autostart=False, hdr=False),
        emit=events.append,
        data_dir=tmp_path / "data",
    )
    assert res["success"] is True
    cfg = json.loads((appdata / "ABSO" / "tray-config.json").read_text(encoding="utf-8"))
    assert cfg["setupSurvey"]["hdr"] is False
    assert "overwatch2-hdr" in cfg["hiddenProfiles"]
    assert "overwatch2" not in cfg["hiddenProfiles"]


def test_report_infinite_percentage_and_path_traversal_guard(tmp_path: Path) -> None:
    analysis = FrameTimeAnalysis(
        avg_fps=120.0,
        avg_frame_time_ms=8.33,
        p95_frame_time_ms=10.0,
        p99_frame_time_ms=12.0,
        p1_low_fps=90.0,
        p01_low_fps=80.0,
        frame_time_stdev=1.0,
        dropped_frame_count=1,
        total_frames=100,
    )
    comp = ComparisonResult(
        before=analysis,
        after=analysis,
        deltas={
            "dropped_frame_count": MetricDelta(
                name="dropped_frame_count",
                before=0.0,
                after=2.0,
                absolute=2.0,
                percentage=math.inf,
                improved=False,
            )
        },
    )
    gen = BenchmarkReportGenerator()
    text = gen.generate_comparison_report(comp)
    assert "N/A" in text

    with pytest.raises(ValueError, match="Invalid report filename"):
        gen.save_report(text, "../escape.txt", tmp_path)


def test_utils_admin_validation_os_release_and_display_reset() -> None:
    # ensure_admin fails loudly when ShellExecuteW returns <= 32 (e.g. UAC cancel)
    with (
        patch("abso.utils.admin.is_admin", return_value=False),
        patch("ctypes.windll.shell32.ShellExecuteW", return_value=5),
        pytest.raises(RuntimeError, match="code 5"),
    ):
        ensure_admin()

    # ensure_admin includes -m abso when unfrozen
    with (
        patch("abso.utils.admin.is_admin", return_value=False),
        patch("ctypes.windll.shell32.ShellExecuteW", return_value=42) as mock_se,
        patch("sys.exit"),
        patch.object(sys, "argv", ["abso", "apply", "overwatch2"]),
    ):
        ensure_admin()
    assert "-m abso apply overwatch2" in mock_se.call_args[0][3]

    # validation fixes
    with pytest.raises(ValidationError):
        validate_dword_value(True, "flag")
    with pytest.raises(ValidationError):
        validate_priority_value(False, "prio")
    assert validate_executable_path("foo..bar.exe") == "foo..bar.exe"
    with pytest.raises(ValidationError):
        validate_executable_path(r"..\evil.exe")
    with pytest.raises(ValidationError):
        validate_executable_path(r"sub\game.exe")
    with pytest.raises(ValidationError):
        validate_executable_path(r"C:\Games\dir:ads\game.exe")

    # os_release tolerates OSError
    with patch("abso.utils.os_release.winreg.QueryValueEx", side_effect=PermissionError("denied")):
        assert _read_str(MagicMock(), "DisplayVersion", "fallback") == "fallback"
        assert _read_int(MagicMock(), "UBR", 7) == 7

    # display_reset catches OSError from _send_inputs
    with (
        patch("abso.utils.display_reset._send_inputs", side_effect=OSError("blocked")),
        patch("abso.utils.display_reset.time.sleep", return_value=None),
    ):
        outcome = _run_driver_hotkey(repeat=1, interval_s=0.0, post_kick_s=0.0)
    assert outcome["success"] is False
    assert "SendInput raised" in (outcome["error"] or "")


# ---------------------------------------------------------------------------
# Batch 4: CLI fixes
# ---------------------------------------------------------------------------


def test_cli_dry_run_and_unknown_profile_errors(tmp_path: Path) -> None:
    runner = CliRunner()
    res = runner.invoke(abso_main.cli, ["verify", "no-such-profile-xyz", "--json"])
    assert res.exit_code == 1
    assert json.loads(res.output)["success"] is False

    res_dry = runner.invoke(abso_main.cli, ["apply", "no-such-profile-xyz", "--dry-run", "--json"])
    assert res_dry.exit_code == 1
    assert json.loads(res_dry.output)["success"] is False


def test_cli_clear_current_profile_preserves_setup_keys_and_set_preserves_reboot(tmp_path: Path) -> None:
    state_file = tmp_path / ".abso_state.json"
    state_file.write_text(
        json.dumps(
            {
                "current_profile": "overwatch2-gsync",
                "applied_at": "2026-06-05T12:00:00",
                "reboot_pending": True,
                "reboot_reasons": ["GraphicsSettingsHandler"],
                "setup_completed": True,
                "baseline_backup_id": "2026-06-01_000000",
            }
        ),
        encoding="utf-8",
    )
    with (
        patch("abso.main._state_file_targets", return_value=[state_file]),
        patch("abso.main._get_system_boot_time", return_value=datetime(2026, 6, 4, 0, 0)),
    ):
        # Re-applying same profile before boot preserves reboot_pending
        abso_main.set_current_profile("overwatch2-gsync", requires_reboot=False)
        saved = json.loads(state_file.read_text(encoding="utf-8"))
        assert saved["reboot_pending"] is True
        assert saved["reboot_reasons"] == ["GraphicsSettingsHandler"]

        # Restoring clears current_profile but keeps setup keys
        abso_main.clear_current_profile()
        cleared = json.loads(state_file.read_text(encoding="utf-8"))
        assert cleared["current_profile"] is None
        assert cleared["setup_completed"] is True
        assert cleared["baseline_backup_id"] == "2026-06-01_000000"

        # Uninstall removes state file completely
        abso_main.clear_current_profile(remove_files=True)
        assert not state_file.exists()


def test_cli_uninstall_preserves_state_on_restore_failure_without_force(tmp_path: Path) -> None:
    backups_dir = tmp_path / "backups"
    bdir = backups_dir / "2026-07-01_000000"
    bdir.mkdir(parents=True)
    (bdir / "manifest.json").write_text(
        json.dumps({"timestamp": "2026-07-01_000000", "backup_type": "baseline", "components": {}}),
        encoding="utf-8",
    )
    manager = MagicMock()
    manager.restore_backup.side_effect = RuntimeError("restore boom")

    runner = CliRunner()
    with (
        patch("abso.main.is_admin", return_value=True),
        patch("abso.main.BACKUPS_DIR", backups_dir),
        patch("abso.main._read_state_snapshot", return_value={"baseline_backup_id": "2026-07-01_000000"}),
        patch("abso.main.BackupManager", return_value=manager),
        patch("abso.main.clear_current_profile") as clear_fn,
        patch("abso.tray.install_startup"),
    ):
        res = runner.invoke(abso_main.cli, ["uninstall", "--yes", "--json"])
        payload = json.loads(res.output)
        assert payload["success"] is False
        assert payload["data"]["state_cleared"] is False
        clear_fn.assert_not_called()

        res_force = runner.invoke(abso_main.cli, ["uninstall", "--yes", "--force", "--json"])
        payload_force = json.loads(res_force.output)
        assert payload_force["success"] is True
        assert payload_force["data"]["state_cleared"] is True
        clear_fn.assert_called_once_with(remove_files=True)


def test_cli_backup_delete_prune_timer_config_update_check_and_reset_display(
    tmp_path: Path, monkeypatch
) -> None:
    runner = CliRunner()

    # backup-delete protects baseline without --force
    bdir = tmp_path / "2026-01-01_000000"
    bdir.mkdir()
    (bdir / "manifest.json").write_text(
        json.dumps({"timestamp": "2026-01-01_000000", "backup_type": "baseline", "components": {}}),
        encoding="utf-8",
    )
    with patch("abso.main.BACKUPS_DIR", tmp_path):
        r1 = runner.invoke(abso_main.cli, ["backup-delete", "2026-01-01_000000", "--json"])
        assert r1.exit_code == 1
        assert bdir.exists()

        r2 = runner.invoke(abso_main.cli, ["backup-delete", "2026-01-01_000000", "--force", "--json"])
        assert r2.exit_code == 0
        assert not bdir.exists()

    # prune rejects --keep 0
    r_prune = runner.invoke(abso_main.cli, ["prune", "--keep", "0"])
    assert r_prune.exit_code != 0

    # timer handles None resolution gracefully
    fake_timer = MagicMock()
    fake_timer.detect.return_value = {
        "available": True,
        "current_resolution_ms": None,
        "maximum_resolution_ms": None,
    }
    with patch("abso.settings.timer.TimerSettingsHandler", return_value=fake_timer):
        r_timer = runner.invoke(abso_main.cli, ["timer", "--status"])
    assert r_timer.exit_code == 0
    assert "Unknown" in r_timer.output

    # config --validate --json and --show --json
    cfg_path = tmp_path / "abso.yaml"
    cfg_path.write_text("max_backups: 10\n", encoding="utf-8")
    monkeypatch.setenv("ABSO_CONFIG", str(cfg_path))
    r_cfg_val = runner.invoke(abso_main.cli, ["config", "--validate", "--json"])
    assert r_cfg_val.exit_code == 0
    assert json.loads(r_cfg_val.output)["data"]["valid"] is True

    r_cfg_show = runner.invoke(abso_main.cli, ["config", "--show", "--json"])
    assert r_cfg_show.exit_code == 0
    assert json.loads(r_cfg_show.output)["data"]["config"]["max_backups"] == 10

    # update-check rejects malicious ABSO_UPDATE_REPO and handles prerelease semver
    assert abso_main._version_sort_key("1.2.3-beta1") == (1, 2, 3)
    assert abso_main._is_newer_version("1.2.3-beta1", "1.2.3") is False
    assert abso_main._is_newer_version("1.2.3", "1.2.3-beta1") is True

    monkeypatch.setenv("ABSO_UPDATE_REPO", "owner/repo?evil=1")
    r_upd = runner.invoke(abso_main.cli, ["update-check", "--json"])
    assert r_upd.exit_code == 1
    assert json.loads(r_upd.output)["success"] is False

    # reset-display --json propagates top-level success=False on failure
    with (
        patch("abso.utils.display_reset.is_available", return_value=True),
        patch(
            "abso.utils.display_reset.refresh_display_pipeline",
            return_value={"success": False, "error": "failed"},
        ),
    ):
        r_rd = runner.invoke(abso_main.cli, ["reset-display", "--json"])
    assert json.loads(r_rd.output)["success"] is False
