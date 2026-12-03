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
