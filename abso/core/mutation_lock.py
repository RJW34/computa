"""Cross-process Windows named mutex for serializing mutating computa operations."""

from __future__ import annotations

import contextlib
import ctypes
import logging
import sys
from collections.abc import Iterator
from ctypes import wintypes

logger = logging.getLogger(__name__)

_WAIT_OBJECT_0 = 0x00000000
_WAIT_ABANDONED = 0x00000080
_WAIT_TIMEOUT = 0x00000102
_ERROR_ACCESS_DENIED = 5

DEFAULT_MUTEX_NAME = r"Global\ComputaMutateLock"
LOCAL_FALLBACK_MUTEX_NAME = r"Local\ComputaMutateLock"


class MutationLockError(RuntimeError):
    """Raised when another computa process holds the mutation lock."""


@contextlib.contextmanager
def acquire_mutation_lock(
    timeout_seconds: float = 30.0,
    *,
    mutex_name: str = DEFAULT_MUTEX_NAME,
) -> Iterator[None]:
    """Serialize mutating computa CLI/tray/GUI operations across processes.

    Uses a Windows named mutex so concurrent `apply`, `restore`, `reapply`,
    `apply-pending`, `repair-game-mode`, `debloat`, and `uninstall` calls
    cannot interleave registry/display mutations or corrupt `.abso_state.json`.
    """
    if sys.platform != "win32":
        yield
        return

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.ReleaseMutex.argtypes = [wintypes.HANDLE]
    kernel32.ReleaseMutex.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    handle = kernel32.CreateMutexW(None, False, mutex_name)
    if not handle:
        err = ctypes.get_last_error()
        if err == _ERROR_ACCESS_DENIED and mutex_name == DEFAULT_MUTEX_NAME:
            handle = kernel32.CreateMutexW(None, False, LOCAL_FALLBACK_MUTEX_NAME)
        if not handle:
            logger.warning("Could not create mutation mutex %s (winerr=%s); proceeding unlocked", mutex_name, err)
            yield
            return

    acquired = False
    try:
        timeout_ms = max(0, int(timeout_seconds * 1000))
        wait_res = kernel32.WaitForSingleObject(handle, timeout_ms)
        if wait_res in (_WAIT_OBJECT_0, _WAIT_ABANDONED):
            acquired = True
            if wait_res == _WAIT_ABANDONED:
                logger.warning("Acquired abandoned mutation mutex %s from a crashed process", mutex_name)
            yield
        elif wait_res == _WAIT_TIMEOUT:
            raise MutationLockError(
                "Another computa operation is already in progress. Wait for it to finish and try again."
            )
        else:
            raise MutationLockError(
                f"Failed to acquire computa mutation lock (wait status 0x{wait_res:08X})."
            )
    finally:
        if acquired:
            kernel32.ReleaseMutex(handle)
        kernel32.CloseHandle(handle)
