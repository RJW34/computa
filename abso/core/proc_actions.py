"""Win32 process-action primitives for the watchdog actuator (Tier B).

Priority get/set, working-set trim (EmptyWorkingSet), and working-set size
read (the watchdog "ram" metric). These are the reversible mechanisms the
:mod:`abso.core.watchdog_engine` actuator dispatches.

All ctypes calls use explicit prototypes (mandatory on 64-bit Windows so the
OpenProcess HANDLE is not truncated) and accept an injectable ``kernel32`` so
the hermetic tests never touch a real process.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import logging

logger = logging.getLogger(__name__)

# Priority classes (SetPriorityClass / GetPriorityClass).
IDLE_PRIORITY_CLASS = 0x00000040
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
NORMAL_PRIORITY_CLASS = 0x00000020
ABOVE_NORMAL_PRIORITY_CLASS = 0x00008000
HIGH_PRIORITY_CLASS = 0x00000080

# Process access rights.
PROCESS_SET_INFORMATION = 0x0200
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_SET_QUOTA = 0x0100  # required (with QUERY) for EmptyWorkingSet
TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
STILL_ACTIVE = 259


class PROCESSENTRY32W(ctypes.Structure):
    """Win32 PROCESSENTRY32W for CreateToolhelp32Snapshot process enumeration."""

    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    """Win32 PROCESS_MEMORY_COUNTERS (psapi)."""

    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


_KERNEL32: ctypes.WinDLL | None = None


def _kernel32() -> ctypes.WinDLL:
    """Cached kernel32 with explicit prototypes (avoids Win64 HANDLE truncation)."""
    global _KERNEL32
    if _KERNEL32 is None:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.CloseHandle.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.GetPriorityClass.restype = wintypes.DWORD
        k.GetPriorityClass.argtypes = [wintypes.HANDLE]
        k.SetPriorityClass.restype = wintypes.BOOL
        k.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k.K32EmptyWorkingSet.restype = wintypes.BOOL
        k.K32EmptyWorkingSet.argtypes = [wintypes.HANDLE]
        k.K32GetProcessMemoryInfo.restype = wintypes.BOOL
        k.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
        k.GetProcessTimes.restype = wintypes.BOOL
        k.GetProcessTimes.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
        ]
        k.GetExitCodeProcess.restype = wintypes.BOOL
        k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k.QueryFullProcessImageNameW.restype = wintypes.BOOL
        k.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        k.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        k.Process32FirstW.restype = wintypes.BOOL
        k.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        k.Process32NextW.restype = wintypes.BOOL
        k.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        _KERNEL32 = k
    return _KERNEL32


def get_priority_class(pid: int, *, kernel32: ctypes.WinDLL | None = None) -> int | None:
    """Return a process's priority class, or ``None`` if it can't be read."""
    k = kernel32 or _kernel32()
    handle = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        cls = k.GetPriorityClass(handle)
        return int(cls) if cls else None
    finally:
        k.CloseHandle(handle)


def set_priority_class(pid: int, priority_class: int, *, kernel32: ctypes.WinDLL | None = None) -> bool:
    """Set a process's priority class. Returns ``True`` on success."""
    k = kernel32 or _kernel32()
    handle = k.OpenProcess(PROCESS_SET_INFORMATION, False, pid)
    if not handle:
        return False
    try:
        return bool(k.SetPriorityClass(handle, priority_class))
    finally:
        k.CloseHandle(handle)


def get_working_set_mb(pid: int, *, kernel32: ctypes.WinDLL | None = None) -> float | None:
    """Return a process's working-set size in MB (the watchdog 'ram' metric)."""
    k = kernel32 or _kernel32()
    handle = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        counters = PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
        ptr = ctypes.pointer(counters)
        if not k.K32GetProcessMemoryInfo(handle, ptr, counters.cb):
            return None
        return counters.WorkingSetSize / (1024.0 * 1024.0)
    finally:
        k.CloseHandle(handle)


def trim_working_set(pid: int, *, kernel32: ctypes.WinDLL | None = None) -> bool:
    """Trim a process's working set via EmptyWorkingSet (the 'trim' action).

    One-shot and harmless: the OS re-pages the process on demand. Not tracked
    for restore (there is nothing to revert).
    """
    k = kernel32 or _kernel32()
    handle = k.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_SET_QUOTA, False, pid)
    if not handle:
        return False
    try:
        return bool(k.K32EmptyWorkingSet(handle))
    finally:
        k.CloseHandle(handle)


def get_process_creation_time(
    pid: int, *, kernel32: ctypes.WinDLL | None = None
) -> int | None:
    """Return process creation FILETIME as a 64-bit int, or ``None`` if unreadable."""
    k = kernel32 or _kernel32()
    handle = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        created = wintypes.FILETIME()
        exited = wintypes.FILETIME()
        kernel = wintypes.FILETIME()
        user = wintypes.FILETIME()
        if not k.GetProcessTimes(
            handle,
            ctypes.byref(created),
            ctypes.byref(exited),
            ctypes.byref(kernel),
            ctypes.byref(user),
        ):
            return None
        return (int(created.dwHighDateTime) << 32) | int(created.dwLowDateTime)
    finally:
        k.CloseHandle(handle)


def get_process_image_path(
    pid: int, *, kernel32: ctypes.WinDLL | None = None
) -> str | None:
    """Return the full path of a process's executable, or None if it cannot be read."""
    k = kernel32 or _kernel32()
    handle = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        buf_size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(buf_size.value)
        if not k.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_size)):
            return None
        return buf.value or None
    finally:
        k.CloseHandle(handle)


def get_process_image_name(
    pid: int, *, kernel32: ctypes.WinDLL | None = None
) -> str | None:
    """Return full executable basename (not 14-char kernel-truncated) via Win32."""
    full_path = get_process_image_path(pid, kernel32=kernel32)
    if not full_path:
        return None
    return full_path.rsplit("\\", 1)[-1].rsplit("/", 1)[-1]


def is_process_alive(
    pid: int,
    *,
    expected_creation_time: int | None = None,
    kernel32: ctypes.WinDLL | None = None,
) -> bool:
    """Return True if *pid* is running (and matches *expected_creation_time* if given).

    Uses ``PROCESS_QUERY_LIMITED_INFORMATION`` (0x1000) so anti-cheat drivers
    that strip full ``PROCESS_QUERY_INFORMATION`` (0x0400) do not falsely
    report a running game as exited.
    """
    k = kernel32 or _kernel32()
    handle = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False
    try:
        exit_code = wintypes.DWORD(0)
        if not k.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return False
        if int(exit_code.value) != STILL_ACTIVE:
            return False
        if expected_creation_time is not None:
            created = wintypes.FILETIME()
            exited = wintypes.FILETIME()
            kernel = wintypes.FILETIME()
            user = wintypes.FILETIME()
            if k.GetProcessTimes(
                handle,
                ctypes.byref(created),
                ctypes.byref(exited),
                ctypes.byref(kernel),
                ctypes.byref(user),
            ):
                actual = (int(created.dwHighDateTime) << 32) | int(created.dwLowDateTime)
                if actual != expected_creation_time:
                    return False
        return True
    finally:
        k.CloseHandle(handle)


def snapshot_running_processes(
    *, kernel32: ctypes.WinDLL | None = None
) -> list[tuple[int, int, str]] | None:
    """Return ``[(pid, ppid, exe_name), ...]`` via CreateToolhelp32Snapshot, or ``None`` on error."""
    try:
        k = kernel32 or _kernel32()
    except Exception:  # noqa: BLE001 - non-Windows or DLL error
        return None

    snap = k.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return None

    results: list[tuple[int, int, str]] = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if not k.Process32FirstW(snap, ctypes.byref(entry)):
            return results
        while True:
            name = str(entry.szExeFile)
            if name:
                results.append((int(entry.th32ProcessID), int(entry.th32ParentProcessID), name))
            if not k.Process32NextW(snap, ctypes.byref(entry)):
                break
        return results
    except Exception:  # noqa: BLE001
        return None
    finally:
        k.CloseHandle(snap)
