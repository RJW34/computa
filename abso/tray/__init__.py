"""computa System Tray Application.

Ultra-lightweight PowerShell-based tray for quick profile switching.

Features:
- Left-click shows profile menu
- Apply profile via CLI (JSON mode)

Files:
- ABSO-Tray.ps1: Main tray application (~25-30MB RAM)
- ABSO-Tray.vbs: Hidden launcher (no console flash)
- Install-Startup.ps1: Add/remove from Windows startup

Usage:
    # Start tray manually
    wscript.exe "abso/tray/ABSO-Tray.vbs"

    # Or via Python
    python -m abso.tray

    # Add to Windows startup
    powershell -File "abso/tray/Install-Startup.ps1" -Install
"""

import json
import subprocess
import sys
import time
from pathlib import Path

from abso.core.app_paths import app_data_dir, app_install_dir

TRAY_MUTEX_NAME = "Global\\ABSO_Tray_SingleInstance_v2"


def get_tray_dir() -> Path:
    """Get the tray scripts directory."""
    module_dir = Path(__file__).resolve().parent
    candidates: list[Path] = []

    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        # One-file PyInstaller extracts this module to a temporary _MEI*
        # directory. Prefer a durable source/install tree beside the exe so
        # startup registration never points at a transient extraction path.
        candidates.extend([
            exe_dir / "abso" / "tray",
            exe_dir.parent / "abso" / "tray",
            Path.cwd() / "abso" / "tray",
        ])

    candidates.append(module_dir)

    for candidate in candidates:
        if (
            (candidate / "ABSO-Tray.ps1").exists()
            and (candidate / "ABSO-Tray.vbs").exists()
            and (candidate / "Install-Startup.ps1").exists()
        ):
            return candidate

    return module_dir


def deploy_tray_assets(dest_root: Path | None = None) -> Path | None:
    """Copy bundled tray assets to a durable directory beside the exe.

    A bare-exe install (friend machines: install.ps1 only ships computa.exe)
    has no tray files on disk; the frozen bundle extracts them to a transient
    ``_MEI*`` directory that vanishes after exit. Deploying them beside the
    exe keeps startup registration and tray launches pointing at paths that
    survive reboots.

    Args:
        dest_root: Override the exe-side root (tests). When None and not
            running frozen, this is a no-op returning None.

    Returns:
        The durable tray directory, or None when running from source.
    """
    import shutil

    if dest_root is None:
        if not getattr(sys, "frozen", False):
            return None
        dest_root = Path(sys.executable).resolve().parent

    source = Path(__file__).resolve().parent
    if not (source / "ABSO-Tray.ps1").exists():
        raise FileNotFoundError(f"Bundled tray assets not found at {source}")

    dest = dest_root / "abso" / "tray"
    if source == dest.resolve():
        return dest
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        source,
        dest,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    return dest


def _ensure_durable_tray_dir() -> Path:
    """Resolve a tray dir that outlives this process.

    When a bare frozen exe only has the transient one-file extraction copy
    (no durable install beside the exe), deploy the bundled assets first: a
    tray launched from — or startup registration pointing at — the ``_MEI*``
    dir breaks as soon as that dir is cleaned up.
    """
    tray_dir = get_tray_dir()
    module_dir = Path(__file__).resolve().parent
    if getattr(sys, "frozen", False) and tray_dir == module_dir:
        try:
            deployed = deploy_tray_assets()
            if deployed is not None:
                return deployed
        except Exception as e:
            print(f"Warning: couldn't deploy durable tray assets: {e}", file=sys.stderr)
    return tray_dir


def start_tray() -> None:
    """Start the computa system tray application."""
    tray_dir = _ensure_durable_tray_dir()
    native_launcher = tray_dir / "computa-tray.exe"
    vbs_path = tray_dir / "ABSO-Tray.vbs"

    if native_launcher.exists():
        # Prefer the native Win32 GUI-subsystem launcher (zero console flash, no VBScript)
        subprocess.Popen(
            [str(native_launcher)],
            cwd=str(tray_dir),
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        print("computa tray started.")
        return

    if not vbs_path.exists():
        print(f"Error: Tray launcher not found: {vbs_path}", file=sys.stderr)
        sys.exit(1)

    # Fallback: launch via wscript for hidden startup when native shim isn't built
    subprocess.Popen(
        ["wscript.exe", str(vbs_path)],
        cwd=str(tray_dir),
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
    print("computa tray started.")


def install_startup(uninstall: bool = False) -> None:
    """Install or uninstall from Windows startup."""
    tray_dir = _ensure_durable_tray_dir()
    installer = tray_dir / "Install-Startup.ps1"

    flag = "-Uninstall" if uninstall else "-Install"
    subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(installer),
            flag,
        ],
        check=True,
    )


def _contains_literal(text: str, needle: Path) -> bool:
    """Return True when text contains a path literal, case-insensitively."""
    if not text:
        return False
    return str(needle).lower() in text.lower()


def _annotate_installed_startup_status(status: dict[str, object]) -> dict[str, object]:
    """Mark startup status healthy when it points at installed tray assets."""
    primary_tray_dir = app_install_dir() / "abso" / "tray"
    legacy_tray_dir = app_data_dir() / "abso" / "tray"
    candidate_dirs = [primary_tray_dir]
    if legacy_tray_dir != primary_tray_dir:
        candidate_dirs.append(legacy_tray_dir)

    installed_tray_dir = next(
        (d for d in candidate_dirs if (d / "ABSO-StartupLaunch.ps1").exists() or (d / "ABSO-Tray.vbs").exists()),
        primary_tray_dir,
    )
    installed_launcher = installed_tray_dir / "ABSO-StartupLaunch.ps1"
    installed_vbs = installed_tray_dir / "ABSO-Tray.vbs"
    action_arguments = str(status.get("task_action_arguments") or "")
    uses_installed_launcher = any(
        (d / "ABSO-StartupLaunch.ps1").exists()
        and _contains_literal(action_arguments, d / "ABSO-StartupLaunch.ps1")
        for d in candidate_dirs
    )
    uses_installed_vbs = any(
        (d / "ABSO-Tray.vbs").exists()
        and _contains_literal(action_arguments, d / "ABSO-Tray.vbs")
        for d in candidate_dirs
    )

    enriched = dict(status)
    enriched["task_action_installed_launcher_path"] = str(installed_launcher)
    enriched["task_action_installed_vbs_path"] = str(installed_vbs)
    enriched["task_action_uses_installed_launcher"] = uses_installed_launcher
    enriched["task_action_uses_installed_vbs"] = uses_installed_vbs
    enriched["task_action_path_installed"] = bool(uses_installed_launcher or uses_installed_vbs)
    return enriched


def get_startup_status() -> dict[str, object]:
    """Get startup registration status from the installer script."""
    tray_dir = get_tray_dir()
    installer = tray_dir / "Install-Startup.ps1"

    result = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(installer),
            "-Status",
            "-Json",
        ],
        capture_output=True,
        text=True,
        check=True,
    )

    status = json.loads(result.stdout.strip() or "{}")
    if not isinstance(status, dict):
        return {}
    return _annotate_installed_startup_status(status)


def _tray_mutex_exists() -> bool:
    """Return True when the tray's single-instance mutex is currently owned."""
    if sys.platform != "win32":
        return False

    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.OpenMutexW.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        synchronize = 0x00100000
        handle = kernel32.OpenMutexW(synchronize, False, TRAY_MUTEX_NAME)
        if not handle:
            return False
        kernel32.CloseHandle(handle)
        return True
    except Exception:
        return False


def get_tray_processes() -> list[dict[str, object]]:
    """Return running PowerShell processes that host ABSO tray."""
    ps_command = (
        "Get-CimInstance Win32_Process "
        "| Where-Object { "
        "$_.ProcessId -ne $PID -and "
        "($_.Name -eq 'powershell.exe' -or $_.Name -eq 'pwsh.exe') -and "
        "$_.CommandLine -and "
        "$_.CommandLine -like '*ABSO-Tray.ps1*' -and "
        "$_.CommandLine -notlike '*Get-CimInstance Win32_Process*' "
        "} "
        "| Select-Object ProcessId, Name, CommandLine "
        "| ConvertTo-Json -Compress"
    )
    result = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            ps_command,
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    if result.returncode != 0 or not result.stdout.strip():
        return []

    payload = json.loads(result.stdout)
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        return [payload]
    return []


def _tray_runtime_snapshot() -> dict[str, object]:
    processes = get_tray_processes()
    mutex_exists = _tray_mutex_exists()
    return {
        "running": mutex_exists or bool(processes),
        "mutex_exists": mutex_exists,
        "processes": processes,
    }


def is_tray_running() -> bool:
    """Return True when at least one tray host process is detected."""
    return bool(_tray_runtime_snapshot()["running"])


def ensure_tray_running(start_if_missing: bool = False) -> dict[str, object]:
    """Check tray process and optionally start it when missing."""
    before = _tray_runtime_snapshot()
    running_before = bool(before["running"])
    started = False
    error: str | None = None

    if (not running_before) and start_if_missing:
        try:
            start_tray()
            started = True
            time.sleep(1.0)
        except Exception as e:
            error = str(e)

    after = _tray_runtime_snapshot()
    running_after = bool(after["running"])
    return {
        "running_before": running_before,
        "started": started,
        "running_after": running_after,
        "mutex_exists": after["mutex_exists"],
        "error": error,
        "processes": after["processes"] if running_after else [],
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="computa System Tray")
    parser.add_argument(
        "--install-startup",
        action="store_true",
        help="Add to Windows startup",
    )
    parser.add_argument(
        "--uninstall-startup",
        action="store_true",
        help="Remove from Windows startup",
    )
    parser.add_argument(
        "--startup-status",
        action="store_true",
        help="Show current startup registration status",
    )

    args = parser.parse_args()

    if args.install_startup:
        install_startup(uninstall=False)
    elif args.uninstall_startup:
        install_startup(uninstall=True)
    elif args.startup_status:
        print(json.dumps(get_startup_status(), indent=2))
    else:
        start_tray()
