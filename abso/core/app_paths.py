"""Shared application install and data paths."""

from __future__ import annotations

import os
from pathlib import Path

APP_DIR_NAME = "AdaptiveBattleStationOptimizer"
INSTALL_DIR_NAME = "computa"
STATE_FILE_NAME = ".abso_state.json"


def local_appdata_root(local_appdata: str | Path | None = None) -> Path:
    """Return the Windows LocalAppData root, honoring redirected environments."""
    if local_appdata is None:
        local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        return Path(local_appdata)
    return Path.home() / "AppData" / "Local"


def program_files_root(program_files: str | Path | None = None) -> Path:
    """Return the Windows Program Files root, honoring redirected environments."""
    if program_files is None:
        program_files = os.environ.get("PROGRAMFILES")
    if program_files:
        return Path(program_files)
    return Path(r"C:\Program Files")


def app_data_dir(
    *,
    create: bool = False,
    local_appdata: str | Path | None = None,
) -> Path:
    """Return computa's mutable user app-data directory (config, state, backups, reports)."""
    path = local_appdata_root(local_appdata) / APP_DIR_NAME
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def app_install_dir(
    *,
    create: bool = False,
    program_files: str | Path | None = None,
    local_appdata: str | Path | None = None,
    prefer_existing_legacy: bool = True,
) -> Path:
    """Return computa's binary/script install directory.

    Defaults to the elevated machine install root (``%ProgramFiles%\\computa``)
    so scheduled-task elevated tray scripts and ``computa.exe`` sit under
    Admin-only ACLs. When ``prefer_existing_legacy=True`` and the elevated root
    has not been populated yet, an existing legacy install under
    ``%LOCALAPPDATA%\\AdaptiveBattleStationOptimizer`` is returned for smooth
    migration and local dev compatibility.
    """
    primary = program_files_root(program_files) / INSTALL_DIR_NAME
    if prefer_existing_legacy and not (primary / "computa.exe").exists():
        legacy = app_data_dir(local_appdata=local_appdata)
        if (legacy / "computa.exe").exists():
            return legacy
    if create:
        primary.mkdir(parents=True, exist_ok=True)
    return primary


def app_state_file(*, local_appdata: str | Path | None = None) -> Path:
    """Return computa's installed active-profile state file."""
    return app_data_dir(local_appdata=local_appdata) / STATE_FILE_NAME
