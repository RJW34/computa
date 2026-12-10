"""Verification tests for the split tray modules and pre-compiled native tray helpers."""

from __future__ import annotations

import json
import struct
import subprocess
import sys
from pathlib import Path

import pytest

import abso.tray as tray_pkg
import build
from abso.core.health import TRAY_RUNTIME_MODULES

REPO_ROOT = Path(__file__).resolve().parents[1]
TRAY_DIR = REPO_ROOT / "abso" / "tray"
TRAY_SCRIPT = TRAY_DIR / "ABSO-Tray.ps1"
INSTALLER_ISS = REPO_ROOT / "scripts" / "installer.iss"

EXPECTED_SPLIT_MODULES = (
    "ABSO-Catalog.ps1",
    "ABSO-Apply.ps1",
    "ABSO-Menu.ps1",
    "ABSO-Dialogs.ps1",
    "ABSO-SessionWatch.ps1",
)

EXPECTED_NATIVE_TYPES = (
    "DwmHelper",
    "TrayProcessPriority",
    "AbsoMci",
    "IconHelper",
    "HotkeyMessageWindow",
    "ABSO.TrayDpi",
    "ABSO.PowerState",
    "Abso.Tray.DisplaySettingsReader",
)


def _read_pe_subsystem(exe_path: Path) -> int:
    """Return the Windows PE OptionalHeader.Subsystem value (2 = GUI, 3 = CUI)."""
    data = exe_path.read_bytes()
    assert data[:2] == b"MZ"
    pe_offset = struct.unpack_from("<I", data, 0x3C)[0]
    assert data[pe_offset : pe_offset + 4] == b"PE\x00\x00"
    optional_header_offset = pe_offset + 24
    # Subsystem is at offset 68 in both PE32 and PE32+ Optional Headers.
    return struct.unpack_from("<H", data, optional_header_offset + 68)[0]


def test_tray_split_modules_exist_are_ordered_and_tracked() -> None:
    """ABSO-Tray.ps1 should stay lean and dot-source all 5 split modules in order."""
    tray_text = TRAY_SCRIPT.read_text(encoding="utf-8")
    tray_lines = tray_text.splitlines()
    assert len(tray_lines) < 3500, f"ABSO-Tray.ps1 grew back to {len(tray_lines)} lines"

    positions = []
    for name in EXPECTED_SPLIT_MODULES:
        module_path = TRAY_DIR / name
        assert module_path.is_file(), f"Missing split tray module: {name}"
        assert name in TRAY_RUNTIME_MODULES, f"{name} missing from TRAY_RUNTIME_MODULES"
        assert f'"{name}"' in tray_text, f"{name} missing from ABSO-Tray.ps1 hash/module list"
        load_stmt = f'. (Join-Path $script:ScriptDir "{name}")'
        assert load_stmt in tray_text, f"{name} is not dot-sourced by ABSO-Tray.ps1"
        positions.append(tray_text.index(load_stmt))

    assert positions == sorted(positions), "Split tray modules must load in dependency order"


def test_installer_shortcut_uses_native_tray_launcher() -> None:
    """The Start Menu tray shortcut should invoke computa-tray.exe, not wscript.exe."""
    iss = INSTALLER_ISS.read_text(encoding="utf-8")
    assert r'Filename: "{app}\abso\tray\computa-tray.exe"' in iss


def test_build_extensions_include_native_tray_binaries() -> None:
    """Both build.py and abso.spec must package .dll and .exe tray runtime helpers."""
    assert ".dll" in build.TRAY_RUNTIME_EXTENSIONS
    assert ".exe" in build.TRAY_RUNTIME_EXTENSIONS
    spec = (REPO_ROOT / "abso.spec").read_text(encoding="utf-8")
    assert "'.dll'" in spec
    assert "'.exe'" in spec


def test_start_tray_prefers_native_launcher_and_falls_back_to_vbs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """start_tray() should launch computa-tray.exe when present and fall back to VBS."""
    tray_dir = tmp_path / "tray"
    tray_dir.mkdir()
    vbs = tray_dir / "ABSO-Tray.vbs"
    vbs.write_text("' fallback\n", encoding="utf-8")
    exe = tray_dir / "computa-tray.exe"
    exe.write_bytes(b"MZ")

    launched: list[tuple[list[str], str]] = []

    def fake_popen(cmd, cwd=None, **_kwargs):
        launched.append((list(cmd), str(cwd)))
        return object()

    monkeypatch.setattr(tray_pkg, "get_tray_dir", lambda: tray_dir)
    monkeypatch.setattr(tray_pkg.subprocess, "Popen", fake_popen)

    tray_pkg.start_tray()
    assert launched[-1][0] == [str(exe)]

    exe.unlink()
    tray_pkg.start_tray()
    assert launched[-1][0] == ["wscript.exe", str(vbs)]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows .NET csc.exe / PowerShell 5.1 test")
def test_native_tray_dll_and_gui_launcher_compile_and_load() -> None:
    """ComputaTray.dll and computa-tray.exe must compile cleanly and expose all interop types."""
    assert build.build_tray_native() is True

    dll_path = TRAY_DIR / "ComputaTray.dll"
    launcher_path = TRAY_DIR / "computa-tray.exe"
    assert dll_path.is_file()
    assert launcher_path.is_file()

    # IMAGE_SUBSYSTEM_WINDOWS_GUI (2) guarantees no console window flash.
    assert _read_pe_subsystem(launcher_path) == 2

    type_list = ", ".join(f"'{t}'" for t in EXPECTED_NATIVE_TYPES)
    dll_quoted = str(dll_path).replace("'", "''")
    ps_cmd = (
        "$ErrorActionPreference = 'Stop'; "
        f"Add-Type -Path '{dll_quoted}'; "
        f"$missing = @(@({type_list}) | Where-Object {{ -not ($_ -as [type]) }}); "
        "@{ "
        "  missing = @($missing); "
        "  esContinuous = [uint32][ABSO.PowerState]::ES_CONTINUOUS; "
        "  esAwake = [uint32][ABSO.PowerState]::ES_AWAKE; "
        "} | ConvertTo-Json -Compress"
    )
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_cmd],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert completed.returncode == 0, completed.stderr + completed.stdout
    payload = json.loads(completed.stdout.strip())
    assert payload["missing"] == []
    assert payload["esContinuous"] == 0x80000000
    assert payload["esAwake"] == 0x80000003
