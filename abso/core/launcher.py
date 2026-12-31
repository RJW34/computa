"""Launch orchestration for profile-driven game sessions."""

from __future__ import annotations

import ctypes
import logging
import subprocess
import sys
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from abso.core.backup import BackupManager
from abso.core.exceptions import LaunchTargetNotFoundError, ProfileLaunchError
from abso.core.game_detector import (
    InstalledGame,
    detect_installed_games,
)
from abso.core.transaction import ProfileTransactionManager, TransactionResult
from abso.profiles.catalog import get_profile_instances, resolve_profile_id

logger = logging.getLogger(__name__)


class _Win32ProcessAdapter:
    """Minimal Popen-like adapter wrapping a Win32 process handle."""

    def __init__(self, handle: int, pid: int) -> None:
        self._handle = handle
        self.pid = pid

    def wait(self) -> int:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        infinite = 0xFFFFFFFF
        try:
            kernel32.WaitForSingleObject(self._handle, infinite)
            code = wintypes.DWORD(0)
            if kernel32.GetExitCodeProcess(self._handle, ctypes.byref(code)):
                return int(code.value)
            return 0
        finally:
            if self._handle:
                kernel32.CloseHandle(self._handle)
                self._handle = 0

    def __del__(self) -> None:
        if getattr(self, "_handle", 0):
            try:
                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
                kernel32.CloseHandle.restype = wintypes.BOOL
                kernel32.CloseHandle(self._handle)
            except Exception:
                pass
            self._handle = 0


class _STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD),
        ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD),
        ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD),
        ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.POINTER(ctypes.c_byte)),
        ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
    ]


class _PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE),
        ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD),
        ("dwThreadId", wintypes.DWORD),
    ]


def _spawn_process_de_elevated_if_admin(args: list[str], *, cwd: str) -> Any:
    """Spawn *args* at standard medium integrity when computa itself is elevated.

    Prevents launched games, mods, and overlays from inheriting Administrator
    privileges (and avoids breaking Discord/OBS capture from medium-integrity apps).
    Falls back cleanly to ``subprocess.Popen`` if non-admin or if the desktop shell
    token cannot be duplicated (e.g. headless CI session).
    """
    if sys.platform != "win32":
        return subprocess.Popen(args, cwd=cwd)

    try:
        from abso.utils.admin import is_admin

        if not is_admin():
            return subprocess.Popen(args, cwd=cwd)
    except Exception:
        return subprocess.Popen(args, cwd=cwd)

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

    user32.GetShellWindow.argtypes = []
    user32.GetShellWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD

    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    advapi32.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    advapi32.DuplicateTokenEx.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    advapi32.DuplicateTokenEx.restype = wintypes.BOOL
    advapi32.CreateProcessWithTokenW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPCWSTR,
        wintypes.LPWSTR,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.LPCWSTR,
        ctypes.POINTER(_STARTUPINFOW),
        ctypes.POINTER(_PROCESS_INFORMATION),
    ]
    advapi32.CreateProcessWithTokenW.restype = wintypes.BOOL

    shell_hwnd = user32.GetShellWindow()
    if not shell_hwnd:
        return subprocess.Popen(args, cwd=cwd)

    shell_pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(shell_hwnd, ctypes.byref(shell_pid))
    if not shell_pid.value:
        return subprocess.Popen(args, cwd=cwd)

    shell_proc = kernel32.OpenProcess(0x0400, False, shell_pid.value)  # PROCESS_QUERY_INFORMATION
    if not shell_proc:
        return subprocess.Popen(args, cwd=cwd)

    shell_token = wintypes.HANDLE()
    dup_token = wintypes.HANDLE()
    try:
        # TOKEN_DUPLICATE | TOKEN_QUERY
        if not advapi32.OpenProcessToken(shell_proc, 0x0002 | 0x0008, ctypes.byref(shell_token)):
            return subprocess.Popen(args, cwd=cwd)

        # TOKEN_ALL_ACCESS_ASSIGN = TOKEN_ASSIGN_PRIMARY|TOKEN_DUPLICATE|TOKEN_QUERY|TOKEN_ADJUST_DEFAULT|TOKEN_ADJUST_SESSIONID
        desired_access = 0x0001 | 0x0002 | 0x0008 | 0x0080 | 0x0100
        # SecurityImpersonation=2, TokenPrimary=1
        if not advapi32.DuplicateTokenEx(
            shell_token, desired_access, None, 2, 1, ctypes.byref(dup_token)
        ):
            return subprocess.Popen(args, cwd=cwd)

        cmdline = subprocess.list2cmdline(args)
        cmdline_buf = ctypes.create_unicode_buffer(cmdline)
        si = _STARTUPINFOW()
        si.cb = ctypes.sizeof(_STARTUPINFOW)
        pi = _PROCESS_INFORMATION()
        # LOGON_WITH_PROFILE = 0x00000001
        ok = advapi32.CreateProcessWithTokenW(
            dup_token,
            0x00000001,
            args[0],
            cmdline_buf,
            0,
            None,
            cwd,
            ctypes.byref(si),
            ctypes.byref(pi),
        )
        if not ok:
            logger.debug(
                "CreateProcessWithTokenW failed (winerr=%d); falling back to subprocess.Popen",
                ctypes.get_last_error(),
            )
            return subprocess.Popen(args, cwd=cwd)

        if pi.hThread:
            kernel32.CloseHandle(pi.hThread)
        return _Win32ProcessAdapter(int(pi.hProcess), int(pi.dwProcessId))
    finally:
        if dup_token.value:
            kernel32.CloseHandle(dup_token)
        if shell_token.value:
            kernel32.CloseHandle(shell_token)
        kernel32.CloseHandle(shell_proc)


@dataclass
class LaunchTarget:
    """Resolved executable target for a profile launch."""

    profile_id: str
    game_name: str | None
    platform: str | None
    executable_name: str
    executable_path: Path
    source: str
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "game_name": self.game_name,
            "platform": self.platform,
            "executable_name": self.executable_name,
            "executable_path": str(self.executable_path),
            "source": self.source,
            "warnings": list(self.warnings),
        }


@dataclass
class LaunchResult:
    """Lifecycle result for apply -> launch -> optional restore."""

    success: bool
    profile_id: str
    transaction: TransactionResult
    requested_profile_id: str | None = None
    fallback_chain: list[dict[str, str]] = field(default_factory=list)
    target: LaunchTarget | None = None
    launched: bool = False
    process_id: int | None = None
    wait_requested: bool = True
    exit_code: int | None = None
    restore_attempted: bool = False
    restored: bool = False
    restore_backup_id: str | None = None
    restore_error: str | None = None
    error: str | None = None
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "profile_id": self.profile_id,
            "requested_profile_id": self.requested_profile_id,
            "fallback_applied": bool(self.fallback_chain),
            "fallback_chain": list(self.fallback_chain),
            "launched": self.launched,
            "process_id": self.process_id,
            "wait_requested": self.wait_requested,
            "exit_code": self.exit_code,
            "restore_attempted": self.restore_attempted,
            "restored": self.restored,
            "restore_backup_id": self.restore_backup_id,
            "restore_error": self.restore_error,
            "error": self.error,
            "warnings": list(self.warnings),
            "target": self.target.to_dict() if self.target else None,
            "transaction": self.transaction.to_dict(),
        }


def _find_executable_path(install_path: Path, executable_name: str) -> Path | None:
    """Resolve an executable within an install root."""
    direct = install_path / executable_name
    if direct.exists():
        return direct

    try:
        matches = sorted(
            (path for path in install_path.rglob(executable_name) if path.is_file()),
            key=lambda p: (len(p.parts), str(p).lower()),
        )
    except OSError:
        return None

    return matches[0] if matches else None


def ensure_direct_launch_supported(profile_id: str) -> None:
    """Reject unsupported launcher/lifetime routing before any profile write."""
    canonical = resolve_profile_id(profile_id) or profile_id
    profile = get_profile_instances().get(canonical)
    reason = getattr(profile, "external_launch_required_reason", None)
    if isinstance(reason, str) and reason.strip():
        raise ProfileLaunchError(
            "This profile requires an external game launcher",
            details=(
                f"{reason.strip()} Apply settings separately with 'computa apply {canonical}', "
                "then start the game through its platform client."
            ),
        )


def resolve_launch_target(
    profile_id: str,
    launch_path: Path | None = None,
    detected_games: list[InstalledGame] | None = None,
) -> LaunchTarget:
    """Resolve the launchable executable for a profile."""
    canonical_profile_id = resolve_profile_id(profile_id) or profile_id
    ensure_direct_launch_supported(canonical_profile_id)
    if launch_path:
        candidate = launch_path.expanduser()
        if not candidate.exists() or not candidate.is_file():
            raise LaunchTargetNotFoundError(
                "Launch path does not exist",
                details=str(candidate),
            )
        return LaunchTarget(
            profile_id=canonical_profile_id,
            game_name=None,
            platform="manual",
            executable_name=candidate.name,
            executable_path=candidate,
            source="manual_path",
        )

    profiles = get_profile_instances()
    profile = profiles.get(canonical_profile_id)
    if profile is None:
        raise LaunchTargetNotFoundError(
            "Profile has no launch metadata",
            details=canonical_profile_id,
        )

    games = detected_games if detected_games is not None else detect_installed_games()
    hint_names = {hint.lower() for hint in (profile.executable_hints or ())}
    candidates = [
        game
        for game in games
        if (game.executable and game.executable.lower() in hint_names)
        or game.profile_match == canonical_profile_id
    ]

    if not candidates:
        hints = ", ".join(profile.executable_hints) or "(none)"
        raise LaunchTargetNotFoundError(
            "No installed game matched this profile",
            details=f"profile={canonical_profile_id}, executable_hints={hints}",
        )

    warnings: list[str] = []
    if len(candidates) > 1:
        warnings.append(
            f"Multiple installs matched '{canonical_profile_id}'. Using the first resolvable executable."
        )

    preferred_order = {
        exe.lower(): index
        for index, exe in enumerate(profile.executable_hints)
    }
    platform_priority = {
        "standalone": 0,
        "battle_net": 1,
        "steam": 2,
        "epic": 3,
    }
    ordered_candidates = sorted(
        candidates,
        key=lambda game: (
            preferred_order.get(game.executable.lower(), len(preferred_order)),
            platform_priority.get(game.platform, 99),
            str(game.install_path).lower(),
        ),
    )

    for game in ordered_candidates:
        executable_path = _find_executable_path(game.install_path, game.executable)
        if executable_path is None:
            continue

        return LaunchTarget(
            profile_id=canonical_profile_id,
            game_name=game.name,
            platform=game.platform,
            executable_name=game.executable,
            executable_path=executable_path,
            source="game_detector",
            warnings=warnings,
        )

    install_roots = ", ".join(str(game.install_path) for game in ordered_candidates)
    raise LaunchTargetNotFoundError(
        "Game install detected but executable path could not be resolved",
        details=install_roots,
    )


def launch_profile(
    profile_id: str,
    backup_dir: Path,
    *,
    create_backup: bool = True,
    wait: bool = True,
    restore_on_exit: bool = False,
    launch_path: Path | None = None,
    launch_args: list[str] | None = None,
    transaction_manager: ProfileTransactionManager | None = None,
    popen_factory: Callable[..., subprocess.Popen[Any]] = subprocess.Popen,
) -> LaunchResult:
    """Apply profile, launch target executable, and optionally restore on exit."""
    requested_profile_id = resolve_profile_id(profile_id) or profile_id
    ensure_direct_launch_supported(requested_profile_id)
    if restore_on_exit and not wait:
        raise ProfileLaunchError(
            "restore_on_exit requires wait=True",
            details="Use the default wait behavior or disable restore_on_exit.",
        )
    if restore_on_exit and not create_backup:
        raise ProfileLaunchError(
            "restore_on_exit requires backups",
            details="Remove --no-backup or disable restore_on_exit.",
        )

    # Resolve the launch target BEFORE applying any profile mutations so an
    # uninstalled game or invalid --launch-path fails cleanly without modifying
    # system settings.
    target = resolve_launch_target(profile_id=requested_profile_id, launch_path=launch_path)

    tx_manager = transaction_manager or ProfileTransactionManager(backup_dir)
    tx = tx_manager.execute(profile_id=requested_profile_id, create_backup=create_backup)
    actual_profile_id = tx.profile_id or requested_profile_id
    raw_fallback_chain = getattr(tx, "fallback_chain", None)
    fallback_chain = raw_fallback_chain if isinstance(raw_fallback_chain, list) else []
    result = LaunchResult(
        success=False,
        profile_id=actual_profile_id,
        requested_profile_id=requested_profile_id,
        fallback_chain=fallback_chain,
        transaction=tx,
        wait_requested=wait,
    )

    if not tx.success or tx.apply_result is None or not tx.apply_result.success:
        result.error = tx.error or "Profile apply failed before launch without a detailed error"
        return result

    if actual_profile_id != requested_profile_id:
        try:
            target = resolve_launch_target(profile_id=actual_profile_id, launch_path=launch_path)
        except (LaunchTargetNotFoundError, ProfileLaunchError) as e:
            result.error = str(e)
            if restore_on_exit and tx.backup_id:
                _restore_launch_backup(result, backup_dir, tx.backup_id)
            return result

    result.target = target
    result.warnings.extend(target.warnings)

    args = [str(target.executable_path), *(launch_args or [])]
    try:
        if popen_factory is subprocess.Popen:
            process = _spawn_process_de_elevated_if_admin(
                args,
                cwd=str(target.executable_path.parent),
            )
        else:
            process = popen_factory(
                args,
                cwd=str(target.executable_path.parent),
            )
    except OSError as e:
        result.error = f"Launch failed: {e}"
        if restore_on_exit and tx.backup_id:
            _restore_launch_backup(result, backup_dir, tx.backup_id)
        return result

    result.launched = True
    result.process_id = process.pid
    result.success = True

    if not wait:
        return result

    try:
        result.exit_code = process.wait()
    except Exception as e:  # pragma: no cover - defensive wait handling
        result.error = f"Failed while waiting for process exit: {e}"
        result.success = False
        return result

    if restore_on_exit and tx.backup_id:
        _restore_launch_backup(result, backup_dir, tx.backup_id)

    if restore_on_exit and not result.restored:
        result.success = False
    elif result.exit_code not in (None, 0):
        result.warnings.append(f"Process exited with code {result.exit_code}.")

    return result


def launch_profile_without_apply(
    profile_id: str,
    *,
    wait: bool = True,
    launch_path: Path | None = None,
    launch_args: list[str] | None = None,
    popen_factory: Callable[..., subprocess.Popen[Any]] = subprocess.Popen,
) -> LaunchResult:
    """Launch a profile target when live verification already proved it active."""
    profile_id = resolve_profile_id(profile_id) or profile_id
    ensure_direct_launch_supported(profile_id)
    tx = TransactionResult(
        success=True,
        profile_id=profile_id,
        requested_profile_id=profile_id,
        state="skipped_apply",
    )
    tx.add_checkpoint(
        "apply",
        "skipped",
        "Profile already verified active; launch skipped redundant apply.",
    )
    result = LaunchResult(
        success=False,
        profile_id=profile_id,
        requested_profile_id=profile_id,
        transaction=tx,
        wait_requested=wait,
    )

    try:
        target = resolve_launch_target(profile_id=profile_id, launch_path=launch_path)
    except (LaunchTargetNotFoundError, ProfileLaunchError) as e:
        result.error = str(e)
        return result

    result.target = target
    result.warnings.extend(target.warnings)

    args = [str(target.executable_path), *(launch_args or [])]
    try:
        if popen_factory is subprocess.Popen:
            process = _spawn_process_de_elevated_if_admin(
                args,
                cwd=str(target.executable_path.parent),
            )
        else:
            process = popen_factory(
                args,
                cwd=str(target.executable_path.parent),
            )
    except OSError as e:
        result.error = f"Launch failed: {e}"
        return result

    result.launched = True
    result.process_id = process.pid
    result.success = True

    if not wait:
        return result

    try:
        result.exit_code = process.wait()
    except Exception as e:  # pragma: no cover - defensive wait handling
        result.error = f"Failed while waiting for process exit: {e}"
        result.success = False
        return result

    if result.exit_code not in (None, 0):
        result.warnings.append(f"Process exited with code {result.exit_code}.")

    return result


def _restore_launch_backup(result: LaunchResult, backup_dir: Path, backup_id: str) -> None:
    """Restore baseline backup after a launched session exits."""
    result.restore_attempted = True
    result.restore_backup_id = backup_id

    try:
        restore_summary = BackupManager(backup_dir).restore_backup(backup_id)
        incomplete = restore_summary.failed_components + restore_summary.skipped_components
        blocking = [item["handler"] for item in incomplete if item.get("blocking", True)]
        if blocking:
            result.restore_error = f"Restore incomplete for handlers: {', '.join(blocking)}"
            return
        # Handlers with no automatic restore (NVIDIA driver settings on every
        # NVIDIA machine) are always skipped. Treating that as failure made
        # restore-on-exit unable to succeed and left the profile marked active.
        result.restored = True
        if incomplete:
            result.warnings.append(
                "Restored, except settings computa cannot restore automatically: "
                + ", ".join(item["handler"] for item in incomplete)
            )
    except Exception as e:
        result.restore_error = str(e)
