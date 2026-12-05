"""The tray preview tool must keep working as the tray script changes."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
PREVIEW_TOOL = REPO_ROOT / "scripts" / "render_tray_preview.ps1"
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell tool")


def test_preview_sandbox_patches_still_apply(tmp_path: Path) -> None:
    """Every text patch that turns the tray into a harmless preview must still match.

    The tool starts a patched copy of the real tray script. If the tray script
    changes under one of its anchors, or gains a folder lookup the sandbox does
    not redirect, the tool must stop instead of running a tray that could touch
    the live install. `-CheckOnly` builds and patches the sandbox and starts
    nothing.
    """
    completed = subprocess.run(
        [
            "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", str(PREVIEW_TOOL), "-OutDir", str(tmp_path / "out"), "-CheckOnly",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "Preview sandbox patches apply cleanly." in completed.stdout


def test_preview_tool_refuses_folder_lookups_it_does_not_redirect() -> None:
    """The first version missed .NET folder lookups and overwrote a live tray file."""
    tool = PREVIEW_TOOL.read_text(encoding="utf-8")

    assert r"if ($rewritten -match 'GetFolderPath\(') {" in tool
    assert "Get-LiveFileFingerprint" in tool
    for redirected in ("LOCALAPPDATA", "APPDATA", "TEMP", "USERPROFILE"):
        assert f"`$env:{redirected} = " in tool, redirected


def test_preview_tool_measures_the_menu_pulse_frame() -> None:
    """The menu repaints only its animated rows about 11 times a second.

    The tool times that against repainting every row, and checks that the
    row-by-row frame is the picture a full repaint would give, so a new
    animation outside `IsPulsingItem` shows up as a mismatch in the log.
    """
    tool = PREVIEW_TOOL.read_text(encoding="utf-8")

    assert "$_.Available -and [DarkThemeRenderer]::IsPulsingItem($_)" in tool
    assert "menu pulse frame: {0:N1} ms for {1} animated rows" in tool
    assert "menu pulse frame is the picture of a full repaint: {0}" in tool


def test_preview_tool_renders_the_background_load_surfaces() -> None:
    """The Background Load panel and its menu row are looked at before they ship.

    The panel runs with no backend in the sandbox ($script:PythonExe is $null,
    so no helper starts) and is filled from fixed samples instead.
    """
    tool = PREVIEW_TOOL.read_text(encoding="utf-8")

    assert '"07-actions-flyout"' in tool
    assert '$_.Text -eq "Background Load"' in tool
    assert "Show-BackgroundLoadPanel -Opacity 0" in tool
    assert "Set-BackgroundLoadPanelSnapshot -Snapshot $script:PreviewLoadSamples[$name]" in tool
    assert '"08-background-load-$name"' in tool
    assert 'foreach ($name in @("busy", "quiet"))' in tool
    assert "$script:PythonExe = $null" in tool
    # Footer strip with and without the load cue, on this machine's strip and
    # on a full one, and the load toast raised by the real watch.
    assert '"09-footer-$label-text-$name" -Crop $crop' in tool
    assert 'foreach ($label in @("own", "full"))' in tool
    assert "Invoke-BackgroundLoadWatch" in tool
    assert '"10-toast-background-load"' in tool


def test_preview_tool_shows_the_squares_with_logos_and_checks_their_grid() -> None:
    """The render shows real logos without starting the tray's logo refresh.

    The refresh starts the backend, which the preview never does; the tool
    copies a logo folder into the sandbox instead. It also logs the squares'
    geometry and pictures each flyout against the menu, because where a
    flyout opens is part of the layout.
    """
    tool = PREVIEW_TOOL.read_text(encoding="utf-8")

    assert "function Start-TrayGameLogoRefresh { }" in tool
    assert 'Copy-Item -Path $LogoDir -Destination (Join-Path $sandboxRoaming "ABSO\\game-logos") -Recurse' in tool
    assert "squares off the grid: $($offGrid.Count)" in tool
    assert "lowest item ends at {4}" in tool
    assert "function Save-PreviewMenuWithFlyout" in tool
    assert "if (-not $Menu.Visible) {" in tool
