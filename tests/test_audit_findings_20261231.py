"""Real-object regression tests for open findings fixed on 2026-12-31.

Each test targets an open/regressed gap from reports/neon-audit-20261230/REPORT.md
verified against code at master HEAD (9529c58). All tests use isolated temp
directories and fake OS boundaries — zero live system mutations.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from abso.core import updater
from abso.main import cli

REPO_ROOT = Path(__file__).resolve().parents[1]
TRAY_DIR = REPO_ROOT / "abso" / "tray"


def _ps_quote(path: Path | str) -> str:
    return "'" + str(path).replace("'", "''") + "'"


class _FakeHttpResponse(io.BytesIO):
    def __init__(self, data: bytes, url: str) -> None:
        super().__init__(data)
        self.url = url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


# ---------------------------------------------------------------------------
# C1: Remaining elevated auto-updater staging, handoff, and update-check gaps
# ---------------------------------------------------------------------------


def test_c1_default_updates_dir_fails_closed_when_acl_hardening_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Elevated installed runtime must never downgrade to user-writable LocalAppData."""
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path / "ProgramData"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "LocalAppData"))
    monkeypatch.setattr(updater.sys, "frozen", True, raising=False)
    monkeypatch.setattr(updater.sys, "platform", "win32")

    with (
        patch("abso.utils.admin.is_admin", return_value=True),
        patch(
            "abso.core.updater.subprocess.run",
            return_value=MagicMock(returncode=5, stdout="", stderr="Access denied"),
        ),
        pytest.raises(RuntimeError, match="admin-only updates directory"),
    ):
        updater.default_updates_dir()


def test_c1_update_check_frozen_ignores_abso_update_repo_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Frozen/installed `computa update-check` must ignore HKCU ABSO_UPDATE_REPO."""
    monkeypatch.setenv("ABSO_UPDATE_REPO", "evil-attacker/backdoor")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    seen_urls: list[str] = []

    def fake_urlopen(request, timeout=0):
        seen_urls.append(request.full_url)
        body = json.dumps({"tag_name": "v0.0.1", "html_url": "https://github.com/RJW34/computa"}).encode()
        return _FakeHttpResponse(body, request.full_url)

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        result = CliRunner().invoke(cli, ["update-check", "--json"])

    assert result.exit_code == 0, result.output
    assert seen_urls == [f"https://api.github.com/repos/{updater.DEFAULT_UPDATE_REPO}/releases/latest"]


def test_c1_update_cmd_enforces_allowed_root_before_launch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Interactive `computa update --yes` must pass allowed_root to launch_silent_installer."""
    trusted_root = tmp_path / "trusted-updates"
    trusted_root.mkdir()
    outside = tmp_path / "outside" / "computa-setup.exe"
    outside.parent.mkdir()
    outside.write_bytes(b"MZ-tampered")
    digest = hashlib.sha256(b"MZ-tampered").hexdigest()

    fake_stage = {
        "status": "ready_to_install",
        "latest_version": "9.9.9",
        "installed_version": "1.0.0",
        "update_available": True,
        "installer_path": str(outside),
        "sha256": digest,
    }
    with (
        patch("abso.core.updater.stage_update", return_value=fake_stage),
        patch("abso.core.updater.default_updates_dir", return_value=trusted_root),
        patch("abso.core.updater.subprocess.Popen") as mock_popen,
    ):
        result = CliRunner().invoke(cli, ["update", "--yes", "--json"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["data"]["status"] == "install_launch_failed"
    assert "outside trusted staging root" in payload["data"]["error"]
    mock_popen.assert_not_called()


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell 5.1 tray handoff test")
def test_c1_elevated_tray_handoff_rejects_localappdata_updates_root(tmp_path: Path) -> None:
    """When elevated, tray handoff must accept ProgramData updates and reject LocalAppData."""
    local_updates = tmp_path / "local" / "AdaptiveBattleStationOptimizer" / "updates" / "9.9.9"
    local_updates.mkdir(parents=True)
    local_exe = local_updates / "computa-setup.exe"
    local_exe.write_bytes(b"MZ-local")
    local_hash = hashlib.sha256(b"MZ-local").hexdigest()

    pd_updates = tmp_path / "programdata" / "computa" / "updates" / "9.9.9"
    pd_updates.mkdir(parents=True)
    pd_exe = pd_updates / "computa-setup.exe"
    pd_exe.write_bytes(b"MZ-pd")
    pd_hash = hashlib.sha256(b"MZ-pd").hexdigest()

    def load(file: str, function: str) -> list[str]:
        return [
            f"$ast = [System.Management.Automation.Language.Parser]::ParseFile({_ps_quote(TRAY_DIR / file)}, [ref]$null, [ref]$null)",
            f"$def = $ast.Find({{ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq '{function}' }}, $true)",
            ". ([scriptblock]::Create($def.Extent.Text))",
        ]

    script = tmp_path / "test_elevated_handoff.ps1"
    script.write_text(
        "\n".join(
            [
                "$ErrorActionPreference = 'Stop'",
                "Add-Type -AssemblyName System.Windows.Forms",
                f"$env:LOCALAPPDATA = {_ps_quote(tmp_path / 'local')}",
                f"$env:PROGRAMDATA = {_ps_quote(tmp_path / 'programdata')}",
                *load("ABSO-Tray.ps1", "Get-TrayFileSha256"),
                *load("ABSO-SessionWatch.ps1", "Invoke-VerifiedInstallerHandoff"),
                "function Test-TrayProcessElevated { return $true }",
                "function Write-TrayLog { param([string]$Message, [string]$Level) }",
                "function Show-Notification { }",
                "$script:launched = @()",
                "function Start-Process { param($FilePath) $script:launched += $FilePath }",
                f"$fromLocal = Invoke-VerifiedInstallerHandoff -InstallerPath {_ps_quote(local_exe)} -LatestVersion '9.9.9' -ExpectedSha256 '{local_hash}'",
                f"$fromPd = Invoke-VerifiedInstallerHandoff -InstallerPath {_ps_quote(pd_exe)} -LatestVersion '9.9.9' -ExpectedSha256 '{pd_hash}'",
                "@{ fromLocal = $fromLocal; fromPd = $fromPd; launchedCount = $script:launched.Count } | ConvertTo-Json -Compress",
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
    assert completed.returncode == 0, completed.stdout + completed.stderr
    res = json.loads(completed.stdout.strip())
    assert res == {"fromLocal": False, "fromPd": True, "launchedCount": 1}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows NTFS junction and icacls tests")
def test_c1_updater_hardens_parent_sets_owner_and_rejects_ntfs_junctions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Updater must set Administrators owner, harden parent computa dir, and reject NTFS junctions."""
    pd_root = tmp_path / "ProgramData"
    pd_root.mkdir()
    monkeypatch.setenv("PROGRAMDATA", str(pd_root))
    monkeypatch.setattr(updater.sys, "frozen", True, raising=False)

    # 1. Verify default_updates_dir hardens both ProgramData\computa and updates with /setowner *S-1-5-32-544.
    icacls_calls: list[list[str]] = []

    def fake_icacls(cmd, **_kwargs):
        icacls_calls.append(list(cmd))
        return MagicMock(returncode=0, stdout="", stderr="")

    with (
        patch("abso.utils.admin.is_admin", return_value=True),
        patch("abso.core.updater.subprocess.run", side_effect=fake_icacls),
    ):
        updates_dir = updater.default_updates_dir()

    assert updates_dir == pd_root / "computa" / "updates"
    parent_dir = pd_root / "computa"
    owner_targets = [c[1] for c in icacls_calls if "/setowner" in c and "*S-1-5-32-544" in c]
    acl_targets = [c[1] for c in icacls_calls if "/inheritance:r" in c]
    assert str(parent_dir) in owner_targets
    assert str(updates_dir) in owner_targets
    assert str(parent_dir) in acl_targets
    assert str(updates_dir) in acl_targets

    # 2. Pre-created NTFS junction at ProgramData\computa\updates must be rejected in both Python and PS!
    attacker_dir = tmp_path / "attacker"
    (attacker_dir / "9.9.9").mkdir(parents=True)
    evil_exe = attacker_dir / "9.9.9" / "computa-setup.exe"
    evil_exe.write_bytes(b"MZ-evil-junction")
    evil_hash = hashlib.sha256(b"MZ-evil-junction").hexdigest()

    junc_pd = tmp_path / "ProgramDataJunc"
    (junc_pd / "computa").mkdir(parents=True)
    junc_updates = junc_pd / "computa" / "updates"
    mk = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(junc_updates), str(attacker_dir)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert mk.returncode == 0, mk.stdout + mk.stderr
    try:
        # 2a. default_updates_dir must fail closed on junctioned updates dir.
        monkeypatch.setenv("PROGRAMDATA", str(junc_pd))
        with (
            patch("abso.utils.admin.is_admin", return_value=True),
            patch("abso.core.updater.subprocess.run", side_effect=fake_icacls),
            pytest.raises(RuntimeError, match="reparse|junction"),
        ):
            updater.default_updates_dir()

        # 2b. launch_silent_installer must reject installer reached through junctioned allowed_root.
        junc_installer = junc_updates / "9.9.9" / "computa-setup.exe"
        with (
            patch("abso.core.updater.subprocess.Popen") as mock_popen,
            pytest.raises(ValueError, match="reparse|junction"),
        ):
            updater.launch_silent_installer(
                junc_installer,
                expected_sha256=evil_hash,
                allowed_root=junc_updates,
            )
        mock_popen.assert_not_called()

        # 2c. PowerShell tray Invoke-VerifiedInstallerHandoff must reject junctioned parent directory!
        def load(file: str, function: str) -> list[str]:
            return [
                f"$ast = [System.Management.Automation.Language.Parser]::ParseFile({_ps_quote(TRAY_DIR / file)}, [ref]$null, [ref]$null)",
                f"$def = $ast.Find({{ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq '{function}' }}, $true)",
                ". ([scriptblock]::Create($def.Extent.Text))",
            ]

        script = tmp_path / "test_junction_handoff.ps1"
        script.write_text(
            "\n".join(
                [
                    "$ErrorActionPreference = 'Stop'",
                    "Add-Type -AssemblyName System.Windows.Forms",
                    f"$env:PROGRAMDATA = {_ps_quote(junc_pd)}",
                    *load("ABSO-Tray.ps1", "Get-TrayFileSha256"),
                    *load("ABSO-SessionWatch.ps1", "Invoke-VerifiedInstallerHandoff"),
                    "function Test-TrayProcessElevated { return $true }",
                    "function Write-TrayLog { param([string]$Message, [string]$Level) }",
                    "function Show-Notification { }",
                    "$script:launched = 0",
                    "function Start-Process { $script:launched++ }",
                    f"$ok = Invoke-VerifiedInstallerHandoff -InstallerPath {_ps_quote(junc_installer)} -LatestVersion '9.9.9' -ExpectedSha256 '{evil_hash}'",
                    "@{ ok = $ok; launched = $script:launched } | ConvertTo-Json -Compress",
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
        assert completed.returncode == 0, completed.stdout + completed.stderr
        ps_res = json.loads(completed.stdout.strip())
        assert ps_res == {"ok": False, "launched": 0}
    finally:
        subprocess.run(["cmd", "/c", "rmdir", str(junc_updates)], capture_output=True, check=False)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows NTFS junction and icacls tests")
def test_c1_stage_update_hardens_version_subdir_and_rejects_version_junction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """stage_update must reject a junctioned <version> subdir and harden <version> when elevated."""
    from abso.core import ed25519

    seed, pubkey = ed25519.generate_keypair()
    installer_bytes = b"MZ-real-installer"
    digest = hashlib.sha256(installer_bytes).hexdigest()
    release_json = json.dumps(
        {
            "tag_name": "v9.9.9",
            "html_url": "https://github.com/RJW34/computa/releases/tag/v9.9.9",
            "assets": [
                {
                    "name": "computa-setup.exe",
                    "browser_download_url": "https://github.com/RJW34/computa/releases/download/v9.9.9/computa-setup.exe",
                },
                {
                    "name": "SHA256SUMS.txt",
                    "browser_download_url": "https://github.com/RJW34/computa/releases/download/v9.9.9/SHA256SUMS.txt",
                },
                {
                    "name": "SHA256SUMS.txt.sig",
                    "browser_download_url": "https://github.com/RJW34/computa/releases/download/v9.9.9/SHA256SUMS.txt.sig",
                },
            ],
        }
    ).encode("utf-8")
    checksums_bytes = f"# computa 9.9.9\n{digest}  computa-setup.exe\n".encode()
    sig_bytes = (ed25519.sign(seed, checksums_bytes).hex() + "\n").encode("ascii")

    def fake_urlopen(req, timeout=0):
        url = req.full_url
        if url.endswith("/releases/latest"):
            return _FakeHttpResponse(release_json, url)
        if url.endswith("SHA256SUMS.txt"):
            return _FakeHttpResponse(checksums_bytes, url)
        if url.endswith("SHA256SUMS.txt.sig"):
            return _FakeHttpResponse(sig_bytes, url)
        return _FakeHttpResponse(installer_bytes, url)

    # 1. Pre-created NTFS junction at <updates>/9.9.9 must fail closed without writing to attacker dir.
    attacker_dir = tmp_path / "attacker_ver"
    attacker_dir.mkdir()
    base_updates = tmp_path / "updates_with_ver_junc"
    base_updates.mkdir()
    ver_junc = base_updates / "9.9.9"
    mk = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(ver_junc), str(attacker_dir)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert mk.returncode == 0, mk.stdout + mk.stderr
    try:
        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            res_junc = updater.stage_update(
                current_version="1.0.0",
                state_path=tmp_path / "state1.json",
                updates_dir=base_updates,
                signing_public_key_hex=pubkey.hex(),
            )
        assert res_junc["status"] == "download_failed"
        assert "reparse" in res_junc["error"].lower() or "junction" in res_junc["error"].lower()
        assert list(attacker_dir.iterdir()) == []
    finally:
        subprocess.run(["cmd", "/c", "rmdir", str(ver_junc)], capture_output=True, check=False)

    # 2. Elevated frozen stage_update must harden the <version> subdir with /setowner + /inheritance:r.
    pd_root = tmp_path / "pd_ver"
    pd_root.mkdir()
    monkeypatch.setenv("PROGRAMDATA", str(pd_root))
    monkeypatch.setattr(updater.sys, "frozen", True, raising=False)

    icacls_calls: list[list[str]] = []

    def fake_icacls(cmd, **_kwargs):
        icacls_calls.append(list(cmd))
        return MagicMock(returncode=0, stdout="", stderr="")

    with (
        patch("urllib.request.urlopen", side_effect=fake_urlopen),
        patch("abso.utils.admin.is_admin", return_value=True),
        patch("abso.core.updater.subprocess.run", side_effect=fake_icacls),
    ):
        res_ok = updater.stage_update(
            current_version="1.0.0",
            state_path=tmp_path / "state2.json",
            signing_public_key_hex=pubkey.hex(),
        )

    assert res_ok["status"] == "ready_to_install", res_ok
    expected_ver_dir = str(pd_root / "computa" / "updates" / "9.9.9")
    assert any(c[1] == expected_ver_dir and "/setowner" in c for c in icacls_calls)
    assert any(c[1] == expected_ver_dir and "/inheritance:r" in c for c in icacls_calls)


# ---------------------------------------------------------------------------
# C3: Localized netsh partial-match fallback & schtasks XML trigger bug
# ---------------------------------------------------------------------------


def test_c3_german_netsh_with_ecn_match_still_fills_missing_tcp_settings() -> None:
    """Matching ECN-Funktion on German Windows must not suppress Get-NetTCPSetting fallback."""
    from abso.settings.network import NetworkSettingsHandler

    german_netsh = (
        "Abfrage des aktiven Status...\n\n"
        "Globale TCP-Parameter\n"
        "----------------------------------------------\n"
        "Empfangsseitige Skalierung                    : aktiviert\n"
        "Automatische Abstimmungsstufe Empfangsfenster : normal\n"
        "RFC 1323-Zeitstempel                          : deaktiviert\n"
        "ECN-Funktion                                  : deaktiviert\n"
    )
    ps_json = json.dumps(
        {
            "AutoTuningLevelLocal": "Normal",
            "EcnCapability": "Disabled",
            "Timestamps": "Disabled",
        }
    )
    handler = NetworkSettingsHandler()
    with patch(
        "abso.settings.network.subprocess.run",
        side_effect=[
            MagicMock(returncode=0, stdout=german_netsh),
            MagicMock(returncode=0, stdout=ps_json),
        ],
    ):
        settings = handler._get_tcp_global_settings()

    assert settings["ecncapability"] == "disabled"
    assert settings["autotuninglevel"] == "normal"
    assert settings["timestamps"] == "disabled"


def test_c3_network_ps_fallback_handles_ps51_enums_and_rss() -> None:
    """PS 5.1 fallback must coerce enums to strings, include RSS via Get-NetOffloadGlobalSetting, and handle integer 0."""
    from abso.settings.network import NetworkSettingsHandler

    german_netsh = (
        "Abfrage des aktiven Status...\n"
        "Empfangsseitige Skalierung                    : aktiviert\n"
        "Automatische Abstimmungsstufe Empfangsfenster : normal\n"
        "RFC 1323-Zeitstempel                          : deaktiviert\n"
        "ECN-Funktion                                  : deaktiviert\n"
    )
    ps_string_json = json.dumps(
        {
            "AutoTuningLevelLocal": "Normal",
            "EcnCapability": "Disabled",
            "Timestamps": "Disabled",
            "ReceiveSideScaling": "Enabled",
        }
    )
    ps_int_json = json.dumps(
        {
            "AutoTuningLevelLocal": 3,
            "EcnCapability": 0,
            "Timestamps": 0,
            "ReceiveSideScaling": 1,
        }
    )
    handler = NetworkSettingsHandler()

    # 1. Verify PS command stringifies enum properties and includes Get-NetOffloadGlobalSetting.
    captured_cmds: list[list[str]] = []

    def fake_run_str(cmd, **_kwargs):
        captured_cmds.append(list(cmd))
        if len(captured_cmds) == 1:
            return MagicMock(returncode=0, stdout=german_netsh)
        return MagicMock(returncode=0, stdout=ps_string_json)

    with patch("abso.settings.network.subprocess.run", side_effect=fake_run_str):
        res_str = handler._get_tcp_global_settings()

    assert len(captured_cmds) == 2
    ps_script = captured_cmds[1][-1]
    assert "Get-NetOffloadGlobalSetting" in ps_script
    assert "ReceiveSideScaling" in ps_script
    assert "[string]" in ps_script or "$(" in ps_script
    assert res_str == {
        "ecncapability": "disabled",
        "autotuninglevel": "normal",
        "timestamps": "disabled",
        "rss": "enabled",
    }

    # 2. Raw CIM integer enum output (including falsy 0 = Disabled) must still map to English tokens.
    with patch(
        "abso.settings.network.subprocess.run",
        side_effect=[
            MagicMock(returncode=0, stdout="Localized without any English keys\n"),
            MagicMock(returncode=0, stdout=ps_int_json),
        ],
    ):
        res_int = handler._get_tcp_global_settings()

    assert res_int == {
        "autotuninglevel": "normal",
        "ecncapability": "disabled",
        "timestamps": "disabled",
        "rss": "enabled",
    }


def test_c3_schtasks_xml_fallback_ignores_disabled_trigger_on_enabled_task() -> None:
    """A disabled <Trigger> inside an enabled task must not mark the task Disabled."""
    from abso.settings.tasks import TasksSettingsHandler

    german_list = "Status:                     Bereit\nStatus der geplanten Aufgabe: Aktiviert\n"
    task_xml = (
        '<?xml version="1.0" encoding="UTF-16"?>'
        '<Task version="1.3" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">'
        "  <Triggers>"
        "    <LogonTrigger><Enabled>false</Enabled></LogonTrigger>"
        "  </Triggers>"
        "  <Settings>"
        "    <Enabled>true</Enabled>"
        "  </Settings>"
        "</Task>"
    )
    disabled_task_xml = (
        '<Task version="1.3" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">'
        "  <Triggers><LogonTrigger><Enabled>true</Enabled></LogonTrigger></Triggers>"
        "  <Settings><Enabled>false</Enabled></Settings>"
        "</Task>"
    )
    handler = TasksSettingsHandler()
    task_name = next(iter(TasksSettingsHandler.GAMING_TASKS))
    with patch(
        "abso.settings.tasks.subprocess.run",
        side_effect=[
            MagicMock(returncode=0, stdout=german_list),
            MagicMock(returncode=0, stdout=task_xml),
            MagicMock(returncode=0, stdout=german_list),
            MagicMock(returncode=0, stdout=disabled_task_xml),
        ],
    ):
        enabled_info = handler._get_task_info(task_name)
        disabled_info = handler._get_task_info(task_name)

    assert enabled_info["scheduled_task_state"] == "Enabled"
    assert enabled_info["state"] == "Ready"
    assert disabled_info["scheduled_task_state"] == "Disabled"
    assert disabled_info["state"] == "Disabled"


# ---------------------------------------------------------------------------
# C4: WindowsSettingsHandler.apply() HAGS reboot_reasons -> verify_active()
# ---------------------------------------------------------------------------


def test_c4_windows_hags_apply_and_legacy_handler_reason_stay_reboot_gated() -> None:
    """Flipping HAGS must emit a matching reboot_reason and recognize legacy 'WindowsSettingsHandler'."""
    from abso.core.applier import ApplyResult
    from abso.core.compliance import ComplianceEngine
    from abso.settings.windows import WindowsSettingsHandler

    handler = WindowsSettingsHandler()
    with (
        patch.object(handler, "_detect_for_apply", return_value={"hags": False}),
        patch.object(handler, "_set_hags"),
    ):
        apply_out = handler.apply({"hags": True})

    assert apply_out["requires_reboot"] is True
    reasons_from_apply = apply_out.get("reboot_reasons") or ["WindowsSettingsHandler"]

    for reasons in (reasons_from_apply, ["WindowsSettingsHandler"]):
        with patch.object(handler, "_detect_for_verify", return_value={"hags": True}):
            verify_h = handler.verify_active(
                {"hags": True, "_reboot_pending": True, "_reboot_reasons": reasons}
            )
        assert verify_h["all_active"] is False, f"HAGS falsely active before reboot for {reasons}"
        assert verify_h["settings"]["hags"]["active"] is False
        assert verify_h["settings"]["hags"]["reboot_gated"] is True
        assert verify_h["settings"]["hags"]["registry_target_written"] is True

        report = ComplianceEngine().evaluate(
            "overwatch2-gsync-hdr",
            ApplyResult(
                success=True,
                applied_settings=["WindowsSettingsHandler"],
                requires_reboot=True,
                reboot_reasons=reasons,
            ),
            {
                "all_active": False,
                "pending_reboot_gated_settings": ["WindowsSettingsHandler.hags"],
                "handlers": {"WindowsSettingsHandler": verify_h},
            },
        )
        assert report.has_critical is False
        assert [w.code for w in report.warnings] == ["VERIFY_PENDING_REBOOT"]


def test_c4_graphics_mpo_verify_gates_on_reboot_reasons_without_breaking_handler_reason() -> None:
    """GraphicsSettingsHandler.verify_active must ignore HAGS-only reboot reasons while honoring GraphicsSettingsHandler."""
    from abso.settings.graphics import GraphicsSettingsHandler

    handler = GraphicsSettingsHandler()
    with (
        patch.object(handler, "detect", return_value={"mpo_disabled": False}),
        patch.object(handler, "_set_mpo_disabled"),
    ):
        apply_out = handler.apply({"disable_mpo": True})

    assert apply_out["requires_reboot"] is True
    reasons_from_apply = apply_out.get("reboot_reasons") or ["GraphicsSettingsHandler"]

    # Unrelated HAGS-only reboot must NOT flag MPO as reboot-gated.
    with patch.object(handler, "detect", return_value={"mpo_disabled": False}):
        hags_only = handler.verify_active(
            {
                "disable_mpo": False,
                "_reboot_pending": True,
                "_reboot_reasons": ["WindowsSettingsHandler.hags"],
            }
        )
    assert hags_only["all_active"] is True
    assert "pending_reboot_gated_settings" not in hags_only
    assert hags_only["settings"]["mpo_disabled"]["live_commit_pending"] is False

    # MPO reason (from apply, bare handler name, qualified name, or empty legacy reasons) MUST flag MPO as reboot-gated.
    for reasons in (
        reasons_from_apply,
        ["GraphicsSettingsHandler.mpo_disabled"],
        ["GraphicsSettingsHandler"],
        [],
    ):
        with patch.object(handler, "detect", return_value={"mpo_disabled": True}):
            mpo_pending = handler.verify_active(
                {
                    "disable_mpo": True,
                    "_reboot_pending": True,
                    "_reboot_reasons": reasons,
                }
            )
        assert mpo_pending["all_active"] is False, f"Failed for {reasons}"
        assert mpo_pending["pending_reboot_gated_settings"] == ["mpo_disabled"]
        assert mpo_pending["settings"]["mpo_disabled"]["live_commit_pending"] is True


# ---------------------------------------------------------------------------
# C7: Debloat user-YAML skip in installed elevated runtimes & fail-closed admin check
# ---------------------------------------------------------------------------


def test_c7_load_debloat_tweaks_skips_user_yaml_in_installed_elevated_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Installed elevated runtime must ignore user-writable ~/.abso/debloat_tweaks.yaml."""
    from abso.settings import debloat

    fake_user_yaml = tmp_path / "debloat_tweaks.yaml"
    fake_user_yaml.write_text(
        "registry_tweaks:\n"
        "  - name: injected_user_tweak\n"
        "    tier: 1\n"
        "    description: injected\n"
        "    hive: HKCU\n"
        "    key: Software\\Injected\n"
        "    value: Test\n"
        "    type: DWORD\n"
        "    desired: 1\n"
        "    default: 0\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(debloat, "_USER_YAML", fake_user_yaml)
    monkeypatch.setattr(sys, "frozen", False, raising=False)

    with (
        patch("abso.core.updater.is_installed_runtime", return_value=True),
        patch("abso.utils.admin.is_admin", return_value=True),
    ):
        tweaks = debloat.load_debloat_tweaks()
    assert all(t.name != "injected_user_tweak" for t in tweaks.registry)

    # Admin probe error under installed/frozen runtime must also fail closed.
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    with patch("abso.utils.admin.is_admin", side_effect=OSError("probe failed")):
        tweaks_err = debloat.load_debloat_tweaks()
    assert all(t.name != "injected_user_tweak" for t in tweaks_err.registry)


def test_c7_ue_and_ow2_config_restore_ignore_untrusted_backup_config_path(
    tmp_path: Path,
) -> None:
    """UE and OW2 restore() must never write to an attacker-supplied config_path in backup JSON."""
    from abso.settings.fortnite_config import FortniteConfigHandler
    from abso.settings.marvel_rivals_config import MarvelRivalsConfigHandler
    from abso.settings.ow2_config import OW2ConfigHandler
    from abso.settings.rivals2_config import Rivals2ConfigHandler

    # conftest.py isolates LOCALAPPDATA and USERPROFILE to clean temp dirs (no games installed).
    evil_ue = tmp_path / "pwn_ue.bat"
    for handler_cls in (Rivals2ConfigHandler, FortniteConfigHandler, MarvelRivalsConfigHandler):
        handler = handler_cls()
        handler.restore(
            {
                "config_found": True,
                "config_path": str(evil_ue),
                "file_content": "@echo PWNED_AS_ADMIN\r\n",
            }
        )
        assert not evil_ue.exists(), f"{handler_cls.__name__} wrote to attacker config_path!"

    evil_ow2 = tmp_path / "nested_evil" / "pwn_ow2.bat"
    OW2ConfigHandler().restore(
        {
            "config_found": True,
            "config_path": str(evil_ow2),
            "file_content": '[Render.13]\nWindowMode = "1"\n@echo PWNED\n',
        }
    )
    assert not evil_ow2.exists(), "OW2ConfigHandler wrote to attacker config_path!"


def test_c7_obs_restore_blocks_absolute_and_relative_path_traversal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OBSSettingsHandler.restore must never create or write files outside obs-studio/basic/profiles."""
    from abso.settings.obs import OBSSettingsHandler

    appdata = tmp_path / "roaming"
    profiles_dir = appdata / "obs-studio" / "basic" / "profiles"
    profiles_dir.mkdir(parents=True)
    monkeypatch.setenv("APPDATA", str(appdata))

    escaped_abs = tmp_path / "ESCAPED_OUTSIDE_OBS"
    escaped_rel = tmp_path / "ESCAPED_REL"
    handler = OBSSettingsHandler()
    ok = handler.restore(
        {
            "obs_path": str(appdata / "obs-studio"),
            "profiles": {
                str(escaped_abs): {"basic_ini": "pwned=abs\n"},
                "../../../../ESCAPED_REL": {"basic_ini": "pwned=rel\n"},
                "LegitProfile": {"basic_ini": "[Output]\nMode=Simple\n"},
            },
        }
    )

    assert ok is False
    assert not escaped_abs.exists()
    assert not escaped_rel.exists()
    assert (profiles_dir / "LegitProfile" / "basic.ini").read_text(encoding="utf-8") == "[Output]\nMode=Simple\n"


# ---------------------------------------------------------------------------
# H6: Regression in `computa verify` crashing with ImportError when reboot_pending=True
# ---------------------------------------------------------------------------


def test_h6_cli_verify_reconciles_reboot_pending_after_boot_without_importerror(
    tmp_path: Path,
) -> None:
    """`computa verify` must not crash when reboot_pending=True and must clear stale flag after boot."""
    from datetime import datetime

    import abso.main as abso_main

    state_file = abso_main.STATE_FILE
    state_file.write_text(
        json.dumps(
            {
                "current_profile": "overwatch2-gsync-hdr",
                "applied_at": "2026-12-30T10:00:00",
                "reboot_pending": True,
                "reboot_reasons": ["WindowsSettingsHandler.hags"],
            }
        ),
        encoding="utf-8",
    )

    seen_kwargs: list[dict] = []

    def fake_verify(profile_name: str, **kwargs):
        seen_kwargs.append(dict(kwargs))
        if kwargs.get("reboot_pending") is False:
            return {
                "profile": profile_name,
                "all_active": True,
                "handlers": {"WindowsSettingsHandler": {"all_active": True, "settings": {}}},
            }
        return {
            "profile": profile_name,
            "all_active": False,
            "pending_reboot_gated_settings": ["WindowsSettingsHandler.hags"],
            "handlers": {"WindowsSettingsHandler": {"all_active": False, "settings": {}}},
        }

    # Case 1: Boot happened AFTER applied_at -> clears reboot_pending and reports active cleanly.
    with (
        patch.object(abso_main.ProfileApplier, "verify_profile", side_effect=fake_verify),
        patch.object(abso_main, "_get_system_boot_time", return_value=datetime(2026, 12, 31, 8, 0, 0)),
    ):
        res_after = CliRunner().invoke(cli, ["verify", "overwatch2-gsync-hdr", "--json"])

    assert res_after.exit_code == 0, res_after.output
    payload_after = json.loads(res_after.output)
    assert payload_after["success"] is True
    assert payload_after["data"]["all_active"] is True
    assert "pending_reboot_gated_settings" not in payload_after["data"]
    assert seen_kwargs == [{"reboot_pending": False, "reboot_reasons": []}]
    saved = json.loads(state_file.read_text(encoding="utf-8"))
    assert saved["reboot_pending"] is False
    assert saved["reboot_reasons"] == []

    # Case 2: Boot happened BEFORE applied_at -> keeps reboot_pending=True and does not crash.
    state_file.write_text(
        json.dumps(
            {
                "current_profile": "overwatch2-gsync-hdr",
                "applied_at": "2026-12-31T10:00:00",
                "reboot_pending": True,
                "reboot_reasons": ["WindowsSettingsHandler.hags"],
            }
        ),
        encoding="utf-8",
    )
    seen_kwargs.clear()
    with (
        patch.object(abso_main.ProfileApplier, "verify_profile", side_effect=fake_verify),
        patch.object(abso_main, "_get_system_boot_time", return_value=datetime(2026, 12, 31, 8, 0, 0)),
    ):
        res_before = CliRunner().invoke(cli, ["verify", "overwatch2-gsync-hdr", "--json"])

    assert res_before.exit_code == 0, res_before.output
    payload_before = json.loads(res_before.output)
    assert payload_before["data"]["all_active"] is False
    assert payload_before["data"]["pending_reboot_gated_settings"] == ["WindowsSettingsHandler.hags"]
    assert json.loads(state_file.read_text(encoding="utf-8"))["reboot_pending"] is True

    # Case 3: Boot happened AFTER applied_at, but a pending apply write is missing -> keep reboot_pending=True.
    state_file.write_text(
        json.dumps(
            {
                "current_profile": "overwatch2-gsync-hdr",
                "applied_at": "2026-12-30T10:00:00",
                "reboot_pending": True,
                "reboot_reasons": ["GraphicsSettingsHandler.mpo_disabled"],
            }
        ),
        encoding="utf-8",
    )

    def fake_verify_missing(profile_name: str, **kwargs):
        return {
            "profile": profile_name,
            "all_active": False,
            "pending_apply_settings": ["GraphicsSettingsHandler.mpo_disabled"],
            "handlers": {"GraphicsSettingsHandler": {"all_active": False, "settings": {}}},
        }

    with (
        patch.object(abso_main.ProfileApplier, "verify_profile", side_effect=fake_verify_missing),
        patch.object(abso_main, "_get_system_boot_time", return_value=datetime(2026, 12, 31, 8, 0, 0)),
    ):
        res_missing = CliRunner().invoke(cli, ["verify", "overwatch2-gsync-hdr", "--json"])

    assert res_missing.exit_code == 0, res_missing.output
    assert json.loads(state_file.read_text(encoding="utf-8"))["reboot_pending"] is True


# ---------------------------------------------------------------------------
# H3: Cross-process mutation lock on all mutating CLI commands & debloat --json --yes
# ---------------------------------------------------------------------------


def _hold_named_mutex_in_background(mutex_name: str):
    """Context manager holding a real Win32 named mutex on a background thread."""
    import contextlib
    import threading

    from abso.core.mutation_lock import acquire_mutation_lock

    @contextlib.contextmanager
    def _ctx():
        acquired = threading.Event()
        release = threading.Event()
        errors: list[BaseException] = []

        def _worker():
            try:
                with acquire_mutation_lock(timeout_seconds=5.0, mutex_name=mutex_name):
                    acquired.set()
                    release.wait(timeout=15.0)
            except BaseException as exc:  # pragma: no cover
                errors.append(exc)
                acquired.set()

        t = threading.Thread(target=_worker, daemon=True)
        t.start()
        assert acquired.wait(timeout=5.0), "Background thread failed to acquire test mutex"
        assert not errors, errors
        try:
            yield
        finally:
            release.set()
            t.join(timeout=5.0)

    return _ctx()


def test_h3_mutating_cli_commands_block_when_real_mutation_mutex_is_held(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """restore, uninstall, apply-pending, repair-game-mode, and cleanup-residue --apply must lock."""
    import os

    from abso.core import mutation_lock

    test_mutex = rf"Local\ComputaTestH3Lock_{os.getpid()}"
    orig_acquire = mutation_lock.acquire_mutation_lock

    def fast_acquire(timeout_seconds: float = 30.0, *, mutex_name: str = mutation_lock.DEFAULT_MUTEX_NAME):
        return orig_acquire(timeout_seconds=0.05, mutex_name=test_mutex)

    monkeypatch.setattr(mutation_lock, "acquire_mutation_lock", fast_acquire)

    runner = CliRunner()
    with _hold_named_mutex_in_background(test_mutex):
        # 1. restore
        with (
            patch("abso.main.is_admin", return_value=True),
            patch("abso.main.BackupManager") as mock_bm,
        ):
            r_restore = runner.invoke(cli, ["restore", "latest", "--json"])
        assert r_restore.exit_code != 0, r_restore.output
        assert "already in progress" in r_restore.output
        mock_bm.return_value.restore_backup.assert_not_called()

        # 2. uninstall
        with (
            patch("abso.main.is_admin", return_value=True),
            patch("abso.main.BackupManager") as mock_bm_u,
            patch("abso.main.clear_current_profile") as mock_clear,
        ):
            r_uninst = runner.invoke(cli, ["uninstall", "--yes", "--skip-restore", "--json"])
        assert r_uninst.exit_code != 0, r_uninst.output
        assert "already in progress" in r_uninst.output
        mock_bm_u.return_value.restore_backup.assert_not_called()
        mock_clear.assert_not_called()

        # 3. apply-pending (non-dry-run)
        with patch("abso.main.apply_pending_profile_settings") as mock_pending:
            r_pending = runner.invoke(cli, ["apply-pending", "overwatch2-gsync-hdr", "--json"])
        assert r_pending.exit_code != 0, r_pending.output
        assert "already in progress" in r_pending.output
        mock_pending.assert_not_called()

        # 4. repair-game-mode
        with patch("abso.main.repair_game_mode") as mock_gm:
            r_gm = runner.invoke(cli, ["repair-game-mode", "overwatch2-gsync-hdr", "--json"])
        assert r_gm.exit_code != 0, r_gm.output
        assert "already in progress" in r_gm.output
        mock_gm.assert_not_called()

        # 5. cleanup-residue --apply
        with (
            patch("abso.main.is_admin", return_value=True),
            patch("abso.core.residue_cleanup.run_residue_cleanup") as mock_res,
        ):
            r_res = runner.invoke(cli, ["cleanup-residue", "--apply", "--json"])
        assert r_res.exit_code != 0, r_res.output
        assert "already in progress" in r_res.output
        mock_res.assert_not_called()


def test_h3_debloat_json_requires_yes_flag() -> None:
    """`computa debloat --tier 1 --json` without --yes must refuse before mutating."""
    runner = CliRunner()
    with (
        patch("abso.main.is_admin", return_value=True),
        patch("abso.main.BackupManager") as mock_bm,
        patch("abso.settings.debloat.DebloatHandler.apply") as mock_apply,
    ):
        result = runner.invoke(cli, ["debloat", "--tier", "1", "--json"])

    assert result.exit_code == 1
    assert "--yes" in result.output
    mock_bm.return_value.create_backup.assert_not_called()
    mock_apply.assert_not_called()


# ---------------------------------------------------------------------------
# M1: Safe resolution of nvidia-smi, PresentMon, nvcplui when elevated
# ---------------------------------------------------------------------------


def test_m1_nvidia_smi_resolves_trusted_path_and_blocks_bare_fallback_when_elevated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Elevated frozen runs must use System32/ProgramFiles nvidia-smi, never untrusted PATH."""
    from abso.utils import proc as proc_utils

    win_dir = tmp_path / "Windows"
    smi_exe = win_dir / "System32" / "nvidia-smi.exe"
    smi_exe.parent.mkdir(parents=True)
    smi_exe.write_bytes(b"MZ")
    monkeypatch.setenv("SYSTEMROOT", str(win_dir))
    monkeypatch.setenv("PROGRAMFILES", str(tmp_path / "ProgramFiles"))

    assert proc_utils.resolve_nvidia_smi_path() == str(smi_exe)

    # Absent from trusted locations under elevated frozen runtime -> must fail closed (None).
    smi_exe.unlink()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    with patch("abso.utils.admin.is_admin", return_value=True):
        assert proc_utils.resolve_nvidia_smi_path() is None


def test_m1_find_presentmon_skips_untrusted_path_when_elevated_frozen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Elevated frozen runs must not execute PresentMon from untrusted user PATH."""
    from abso.core import benchmark

    fake_exe = tmp_path / "computa" / "computa.exe"
    fake_exe.parent.mkdir()
    fake_exe.write_bytes(b"MZ")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe))
    monkeypatch.setattr(benchmark, "_PRESENTMON_SEARCH_PATHS", [tmp_path / "missing.exe"])

    with (
        patch("abso.utils.admin.is_admin", return_value=True),
        patch("abso.core.benchmark.shutil.which", return_value=r"C:\Users\evil\PresentMon.exe"),
        pytest.raises(benchmark.PresentMonNotFoundError),
    ):
        benchmark.FrameTimeBenchmark()._find_presentmon()


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell 5.1 tray dialogs test")
def test_m1_dialogs_open_nvcp_never_launches_bare_nvcplui(tmp_path: Path) -> None:
    """Open-NvidiaControlPanelFromToast must not fall back to bare PATH 'nvcplui.exe'."""
    script = tmp_path / "test_nvcp.ps1"
    script.write_text(
        "\n".join(
            [
                "$ErrorActionPreference = 'Stop'",
                f"$ast = [System.Management.Automation.Language.Parser]::ParseFile({_ps_quote(TRAY_DIR / 'ABSO-Dialogs.ps1')}, [ref]$null, [ref]$null)",
                "$def = $ast.Find({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Open-NvidiaControlPanelFromToast' }, $true)",
                ". ([scriptblock]::Create($def.Extent.Text))",
                f"$env:ProgramFiles = {_ps_quote(tmp_path / 'empty_pf')}",
                f"${{env:ProgramFiles(x86)}} = {_ps_quote(tmp_path / 'empty_pf86')}",
                "$script:launched = @()",
                "function Start-Process { param([string]$FilePath) $script:launched += $FilePath }",
                "$ok = Open-NvidiaControlPanelFromToast",
                "@{ ok = $ok; launched = @($script:launched) } | ConvertTo-Json -Compress",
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
    assert completed.returncode == 0, completed.stdout + completed.stderr
    res = json.loads(completed.stdout.strip())
    assert "nvcplui.exe" not in res["launched"]
    assert res["launched"] == ["ms-settings:display-advancedgraphics"]


# ---------------------------------------------------------------------------
# PR #16/#17 review: residue_cleanup profile_overrides merge & backup collision
# ---------------------------------------------------------------------------


def test_residue_cleanup_merges_abso_yaml_profile_overrides_for_keep_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """cleanup-residue must respect abso.yaml profile_overrides (e.g. Slippi cpu_affinity)."""
    from abso.core import residue_cleanup
    from abso.profiles.slippi_melee import SlippiMeleeProfile

    cfg_path = tmp_path / "abso.yaml"
    cfg_path.write_text(
        "profile_overrides:\n"
        "  slippi-melee:\n"
        "    cpu_affinity:\n"
        "      strategy: p_cores_only\n"
        "    registry:\n"
        "      win32_priority_separation: 42\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("ABSO_CONFIG", str(cfg_path))

    empty = {"findings": [], "changes": [], "errors": []}
    with (
        patch.object(residue_cleanup, "scan_or_clean_appcompat_shims", return_value=empty) as shims,
        patch.object(residue_cleanup, "scan_or_clean_stale_ifeo", return_value=empty),
        patch.object(residue_cleanup, "scan_or_clean_legacy_system_tweaks", return_value=empty) as legacy,
        patch.object(residue_cleanup, "scan_conflicting_background_daemons", return_value=[]),
    ):
        residue_cleanup.run_residue_cleanup(
            apply=False,
            active_profile=SlippiMeleeProfile(),
        )

    assert "Slippi Dolphin.exe" in shims.call_args.kwargs["keep_executables"]
    assert legacy.call_args.kwargs["keep_win32_priority"] is True


def test_residue_cleanup_export_registry_backup_succeeds_twice_in_same_second(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Running _export_registry_backup twice in the same second must not raise FileExistsError."""
    from datetime import datetime

    from abso.core import residue_cleanup

    fixed_now = datetime(2026, 12, 31, 12, 0, 0)

    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_now

    monkeypatch.setattr(residue_cleanup, "datetime", _FrozenDatetime)
    with patch.object(residue_cleanup.winreg, "OpenKey", side_effect=FileNotFoundError):
        first = residue_cleanup._export_registry_backup()
        second = residue_cleanup._export_registry_backup()

    assert first.is_dir()
    assert second.is_dir()
    assert first != second


# ---------------------------------------------------------------------------
# C6: Install-Startup.ps1 Test-DirectorySafeForElevatedTask owner & junction bypass
# ---------------------------------------------------------------------------


@pytest.mark.skipif(sys.platform != "win32", reason="Windows NTFS ACL/owner/junction test")
def test_c6_install_startup_rejects_user_owned_dir_with_stripped_aces_and_junctions(
    tmp_path: Path,
) -> None:
    """User-owned folder with stripped ACEs (implicit Owner WRITE_DAC) and junctions must be rejected."""
    owner_bypass_dir = tmp_path / "owner_bypass"
    owner_bypass_dir.mkdir()
    junc_dir = tmp_path / "pf_junction"

    # Strip non-admin ACEs while remaining NTFS Owner (reproduces the real Windows 11 bypass).
    icacls = Path(r"C:\Windows\System32\icacls.exe")
    strip = subprocess.run(
        [
            str(icacls),
            str(owner_bypass_dir),
            "/inheritance:r",
            "/grant:r",
            "*S-1-5-18:(OI)(CI)F",
            "*S-1-5-32-544:(OI)(CI)F",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert strip.returncode == 0, strip.stdout + strip.stderr

    mk = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(junc_dir), r"C:\Program Files"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert mk.returncode == 0, mk.stdout + mk.stderr

    try:
        script = tmp_path / "test_owner_bypass.ps1"
        script.write_text(
            "\n".join(
                [
                    "$ErrorActionPreference = 'Stop'",
                    f"$ast = [System.Management.Automation.Language.Parser]::ParseFile({_ps_quote(TRAY_DIR / 'Install-Startup.ps1')}, [ref]$null, [ref]$null)",
                    "$def = $ast.Find({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Test-DirectorySafeForElevatedTask' }, $true)",
                    ". ([scriptblock]::Create($def.Extent.Text))",
                    f"$ownerBypass = Test-DirectorySafeForElevatedTask -DirectoryPath {_ps_quote(owner_bypass_dir)}",
                    f"$junctionBypass = Test-DirectorySafeForElevatedTask -DirectoryPath {_ps_quote(junc_dir)}",
                    "$pfSafe = Test-DirectorySafeForElevatedTask -DirectoryPath $env:ProgramFiles",
                    "$pfComputa = Join-Path $env:ProgramFiles 'computa'",
                    "$computaSafe = if (Test-Path -LiteralPath $pfComputa) { Test-DirectorySafeForElevatedTask -DirectoryPath $pfComputa } else { $true }",
                    "@{ ownerBypass = $ownerBypass; junctionBypass = $junctionBypass; pfSafe = $pfSafe; computaSafe = $computaSafe } | ConvertTo-Json -Compress",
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
        assert completed.returncode == 0, completed.stdout + completed.stderr
        res = json.loads(completed.stdout.strip())
        assert res == {
            "ownerBypass": False,
            "junctionBypass": False,
            "pfSafe": True,
            "computaSafe": True,
        }
    finally:
        # Restore inheritance so tmp_path cleanup succeeds cleanly.
        subprocess.run(
            [str(icacls), str(owner_bypass_dir), "/inheritance:e"],
            capture_output=True,
            check=False,
        )
        subprocess.run(["cmd", "/c", "rmdir", str(junc_dir)], capture_output=True, check=False)


def test_h3_mutation_lock_handled_in_apply_reapply_and_launch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Narrow pending-apply paths and reapply full path must return clean errors on MutationLockError."""
    from abso.core import mutation_lock

    test_mutex = f"Local\\ComputaTestH3Paths-{os.getpid()}-{time.time_ns()}"
    orig_acquire = mutation_lock.acquire_mutation_lock

    def fast_acquire(timeout_seconds: float = 30.0, *, mutex_name: str = mutation_lock.DEFAULT_MUTEX_NAME):
        return orig_acquire(timeout_seconds=0.05, mutex_name=test_mutex)

    monkeypatch.setattr(mutation_lock, "acquire_mutation_lock", fast_acquire)

    pending_verify = {
        "all_active": False,
        "pending_apply_settings": ["GraphicsSettingsHandler.mpo_disabled"],
        "pending_reboot_gated_settings": [],
        "mismatched_handlers": ["GraphicsSettingsHandler"],
    }
    runner = CliRunner()
    with _hold_named_mutex_in_background(test_mutex):
        # 1. apply narrow pending path
        with (
            patch("abso.main.get_current_profile", return_value="overwatch2-gsync-hdr"),
            patch("abso.main._build_state_verification_summary", return_value=pending_verify),
            patch("abso.main.apply_pending_profile_settings") as mock_pending_apply,
        ):
            r_apply = runner.invoke(cli, ["apply", "overwatch2-gsync-hdr", "--json"])
        assert r_apply.exception is None or isinstance(r_apply.exception, SystemExit), repr(r_apply.exception)
        assert r_apply.exit_code == 1, r_apply.output
        payload_apply = json.loads(r_apply.output)
        assert payload_apply["success"] is False
        assert "already in progress" in payload_apply["error"]
        mock_pending_apply.assert_not_called()

        # 2. reapply narrow pending path
        with (
            patch("abso.main.get_current_profile", return_value="overwatch2-gsync-hdr"),
            patch("abso.main._build_state_verification_summary", return_value=pending_verify),
            patch("abso.main.apply_pending_profile_settings") as mock_pending_reapply,
        ):
            r_reapply_narrow = runner.invoke(cli, ["reapply", "--json"])
        assert r_reapply_narrow.exception is None or isinstance(
            r_reapply_narrow.exception, SystemExit
        ), repr(r_reapply_narrow.exception)
        assert r_reapply_narrow.exit_code == 1, r_reapply_narrow.output
        payload_rn = json.loads(r_reapply_narrow.output)
        assert payload_rn["success"] is False
        assert "already in progress" in payload_rn["error"]
        mock_pending_reapply.assert_not_called()

        # 3. reapply full transaction path
        with (
            patch("abso.main.get_current_profile", return_value="overwatch2-gsync-hdr"),
            patch("abso.main._build_state_verification_summary", return_value=None),
            patch("abso.main.is_admin", return_value=True),
        ):
            r_reapply_full = runner.invoke(cli, ["reapply", "--json"])
        assert r_reapply_full.exception is None or isinstance(
            r_reapply_full.exception, SystemExit
        ), repr(r_reapply_full.exception)
        assert r_reapply_full.exit_code == 1, r_reapply_full.output
        payload_rf = json.loads(r_reapply_full.output)
        assert payload_rf["success"] is False
        assert "already in progress" in payload_rf["error"]

        # 4. launch narrow pending path
        with (
            patch("abso.main.ensure_direct_launch_supported"),
            patch("abso.main.get_current_profile", return_value="overwatch2-gsync-hdr"),
            patch("abso.main._build_state_verification_summary", return_value=pending_verify),
            patch("abso.main.apply_pending_profile_settings") as mock_pending_launch,
        ):
            r_launch = runner.invoke(cli, ["launch", "overwatch2-gsync-hdr", "--no-wait", "--json"])
        assert r_launch.exception is None or isinstance(r_launch.exception, SystemExit), repr(r_launch.exception)
        assert r_launch.exit_code == 1, r_launch.output
        payload_launch = json.loads(r_launch.output)
        assert payload_launch["success"] is False
        assert "already in progress" in payload_launch["error"]
        mock_pending_launch.assert_not_called()


def test_c7_restore_validates_registry_paths_guids_and_nic_keywords(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Tampered backup JSON must never steer restore() into arbitrary HKLM/HKCU keys or NIC props."""
    from abso.settings import amd as amd_mod
    from abso.settings.audio_engine import AudioEngineHandler
    from abso.settings.color import ColorProfileSettingsHandler
    from abso.settings.interrupt_mode import InterruptModeHandler
    from abso.settings.network import NetworkSettingsHandler
    from abso.settings.nic_driver import NicDriverHandler

    # 1. AMD driver_key traversal / arbitrary HKLM Services key
    monkeypatch.setattr(amd_mod.AmdSettingsHandler, "_amd_present_cached", True)
    with patch.object(amd_mod, "_write_reg_dword") as mock_amd_write:
        ok_amd = amd_mod.AmdSettingsHandler().restore(
            {
                "driver_key": r"SYSTEM\CurrentControlSet\Services\TrustedInstaller",
                "enable_ulps": 0,
            }
        )
    assert ok_amd is False
    mock_amd_write.assert_not_called()

    # 2. InterruptModeHandler non-GPU PCI device / path traversal
    gpu_id = r"PCI\VEN_10DE&DEV_2786&SUBSYS_12345678&REV_A1\4&abcd1234&0&0019"
    nvme_id = r"PCI\VEN_144D&DEV_A80A&SUBSYS_A801144D&REV_00\4&11111111&0&0000"
    traversal_id = r"..\..\Services\Evil"
    with (
        patch.object(InterruptModeHandler, "_get_gpu_pnp_ids", return_value=[gpu_id]),
        patch.object(InterruptModeHandler, "_restore_msi") as mock_msi,
    ):
        ok_msi = InterruptModeHandler().restore({"gpu_msi": {nvme_id: 0, traversal_id: 0}})
    assert ok_msi is False
    mock_msi.assert_not_called()

    # 3. AudioEngineHandler non-UUID / traversal device_guid
    with patch("abso.settings.audio_engine.winreg.OpenKey") as mock_audio_open:
        ok_audio = AudioEngineHandler().restore(
            {"device_guid": r"..\..\Services\Evil", "original_flag": 1}
        )
    assert ok_audio is False
    mock_audio_open.assert_not_called()

    # 4. NetworkSettingsHandler non-UUID / traversal interface guid
    with patch("abso.settings.network.winreg.OpenKey") as mock_net_open:
        ok_net = NetworkSettingsHandler().restore(
            {"interfaces": {r"..\..\..\Services\Evil": {"tcp_no_delay": 1}}}
        )
    assert ok_net is False
    mock_net_open.assert_not_called()

    # 5. ColorProfileSettingsHandler invalid monitor_class_index traversal
    with (
        patch("abso.settings.color.winreg.CreateKeyEx") as mock_color_create,
        patch("abso.settings.color.winreg.OpenKey") as mock_color_open,
    ):
        ok_color = ColorProfileSettingsHandler().restore(
            {
                "icc_profile_list": ["sRGB Color Space Profile.icm"],
                "monitor_class_index": r"..\..\..\..\Run",
            }
        )
    assert ok_color is False
    mock_color_create.assert_not_called()
    mock_color_open.assert_not_called()

    # 6. NicDriverHandler arbitrary untargeted NIC property keyword (e.g. MAC spoofing)
    with patch.object(NicDriverHandler, "_run_ps") as mock_nic_ps:
        ok_nic = NicDriverHandler().restore(
            {
                "adapter": "Ethernet",
                "properties": {"NetworkAddress": "001122334455", "*SpeedDuplex": "1"},
            }
        )
    assert ok_nic is False
    mock_nic_ps.assert_not_called()


def test_c7_process_priority_restore_hardening() -> None:
    """ProcessPriorityHandler.restore() must not stamp AbsoManaged, touch OS binaries, or set Realtime."""
    from abso.settings.process_priority import ProcessPriorityHandler

    handler = ProcessPriorityHandler()

    # 1. Restoring a pre-existing user key must NOT write AbsoManaged=1 even if PerfOptions is created.
    written_names: list[str] = []

    def fake_set_val(_key, name, *_args):
        written_names.append(name)

    with (
        patch("abso.settings.process_priority.winreg.OpenKey", side_effect=FileNotFoundError),
        patch("abso.settings.process_priority.winreg.CreateKey", return_value=MagicMock()),
        patch("abso.settings.process_priority.winreg.CloseKey"),
        patch("abso.settings.process_priority.winreg.SetValueEx", side_effect=fake_set_val),
        patch.object(handler, "_discover_managed_executables", return_value=[]),
    ):
        ok_user = handler.restore({"processes": {"UserApp.exe": {"cpu_priority": 3}}})
    assert ok_user is True
    assert "CpuPriorityClass" in written_names
    assert "AbsoManaged" not in written_names

    # 2. OS / security-critical binaries (e.g. Defender, LSASS) must be rejected without registry writes.
    with (
        patch("abso.settings.process_priority.winreg.CreateKey") as mock_create,
        patch("abso.settings.process_priority.winreg.SetValueEx") as mock_set,
        patch.object(handler, "_discover_managed_executables", return_value=[]),
    ):
        ok_os = handler.restore(
            {
                "processes": {
                    "MsMpEng.exe": {"cpu_priority": 1, "io_priority": 0},
                    "lsass.exe": {"cpu_priority": 1},
                }
            }
        )
    assert ok_os is False
    mock_create.assert_not_called()
    mock_set.assert_not_called()

    # 3. Realtime CPU priority (4) in backup JSON must be rejected.
    with (
        patch("abso.settings.process_priority.winreg.CreateKey") as mock_create_rt,
        patch("abso.settings.process_priority.winreg.SetValueEx") as mock_set_rt,
        patch.object(handler, "_discover_managed_executables", return_value=[]),
    ):
        ok_rt = handler.restore({"processes": {"Game.exe": {"cpu_priority": 4}}})
    assert ok_rt is False
    mock_create_rt.assert_not_called()
    mock_set_rt.assert_not_called()


def test_pr17_get_hdr_icc_profile_handles_reg_sz_and_reg_multi_sz() -> None:
    """_get_hdr_icc_profile must return the full profile string for REG_SZ, not its first character."""
    from abso.settings.color import ColorProfileSettingsHandler

    handler = ColorProfileSettingsHandler()
    mon = {"class_index": "0001"}

    # REG_SZ (single string) must return the full filename, not "H".
    with patch("abso.settings.color.winreg") as mock_reg:
        mock_reg.KEY_READ = 0x20019
        mock_reg.HKEY_CURRENT_USER = 0x80000001
        mock_reg.REG_SZ = 1
        mock_reg.QueryValueEx.return_value = ("HDR Calibrated Profile 1.icc", 1)
        assert handler._get_hdr_icc_profile(mon) == "HDR Calibrated Profile 1.icc"

    # REG_MULTI_SZ (list) skips leading empty strings and returns first active profile.
    with patch("abso.settings.color.winreg") as mock_reg:
        mock_reg.KEY_READ = 0x20019
        mock_reg.HKEY_CURRENT_USER = 0x80000001
        mock_reg.REG_MULTI_SZ = 7
        mock_reg.QueryValueEx.return_value = (["", "HDR Calibrated Profile 2.icc"], 7)
        assert handler._get_hdr_icc_profile(mon) == "HDR Calibrated Profile 2.icc"

    # Empty list or empty string returns None.
    with patch("abso.settings.color.winreg") as mock_reg:
        mock_reg.KEY_READ = 0x20019
        mock_reg.HKEY_CURRENT_USER = 0x80000001
        mock_reg.QueryValueEx.return_value = ([""], 7)
        assert handler._get_hdr_icc_profile(mon) is None


def test_self_review_edge_cases_version_slug_empty_class_index_and_obs_entry(
    tmp_path: Path,
) -> None:
    """Self-review hardening: dot-only release tags, empty class_index, and non-dict OBS entries."""
    from abso.core import ed25519
    from abso.settings.color import ColorProfileSettingsHandler
    from abso.settings.obs import OBSSettingsHandler

    # 1. Dot-only release version tag must fail closed instead of staging into base_updates directly.
    seed, pubkey = ed25519.generate_keypair()
    fake_release = {
        "update_available": True,
        "installed_version": "0.1.0",
        "latest_version": "..",
        "release_url": "https://github.com/RJW34/computa/releases/tag/..",
        "installer_url": "https://github.com/RJW34/computa/releases/download/v1/computa-setup.exe",
        "checksums_url": "https://github.com/RJW34/computa/releases/download/v1/SHA256SUMS.txt",
        "checksums_sig_url": "https://github.com/RJW34/computa/releases/download/v1/SHA256SUMS.txt.sig",
    }
    sha_line = f"# computa ..\n{'a' * 64}  {updater.INSTALLER_ASSET_NAME}\n".encode()
    sig_line = (ed25519.sign(seed, sha_line).hex() + "\n").encode("ascii")
    with (
        patch.object(updater, "fetch_latest_release", return_value=fake_release),
        patch.object(updater, "_download_bytes_trusted", side_effect=[sha_line, sig_line]),
    ):
        res = updater.stage_update(
            updates_dir=tmp_path / "updates",
            state_path=tmp_path / "update_state.json",
            signing_public_key_hex=pubkey.hex(),
        )
    assert res["status"] == "download_failed"
    assert "Invalid release version tag" in str(res.get("error"))

    # 2. Empty string monitor_class_index falls back to primary monitor just like None.
    with patch.object(ColorProfileSettingsHandler, "_restore_icc_profile_list") as mock_restore:
        ok = ColorProfileSettingsHandler().restore(
            {"icc_profile_list": ["sRGB Color Space Profile.icm"], "monitor_class_index": ""}
        )
    assert ok is True
    mock_restore.assert_called_once_with(["sRGB Color Space Profile.icm"])

    # 3. Non-dict OBS profile entry fails gracefully without aborting valid sibling profiles.
    obs_profiles = tmp_path / "obs_profiles"
    obs_profiles.mkdir()
    handler = OBSSettingsHandler()
    handler._profiles_path = obs_profiles
    ok_obs = handler.restore(
        {
            "obs_path": str(obs_profiles),
            "profiles": {
                "Broken": "not-a-dict",
                "Good": {"basic_ini": "[General]\nName=Good\n"},
            },
        }
    )
    assert ok_obs is False
    assert (obs_profiles / "Good" / "basic.ini").read_text(encoding="utf-8") == "[General]\nName=Good\n"


# ---------------------------------------------------------------------------
# Choice 6 (H4): Never touch running game priority on online profiles
# ---------------------------------------------------------------------------


def test_choice6_online_profiles_never_touch_running_game_priority(tmp_path: Path) -> None:
    """Online profiles must never call SetPriorityClass on a running game regardless of watchdog."""
    from abso.core.apply_hooks import enforce_running_process_priority
    from abso.profiles.overwatch2 import Overwatch2GSyncHDRCaptureProfile
    from abso.settings.process_priority import ProcessPriorityHandler

    ow_profile = Overwatch2GSyncHDRCaptureProfile()
    assert ow_profile.is_online_profile is True

    # 1. cpu-balance without --online or --watchdog must NOT create session_upkeep for online profiles.
    balancer_cls = MagicMock()
    with (
        patch("abso.core.cpu_balancer.CpuBalancer", balancer_cls),
        patch("abso.core.cpu_balancer._gather_extra_excluded", return_value=set()),
        patch("abso.core.apply_hooks.enforce_running_process_priority") as mock_enforce,
    ):
        res = CliRunner().invoke(
            cli, ["cpu-balance", "--pid", "4242", "--profile", "overwatch2-gsync-hdr-capture"]
        )
    assert res.exit_code == 0, res.output
    assert balancer_cls.call_args.kwargs["session_upkeep"] is None
    mock_enforce.assert_not_called()

    # 2. enforce_running_process_priority (also used by launch-sweep) must skip online profiles.
    with patch.object(ProcessPriorityHandler, "_set_running_processes_priority") as mock_live:
        assert enforce_running_process_priority(ow_profile) is None
    mock_live.assert_not_called()

    # 3. ProcessPriorityHandler.apply with _is_online_profile=True must skip live priority writes.
    with (
        patch.object(ProcessPriorityHandler, "_set_process_settings", return_value={"success": True}),
        patch.object(ProcessPriorityHandler, "_set_running_processes_priority") as mock_apply_live,
    ):
        apply_res = ProcessPriorityHandler(["Overwatch.exe"]).apply(
            {"cpu_priority": 3, "_is_online_profile": True}
        )
    assert apply_res["success"] is True
    mock_apply_live.assert_not_called()

    # 4. Tray Start-CpuBalancerForGame must pass --online for online profiles even when watchdog=false.
    if sys.platform == "win32":
        ps_script = tmp_path / "test_choice6_online_flag.ps1"
        ps_script.write_text(
            "\n".join(
                [
                    "$ErrorActionPreference = 'Stop'",
                    f"$ast = [System.Management.Automation.Language.Parser]::ParseFile({_ps_quote(TRAY_DIR / 'ABSO-SessionWatch.ps1')}, [ref]$null, [ref]$null)",
                    "$def = $ast.Find({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Start-CpuBalancerForGame' }, $true)",
                    ". ([scriptblock]::Create($def.Extent.Text))",
                    "function Test-CpuBalancerRunning { return $false }",
                    "function Write-TrayLog { param([string]$Message, [string]$Level = 'INFO') }",
                    "function Stop-CpuBalancerForGame { }",
                    "$script:capturedArgs = $null",
                    "function Get-AbsoBackendArgs { param([string[]]$CommandArgs) $script:capturedArgs = $CommandArgs; return ($CommandArgs -join ' ') }",
                    "function Start-Process { return [pscustomobject]@{ Id = 9999; HasExited = $false } }",
                    "$script:PythonExe = 'computa.exe'",
                    "$script:ProjectRoot = '.'",
                    "$script:TrayConfig = [pscustomobject]@{ cpuBalancer = $false; cpuSets = $false; ecoMode = $false; watchdog = $false }",
                    "$script:Profiles = @{ 'overwatch2-gsync-hdr-capture' = [pscustomobject]@{ IsOnline = $true; CpuPartitionPolicy = 'off' } }",
                    "$started = Start-CpuBalancerForGame -GamePid 4242 -ProfileId 'overwatch2-gsync-hdr-capture'",
                    "@{ started = $started; args = @($script:capturedArgs) } | ConvertTo-Json -Compress",
                ]
            ),
            encoding="utf-8",
        )
        completed = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_script)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert completed.returncode == 0, completed.stdout + completed.stderr
        parsed = json.loads(completed.stdout.strip())
        assert parsed["started"] is True
        assert "--online" in parsed["args"]
        assert "--watchdog" not in parsed["args"]


# ---------------------------------------------------------------------------
# Choice 7 & 10 (H5/M2/M3): Opt-in aggressive defaults + HDR brightness + real refresh text
# ---------------------------------------------------------------------------


def test_choice7_and_10_defaults_policy_and_real_monitor_refresh_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """New installs disable aggressive defaults & HDR SDR nits; opt-in matches legacy; refresh text is dynamic."""
    from abso.core import vrr
    from abso.core.applier import ProfileApplier
    from abso.core.config import ConfigManager
    from abso.profiles.counter_strike_2 import CounterStrike2GSyncProfile
    from abso.profiles.fortnite import FortniteGSyncHDRProfile
    from abso.profiles.overwatch2 import Overwatch2GSyncHDRProfile
    from abso.profiles.rivals2_gsync import Rivals2GSyncProfile
    from abso.profiles.rivals2_nosync import Rivals2NoSyncProfile
    from abso.profiles.rocket_league import RocketLeagueGSyncProfile
    from abso.profiles.slippi_melee import SlippiMeleeGSyncProfile

    # 1. Fresh install (no abso.yaml) must strip aggressive defaults and sdr_white_level_nits.
    fresh_cfg = tmp_path / "fresh_missing.yaml"
    monkeypatch.setenv("ABSO_CONFIG", str(fresh_cfg))
    applier = ProfileApplier(skip_multimon_detection=True, skip_capability_checks=True)
    cfg = ConfigManager()

    ow_plan, _, _, _ = applier._build_effective_settings_map(
        "overwatch2-gsync-hdr",
        applier._get_profile("overwatch2-gsync-hdr"),
        cfg.get_profile_overrides("overwatch2-gsync-hdr"),
    )
    assert "sdr_white_level_nits" not in ow_plan.get("WindowsSettingsHandler", {})
    assert "processor_min_state" not in ow_plan.get("PowerSettingsHandler", {})
    assert "disable_core_parking" not in ow_plan.get("PowerSettingsHandler", {})
    assert not ow_plan.get("AudioEngineHandler")
    assert not ow_plan.get("GameDvrHandler")
    assert ow_plan.get("InterruptModeHandler", {}).get("enable_msi") is not True
    assert not ow_plan.get("AmdSettingsHandler")
    # Safe borderless VRR flag (disable_global_fso=False) must NOT be stripped!
    assert ow_plan.get("GraphicsSettingsHandler", {}).get("disable_global_fso") is False
    assert "fullscreen_optimizations" not in ow_plan.get("RegistrySettingsHandler", {})
    assert "Priority" not in ow_plan.get("RegistrySettingsHandler", {}).get("game_priority", {})

    r2_plan, _, _, _ = applier._build_effective_settings_map(
        "rivals2-nosync",
        applier._get_profile("rivals2-nosync"),
        cfg.get_profile_overrides("rivals2-nosync"),
    )
    # disable_global_fso=True is aggressive -> stripped on new install
    assert "disable_global_fso" not in r2_plan.get("GraphicsSettingsHandler", {})

    # 2. Explicit opt-in config (the owner's settings) keeps all legacy defaults and HDR nits.
    opt_in_cfg = tmp_path / "owner_opt_in.yaml"
    opt_in_cfg.write_text(
        "profile_defaults:\n"
        "  aggressive_tweaks: true\n"
        "  hdr_sdr_brightness: true\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("ABSO_CONFIG", str(opt_in_cfg))
    cfg_on = ConfigManager()
    ow_plan_on, _, _, _ = applier._build_effective_settings_map(
        "overwatch2-gsync-hdr",
        applier._get_profile("overwatch2-gsync-hdr"),
        cfg_on.get_profile_overrides("overwatch2-gsync-hdr"),
    )
    assert ow_plan_on["WindowsSettingsHandler"]["sdr_white_level_nits"] == 200
    assert ow_plan_on["AudioEngineHandler"]["disable_enhancements"] is True
    assert ow_plan_on["GameDvrHandler"]["hard_disable"] is True
    assert ow_plan_on["AmdSettingsHandler"]["disable_ulps"] is True

    # Also verify a profile with power/MMCSS/FSO/AMD aggressive defaults (slippi-melee)
    # and direct policy gating for InterruptModeHandler / NicDriverHandler.
    monkeypatch.setenv("ABSO_CONFIG", str(fresh_cfg))
    slippi_off, _, _, _ = applier._build_effective_settings_map(
        "slippi-melee",
        applier._get_profile("slippi-melee"),
        ConfigManager().get_profile_overrides("slippi-melee"),
    )
    assert "processor_min_state" not in slippi_off.get("PowerSettingsHandler", {})
    assert "disable_core_parking" not in slippi_off.get("PowerSettingsHandler", {})
    assert "disable_global_fso" not in slippi_off.get("GraphicsSettingsHandler", {})
    assert "fullscreen_optimizations" not in slippi_off.get("RegistrySettingsHandler", {})
    assert "priority" not in slippi_off.get("RegistrySettingsHandler", {}).get("game_priority", {})
    assert not slippi_off.get("AmdSettingsHandler")

    monkeypatch.setenv("ABSO_CONFIG", str(opt_in_cfg))
    slippi_on, _, _, _ = applier._build_effective_settings_map(
        "slippi-melee",
        applier._get_profile("slippi-melee"),
        ConfigManager().get_profile_overrides("slippi-melee"),
    )
    assert slippi_on["PowerSettingsHandler"]["processor_min_state"] == 100
    assert slippi_on["PowerSettingsHandler"]["disable_core_parking"] is True
    assert slippi_on["GraphicsSettingsHandler"]["disable_global_fso"] is True
    assert slippi_on["RegistrySettingsHandler"]["game_priority"]["priority"] == 6
    assert slippi_on["RegistrySettingsHandler"]["fullscreen_optimizations"]
    assert slippi_on["AmdSettingsHandler"]["disable_ulps"] is True

    from abso.core.config import ABSOConfig, ProfileDefaultsConfig, apply_profile_defaults_policy

    gated_opt = apply_profile_defaults_policy(
        {"InterruptModeHandler": {"enable_msi": True}, "NicDriverHandler": {"nic_tuning": True}},
        ABSOConfig(),
    )
    assert not gated_opt["InterruptModeHandler"]
    assert not gated_opt["NicDriverHandler"]
    kept_opt = apply_profile_defaults_policy(
        {"InterruptModeHandler": {"enable_msi": True}, "NicDriverHandler": {"nic_tuning": True}},
        ABSOConfig(profile_defaults=ProfileDefaultsConfig(aggressive_tweaks=True, hdr_sdr_brightness=True)),
    )
    assert kept_opt["InterruptModeHandler"]["enable_msi"] is True
    assert kept_opt["NicDriverHandler"]["nic_tuning"] is True

    # 3. Refresh text derives from the real monitor (144 Hz -> 141 at 144 Hz, 120 at 144 Hz, 6.9 ms at 144 Hz).
    with patch.object(vrr, "detect_primary_refresh_rate_hz", return_value=144):
        ow_notes = " ".join(Overwatch2GSyncHDRProfile().get_post_apply_notes())
        assert "141 at 144 Hz" in ow_notes
        assert "300 Hz" not in ow_notes

        r2g_notes = " ".join(Rivals2GSyncProfile().get_post_apply_notes())
        assert "141 at 144 Hz" in r2g_notes
        assert "300 Hz" not in r2g_notes

        r2n_notes = " ".join(Rivals2NoSyncProfile().get_post_apply_notes())
        assert "120 at 144 Hz" in r2n_notes
        assert "300 Hz" not in r2n_notes

        cs2_text = " ".join(r["reason"] for r in CounterStrike2GSyncProfile().get_in_game_settings())
        assert "141 at 144 Hz" in cs2_text

        fn_text = " ".join(r["reason"] for r in FortniteGSyncHDRProfile().get_in_game_settings())
        assert "141 at 144 Hz" in fn_text

        rl_notes = " ".join(RocketLeagueGSyncProfile().get_post_apply_notes())
        assert "141 at 144 Hz" in rl_notes

        slippi_text = " ".join(r["reason"] for r in SlippiMeleeGSyncProfile().get_in_game_settings())
        assert "6.9 ms at 144 Hz" in slippi_text
        assert "300 Hz" not in slippi_text


# ---------------------------------------------------------------------------
# Choice 11 (L1): pacdeluxe-capture & ryujinx-ssbu-capture + streaming aliases
# ---------------------------------------------------------------------------


def test_choice11_pacdeluxe_and_ryujinx_capture_profiles_preserve_streaming_apps() -> None:
    """pacdeluxe-streaming and ryujinx-ssbu-streaming must resolve to capture-safe lanes keeping OBS/Medal/RTSS."""
    from abso.profiles.catalog import PROFILE_CATALOG, get_profile_instances, resolve_profile_id

    assert resolve_profile_id("pacdeluxe-streaming") == "pacdeluxe-capture"
    assert resolve_profile_id("ryujinx-ssbu-streaming") == "ryujinx-ssbu-capture"
    assert "pacdeluxe-capture" in PROFILE_CATALOG
    assert "ryujinx-ssbu-capture" in PROFILE_CATALOG

    instances = get_profile_instances()
    for pid in ("pacdeluxe-capture", "ryujinx-ssbu-capture"):
        prof = instances[pid]
        assert prof.is_capture_safe is True
        killset = {img.lower() for img in prof.launch_process_killset().resolve(include_opt_in=True)}
        for kept in ("obs64.exe", "obs32.exe", "medal.exe", "medalencoder.exe", "rtss.exe"):
            assert kept not in killset, f"{pid} must not kill {kept}"
        prio = prof.get_settings("ProcessPriorityHandler") or {}
        assert prio.get("cpu_priority") == 2
        assert prio.get("io_priority") == 2


# ---------------------------------------------------------------------------
# Choice 8 (H6): Unreadable display settings show "can't verify" & never reapply
# ---------------------------------------------------------------------------


def test_choice8_unreadable_display_settings_show_cant_verify_and_never_reapply() -> None:
    """Unreadable (None) display settings must report 'can't verify' and never trigger reapply."""
    from abso.core.profile_status import summarize_profile_verification
    from abso.main import _verification_needs_no_apply
    from abso.settings.windows import WindowsSettingsHandler

    unreadable_detect = {
        "hdr": None,
        "hdr_active": None,
        "auto_hdr": None,
        "advanced_color": None,
        "sdr_white_level_nits": None,
        "windowed_optimizations": None,
        "vrr_optimize": None,
        "refresh_rate": None,
        "max_refresh_rate": None,
    }
    handler = WindowsSettingsHandler()
    with patch.object(handler, "_detect_for_verify", return_value=unreadable_detect):
        res = handler.verify_active(
            {
                "hdr": True,
                "auto_hdr": False,
                "advanced_color": True,
                "sdr_white_level_nits": 200,
                "windowed_optimizations": True,
                "vrr_optimize": True,
                "refresh_rate": 300,
                "max_refresh_rate": True,
            }
        )

    # Must NOT fail all_active (which would trigger redundant display reapply)
    # and must NOT falsely claim active=True either.
    assert res["all_active"] is True
    for key in (
        "hdr",
        "auto_hdr",
        "advanced_color",
        "sdr_white_level_nits",
        "windowed_optimizations",
        "vrr_optimize",
        "refresh_rate",
        "max_refresh_rate",
    ):
        info = res["settings"][key]
        assert info["status"] == "can't verify", key
        assert info["unverifiable"] is True, key
        assert info["active"] is None, key
        assert key in res.get("unverifiable_settings", []), key

    # Summarized verification must NOT cause reapply.
    verify_payload = {
        "profile": "overwatch2-gsync-hdr",
        "all_active": True,
        "handlers": {"WindowsSettingsHandler": res},
        "unverifiable_settings": [f"WindowsSettingsHandler.{k}" for k in res["unverifiable_settings"]],
    }
    summary = summarize_profile_verification("overwatch2-gsync-hdr", verify_payload)
    assert _verification_needs_no_apply(summary) is True
    assert "WindowsSettingsHandler.hdr" in summary.get("unverifiable_settings", [])

    # CLI verify must render "can't verify" (not "Active" or "Mismatch") for unreadable display keys.
    with (
        patch("abso.main._read_state_snapshot", return_value={"current_profile": "overwatch2-gsync-hdr", "reboot_pending": False}),
        patch("abso.main.ProfileApplier.verify_profile", return_value=verify_payload),
    ):
        cli_res = CliRunner().invoke(cli, ["verify", "overwatch2-gsync-hdr"])
    assert cli_res.exit_code == 0, cli_res.output
    assert "can't verify" in cli_res.output.lower()


# ---------------------------------------------------------------------------
# Choice 3 (H2): Replace bundled Discord webhook with GitHub Issues link
# ---------------------------------------------------------------------------


def test_choice3_feedback_uses_github_issues_and_stops_shipping_webhook(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """abso.spec/build.py must not ship feedback-webhook.txt; feedback returns a scrubbed GitHub Issues URL."""
    from abso.core import feedback

    spec_text = (REPO_ROOT / "abso.spec").read_text(encoding="utf-8")
    build_text = (REPO_ROOT / "build.py").read_text(encoding="utf-8")
    assert "feedback-webhook.txt" not in spec_text
    assert "feedback-webhook.txt" not in build_text

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("USERNAME", "aliceuser")
    monkeypatch.setenv("COMPUTERNAME", "RIGBOX")
    monkeypatch.setattr(feedback, "build_report", lambda: "GPU: TestGPU\nlog line")

    res = feedback.send_feedback(r"crash at C:\Users\aliceuser\foo.log on RIGBOX")
    assert res["mode"] == "github_issues"
    issue_url = str(res["issue_url"])
    assert issue_url.startswith("https://github.com/RJW34/computa/issues/new?")
    assert "aliceuser" not in issue_url
    assert "RIGBOX" not in issue_url
    saved = Path(str(res["saved_to"])).read_text(encoding="utf-8")
    assert "aliceuser" not in saved
    assert "RIGBOX" not in saved
    assert not hasattr(feedback, "_post")


# ---------------------------------------------------------------------------
# Choice 5 (H3): Restore absent values (None -> delete) & per-monitor HDR/WCG/SDR
# ---------------------------------------------------------------------------


def test_choice5_restore_removes_absent_values_and_restores_hdr_per_monitor() -> None:
    """Restore must delete values that were absent (None) before apply and restore HDR per monitor."""
    from types import SimpleNamespace

    from abso.settings.registry import RegistrySettingsHandler
    from abso.settings.windows import WindowsSettingsHandler

    # 1. RegistrySettingsHandler deletes absent (None) values while restoring present ones.
    reg_handler = RegistrySettingsHandler()
    deleted_reg: list[tuple[int, str, str]] = []
    written_gp: list[dict] = []

    with (
        patch.object(
            reg_handler,
            "_delete_reg_value",
            side_effect=lambda h, k, v: deleted_reg.append((h, k, v)),
        ),
        patch.object(
            reg_handler,
            "_set_game_priority",
            side_effect=lambda s: written_gp.append(dict(s)),
        ),
    ):
        ok_reg = reg_handler.restore(
            {
                "system_responsiveness": None,
                "network_throttling": None,
                "win32_priority_separation": None,
                "game_priority": {
                    "gpu_priority": None,
                    "priority": 2,
                    "scheduling_category": None,
                },
            }
        )
    assert ok_reg is True
    deleted_names = {name for _h, _k, name in deleted_reg}
    assert {
        "SystemResponsiveness",
        "NetworkThrottlingIndex",
        "Win32PrioritySeparation",
        "GPU Priority",
        "Scheduling Category",
    } <= deleted_names
    assert written_gp == [{"priority": 2}]

    # 2. WindowsSettingsHandler deletes absent (None) values and strips absent DirectX tokens.
    win_handler = WindowsSettingsHandler()
    win_deleted: list[tuple[int, str, str]] = []
    dx_removed: list[str] = []

    with (
        patch.object(
            win_handler,
            "_delete_reg_value",
            side_effect=lambda h, k, v: win_deleted.append((h, k, v)),
        ),
        patch.object(
            win_handler,
            "_remove_directx_flag",
            side_effect=lambda flag: dx_removed.append(flag),
        ),
        patch.object(win_handler, "apply", return_value={"success": True}) as mock_apply,
    ):
        ok_win_abs = win_handler.restore(
            {
                "game_mode": None,
                "hags": None,
                "auto_hdr": None,
                "windowed_optimizations": None,
                "vrr_optimize": None,
            }
        )
    assert ok_win_abs is True
    win_del_names = {name for _h, _k, name in win_deleted}
    # AllowAutoGameMode and SwapEffectUpgradeCache were not in this backup, so they stay.
    assert win_del_names == {"AutoGameModeEnabled", "HwSchMode"}
    assert set(dx_removed) == {"AutoHDREnable", "SwapEffectUpgradeEnable", "VRROptimizeEnable"}
    mock_apply.assert_not_called()

    # 3. WindowsSettingsHandler restores HDR, WCG, and SDR white level PER MONITOR instead of flattened scalar.
    def _hdr_summary(first_active: bool, second_active: bool) -> dict:
        return {
            "per_target": [
                {"adapter_low_part": 1, "adapter_high_part": 0, "target_id": tid, "hdr_active": on}
                for tid, on in ((101, first_active), (202, second_active))
            ]
        }

    luid = SimpleNamespace(LowPart=1, HighPart=0)
    hdr_calls: list[tuple[int, bool]] = []
    wcg_calls: list[dict[str, bool]] = []
    sdr_calls: list[tuple[int, float]] = []

    with (
        patch.object(win_handler, "_get_active_display_targets", return_value=[(luid, 101), (luid, 202)]),
        patch.object(
            win_handler,
            "_get_hdr_state_summary",
            side_effect=[_hdr_summary(False, True), _hdr_summary(True, False)],
        ),
        patch("abso.settings.windows.time.sleep"),
        patch.object(
            win_handler,
            "_set_target_hdr_state",
            side_effect=lambda _a, tid, en: (hdr_calls.append((tid, en)) or True),
        ),
        patch.object(
            win_handler,
            "_restore_advanced_color_per_monitor",
            side_effect=lambda per_mon: (wcg_calls.append(dict(per_mon)) or True),
        ),
        patch.object(
            win_handler,
            "_write_sdr_white_level",
            side_effect=lambda _a, tid, enc: (sdr_calls.append((tid, enc)) or 0),
        ),
        patch.object(win_handler, "apply", return_value={"success": True}) as mock_apply_pm,
    ):
        ok_pm = win_handler.restore(
            {
                "hdr": True,
                "hdr_per_target": [
                    {
                        "adapter_low_part": 1,
                        "adapter_high_part": 0,
                        "target_id": 101,
                        "hdr_supported": True,
                        "hdr_active": True,
                        "hdr_user_enabled": True,
                    },
                    {
                        "adapter_low_part": 1,
                        "adapter_high_part": 0,
                        "target_id": 202,
                        "hdr_supported": True,
                        "hdr_active": False,
                        "hdr_user_enabled": False,
                    },
                ],
                "advanced_color": True,
                "advanced_color_per_monitor": {"MON_A": True, "MON_B": False},
                "sdr_white_level_nits": 240.0,
                "sdr_white_level_per_target": [
                    {"target_id": 101, "nits": 240.0, "hdr_enabled": True},
                    {"target_id": 202, "nits": None, "hdr_enabled": False},
                ],
                "game_mode": True,
            }
        )
    assert ok_pm is True
    assert hdr_calls == [(101, True), (202, False)]
    assert wcg_calls == [{"MON_A": True, "MON_B": False}]
    assert len(sdr_calls) == 1 and sdr_calls[0][0] == 101
    # Scalar hdr/advanced_color/sdr_white_level_nits must NOT be replayed to apply().
    mock_apply_pm.assert_called_once_with({"game_mode": True})

    # 4. DirectX token removal preserves unknown tokens and returns None when last token removed.
    assert (
        WindowsSettingsHandler._directx_settings_without_flag(
            "CustomFlag=1;AutoHDREnable=0;VRROptimizeEnable=1", "AutoHDREnable"
        )
        == "CustomFlag=1;VRROptimizeEnable=1"
    )
    assert WindowsSettingsHandler._directx_settings_without_flag("AutoHDREnable=0", "AutoHDREnable") is None
    # Invalid traversal monitor ID in advanced_color_per_monitor must be rejected.
    with patch("abso.settings.windows.winreg.OpenKey") as mock_wcg_open:
        assert win_handler._restore_advanced_color_per_monitor({r"..\..\Evil": True}) is False
    mock_wcg_open.assert_not_called()


# ---------------------------------------------------------------------------
# Choice 1 (C1): Ed25519 signature verification on SHA256SUMS.txt
# ---------------------------------------------------------------------------


def test_choice1_updater_requires_valid_ed25519_signature_on_checksums_and_signing_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """stage_update must require & verify an Ed25519 signature on SHA256SUMS.txt before downloading .exe."""
    from abso.core import ed25519

    # 1. Pure-Python RFC 8032 Ed25519 vector (RFC 8032 Section 7.1 TEST 2) + round-trip + malleability rejection.
    rfc_seed = bytes.fromhex("4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb")
    rfc_pub = bytes.fromhex("3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c")
    rfc_sig = bytes.fromhex(
        "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da"
        "085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00"
    )
    assert ed25519.public_key_from_seed(rfc_seed) == rfc_pub
    assert ed25519.sign(rfc_seed, b"\x72") == rfc_sig
    assert ed25519.verify(rfc_pub, b"\x72", rfc_sig) is True

    seed, pubkey = ed25519.generate_keypair()
    assert len(seed) == 32 and len(pubkey) == 32
    assert ed25519.public_key_from_seed(seed) == pubkey
    msg = b"computa-release-checksums-payload\n"
    sig = ed25519.sign(seed, msg)
    assert len(sig) == 64
    assert ed25519.sign(seed, msg) == sig  # deterministic RFC 8032
    assert ed25519.verify(pubkey, msg, sig) is True
    assert ed25519.verify(pubkey, msg + b"x", sig) is False
    bad_sig = bytes([sig[0] ^ 0x01]) + sig[1:]
    assert ed25519.verify(pubkey, msg, bad_sig) is False
    bad_pub = bytes([pubkey[0] ^ 0x01]) + pubkey[1:]
    assert ed25519.verify(bad_pub, msg, sig) is False
    # S >= L malleable signature must be rejected.
    s_int = int.from_bytes(sig[32:], "little")
    malleable_sig = sig[:32] + (s_int + ed25519.L).to_bytes(32, "little")
    assert ed25519.verify(pubkey, msg, malleable_sig) is False

    # 2. stage_update with throwaway keypair: accepts valid sig, refuses missing/tampered/wrong-key/unset-key.
    installer_bytes = b"MZ-signed-test-installer"
    digest = hashlib.sha256(installer_bytes).hexdigest()
    checksums_bytes = f"# computa 9.9.0\n{digest}  computa-setup.exe\n".encode()
    sig_hex_bytes = (ed25519.sign(seed, checksums_bytes).hex() + "\n").encode("ascii")

    def make_release(*, include_sig: bool = True) -> bytes:
        assets = [
            {
                "name": "computa-setup.exe",
                "browser_download_url": "https://github.com/RJW34/computa/releases/download/v9.9.0/computa-setup.exe",
            },
            {
                "name": "SHA256SUMS.txt",
                "browser_download_url": "https://github.com/RJW34/computa/releases/download/v9.9.0/SHA256SUMS.txt",
            },
        ]
        if include_sig:
            assets.append(
                {
                    "name": "SHA256SUMS.txt.sig",
                    "browser_download_url": "https://github.com/RJW34/computa/releases/download/v9.9.0/SHA256SUMS.txt.sig",
                }
            )
        return json.dumps(
            {
                "tag_name": "v9.9.0",
                "html_url": "https://github.com/RJW34/computa/releases/tag/v9.9.0",
                "assets": assets,
            }
        ).encode("utf-8")

    # 2a. Valid signature succeeds.
    fetched: list[str] = []

    def urlopen_valid(req, timeout=0):
        url = req.full_url
        fetched.append(url)
        if url.endswith("/releases/latest"):
            return _FakeHttpResponse(make_release(include_sig=True), url)
        if url.endswith("SHA256SUMS.txt"):
            return _FakeHttpResponse(checksums_bytes, url)
        if url.endswith("SHA256SUMS.txt.sig"):
            return _FakeHttpResponse(sig_hex_bytes, url)
        return _FakeHttpResponse(installer_bytes, url)

    with patch("urllib.request.urlopen", side_effect=urlopen_valid):
        ok_res = updater.stage_update(
            current_version="1.0.0",
            state_path=tmp_path / "state_ok.json",
            updates_dir=tmp_path / "updates_ok",
            signing_public_key_hex=pubkey.hex(),
        )
    assert ok_res["status"] == "ready_to_install", ok_res
    assert Path(ok_res["installer_path"]).read_bytes() == installer_bytes

    # 2b. Missing SHA256SUMS.txt.sig asset returns manual_update_required without fetching installer.
    fetched_missing: list[str] = []

    def urlopen_missing_sig(req, timeout=0):
        fetched_missing.append(req.full_url)
        return _FakeHttpResponse(make_release(include_sig=False), req.full_url)

    with patch("urllib.request.urlopen", side_effect=urlopen_missing_sig):
        miss_res = updater.stage_update(
            current_version="1.0.0",
            state_path=tmp_path / "state_miss.json",
            updates_dir=tmp_path / "updates_miss",
            signing_public_key_hex=pubkey.hex(),
        )
    assert miss_res["status"] == "manual_update_required"
    assert not any(u.endswith("computa-setup.exe") for u in fetched_missing)

    # 2c. Tampered SHA256SUMS.txt (even with valid SHA-256 of evil exe) fails BEFORE downloading .exe.
    fetched_tampered: list[str] = []
    evil_checksums = f"{'f' * 64}  computa-setup.exe\n".encode()

    def urlopen_tampered(req, timeout=0):
        url = req.full_url
        fetched_tampered.append(url)
        if url.endswith("/releases/latest"):
            return _FakeHttpResponse(make_release(include_sig=True), url)
        if url.endswith("SHA256SUMS.txt"):
            return _FakeHttpResponse(evil_checksums, url)
        if url.endswith("SHA256SUMS.txt.sig"):
            return _FakeHttpResponse(sig_hex_bytes, url)
        raise AssertionError("Installer must never be fetched when signature verification fails")

    updates_tampered = tmp_path / "updates_tampered"
    with patch("urllib.request.urlopen", side_effect=urlopen_tampered):
        bad_res = updater.stage_update(
            current_version="1.0.0",
            state_path=tmp_path / "state_bad.json",
            updates_dir=updates_tampered,
            signing_public_key_hex=pubkey.hex(),
        )
    assert bad_res["status"] == "download_failed"
    assert "signature" in bad_res["error"].lower()
    assert not any(u.endswith("computa-setup.exe") for u in fetched_tampered)
    assert not list(updates_tampered.rglob("*.exe"))

    # 2d. Unconfigured UPDATE_SIGNING_PUBLIC_KEY_HEX fails closed without downloading installer.
    monkeypatch.setattr(updater, "UPDATE_SIGNING_PUBLIC_KEY_HEX", "")
    fetched_unconf: list[str] = []

    def urlopen_unconf(req, timeout=0):
        fetched_unconf.append(req.full_url)
        return _FakeHttpResponse(make_release(include_sig=True), req.full_url)

    with patch("urllib.request.urlopen", side_effect=urlopen_unconf):
        unconf_res = updater.stage_update(
            current_version="1.0.0",
            state_path=tmp_path / "state_unconf.json",
            updates_dir=tmp_path / "updates_unconf",
        )
    assert unconf_res["status"] == "manual_update_required"
    assert not any(u.endswith("computa-setup.exe") for u in fetched_unconf)

    # 3. scripts/sign_release.py refuses repo paths, keeps private key off stdout, and round-trips sign/verify.
    sign_script = REPO_ROOT / "scripts" / "sign_release.py"
    assert sign_script.is_file()

    # 3a. Refuses writing private key inside a git repository.
    fake_repo = tmp_path / "fake_repo"
    (fake_repo / ".git").mkdir(parents=True)
    in_repo_key = fake_repo / "release.key"
    refused = subprocess.run(
        [sys.executable, str(sign_script), "keygen", "--out", str(in_repo_key)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert refused.returncode != 0
    assert not in_repo_key.exists()

    # 3b. Outside any git repo: creates key, never prints private key, prints valid pubkey hex.
    import tempfile

    with tempfile.TemporaryDirectory() as external_tmp:
        ext_root = Path(external_tmp)
        out_key = ext_root / "outside_keys" / "test-release.key"
        gen = subprocess.run(
            [sys.executable, str(sign_script), "keygen", "--out", str(out_key)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert gen.returncode == 0, gen.stdout + gen.stderr
        assert out_key.is_file()
        priv_hex = out_key.read_text(encoding="utf-8").strip()
        assert len(priv_hex) == 64
        assert priv_hex.lower() not in (gen.stdout + gen.stderr).lower()
        expected_pub_hex = ed25519.public_key_from_seed(bytes.fromhex(priv_hex)).hex()
        assert expected_pub_hex in gen.stdout.lower()

        # 3c. sign & verify round-trip on SHA256SUMS.txt.
        sums_path = ext_root / "SHA256SUMS.txt"
        sums_path.write_bytes(checksums_bytes)
        sig_path = ext_root / "SHA256SUMS.txt.sig"
        signed = subprocess.run(
            [sys.executable, str(sign_script), "sign", "--key", str(out_key), "--in", str(sums_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert signed.returncode == 0, signed.stdout + signed.stderr
        assert sig_path.is_file()
        assert updater.verify_checksums_signature(
            checksums_bytes, sig_path.read_bytes(), public_key_hex=expected_pub_hex
        )
        verified = subprocess.run(
            [
                sys.executable,
                str(sign_script),
                "verify",
                "--pubkey",
                expected_pub_hex,
                "--in",
                str(sums_path),
                "--sig",
                str(sig_path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert verified.returncode == 0, verified.stdout + verified.stderr

        sums_path.write_bytes(checksums_bytes + b"tampered\n")
        tampered_verify = subprocess.run(
            [
                sys.executable,
                str(sign_script),
                "verify",
                "--pubkey",
                expected_pub_hex,
                "--in",
                str(sums_path),
                "--sig",
                str(sig_path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert tampered_verify.returncode != 0


# ---------------------------------------------------------------------------
# Choice 4 (C5): Real NVAPI DRS backup and non-destructive restore
# ---------------------------------------------------------------------------


def test_choice4_nvidia_drs_backup_and_restore_against_fake() -> None:
    """NvidiaSettingsHandler must snapshot and restore Base + game profiles via NVAPI DRS."""
    from abso.settings.nvidia import NvidiaSettingsHandler
    from abso.settings.nvidia.nvapi_drs import (
        NVDRS_GLOBAL_PROFILE_NAME,
        DRSProfileManager,
        NVAPIError,
        NvAPIStatus,
        NvDRSSettingLocation,
    )

    class _FakeNVAPIDRS:
        """In-memory NVAPI DRS store with Base Profile, game profiles, and commit tracking."""

        def __init__(self) -> None:
            self._dirty = False
            self.save_count = 0
            # Committed store: profile_name -> {"is_predefined": bool, "num_apps": int, "settings": {id: int}}
            self.committed: dict[str, dict] = {
                NVDRS_GLOBAL_PROFILE_NAME: {
                    "is_predefined": True,
                    "num_apps": 0,
                    "settings": {
                        DRSProfileManager.SETTING_IDS["vrr_mode"]: 0x00000001,
                    },
                },
                "Overwatch 2": {
                    "is_predefined": True,
                    "num_apps": 1,
                    "settings": {
                        DRSProfileManager.SETTING_IDS["power_management"]: 0x00000000,
                    },
                },
            }
            self._working: dict[str, dict] | None = None

        def __enter__(self):
            self._dirty = False
            self._working = {
                name: {
                    "is_predefined": info["is_predefined"],
                    "num_apps": info["num_apps"],
                    "settings": dict(info["settings"]),
                }
                for name, info in self.committed.items()
            }
            return self

        def __exit__(self, exc_type, exc_val, exc_tb):
            if exc_type is None and self._dirty:
                self.save_settings()
            self._working = None
            self._dirty = False
            return False

        def save_settings(self) -> None:
            assert self._working is not None
            self.committed = {
                name: {
                    "is_predefined": info["is_predefined"],
                    "num_apps": info["num_apps"],
                    "settings": dict(info["settings"]),
                }
                for name, info in self._working.items()
            }
            self.save_count += 1
            self._dirty = False

        def get_base_profile(self) -> str:
            return NVDRS_GLOBAL_PROFILE_NAME

        def find_profile_by_name(self, name: str) -> str | None:
            assert self._working is not None
            return name if name in self._working else None

        def create_profile(self, name: str) -> str:
            assert self._working is not None
            if name not in self._working:
                self._working[name] = {"is_predefined": False, "num_apps": 0, "settings": {}}
                self._dirty = True
            return name

        def enumerate_profiles(self) -> list[dict]:
            assert self._working is not None
            return [
                {
                    "name": name,
                    "handle": name,
                    "is_predefined": info["is_predefined"],
                    "num_apps": info["num_apps"],
                }
                for name, info in self._working.items()
            ]

        def get_setting_info(self, handle: str, setting_id: int) -> dict | None:
            assert self._working is not None
            # Simulate real drivers rejecting unsupported per-app settings on Base Profile.
            if (
                handle == NVDRS_GLOBAL_PROFILE_NAME
                and setting_id == DRSProfileManager.SETTING_IDS["vrr_app_override_request_state"]
            ):
                raise NVAPIError("unsupported on Base Profile", NvAPIStatus.NOT_SUPPORTED)
            profile = self._working[handle]
            if setting_id in profile["settings"]:
                return {
                    "value": profile["settings"][setting_id],
                    "location": int(NvDRSSettingLocation.CURRENT_PROFILE),
                    "is_predefined": False,
                }
            # Inherited from Base Profile on game profiles (not an explicit per-profile override).
            if (
                handle != NVDRS_GLOBAL_PROFILE_NAME
                and setting_id in self._working[NVDRS_GLOBAL_PROFILE_NAME]["settings"]
            ):
                return {
                    "value": self._working[NVDRS_GLOBAL_PROFILE_NAME]["settings"][setting_id],
                    "location": int(NvDRSSettingLocation.BASE_PROFILE),
                    "is_predefined": False,
                }
            return None

        def get_setting(self, handle: str, setting_id: int) -> int | None:
            info = self.get_setting_info(handle, setting_id)
            return None if info is None else info["value"]

        def set_setting(self, handle: str, setting_id: int, value: int) -> None:
            assert self._working is not None
            self._working[handle]["settings"][setting_id] = int(value)
            self._dirty = True

        def delete_setting(self, handle: str, setting_id: int) -> None:
            assert self._working is not None
            if setting_id in self._working[handle]["settings"]:
                del self._working[handle]["settings"][setting_id]
                self._dirty = True

    fake_drs = _FakeNVAPIDRS()

    def _make_manager() -> DRSProfileManager:
        mgr = DRSProfileManager()
        mgr._drs = fake_drs  # type: ignore[assignment]
        return mgr

    handler = NvidiaSettingsHandler()
    assert handler.restore_guarantee == "partial"

    # 1. Backup reads Base Profile + managed game profiles without mutating/saving DRS.
    with (
        patch.object(handler, "_detect_gpu_info", return_value={"gpu_name": "NVIDIA GeForce RTX 4090"}),
        patch("abso.settings.nvidia.nvapi_drs.DRSProfileManager", side_effect=_make_manager),
    ):
        snap = handler.backup()

    assert snap["success"] is True, snap
    assert snap["nvidia_present"] is True
    assert snap["backend"] == "nvapi_drs"
    assert fake_drs.save_count == 0
    assert snap["global_settings"]["vrr_mode"]["present"] is True
    assert snap["global_settings"]["vrr_mode"]["value"] == 0x00000001
    assert snap["global_settings"]["frame_rate_limiter"]["present"] is False
    assert snap["profiles"]["Overwatch 2"]["existed"] is True
    assert snap["profiles"]["Overwatch 2"]["settings"]["power_management"]["present"] is True
    assert snap["profiles"]["Overwatch 2"]["settings"]["power_management"]["value"] == 0x00000000
    assert snap["profiles"]["Overwatch 2"]["settings"]["vsync_mode"]["present"] is False
    assert snap["profiles"]["Rivals 2 Online"]["existed"] is False

    # 2. Simulate apply mutating existing settings, adding previously absent ones, and creating a new profile.
    with fake_drs as drs:
        drs.set_setting(NVDRS_GLOBAL_PROFILE_NAME, DRSProfileManager.SETTING_IDS["vrr_mode"], 0x00000002)
        drs.set_setting(NVDRS_GLOBAL_PROFILE_NAME, DRSProfileManager.SETTING_IDS["frame_rate_limiter"], 297)
        drs.set_setting("Overwatch 2", DRSProfileManager.SETTING_IDS["power_management"], 0x00000001)
        drs.set_setting("Overwatch 2", DRSProfileManager.SETTING_IDS["vsync_mode"], 0x47814940)
        drs.set_setting("Overwatch 2", DRSProfileManager.SETTING_IDS["vsync_tear_control"], 0x96861077)
        drs.set_setting("Overwatch 2", DRSProfileManager.SETTING_IDS["vrr_app_override"], 0x00000000)
        r2_handle = drs.create_profile("Rivals 2 Online")
        drs.set_setting(r2_handle, DRSProfileManager.SETTING_IDS["vsync_mode"], 0x08416747)
    assert fake_drs.save_count == 1

    # 3. Restore reverts modified settings AND deletes previously absent settings across Base + game profiles.
    with patch("abso.settings.nvidia.nvapi_drs.DRSProfileManager", side_effect=_make_manager):
        restored = handler.restore(snap)

    assert restored is True
    assert fake_drs.save_count == 2
    assert fake_drs.committed[NVDRS_GLOBAL_PROFILE_NAME]["settings"] == {
        DRSProfileManager.SETTING_IDS["vrr_mode"]: 0x00000001,
    }
    assert fake_drs.committed["Overwatch 2"]["settings"] == {
        DRSProfileManager.SETTING_IDS["power_management"]: 0x00000000,
    }
    assert fake_drs.committed["Rivals 2 Online"]["settings"] == {}

    # 3b. Second restore when already at backup state must be a surgical no-op (zero DRS writes/saves).
    with patch("abso.settings.nvidia.nvapi_drs.DRSProfileManager", side_effect=_make_manager):
        assert handler.restore(snap) is True
    assert fake_drs.save_count == 2

    # 4. Tampered backup JSON with unknown setting ID or out-of-range value must fail closed without touching DRS.
    tampered = {
        "nvidia_present": True,
        "backend": "nvapi_drs",
        "global_settings": {
            "evil_setting": {"setting_id": 0xDEADBEEF, "present": True, "value": 1},
        },
        "profiles": {},
    }
    with patch("abso.settings.nvidia.nvapi_drs.DRSProfileManager", side_effect=_make_manager):
        assert handler.restore(tampered) is False
    assert fake_drs.save_count == 2

    # 5. Missing nvapi64.dll fails backup honestly without raising.
    class _MissingDRS:
        def __enter__(self):
            raise NVAPIError("nvapi64.dll not found", NvAPIStatus.LIBRARY_NOT_FOUND)

        def __exit__(self, *exc):
            return False

    def _make_missing_manager() -> DRSProfileManager:
        mgr = DRSProfileManager()
        mgr._drs = _MissingDRS()  # type: ignore[assignment]
        return mgr

    with (
        patch.object(handler, "_detect_gpu_info", return_value={"gpu_name": "NVIDIA GeForce RTX 4090"}),
        patch("abso.settings.nvidia.nvapi_drs.DRSProfileManager", side_effect=_make_missing_manager),
    ):
        failed_snap = handler.backup()
    assert failed_snap["success"] is False
    assert failed_snap["nvidia_present"] is True





















