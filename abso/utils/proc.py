"""Subprocess helpers for windowless child execution on Windows.

When ABSO runs as a windowless process (the frozen GUI executable, or a backend
spawned hidden by the PowerShell tray), shelling out to ``tasklist`` /
``taskkill`` / ``powercfg`` / ``powershell`` makes a console window flash for
each call. Passing ``CREATE_NO_WINDOW`` suppresses that flash. On non-Windows
platforms the flag does not exist, so the helper returns 0 (a no-op).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

# Fall back to the documented constant value if the attribute is missing
# (e.g. on a non-Windows host running the test suite).
CREATE_NO_WINDOW: int = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def no_window_creationflags() -> int:
    """Return ``CREATE_NO_WINDOW`` on Windows, ``0`` elsewhere."""
    return CREATE_NO_WINDOW if sys.platform == "win32" else 0


def is_elevated_frozen_runtime() -> bool:
    """Return True when running elevated in a frozen/installed build."""
    if sys.platform != "win32":
        return False
    frozen_or_installed = bool(getattr(sys, "frozen", False))
    if not frozen_or_installed:
        try:
            from abso.core.updater import is_installed_runtime

            frozen_or_installed = bool(is_installed_runtime())
        except Exception:
            frozen_or_installed = False
    if not frozen_or_installed:
        return False
    try:
        from abso.utils.admin import is_admin

        return bool(is_admin())
    except Exception:
        return True


def resolve_nvidia_smi_path() -> str | None:
    """Resolve ``nvidia-smi.exe`` from trusted system directories first.

    Avoids executing a spoofed ``nvidia-smi.exe`` from CWD or user-writable
    PATH entries when running elevated in a frozen/installed runtime.
    """
    if sys.platform == "win32":
        candidates = []
        sys_root = os.environ.get("SYSTEMROOT")
        if sys_root:
            candidates.append(Path(sys_root) / "System32" / "nvidia-smi.exe")
        prog_files = os.environ.get("PROGRAMFILES")
        if prog_files:
            candidates.append(
                Path(prog_files) / "NVIDIA Corporation" / "NVSMI" / "nvidia-smi.exe"
            )
        for candidate in candidates:
            if candidate.is_file():
                return str(candidate)
        if is_elevated_frozen_runtime():
            return None
    return "nvidia-smi"
