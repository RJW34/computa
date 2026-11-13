"""Startup task entry point must not depend on a visible console at logon.

Task Scheduler starting powershell.exe directly creates a console that only
hides once the script runs; at logon that console was torn down before
PowerShell initialized (task result 0xC000013A) and the tray never started.
"""

from __future__ import annotations

from pathlib import Path

TRAY_DIR = Path(__file__).resolve().parents[1] / "abso" / "tray"
INSTALL_SCRIPT = TRAY_DIR / "Install-Startup.ps1"
STARTUP_VBS = TRAY_DIR / "ABSO-StartupLaunch.vbs"


def test_startup_vbs_launches_sibling_launcher_hidden() -> None:
    vbs = STARTUP_VBS.read_text(encoding="utf-8")
    assert '"ABSO-StartupLaunch.ps1"' in vbs
    # Window style 0 creates PowerShell already hidden; False = do not wait.
    assert '& """", 0, False' in vbs
    # Only the sibling launcher may be run through the argument.
    assert "LCase(strRequested) = LCase(strLauncher)" in vbs


def test_install_startup_registers_console_free_entry_point() -> None:
    script = INSTALL_SCRIPT.read_text(encoding="utf-8")
    assert '$StartupVbsPath = Join-Path $PSScriptRoot "ABSO-StartupLaunch.vbs"' in script
    assert 'Execute = "wscript.exe"' in script
    # The launcher .ps1 path stays in the arguments so the installer, tray
    # self-repair, and Python health checks still see the task as current.
    assert 'Arguments = "//B //NoLogo `"$StartupVbsPath`" `"$StartupLauncherPath`""' in script


def test_task_and_shortcut_both_use_the_entry_point() -> None:
    script = INSTALL_SCRIPT.read_text(encoding="utf-8")
    register = script.split("function Register-StartupTask", 1)[1].split("function Remove-StartupTask", 1)[0]
    shortcut = script.split("function Create-Shortcut", 1)[1].split("function Register-StartupTask", 1)[0]
    for body in (register, shortcut):
        assert "Get-StartupEntryPoint" in body
        assert '"powershell.exe"' not in body
