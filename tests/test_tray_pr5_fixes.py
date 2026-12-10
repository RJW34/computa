"""Behavioral PowerShell 5.1 verification tests for PR-5 tray runtime & security fixes."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TRAY_DIR = REPO_ROOT / "abso" / "tray"


def _ps_quote(path: Path) -> str:
    return "'" + str(path).replace("'", "''") + "'"


def test_all_tray_and_script_ps1_files_parse_cleanly_in_ps51() -> None:
    """Every PowerShell script in abso/tray/ and scripts/ must have zero PS 5.1 syntax errors."""
    files = sorted(TRAY_DIR.glob("*.ps1")) + sorted((REPO_ROOT / "scripts").glob("*.ps1"))
    assert files
    file_literals = ", ".join(_ps_quote(f) for f in files)
    cmd = (
        f"$errors = @(); "
        f"foreach ($f in @({file_literals})) {{ "
        f"  $e = $null; "
        f"  [System.Management.Automation.Language.Parser]::ParseFile($f, [ref]$null, [ref]$e) | Out-Null; "
        f"  if ($e.Count -gt 0) {{ $errors += ($f + ': ' + ($e | ForEach-Object {{ $_.Message }}) -join '; ') }} "
        f"}}; "
        f"if ($errors.Count -gt 0) {{ $errors | Write-Error; exit 1 }}"
    )
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", cmd],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr + completed.stdout


def test_theme_pack_blocks_path_traversal_and_absolute_paths(tmp_path: Path) -> None:
    """ABSO-ThemePack.ps1 must reject ../ traversal and absolute paths in theme.json."""
    secret_icon = tmp_path / "outside.ico"
    secret_icon.write_bytes(b"secret")
    theme_dir = tmp_path / "themes" / "evil"
    theme_dir.mkdir(parents=True)
    valid_icon = theme_dir / "ok.ico"
    valid_icon.write_bytes(b"ok")

    script = tmp_path / "test_theme.ps1"
    script.write_text(
        "\n".join(
            [
                "$ErrorActionPreference = 'Stop'",
                f". {_ps_quote(TRAY_DIR / 'ABSO-ThemePack.ps1')}",
                f"$blockedRel = Resolve-ContainedThemeAssetPath -ThemeDir {_ps_quote(theme_dir)} -RelativeEntry '..\\..\\outside.ico'",
                f"$blockedAbs = Resolve-ContainedThemeAssetPath -ThemeDir {_ps_quote(theme_dir)} -RelativeEntry {_ps_quote(secret_icon)}",
                f"$allowed = Resolve-ContainedThemeAssetPath -ThemeDir {_ps_quote(theme_dir)} -RelativeEntry 'ok.ico'",
                "@{ blockedRel = ($null -eq $blockedRel); blockedAbs = ($null -eq $blockedAbs); allowed = $allowed } | ConvertTo-Json -Compress",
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
    assert payload["blockedRel"] is True
    assert payload["blockedAbs"] is True
    assert Path(payload["allowed"]).resolve() == valid_icon.resolve()


def test_install_startup_output_file_writes_status_json(tmp_path: Path) -> None:
    """Install-Startup.ps1 -Status -Json -OutputFile writes valid JSON without RunAs redirection."""
    out_file = tmp_path / "startup-status.json"
    completed = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(TRAY_DIR / "Install-Startup.ps1"),
            "-Status",
            "-Json",
            "-OutputFile",
            str(out_file),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert out_file.exists()
    data = json.loads(out_file.read_text(encoding="utf-8"))
    assert "mode" in data
    assert "task_name" in data


def test_settings_panel_save_and_close_work_across_ps51_scope(tmp_path: Path) -> None:
    """Show-SettingsPanel Save/Close buttons must persist settings without closure crashes."""
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    cfg_file = cfg_dir / "tray-config.json"

    script = tmp_path / "test_settings_ui.ps1"
    script.write_text(
        "\n".join(
            [
                "$ErrorActionPreference = 'Stop'",
                "Add-Type -AssemblyName System.Windows.Forms",
                "Add-Type -AssemblyName System.Drawing",
                f". {_ps_quote(TRAY_DIR / 'ABSO-Theme.ps1')}",
                f". {_ps_quote(TRAY_DIR / 'ABSO-Settings.ps1')}",
                f"$script:ConfigDir = {_ps_quote(cfg_dir)}",
                f"$script:ConfigFile = {_ps_quote(cfg_file)}",
                "$script:Profiles = [ordered]@{ 'overwatch2-gsync' = @{ Name = 'Overwatch 2'; Cat = 'Shooters' } }",
                "$cfg = Get-DefaultConfig",
                "$savedCallbackHit = $false",
                "Show-SettingsPanel -Config $cfg -OnSave { param($c) $script:savedCallbackHit = $true }",
                "$script:SettingsPanelState.SoundCheck.Checked = $false",
                "$script:SettingsPanelState.CpuBalancerCheck.Checked = $true",
                "$script:SettingsPanelState.AggressiveJanitorCheck.Checked = $true",
                "$script:SettingsPanelState.Hk1Text.Text = 'Ctrl+Alt+M'",
                "$saveBtn = $script:SettingsForm.Controls | Where-Object { $_ -is [System.Windows.Forms.Button] -and $_.Text -eq 'Save' } | Select-Object -First 1",
                "if (-not $saveBtn) { throw 'Save button not found' }",
                "$saveBtn.PerformClick()",
                "[System.Windows.Forms.Application]::DoEvents()",
                "@{ callback = [bool]$script:savedCallbackHit; formClosed = ($null -eq $script:SettingsForm) } | ConvertTo-Json -Compress",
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
    assert completed.returncode == 0, completed.stderr + completed.stdout
    res = json.loads(completed.stdout.strip().splitlines()[-1])
    assert res["callback"] is True
    assert res["formClosed"] is True

    persisted = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert persisted["soundEnabled"] is False
    assert persisted["cpuBalancer"] is True
    assert persisted["aggressiveProcessJanitor"] is True
    assert persisted["hotkeys"]["openMenu"] == "Ctrl+Alt+M"


def test_quick_panel_auto_hide_survives_update_quick_panel(tmp_path: Path) -> None:
    """Startup auto-hide must still fire even if Update-QuickPanel rebuilds the panel mid-countdown."""
    script = tmp_path / "test_qp_autohide.ps1"
    script.write_text(
        "\n".join(
            [
                "$ErrorActionPreference = 'Stop'",
                "Add-Type -AssemblyName System.Windows.Forms",
                "Add-Type -AssemblyName System.Drawing",
                "function Write-TrayLog { param($Message, $Level) }",
                f". {_ps_quote(TRAY_DIR / 'ABSO-Theme.ps1')}",
                f". {_ps_quote(TRAY_DIR / 'ABSO-QuickPanel.ps1')}",
                "$profiles = [ordered]@{ 'overwatch2-gsync-hdr-capture' = @{ Name = 'Overwatch 2'; GroupName = 'Overwatch 2'; Variant = 'Streaming G-SYNC (HDR)'; Cat = 'Shooters' } }",
                "Show-QuickPanel -Favorites @() -Profiles $profiles -ActiveProfile 'overwatch2-gsync-hdr-capture' -AutoHideMs 900 -OnApply {}",
                "$sw = [System.Diagnostics.Stopwatch]::StartNew()",
                "$visibleAfterShow = [bool]$script:QuickPanelVisible",
                "while ($sw.ElapsedMilliseconds -lt 200) { [System.Windows.Forms.Application]::DoEvents(); Start-Sleep -Milliseconds 15 }",
                "Update-QuickPanel -Favorites @() -Profiles $profiles -ActiveProfile 'overwatch2-gsync-hdr-capture' -OnApply {}",
                "$visibleAfterUpdate = [bool]$script:QuickPanelVisible",
                "while ($sw.ElapsedMilliseconds -lt 3000 -and $script:QuickPanelVisible) { [System.Windows.Forms.Application]::DoEvents(); Start-Sleep -Milliseconds 20 }",
                "@{ afterShow = $visibleAfterShow; afterUpdate = $visibleAfterUpdate; afterTimeout = [bool]$script:QuickPanelVisible; formNull = ($null -eq $script:QuickPanelForm) } | ConvertTo-Json -Compress",
            ]
        ),
        encoding="utf-8",
    )
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert completed.returncode == 0, completed.stderr + completed.stdout
    res = json.loads(completed.stdout.strip().splitlines()[-1])
    assert res == {"afterShow": True, "afterUpdate": True, "afterTimeout": False, "formNull": True}
