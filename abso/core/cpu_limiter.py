"""Reversible CPU limiter via hard-affinity shrink (Tier B scaffold, default OFF).

The one Process Lasso mechanism ABSO genuinely lacks: cap a runaway-but-wanted
background process by temporarily shrinking its HARD affinity mask to a small
core subset while it misbehaves, then restoring the original mask on
release/exit. The state is ephemeral (the OS drops affinity at process exit), so
there is nothing to persist.

Hard affinity is REQUIRED here -- ``SetProcessAffinityMask``, not CPU Sets. CPU
Sets are only a scheduler hint and would silently fail to cap CPU.

ONLINE SAFETY: mid-match affinity mutation is exactly the timing nondeterminism
RollbackGuard exists to prevent, and is higher anti-cheat risk than launch-time
IFEO. The limiter therefore MUST stay disabled for online profiles and must
never act on the game / foreground / anti-cheat PIDs. Those gates live with the
caller (tray/governor); this module is the dormant primitive. Default OFF.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import logging
from collections.abc import Callable

logger = logging.getLogger(__name__)

PROCESS_SET_INFORMATION = 0x0200
PROCESS_QUERY_INFORMATION = 0x0400


def shrink_mask(
    system_mask: int,
    keep_cores: int,
    *,
    preferred_mask: int | None = None,
) -> int:
    """Return an affinity mask of ``keep_cores`` background-safe logical processors.

    Returns 0 (a no-op signal) when the request is degenerate. When
    ``preferred_mask`` is supplied (for example E-cores on Intel Hybrid or
    non-V-Cache CCD1 on Ryzen X3D), bits from ``system_mask & preferred_mask``
    are chosen first. Otherwise the *highest-indexed* set bits of
    ``system_mask`` are chosen so throttled background apps stay off Core 0 /
    P-cores / V-Cache CCD0 where Windows DPCs and games run.
    """
    if keep_cores <= 0 or system_mask == 0:
        return 0
    result = 0
    taken = 0

    def _take_highest(pool: int) -> None:
        nonlocal result, taken
        for bit in range(63, -1, -1):
            if taken >= keep_cores:
                break
            candidate = 1 << bit
            if (pool & candidate) and not (result & candidate):
                result |= candidate
                taken += 1

    if preferred_mask:
        _take_highest(system_mask & preferred_mask)
    if taken < keep_cores:
        _take_highest(system_mask)
    return result


def _detect_background_core_mask() -> int | None:
    """Best-effort topology mask for E-cores / non-V-Cache CCD1."""
    try:
        from abso.core.cpu_sets import classify_partition, get_system_cpu_sets

        entries = get_system_cpu_sets()
        if not entries:
            return None
        partition = classify_partition(entries)
        if not partition.background_ids:
            return None
        id_to_logical = {entry.id: entry.logical_index for entry in entries}
        mask = 0
        for cpu_set_id in partition.background_ids:
            logical_idx = id_to_logical.get(cpu_set_id)
            if logical_idx is not None and 0 <= logical_idx < 64:
                mask |= 1 << logical_idx
        return mask or None
    except Exception:  # noqa: BLE001 - fall back to highest-indexed bits
        return None


_KERNEL32: ctypes.WinDLL | None = None


def _kernel32() -> ctypes.WinDLL:
    """Cached kernel32 with explicit prototypes.

    Setting ``restype``/``argtypes`` is mandatory on 64-bit Windows: the ctypes
    default ``c_int`` return would truncate the 64-bit HANDLE from OpenProcess,
    and DWORD_PTR affinity masks must be passed as ``c_size_t``.
    """
    global _KERNEL32
    if _KERNEL32 is None:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.CloseHandle.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.GetProcessAffinityMask.restype = wintypes.BOOL
        k.GetProcessAffinityMask.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(ctypes.c_size_t),
            ctypes.POINTER(ctypes.c_size_t),
        ]
        k.SetProcessAffinityMask.restype = wintypes.BOOL
        k.SetProcessAffinityMask.argtypes = [wintypes.HANDLE, ctypes.c_size_t]
        _KERNEL32 = k
    return _KERNEL32


def get_process_affinity(
    pid: int, *, kernel32: ctypes.WinDLL | None = None
) -> tuple[int, int] | None:
    """Return ``(process_mask, system_mask)`` for a process, or ``None``."""
    k = kernel32 or _kernel32()
    handle = k.OpenProcess(PROCESS_QUERY_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        proc_mask = ctypes.c_size_t(0)
        sys_mask = ctypes.c_size_t(0)
        ok = k.GetProcessAffinityMask(handle, ctypes.byref(proc_mask), ctypes.byref(sys_mask))
        if not ok:
            return None
        return proc_mask.value, sys_mask.value
    finally:
        k.CloseHandle(handle)


def set_process_affinity(pid: int, mask: int, *, kernel32: ctypes.WinDLL | None = None) -> bool:
    """Set a process's hard affinity mask. Returns ``True`` on success."""
    k = kernel32 or _kernel32()
    handle = k.OpenProcess(PROCESS_SET_INFORMATION, False, pid)
    if not handle:
        return False
    try:
        return bool(k.SetProcessAffinityMask(handle, ctypes.c_size_t(mask)))
    finally:
        k.CloseHandle(handle)


class CpuLimiter:
    """Tracks original affinity masks so a throttle can be cleanly reverted.

    Dependencies are injected so the snapshot/restore bookkeeping is fully
    unit-testable without touching real processes.
    """

    def __init__(
        self,
        keep_cores: int = 4,
        *,
        getter: Callable[[int], tuple[int, int] | None] | None = None,
        setter: Callable[[int, int], bool] | None = None,
        preferred_mask: int | None = None,
        creation_time_getter: Callable[[int], int | None] | None = None,
    ) -> None:
        self._keep_cores = keep_cores
        using_real_win32 = getter is None and setter is None
        self._getter = getter or get_process_affinity
        self._setter = setter or set_process_affinity
        if preferred_mask is not None:
            self._preferred_mask: int | None = preferred_mask
        elif using_real_win32:
            self._preferred_mask = _detect_background_core_mask()
        else:
            self._preferred_mask = None
        if creation_time_getter is not None:
            self._get_creation_time: Callable[[int], int | None] | None = creation_time_getter
        elif using_real_win32:
            from abso.core.proc_actions import get_process_creation_time

            self._get_creation_time = get_process_creation_time
        else:
            self._get_creation_time = None
        self._original: dict[int, tuple[int, int | None]] = {}

    def limit(self, pid: int) -> bool:
        """Shrink ``pid`` to ``keep_cores``; snapshot its original mask first.

        No-ops (returns ``False``) when the process cannot be read, the shrink
        is degenerate, or the target already equals the current mask.
        """
        masks = self._getter(pid)
        if masks is None:
            return False
        proc_mask, sys_mask = masks
        target = shrink_mask(
            sys_mask, self._keep_cores, preferred_mask=self._preferred_mask
        )
        if target == 0 or target == proc_mask:
            return False
        ctime = self._get_creation_time(pid) if self._get_creation_time is not None else None
        if self._setter(pid, target):
            self._original.setdefault(pid, (proc_mask, ctime))
            return True
        return False

    def restore(self, pid: int) -> bool:
        """Restore a previously-limited process's original affinity mask.

        Verifies the process creation time when captured so PID reuse never
        mutates an unrelated newly-spawned process.
        """
        saved = self._original.pop(pid, None)
        if saved is None:
            return False
        original, saved_ctime = saved
        if saved_ctime is not None and self._get_creation_time is not None:
            current_ctime = self._get_creation_time(pid)
            if current_ctime != saved_ctime:
                logger.debug(
                    "CpuLimiter: skipping restore for pid %d (exited or PID reused)",
                    pid,
                )
                return False
        return self._setter(pid, original)

    def restore_all(self) -> None:
        """Restore every process this limiter throttled."""
        for pid in list(self._original):
            self.restore(pid)

    @property
    def limited_pids(self) -> frozenset[int]:
        return frozenset(self._original)


def cpu_limiter_enabled() -> bool:
    """Return ``True`` if the CPU limiter is opted in via ``abso.yaml``."""
    try:
        from abso.core.config import get_config

        return bool(get_config().cpu_limiter.enabled)
    except Exception as exc:
        logger.debug("cpu_limiter config unavailable: %s", exc)
        return False
