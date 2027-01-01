"""Hermetic regression tests covering fixes from the 2026-12-30 independent audit.

These tests intentionally avoid over-mocking core orchestration boundaries
(BackupManager, ComplianceEngine, real handler verify/restore methods, and real
PowerShell 5.1 script functions) while remaining 100% isolated from the live OS.
"""

from __future__ import annotations

import hashlib
import json
import struct
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from abso.core import feedback, updater
from abso.core.applier import ApplyResult
from abso.core.apply_hooks import enforce_running_process_priority
from abso.core.backup import BackupManager
from abso.core.compliance import ComplianceEngine
from abso.core.config import resolve_default_config_path
from abso.core.cpu_limiter import _detect_background_core_mask
from abso.core.cpu_sets import CpuSetEntry
from abso.core.mutation_lock import acquire_mutation_lock
from abso.core.process_janitor import ProcessJanitor
from abso.main import cli
from abso.profiles.yaml_loader import YAMLProfileLoader
from abso.settings.debloat import DebloatHandler, RegistryTweak
from abso.settings.defender_exclusions import DefenderExclusionsHandler
from abso.settings.emissary_config import EmissaryConfigHandler
from abso.settings.melee_unlocked_config import MeleeUnlockedConfigHandler
from abso.settings.memory import MemorySettingsHandler
from abso.settings.mouse import MouseSettingsHandler
from abso.settings.network import NetworkSettingsHandler
from abso.settings.nvidia import NvidiaSettingsHandler
from abso.settings.nvidia.nvapi_drs import NVAPIDRS
from abso.settings.obs import OBSSettingsHandler
from abso.settings.power import PowerSettingsHandler
from abso.settings.process_priority import ProcessPriorityHandler
from abso.settings.services import ServicesSettingsHandler
from abso.settings.storage import StorageSettingsHandler
from abso.settings.tasks import TasksSettingsHandler
from abso.settings.windows import WindowsSettingsHandler

REPO_ROOT = Path(__file__).resolve().parents[1]
TRAY_DIR = REPO_ROOT / "abso" / "tray"


def _ps_quote(path: Path | str) -> str:
    return "'" + str(path).replace("'", "''") + "'"


# ---------------------------------------------------------------------------
# C1: Auto-updater security (repo hijack, redirect validation, TOCTOU)
# ---------------------------------------------------------------------------


def test_c1_frozen_runtime_ignores_abso_update_repo_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ABSO_UPDATE_REPO", "evil-attacker/backdoor")
    monkeypatch.setattr(updater.sys, "frozen", True, raising=False)
    assert updater.resolve_update_repo() == updater.DEFAULT_UPDATE_REPO


def test_c1_redirect_handler_blocks_untrusted_host_before_connect() -> None:
    handler = updater._TrustedRedirectHandler()
    with pytest.raises(ValueError, match="Refusing untrusted redirect URL"):
        handler.redirect_request(None, None, 302, "Found", {}, "https://evil.example.com/setup.exe")


def test_c1_launch_silent_installer_rejects_hash_mismatch_and_outside_root(tmp_path: Path) -> None:
    updates_root = tmp_path / "updates"
    updates_root.mkdir()
    installer = updates_root / "computa-setup.exe"
    installer.write_bytes(b"real-bytes")
    good_hash = hashlib.sha256(b"real-bytes").hexdigest()

    # Tampered SHA-256 must fail closed before Popen.
    with (
        patch("abso.core.updater.subprocess.Popen") as mock_popen,
        pytest.raises(ValueError, match="SHA-256 changed before launch"),
    ):
        updater.launch_silent_installer(
            installer,
            expected_sha256="0" * 64,
            allowed_root=updates_root,
        )
    mock_popen.assert_not_called()

    # Path outside trusted staging root must fail closed before Popen.
    outside = tmp_path / "outside.exe"
    outside.write_bytes(b"real-bytes")
    with (
        patch("abso.core.updater.subprocess.Popen") as mock_popen,
        pytest.raises(ValueError, match="outside trusted staging root"),
    ):
        updater.launch_silent_installer(
            outside,
            expected_sha256=good_hash,
            allowed_root=updates_root,
        )
    mock_popen.assert_not_called()


def test_c1_tray_installer_handoff_rejects_bad_hash_and_uses_no_temp_json(tmp_path: Path) -> None:
    session_watch = (TRAY_DIR / "ABSO-SessionWatch.ps1").read_text(encoding="utf-8")
    assert "computa-autoupdate-" not in session_watch

    fake_installer = tmp_path / "computa-setup.exe"
    fake_installer.write_bytes(b"MZ-fake")
    script = tmp_path / "test_handoff.ps1"
    script.write_text(
        "\n".join(
            [
                "$ErrorActionPreference = 'Stop'",
                "$tokens = $null; $errors = $null",
                f"$ast = [System.Management.Automation.Language.Parser]::ParseFile({_ps_quote(TRAY_DIR / 'ABSO-SessionWatch.ps1')}, [ref]$tokens, [ref]$errors)",
                "$def = $ast.Find({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Invoke-VerifiedInstallerHandoff' }, $true)",
                ". ([scriptblock]::Create($def.Extent.Text))",
                "function Write-TrayLog { param([string]$Message, [string]$Level) }",
                f"$noHash = Invoke-VerifiedInstallerHandoff -InstallerPath {_ps_quote(fake_installer)} -LatestVersion '9.9.9' -ExpectedSha256 ''",
                f"$outside = Invoke-VerifiedInstallerHandoff -InstallerPath {_ps_quote(fake_installer)} -LatestVersion '9.9.9' -ExpectedSha256 '{'a' * 64}'",
                "@{ noHash = $noHash; outside = $outside } | ConvertTo-Json -Compress",
            ]
        ),
        encoding="utf-8",
    )
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout.strip())
    assert payload["noHash"] is False
    assert payload["outside"] is False


# ---------------------------------------------------------------------------
# C2: pre_switch self-restore & OBSSettingsHandler without OBS
# ---------------------------------------------------------------------------


def test_c2_baseline_selection_never_returns_pre_switch(tmp_path: Path) -> None:
    def write_manifest(backup_id: str, backup_type: str, *, recorded: bool = False) -> None:
        folder = tmp_path / backup_id
        folder.mkdir()
        (folder / "manifest.json").write_text(
            json.dumps({"timestamp": backup_id, "backup_type": backup_type, "components": {}}),
            encoding="utf-8",
        )
        if recorded:
            (folder / "applied-state.json").write_text("{}", encoding="utf-8")

    manager = BackupManager(tmp_path)
    write_manifest("2026-12-30_100001", "pre_switch")
    assert manager.get_baseline_backup() is None

    write_manifest("2026-12-30_100000", "pre_apply", recorded=True)
    assert manager.get_baseline_backup() == tmp_path / "2026-12-30_100000"


def test_c2_obs_backup_restore_roundtrip_without_obs_installed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "empty-appdata"))
    handler = OBSSettingsHandler()
    snap = handler.backup()
    assert snap["obs_path"] is None
    assert snap["profiles"] == {}
    assert handler.restore(snap) is True


# ---------------------------------------------------------------------------
# C3: Non-English Windows locale parsing (Power, Tasks, Network)
# ---------------------------------------------------------------------------


def test_c3_german_powercfg_qh_parses_ac_index_not_minimum_zero() -> None:
    german_qh = (
        "Energieschema-GUID: 381b4222-f694-41f0-9685-ff5bb260df2e  (Ausbalanciert)\n"
        "  Untergruppen-GUID: 54533251-82be-4824-96c1-47b60b740d00  (Prozessorenergieverwaltung)\n"
        "    Einstellungs-GUID: bc5038f7-23e0-4960-96da-33abaf5935ec  (Maximaler Leistungszustand des Prozessors)\n"
        "      Minimaler möglicher Wert: 0x00000000\n"
        "      Maximaler möglicher Wert: 0x00000064\n"
        "      Schrittweite für mögliche Werte: 0x00000001\n"
        "      Aktueller Index für Netzbetrieb: 0x00000064\n"
        "      Aktueller Index für Akkubetrieb: 0x00000050\n"
    )
    handler = PowerSettingsHandler()
    with patch.object(
        handler, "_run_powercfg", return_value=MagicMock(returncode=0, stdout=german_qh)
    ):
        val = handler._get_power_setting(handler.PROCESSOR_SUBGROUP, handler.PROCESSOR_MAX_STATE)
    assert val == 100


def test_c3_localized_ultimate_performance_plan_recognized() -> None:
    assert PowerSettingsHandler._is_ultimate_performance_plan("11111111-1111-1111-1111-111111111111", "Ultimative Leistung")
    assert PowerSettingsHandler._is_ultimate_performance_plan("11111111-1111-1111-1111-111111111111", "Performances optimales")
    assert PowerSettingsHandler._is_ultimate_performance_plan("11111111-1111-1111-1111-111111111111", "究極のパフォーマンス")


def test_c3_german_schtasks_status_triggers_xml_fallback() -> None:
    german_list = "Status:                     Bereit\nStatus der geplanten Aufgabe: Aktiviert\n"
    xml_out = "<Task><Settings><Enabled>true</Enabled></Settings></Task>"
    handler = TasksSettingsHandler()
    with patch(
        "abso.settings.tasks.subprocess.run",
        side_effect=[
            MagicMock(returncode=0, stdout=german_list),
            MagicMock(returncode=0, stdout=xml_out),
        ],
    ):
        info = handler._get_task_info(next(iter(TasksSettingsHandler.GAMING_TASKS)))
    assert info["exists"] is True
    assert info["scheduled_task_state"] == "Enabled"
    assert info["state"] == "Ready"


def test_c3_network_normalizes_localized_netsh_values() -> None:
    assert NetworkSettingsHandler._normalize_netsh_value("Aktiviert") == "enabled"
    assert NetworkSettingsHandler._normalize_netsh_value("Deaktiviert") == "disabled"
    assert NetworkSettingsHandler._normalize_netsh_value("Activé") == "enabled"


# ---------------------------------------------------------------------------
# C4 & M5: Reboot-gated HAGS/Memory compliance without false CRITICAL rollback
# ---------------------------------------------------------------------------


def test_c4_hags_reboot_pending_produces_warning_not_critical_rollback() -> None:
    handler = WindowsSettingsHandler()
    with patch.object(handler, "_detect_for_verify", return_value={"hags": True}):
        verify_h = handler.verify_active(
            {"hags": True, "_reboot_pending": True, "_reboot_reasons": ["WindowsSettingsHandler.hags"]}
        )
    assert verify_h["settings"]["hags"]["reboot_gated"] is True
    assert verify_h["settings"]["hags"]["registry_target_written"] is True

    apply_res = ApplyResult(
        success=True,
        applied_settings=["WindowsSettingsHandler"],
        requires_reboot=True,
        reboot_reasons=["WindowsSettingsHandler.hags"],
    )
    report = ComplianceEngine().evaluate(
        "overwatch2-gsync-hdr",
        apply_res,
        {
            "all_active": False,
            "pending_reboot_gated_settings": ["WindowsSettingsHandler.hags"],
            "handlers": {"WindowsSettingsHandler": verify_h},
        },
    )
    assert report.has_critical is False
    assert [issue.code for issue in report.warnings] == ["VERIFY_PENDING_REBOOT"]


def test_c4_unrelated_reboot_reason_does_not_flag_active_hags() -> None:
    handler = WindowsSettingsHandler()
    with patch.object(handler, "_detect_for_verify", return_value={"hags": True}):
        verify_h = handler.verify_active(
            {
                "hags": True,
                "_reboot_pending": True,
                "_reboot_reasons": ["GraphicsSettingsHandler.mpo_disabled"],
            }
        )
    assert verify_h["all_active"] is True
    assert verify_h["settings"]["hags"]["active"] is True


def test_c4_memory_verify_active_emits_reboot_gated_flag() -> None:
    handler = MemorySettingsHandler()
    with patch.object(handler, "detect", return_value={"disable_paging_executive": 1}):
        res = handler.verify_active({"disable_paging_executive": 1, "_reboot_pending": True})
    assert res["settings"]["disable_paging_executive"]["reboot_gated"] is True
    assert res["settings"]["disable_paging_executive"]["registry_target_written"] is True


# ---------------------------------------------------------------------------
# C5: Non-NVIDIA GPU & SDR-only monitor portability
# ---------------------------------------------------------------------------


def test_c5_nvidia_handler_noops_cleanly_on_amd_or_intel_gpu() -> None:
    handler = NvidiaSettingsHandler()
    sample = {
        "executables": ["Overwatch.exe"],
        "game_name": "Overwatch 2",
        "vsync": "on",
        "low_latency_mode": "off",
        "global_vrr_mode": "fullscreen_only",
        "require_exact_binding": True,
    }
    with patch.object(NVAPIDRS, "_find_nvapi_dll", return_value=None):
        pf = handler.preflight(sample)
        ap = handler.apply(sample)
        va = handler.verify_active(sample)
    assert pf["success"] is True
    assert ap["success"] is True
    assert ap.get("changed") is False
    assert va["all_active"] is True


def test_c5_sdr_profile_succeeds_on_sdr_only_monitor() -> None:
    handler = WindowsSettingsHandler()
    with patch.object(
        handler,
        "_get_hdr_state_summary",
        return_value={"available": True, "hdr_capable_count": 0, "hdr_enabled_count": 0, "any_active": False},
    ):
        res = handler.apply({"hdr": False})
    assert res["success"] is True
    assert res.get("error") is None


# ---------------------------------------------------------------------------
# C6 & C7: Startup ACL check, debloat/services/tasks restore allowlists
# ---------------------------------------------------------------------------


def test_c6_install_startup_rejects_localappdata_directory(tmp_path: Path) -> None:
    script = tmp_path / "test_acl.ps1"
    script.write_text(
        "\n".join(
            [
                "$ErrorActionPreference = 'Stop'",
                "$tokens = $null; $errors = $null",
                f"$ast = [System.Management.Automation.Language.Parser]::ParseFile({_ps_quote(TRAY_DIR / 'Install-Startup.ps1')}, [ref]$tokens, [ref]$errors)",
                "$def = $ast.Find({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Test-DirectorySafeForElevatedTask' }, $true)",
                ". ([scriptblock]::Create($def.Extent.Text))",
                "$safe = Test-DirectorySafeForElevatedTask -DirectoryPath $env:LOCALAPPDATA",
                "\"safe=$safe\"",
                "$open = Test-DirectorySafeForElevatedTask -DirectoryPath " + _ps_quote(tmp_path),
                "\"open=$open\"",
                # The real install location must pass, or auto-start can never be enabled.
                "$installed = Test-DirectorySafeForElevatedTask -DirectoryPath $env:ProgramFiles",
                "\"installed=$installed\"",
            ]
        ),
        encoding="utf-8",
    )
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "safe=False" in completed.stdout
    assert "open=False" in completed.stdout
    assert "installed=True" in completed.stdout


def test_new_tray_checks_avoid_cmdlets_missing_in_the_hidden_host() -> None:
    """Get-FileHash and Get-Acl do not load in the tray's wscript-launched host."""
    for name in ("ABSO-SessionWatch.ps1", "Install-Startup.ps1"):
        text = (TRAY_DIR / name).read_text(encoding="utf-8-sig")
        assert "Get-FileHash -" not in text, name
        assert "Get-Acl -" not in text, name


@pytest.mark.parametrize(
    ("elevated", "app_dir", "launches"),
    [
        (False, "AdaptiveBattleStationOptimizer", True),
        # An elevated tray never runs an installer from a user-writable folder.
        (True, "AdaptiveBattleStationOptimizer", False),
        (True, "computa", True),
    ],
)
def test_tray_installer_handoff_launches_a_matching_installer(
    tmp_path: Path, elevated: bool, app_dir: str, launches: bool
) -> None:
    updates = tmp_path / app_dir / "updates" / "9.9.9"
    updates.mkdir(parents=True)
    installer = updates / "computa-setup.exe"
    installer.write_bytes(b"MZ-fake")
    digest = hashlib.sha256(b"MZ-fake").hexdigest()

    def load(file: str, function: str) -> list[str]:
        return [
            f"$ast = [System.Management.Automation.Language.Parser]::ParseFile({_ps_quote(TRAY_DIR / file)}, [ref]$null, [ref]$null)",
            f"$def = $ast.Find({{ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq '{function}' }}, $true)",
            ". ([scriptblock]::Create($def.Extent.Text))",
        ]

    script = tmp_path / "handoff_ok.ps1"
    script.write_text(
        "\n".join(
            [
                "Add-Type -AssemblyName System.Windows.Forms",
                f"$env:LOCALAPPDATA = {_ps_quote(tmp_path)}",
                f"$env:PROGRAMDATA = {_ps_quote(tmp_path)}",
                *load("ABSO-Tray.ps1", "Get-TrayFileSha256"),
                *load("ABSO-SessionWatch.ps1", "Invoke-VerifiedInstallerHandoff"),
                f"function Test-TrayProcessElevated {{ return ${str(elevated).lower()} }}",
                "function Write-TrayLog { param([string]$Message, [string]$Level) }",
                "function Show-Notification { }",
                "$script:launched = 0",
                "function Start-Process { $script:launched++ }",
                f"$bad = Invoke-VerifiedInstallerHandoff -InstallerPath {_ps_quote(installer)} -LatestVersion '9.9.9' -ExpectedSha256 '{'a' * 64}'",
                "$afterBad = $script:launched",
                f"$good = Invoke-VerifiedInstallerHandoff -InstallerPath {_ps_quote(installer)} -LatestVersion '9.9.9' -ExpectedSha256 '{digest}'",
                '"bad=$bad/$afterBad good=$good/$($script:launched)"',
            ]
        ),
        encoding="utf-8",
    )
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        capture_output=True,
        text=True,
        check=False,
    )
    expected = "bad=False/0 good=True/1" if launches else "bad=False/0 good=False/0"
    assert expected in completed.stdout, completed.stdout + completed.stderr


def _written_perf_values(*, key_exists: bool) -> list[str]:
    handler = ProcessPriorityHandler(["game.exe"])
    missing = [MagicMock(), MagicMock() if key_exists else FileNotFoundError()]
    with (
        patch("abso.settings.process_priority.winreg.OpenKey", side_effect=missing),
        patch("abso.settings.process_priority.winreg.CreateKey"),
        patch("abso.settings.process_priority.winreg.CloseKey"),
        patch("abso.settings.process_priority.winreg.SetValueEx") as mock_set,
    ):
        handler._set_process_settings("game.exe", {"cpu_priority": 3})
    return [call.args[1] for call in mock_set.call_args_list]


def test_priority_marker_only_on_keys_computa_created() -> None:
    assert _written_perf_values(key_exists=False) == ["CpuPriorityClass", "AbsoManaged"]
    assert _written_perf_values(key_exists=True) == ["CpuPriorityClass"]


def test_c7_debloat_blocks_hkcr_and_unlisted_restore_deletes() -> None:
    handler = DebloatHandler(tier=1)
    evil_tweak = RegistryTweak(
        name="evil_hkcr",
        tier=1,
        description="bad",
        hive="HKCR",
        key=r"exefile\shell\open\command",
        value="",
        reg_type="SZ",
        desired="calc.exe",
        default="",
    )
    with pytest.raises(ValueError, match="persistence-sensitive"):
        handler._write_registry_value(evil_tweak, "calc.exe")

    with (
        patch("abso.settings.debloat.winreg.OpenKey") as mock_open,
        patch.object(handler, "_set_service_start_type") as mock_svc,
    ):
        ok = handler.restore(
            {
                "registry": {
                    "evil_delete": {
                        "hive": "HKLM",
                        "key": r"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System",
                        "value_name": "EnableLUA",
                        "current": None,
                    }
                },
                "services": {
                    "evil_svc": {"service": "WinDefend", "current_start": 4},
                },
            }
        )
    assert ok is True
    mock_open.assert_not_called()
    mock_svc.assert_not_called()


def test_c7_services_and_tasks_restore_reject_out_of_catalog_entries() -> None:
    svc_handler = ServicesSettingsHandler()
    with patch.object(svc_handler, "_set_service_start_type") as mock_svc:
        assert svc_handler.restore({"services": {"WinDefend": {"exists": True, "start_type": 4}}}) is True
        mock_svc.assert_not_called()

    task_handler = TasksSettingsHandler()
    with patch.object(task_handler, "_set_task_enabled") as mock_task:
        assert task_handler.restore({"tasks": {r"\Evil\PersistenceTask": {"exists": True, "scheduled_task_state": "Enabled"}}}) is True
        mock_task.assert_not_called()


# ---------------------------------------------------------------------------
# H1, H2, L2: Smart-quote injection, Defender Base64-JSON, Feedback scrubbing
# ---------------------------------------------------------------------------


def test_h1_yaml_loader_rejects_unicode_smart_quote_injection(tmp_path: Path) -> None:
    yaml_file = tmp_path / "evil.yaml"
    yaml_file.write_text(
        "\n".join(
            [
                "profile_id: evil-game",
                "display_name: Evil",
                "description: Test",
                "optimization_target: balanced",
                "executable_hints:",
                "  - \"game\u2019; calc.exe; #.exe\"",
            ]
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="executable_hints"):
        YAMLProfileLoader().load_file(yaml_file)


def test_h1_process_priority_uses_win32_ctypes_not_powershell() -> None:
    handler = ProcessPriorityHandler(executables=["game.exe"])
    with (
        patch("abso.settings.process_priority.proc_actions.snapshot_running_processes", return_value=[]),
        patch("subprocess.run") as mock_subproc,
    ):
        handler._set_running_processes_priority(handler.CPU_PRIORITY_HIGH)
    mock_subproc.assert_not_called()


def test_l2_defender_exclusions_uses_base64_json_not_single_quote_literal() -> None:
    handler = DefenderExclusionsHandler()
    with patch.object(handler, "_run_ps", return_value=MagicMock(returncode=0, stderr="")) as mock_ps:
        handler._run_mp_preference_path("Add-MpPreference", r"C:\Games\Bob’s Game")
    script = mock_ps.call_args.args[0]
    assert "FromBase64String" in script
    assert "Bob’s" not in script


def test_h2_feedback_scrubs_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("USERNAME", "aliceuser")
    monkeypatch.setenv("COMPUTERNAME", "RIGBOX")
    monkeypatch.setattr(feedback, "build_report", lambda: "GPU: TestGPU")

    res = feedback.send_feedback(r"crash at C:\Users\aliceuser\foo.log contact alice@example.com on RIGBOX")
    saved = Path(str(res["saved_to"])).read_text(encoding="utf-8")
    assert "aliceuser" not in saved
    assert "alice@example.com" not in saved
    assert "RIGBOX" not in saved


# ---------------------------------------------------------------------------
# H3: Storage 8.3 raw restore, uninstall pre_apply fallback, mutation lock, config
# ---------------------------------------------------------------------------


def test_h3_storage_preserves_raw_8dot3_value_2() -> None:
    handler = StorageSettingsHandler()
    with (
        patch.object(handler, "_get_last_access_raw", return_value=2),
        patch.object(handler, "_get_8dot3_raw", return_value=2),
        patch.object(handler, "_get_trim_enabled", return_value=True),
    ):
        snap = handler.backup()
    assert snap["short_names_raw"] == 2

    with (
        patch.object(handler, "_set_last_access_value", return_value={"success": True}),
        patch.object(handler, "_set_8dot3_value", return_value={"success": True}) as mock_set_8dot3,
        patch.object(handler, "_set_trim_enabled", return_value={"success": True}),
    ):
        assert handler.restore(snap) is True
    mock_set_8dot3.assert_called_once_with("2")


def test_h3_mutation_lock_reentrant_same_thread() -> None:
    with (
        acquire_mutation_lock(timeout_seconds=2.0, mutex_name=r"Local\ComputaTestLock"),
        acquire_mutation_lock(timeout_seconds=2.0, mutex_name=r"Local\ComputaTestLock"),
    ):
        pass


def test_h3_startup_state_repair_preserves_baseline_backup_id(tmp_path: Path) -> None:
    state_file = tmp_path / ".abso_state.json"
    state_file.write_text(
        json.dumps(
            {
                "current_profile": "old",
                "baseline_backup_id": "2026-01-01_000000",
                "setup_completed": True,
            }
        ),
        encoding="utf-8",
    )
    script = tmp_path / "test_repair.ps1"
    script.write_text(
        "\n".join(
            [
                "$ErrorActionPreference = 'Stop'",
                "$tokens = $null; $errors = $null",
                f"$ast = [System.Management.Automation.Language.Parser]::ParseFile({_ps_quote(TRAY_DIR / 'ABSO-StartupState.ps1')}, [ref]$tokens, [ref]$errors)",
                "$def = $ast.Find({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Repair-StartupActiveProfileState' }, $true)",
                ". ([scriptblock]::Create($def.Extent.Text))",
                "function Write-StartupStateLog { param([string]$Message, [string]$Level) }",
                f"$rec = [pscustomobject]@{{ status = 'active'; id = 'overwatch2-gsync-hdr'; sync_state_path = {_ps_quote(state_file)}; timestamp = '2026-12-30T12:00:00Z' }}",
                "$ok = Repair-StartupActiveProfileState -Record $rec",
                "\"ok=$ok\"",
            ]
        ),
        encoding="utf-8",
    )
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "ok=True" in completed.stdout
    repaired = json.loads(state_file.read_text(encoding="utf-8"))
    assert repaired["current_profile"] == "overwatch2-gsync-hdr"
    assert repaired["baseline_backup_id"] == "2026-01-01_000000"
    assert repaired["setup_completed"] is True


def test_m1_elevated_frozen_config_ignores_abso_config_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ABSO_CONFIG", str(tmp_path / "attacker.yaml"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr("sys.frozen", True, raising=False)
    with patch("abso.utils.admin.is_admin", return_value=True):
        resolved = resolve_default_config_path(cwd=tmp_path)
    assert resolved == tmp_path / "local" / "AdaptiveBattleStationOptimizer" / "abso.yaml"


# ---------------------------------------------------------------------------
# H4, H5, H6, H7, M2: Anti-cheat, mouse math, profile defaults, tray/YAML fixes
# ---------------------------------------------------------------------------


def test_h4_enforce_priority_skips_profiles_without_process_priority_handler() -> None:
    from abso.profiles.pokemon_auto_chess import PokemonAutoChessProfile

    with patch.object(ProcessPriorityHandler, "_set_running_processes_priority") as mock_set:
        res = enforce_running_process_priority(PokemonAutoChessProfile())
    assert res is None
    mock_set.assert_not_called()


def test_h4_cpu_balance_online_disables_mid_match_priority_polling() -> None:
    balancer_cls = MagicMock()
    with (
        patch("abso.core.cpu_balancer.CpuBalancer", balancer_cls),
        patch("abso.core.cpu_balancer._gather_extra_excluded", return_value=set()),
    ):
        result = CliRunner().invoke(
            cli,
            ["cpu-balance", "--pid", "4242", "--profile", "overwatch2-gsync-hdr", "--online"],
        )
    assert result.exit_code == 0, result.output
    assert balancer_cls.call_args.kwargs["session_upkeep"] is None


def _janitor_commands(image: str, *, closes: bool) -> tuple[bool, list[list[str]]]:
    janitor = ProcessJanitor()
    janitor._GRACEFUL_CLOSE_WAIT_S = 0.0
    with (
        patch("abso.core.process_janitor.subprocess.run") as mock_run,
        patch.object(janitor, "_query_process_running", return_value=not closes),
    ):
        mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")
        stopped = janitor._stop_process_image(image)
    return stopped, [call.args[0] for call in mock_run.call_args_list]


def test_h4_process_janitor_closes_obs_gracefully_and_never_forces_it() -> None:
    ask = ["taskkill", "/IM", "obs64.exe"]
    assert _janitor_commands("obs64.exe", closes=True) == (True, [ask])
    # A delivered close request is not proof: OBS stays up while recording.
    assert _janitor_commands("obs64.exe", closes=False) == (False, [ask])


def test_h4_process_janitor_forces_medal_when_it_only_hides() -> None:
    stopped, commands = _janitor_commands("Medal.exe", closes=False)
    assert stopped is True
    assert commands == [["taskkill", "/IM", "Medal.exe"], ["taskkill", "/F", "/IM", "Medal.exe"]]


def test_h5_mouse_linear_y_curve_has_constant_slope() -> None:
    xs = [struct.unpack_from("<Q", MouseSettingsHandler.LINEAR_X_CURVE, i * 8)[0] for i in range(5)]
    ys = [struct.unpack_from("<Q", MouseSettingsHandler.LINEAR_Y_CURVE, i * 8)[0] for i in range(5)]
    ratios = [y / x for x, y in zip(xs[1:], ys[1:], strict=True)]
    assert all(abs(r - ratios[0]) < 1e-6 for r in ratios), f"Non-linear Y/X ratios: {ratios}"


def test_h7_emissary_and_melee_unlocked_ignore_framework_reboot_keys(tmp_path: Path) -> None:
    em_path = tmp_path / "Config.toml"
    em_path.write_text('[video]\nvsync = "auto"\ndisplay_mode = "borderless"\n', encoding="utf-8")
    em = EmissaryConfigHandler(config_path=em_path)
    em_res = em.verify_active(
        {"vsync": "auto", "_reboot_pending": False, "_reboot_reasons": []}
    )
    assert em_res["all_active"] is True

    mu_path = tmp_path / "port-settings.ini"
    mu_path.write_text("fps -1\n", encoding="utf-8")
    mu = MeleeUnlockedConfigHandler(settings_path=mu_path)
    mu_res = mu.verify_active(
        {"fps": -1, "_reboot_pending": False, "_reboot_reasons": []}
    )
    assert mu_res["all_active"] is True


def test_h6_tray_catalog_populates_desc_and_dialogs_accepts_empty_audit(tmp_path: Path) -> None:
    dialogs_text = (TRAY_DIR / "ABSO-Dialogs.ps1").read_text(encoding="utf-8")
    assert "if (-not $json.success -or $null -eq $json.data)" in dialogs_text

    script = tmp_path / "test_catalog_desc.ps1"
    script.write_text(
        "\n".join(
            [
                "$ErrorActionPreference = 'Stop'",
                "$tokens = $null; $errors = $null",
                f"$ast = [System.Management.Automation.Language.Parser]::ParseFile({_ps_quote(TRAY_DIR / 'ABSO-Catalog.ps1')}, [ref]$tokens, [ref]$errors)",
                "$wanted = @('Get-CategoryFromOptimizationTarget','Normalize-TrayCategory','Convert-CatalogEntriesToProfileMap')",
                "$defs = $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $wanted -contains $n.Name }, $true)",
                "foreach ($d in $defs) { . ([scriptblock]::Create($d.Extent.Text)) }",
                "function Format-TrayDisplayCopy { param([string]$Text) return $Text }",
                "$entries = @([pscustomobject]@{ id = 'test-p'; display_name = 'Test'; tray_subtitle = 'Sub'; tray_category = 'Shooters'; description = 'Real description text'; executables = @('game.exe') })",
                "$map = Convert-CatalogEntriesToProfileMap -Entries $entries -FallbackProfiles @{}",
                "\"desc=$($map['test-p'].Desc)\"",
            ]
        ),
        encoding="utf-8",
    )
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "desc=Real description text" in completed.stdout


def test_m2_cpu_limiter_detect_background_core_mask_uses_real_cpu_sets_api() -> None:
    entries = [
        CpuSetEntry(id=256, logical_index=0, core_index=0, efficiency_class=1),
        CpuSetEntry(id=257, logical_index=1, core_index=1, efficiency_class=0),
        CpuSetEntry(id=258, logical_index=2, core_index=2, efficiency_class=0),
    ]
    with patch("abso.core.cpu_sets.get_system_cpu_sets", return_value=entries):
        mask = _detect_background_core_mask()
    assert mask == ((1 << 1) | (1 << 2))


def test_tray_reads_state_from_localappdata_when_installed_in_program_files(tmp_path: Path) -> None:
    """The program may live in Program Files; its data never does."""
    program_files = tmp_path / "pf"
    (program_files / "computa" / "abso" / "tray").mkdir(parents=True)
    data = tmp_path / "local" / "AdaptiveBattleStationOptimizer"
    data.mkdir(parents=True)
    (data / ".abso_state.json").write_text(
        json.dumps({"current_profile": "test-profile", "applied_at": "2026-12-31T00:22:26"}),
        encoding="utf-8",
    )

    def load(file: str, function: str) -> list[str]:
        return [
            f"$ast = [System.Management.Automation.Language.Parser]::ParseFile({_ps_quote(TRAY_DIR / file)}, [ref]$null, [ref]$null)",
            f"$def = $ast.Find({{ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq '{function}' }}, $true)",
            ". ([scriptblock]::Create($def.Extent.Text))",
        ]

    script = tmp_path / "state_path.ps1"
    script.write_text(
        "\n".join(
            [
                f"$env:ProgramFiles = {_ps_quote(program_files)}",
                f"$env:LOCALAPPDATA = {_ps_quote(tmp_path / 'local')}",
                *load("ABSO-Dialogs.ps1", "Get-InstalledAppRoot"),
                *load("ABSO-Dialogs.ps1", "Get-InstalledTrayDir"),
                *load("ABSO-Tray.ps1", "Read-TrayBackendProfileState"),
                "function ConvertTo-StartupTimestamp { param($Value) [datetime]$Value }",
                "(Read-TrayBackendProfileState).current_profile",
                "Get-InstalledTrayDir",
            ]
        ),
        encoding="utf-8",
    )
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.stdout.split("\n")[0].strip() == "test-profile", completed.stdout + completed.stderr
    assert completed.stdout.split("\n")[1].strip() == str(program_files / "computa" / "abso" / "tray")
