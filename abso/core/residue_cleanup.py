"""Legacy registry residue scanner and dry-run-by-default cleaner.

Older computa/ABSO versions could leave behind stale system-wide artifacts:
- Dead ``AppCompatFlags\\Layers`` ``PROCESSORAFFINITYMASK=...`` entries
  (especially on bare executable names such as ``Overwatch.exe`` or
  ``Dolphin.exe``).
- Leaked ``IFEO\\<exe>\\PerfOptions`` priority keys for previously applied
  game profiles that were not cleaned on profile switch or restore.
- Legacy ``DisablePagingExecutive = 1`` and stale non-default
  ``Win32PrioritySeparation`` values (e.g., ``0x2A``) remaining when no
  profile requiring them is active.

This module also surfaces read-only notices for known conflicting background
daemons (e.g., ``parsecd.exe``, ``CortexLauncherService.exe``,
``RazerCortex.exe``). All cleanup functions default to ``apply=False``
(dry-run). Applying first exports every touched key to ``.reg`` files, and keeps
anything the active profile sets on purpose.
"""

from __future__ import annotations

import contextlib
import logging
import subprocess
import winreg
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

from abso.core import proc_actions
from abso.core.app_paths import app_data_dir

logger = logging.getLogger(__name__)

APPCOMPAT_LAYERS_KEY = r"Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers"
IFEO_KEY = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Image File Execution Options"
PRIORITY_CONTROL_KEY = r"SYSTEM\CurrentControlSet\Control\PriorityControl"
MEMORY_MGMT_KEY = r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management"

WINDOWS_DEFAULT_WIN32_PRIORITY = 0x02
_AFFINITY_TOKEN_PREFIX = "PROCESSORAFFINITYMASK="

# Known game executables managed by computa/ABSO profiles (built-in and
# bundled user-profile examples). Restricting IFEO cleanup to known managed
# executables guarantees third-party or OS IFEO entries are never touched.
KNOWN_MANAGED_EXECUTABLES: frozenset[str] = frozenset(
    exe.lower()
    for exe in (
        "Overwatch.exe",
        "cs2.exe",
        "Dolphin.exe",
        "Slippi Dolphin.exe",
        "WiiCompiled.exe",
        "melee_source.exe",
        "melee_port.exe",
        "Rivals2-Win64-Shipping.exe",
        "Rivals2.exe",
        "Deadlock.exe",
        "project8.exe",
        "Diablo IV.exe",
        "FortniteClient-Win64-Shipping.exe",
        "FortniteClient-Win64-Shipping_EAC.exe",
        "FortniteClient-Win64-Shipping_EAC_EOS.exe",
        "FortniteClient-Win64-Shipping_BE.exe",
        "Marvel-Win64-Shipping.exe",
        "RocketLeague.exe",
        "Ryujinx.exe",
    )
)

# Some profiles list browsers as executables. Their IFEO entries are not game residue.
_NEVER_CLEAN = frozenset(
    {"brave.exe", "chrome.exe", "firefox.exe", "msedge.exe", "msedgewebview2.exe"}
)
_COMPUTA_PERF_VALUES = ("CpuPriorityClass", "IoPriority", "PagePriority", "AbsoManaged")

CONFLICTING_BACKGROUND_DAEMONS: dict[str, str] = {
    "parsecd.exe": (
        "Parsec background daemon (can hold virtual display adapters and memory while idle)"
    ),
    "cortexlauncherservice.exe": (
        "Razer Cortex launcher service (Razer Cortex Game Booster can conflict with computa "
        "power plans and process priorities)"
    ),
    "razercortex.exe": (
        "Razer Cortex Game Booster (can override power plans and priorities managed by computa)"
    ),
}


def strip_affinity_shim_tokens(raw_value: str) -> tuple[bool, str | None]:
    """Remove ``PROCESSORAFFINITYMASK=...`` tokens from an AppCompatFlags\\Layers string.

    Returns:
        ``(changed, new_value)`` where ``new_value`` is ``None`` when the entire
        registry value should be deleted (no meaningful layer tokens remain).
    """
    tokens = [tok for tok in str(raw_value or "").split() if tok]
    kept = [tok for tok in tokens if not tok.upper().startswith(_AFFINITY_TOKEN_PREFIX)]
    if len(kept) == len(tokens):
        return False, raw_value
    meaningful = [tok for tok in kept if tok != "~"]
    if not meaningful:
        return True, None
    if kept[0] != "~":
        kept.insert(0, "~")
    return True, " ".join(kept)


def _known_managed_executables() -> frozenset[str]:
    """Return lowercase set of all known computa-managed game executables."""
    names = set(KNOWN_MANAGED_EXECUTABLES)
    try:
        from abso.profiles.catalog import get_profile_instances

        for profile in get_profile_instances().values():
            for exe in getattr(profile, "executable_hints", []) or []:
                if isinstance(exe, str) and exe.strip():
                    names.add(exe.strip().lower())
    except Exception as exc:  # noqa: BLE001 - best-effort enrichment
        logger.debug("Could not expand managed executables from catalog: %s", exc)
    return frozenset(names - _NEVER_CLEAN)


def _scan_appcompat_hive(
    hive: int,
    hive_label: str,
    *,
    apply: bool,
    keep: set[str],
    changes: list[str],
    errors: list[str],
) -> list[dict[str, Any]]:
    """Find (and optionally strip) dead PROCESSORAFFINITYMASK AppCompat entries."""
    findings: list[dict[str, Any]] = []
    access = winreg.KEY_READ | (winreg.KEY_SET_VALUE if apply else 0)
    try:
        key = winreg.OpenKey(hive, APPCOMPAT_LAYERS_KEY, 0, access)
    except FileNotFoundError:
        return findings
    except OSError as exc:
        if apply:
            errors.append(f"{hive_label} AppCompatFlags\\Layers: {exc}")
        return findings

    try:
        values: list[tuple[str, str]] = []
        idx = 0
        while True:
            try:
                name, data, _vtype = winreg.EnumValue(key, idx)
                idx += 1
                if isinstance(data, str):
                    values.append((name, data))
            except OSError:
                break

        for name, raw_value in values:
            if name.rsplit("\\", 1)[-1].lower() in keep:
                continue
            changed, cleaned = strip_affinity_shim_tokens(raw_value)
            if not changed:
                continue
            action = "delete" if cleaned is None else f"rewrite -> {cleaned}"
            findings.append(
                {
                    "hive": hive_label,
                    "name": name,
                    "current": raw_value,
                    "action": action,
                }
            )
            if apply:
                try:
                    if cleaned is None:
                        winreg.DeleteValue(key, name)
                        changes.append(f"Deleted {hive_label} AppCompat affinity shim: {name}")
                    else:
                        winreg.SetValueEx(key, name, 0, winreg.REG_SZ, cleaned)
                        changes.append(
                            f"Stripped affinity token from {hive_label} AppCompat shim: {name}"
                        )
                except OSError as exc:
                    errors.append(f"Failed cleaning {hive_label} AppCompat shim '{name}': {exc}")
    finally:
        winreg.CloseKey(key)

    return findings


def scan_or_clean_appcompat_shims(
    *,
    keep_executables: Iterable[str] = (),
    apply: bool = False,
) -> dict[str, Any]:
    """Scan (and optionally clean) dead PROCESSORAFFINITYMASK AppCompat entries."""
    changes: list[str] = []
    errors: list[str] = []
    findings: list[dict[str, Any]] = []
    keep = {exe.lower() for exe in keep_executables}
    for hive, label in (
        (winreg.HKEY_CURRENT_USER, "HKCU"),
        (winreg.HKEY_LOCAL_MACHINE, "HKLM"),
    ):
        findings.extend(
            _scan_appcompat_hive(
                hive, label, apply=apply, keep=keep, changes=changes, errors=errors
            )
        )
    return {"findings": findings, "changes": changes, "errors": errors}


def scan_or_clean_stale_ifeo(
    *,
    active_executables: Iterable[str] | None = None,
    managed_executables: Iterable[str] | None = None,
    apply: bool = False,
) -> dict[str, Any]:
    """Scan (and optionally remove) leaked IFEO\\<exe>\\PerfOptions entries."""
    active_set = {str(e).strip().lower() for e in (active_executables or ()) if str(e).strip()}
    managed_set = (
        {str(e).strip().lower() for e in managed_executables if str(e).strip()}
        if managed_executables is not None
        else set(_known_managed_executables())
    )

    findings: list[dict[str, Any]] = []
    changes: list[str] = []
    errors: list[str] = []

    try:
        ifeo = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, IFEO_KEY, 0, winreg.KEY_READ)
    except OSError as exc:
        return {"findings": [], "changes": [], "errors": [f"Could not read IFEO: {exc}"]}

    subkeys: list[str] = []
    try:
        idx = 0
        while True:
            try:
                subkeys.append(winreg.EnumKey(ifeo, idx))
                idx += 1
            except OSError:
                break
    finally:
        winreg.CloseKey(ifeo)

    for exe in subkeys:
        lowered = exe.lower()
        if lowered not in managed_set or lowered in active_set:
            continue
        perf_path = f"{IFEO_KEY}\\{exe}\\PerfOptions"
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, perf_path, 0, winreg.KEY_READ) as pkey:
                cpu_prio = _query_optional_dword(pkey, "CpuPriorityClass")
                io_prio = _query_optional_dword(pkey, "IoPriority")
        except OSError:
            continue

        findings.append(
            {
                "executable": exe,
                "cpu_priority": cpu_prio,
                "io_priority": io_prio,
            }
        )
        if apply:
            try:
                with winreg.OpenKey(
                    winreg.HKEY_LOCAL_MACHINE, perf_path, 0, winreg.KEY_SET_VALUE
                ) as pkey:
                    for value_name in _COMPUTA_PERF_VALUES:
                        with contextlib.suppress(FileNotFoundError):
                            winreg.DeleteValue(pkey, value_name)
                _delete_key_if_empty(winreg.HKEY_LOCAL_MACHINE, perf_path)
                changes.append(f"Deleted stale IFEO PerfOptions for {exe}")
                _delete_key_if_empty(winreg.HKEY_LOCAL_MACHINE, f"{IFEO_KEY}\\{exe}")
            except OSError as exc:
                errors.append(f"Failed deleting IFEO PerfOptions for {exe}: {exc}")

    return {"findings": findings, "changes": changes, "errors": errors}


def scan_or_clean_legacy_system_tweaks(
    *,
    apply: bool = False,
    reset_win32_priority: bool = False,
    keep_paging: bool = False,
    keep_win32_priority: bool = False,
) -> dict[str, Any]:
    """Check (and optionally reset) DisablePagingExecutive and Win32PrioritySeparation."""
    findings: list[dict[str, Any]] = []
    changes: list[str] = []
    errors: list[str] = []

    # 1. DisablePagingExecutive = 1 (legacy placebo tweak; Windows default is 0)
    dpe = _read_hklm_dword(MEMORY_MGMT_KEY, "DisablePagingExecutive")
    if dpe == 1 and not keep_paging:
        findings.append(
            {
                "name": "DisablePagingExecutive",
                "current": 1,
                "default": 0,
                "action": "reset to 0",
            }
        )
        if apply:
            try:
                _write_hklm_dword(MEMORY_MGMT_KEY, "DisablePagingExecutive", 0)
                changes.append("Reset DisablePagingExecutive from 1 to 0 (Windows default)")
            except OSError as exc:
                errors.append(f"Failed resetting DisablePagingExecutive: {exc}")

    # 2. Win32PrioritySeparation != 0x02 (Windows default)
    w32 = _read_hklm_dword(PRIORITY_CONTROL_KEY, "Win32PrioritySeparation")
    if w32 is not None and w32 != WINDOWS_DEFAULT_WIN32_PRIORITY and not keep_win32_priority:
        findings.append(
            {
                "name": "Win32PrioritySeparation",
                "current": f"0x{w32:02X}",
                "default": f"0x{WINDOWS_DEFAULT_WIN32_PRIORITY:02X}",
                "action": (
                    "reset to 0x02"
                    if reset_win32_priority
                    else "report only (pass --reset-scheduler to reset to 0x02)"
                ),
            }
        )
        if apply and reset_win32_priority:
            try:
                _write_hklm_dword(
                    PRIORITY_CONTROL_KEY,
                    "Win32PrioritySeparation",
                    WINDOWS_DEFAULT_WIN32_PRIORITY,
                )
                changes.append(
                    f"Reset Win32PrioritySeparation from 0x{w32:02X} to "
                    f"0x{WINDOWS_DEFAULT_WIN32_PRIORITY:02X}"
                )
            except OSError as exc:
                errors.append(f"Failed resetting Win32PrioritySeparation: {exc}")

    return {"findings": findings, "changes": changes, "errors": errors}


def scan_conflicting_background_daemons() -> list[dict[str, str]]:
    """Detect running background daemons known to conflict with gaming profiles."""
    snapshot = proc_actions.snapshot_running_processes()
    if snapshot is None:
        return []
    running = {name.lower() for _pid, _ppid, name in snapshot}
    found: list[dict[str, str]] = []
    for image, reason in sorted(CONFLICTING_BACKGROUND_DAEMONS.items()):
        if image in running:
            found.append({"process": image, "reason": reason})
    return found


def _export_registry_backup() -> Path:
    """Export every key the cleanup can touch; double-clicking a file restores it."""
    backup_root = app_data_dir() / "residue-backups"
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    folder: Path | None = None
    for suffix in range(1000):
        name = stamp if suffix == 0 else f"{stamp}_{suffix}"
        candidate = backup_root / name
        try:
            candidate.mkdir(parents=True, exist_ok=False)
            folder = candidate
            break
        except FileExistsError:
            continue
    if folder is None:
        raise FileExistsError(f"Could not allocate unique residue backup folder for {stamp}")
    for name, hive, key in (
        ("layers-user", "HKCU", APPCOMPAT_LAYERS_KEY),
        ("layers-machine", "HKLM", APPCOMPAT_LAYERS_KEY),
        ("ifeo", "HKLM", IFEO_KEY),
        ("priority-control", "HKLM", PRIORITY_CONTROL_KEY),
        ("memory-management", "HKLM", MEMORY_MGMT_KEY),
    ):
        root = winreg.HKEY_CURRENT_USER if hive == "HKCU" else winreg.HKEY_LOCAL_MACHINE
        try:
            winreg.CloseKey(winreg.OpenKey(root, key, 0, winreg.KEY_READ))
        except FileNotFoundError:
            continue
        subprocess.run(
            ["reg.exe", "export", f"{hive}\\{key}", str(folder / f"{name}.reg"), "/y"],
            check=True,
            capture_output=True,
            timeout=60,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    return folder


def run_residue_cleanup(
    *,
    apply: bool = False,
    active_profile: Any | None = None,
    reset_win32_priority: bool = False,
) -> dict[str, Any]:
    """Run all legacy residue checks and optionally apply safe cleanups.

    Raises:
        OSError, subprocess.SubprocessError: The backup failed; nothing was changed.
    """
    active_executables: list[str] = []
    affinity: dict[str, Any] = {}
    memory: dict[str, Any] = {}
    registry: dict[str, Any] = {}
    if active_profile is not None:
        active_executables = list(active_profile.executable_hints or [])
        overrides = None
        profile_id = getattr(active_profile, "profile_id", None)
        if isinstance(profile_id, str) and profile_id.strip():
            try:
                from abso.core.config import ConfigManager

                overrides = ConfigManager().get_profile_overrides(profile_id)
            except Exception as exc:
                logger.debug("Could not load abso.yaml overrides for %s: %s", profile_id, exc)

        def _effective(handler_name: str) -> dict[str, Any]:
            base = active_profile.get_settings(handler_name) or {}
            if overrides is not None:
                from abso.core.config import merge_profile_override_settings

                return merge_profile_override_settings(base, handler_name, overrides)
            return base

        affinity = _effective("CpuAffinityHandler")
        memory = _effective("MemorySettingsHandler")
        registry = _effective("RegistrySettingsHandler")

    backup = _export_registry_backup() if apply else None
    appcompat = scan_or_clean_appcompat_shims(
        keep_executables=active_executables if affinity.get("strategy") else (),
        apply=apply,
    )
    ifeo = scan_or_clean_stale_ifeo(
        active_executables=active_executables,
        apply=apply,
    )
    legacy = scan_or_clean_legacy_system_tweaks(
        apply=apply,
        reset_win32_priority=reset_win32_priority,
        keep_paging=memory.get("disable_paging_executive") == 1,
        keep_win32_priority=registry.get("win32_priority_separation") is not None,
    )
    daemons = scan_conflicting_background_daemons()

    changes = [*appcompat["changes"], *ifeo["changes"], *legacy["changes"]]
    errors = [*appcompat["errors"], *ifeo["errors"], *legacy["errors"]]

    return {
        "dry_run": not apply,
        "backup": str(backup) if backup else None,
        "appcompat_shims": appcompat["findings"],
        "stale_ifeo": ifeo["findings"],
        "legacy_tweaks": legacy["findings"],
        "background_daemons": daemons,
        "changes": changes,
        "errors": errors,
        "success": len(errors) == 0,
    }


def _query_optional_dword(key: Any, name: str) -> int | None:
    try:
        value, _ = winreg.QueryValueEx(key, name)
        return int(value)
    except (OSError, ValueError, TypeError):
        return None


def _read_hklm_dword(subkey: str, value_name: str) -> int | None:
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, subkey, 0, winreg.KEY_READ) as key:
            return _query_optional_dword(key, value_name)
    except OSError:
        return None


def _write_hklm_dword(subkey: str, value_name: str, value: int) -> None:
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, subkey, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, value_name, 0, winreg.REG_DWORD, int(value))


def _delete_key_if_empty(hive: int, subkey: str) -> None:
    with contextlib.suppress(OSError):
        with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ) as key:
            num_subkeys, num_values, _ = winreg.QueryInfoKey(key)
        if num_subkeys == 0 and num_values == 0:
            winreg.DeleteKey(hive, subkey)
