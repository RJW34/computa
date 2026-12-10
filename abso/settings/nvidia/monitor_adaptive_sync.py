"""Monitor Adaptive Sync control via DDC/CI.

Toggles the monitor's firmware Adaptive Sync (FreeSync/VRR) setting using
the DDC/CI protocol over the display connection. This is required for
G-SYNC Compatible to work — the NVIDIA driver can only engage VRR when
the monitor's firmware has Adaptive Sync enabled.

The VCP codes used are manufacturer-specific and not part of the MCCS
standard. Currently supported: CVTE-based controllers (common in Dell,
and other monitors) using VCP 0xE6 + 0xF8 combo.
"""

from __future__ import annotations

import contextlib
import ctypes
import logging
import threading
import time
from ctypes import Structure, byref, wintypes
from typing import Any

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# DDC/CI VCP codes for Adaptive Sync control (manufacturer-specific)
# ---------------------------------------------------------------------------

# CVTE controller boards: requires setting both 0xE6 and 0xF8 to enable,
# clearing 0xF8 to disable. 0xE6 acts as an "arm" signal, 0xF8 as the
# actual toggle.
ADAPTIVE_SYNC_VCP_PROFILES: dict[str, dict[str, Any]] = {
    "CVTE": {
        "enable_sequence": [(0xE6, 1), (0xF8, 1)],
        "disable_sequence": [(0xF8, 0)],
    },
}

# Default profile used when monitor controller model can't be identified.
DEFAULT_VCP_PROFILE = {
    "enable_sequence": [(0xE6, 1), (0xF8, 1)],
    "disable_sequence": [(0xF8, 0)],
}


class PHYSICAL_MONITOR(Structure):
    """Win32 PHYSICAL_MONITOR structure."""

    _fields_ = [
        ("hPhysicalMonitor", wintypes.HANDLE),
        ("szPhysicalMonitorDescription", wintypes.WCHAR * 128),
    ]


_prototypes_configured = False


def _configure_prototypes(user32: Any, dxva2: Any) -> None:
    """Declare Win64-correct argtypes/restypes for the DDC/CI calls.

    Without these, ctypes defaults pointer-sized HMONITOR/HANDLE values to a
    32-bit C int, which truncates handles on 64-bit Python and can break the
    physical-monitor enumeration intermittently. ``windll`` caches the module
    objects, so configuring once is sufficient and idempotent.
    """
    global _prototypes_configured
    if _prototypes_configured:
        return

    user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
    user32.MonitorFromPoint.restype = wintypes.HMONITOR

    dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR.argtypes = [
        wintypes.HMONITOR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR.restype = wintypes.BOOL

    dxva2.GetPhysicalMonitorsFromHMONITOR.argtypes = [
        wintypes.HMONITOR,
        wintypes.DWORD,
        ctypes.POINTER(PHYSICAL_MONITOR),
    ]
    dxva2.GetPhysicalMonitorsFromHMONITOR.restype = wintypes.BOOL

    dxva2.DestroyPhysicalMonitors.argtypes = [
        wintypes.DWORD,
        ctypes.POINTER(PHYSICAL_MONITOR),
    ]
    dxva2.DestroyPhysicalMonitors.restype = wintypes.BOOL

    dxva2.SetVCPFeature.argtypes = [wintypes.HANDLE, ctypes.c_ubyte, wintypes.DWORD]
    dxva2.SetVCPFeature.restype = wintypes.BOOL

    dxva2.GetCapabilitiesStringLength.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.DWORD),
    ]
    dxva2.GetCapabilitiesStringLength.restype = wintypes.BOOL

    dxva2.CapabilitiesRequestAndCapabilitiesReply.argtypes = [
        wintypes.HANDLE,
        ctypes.c_char_p,
        wintypes.DWORD,
    ]
    dxva2.CapabilitiesRequestAndCapabilitiesReply.restype = wintypes.BOOL

    _prototypes_configured = True


def _detect_controller_model(h_physical: wintypes.HANDLE) -> str | None:
    """Detect monitor controller model from DDC/CI capabilities string.

    Returns:
        Model string (e.g. "CVTE") or None.
    """
    try:
        dxva2 = ctypes.windll.dxva2
        cap_len = wintypes.DWORD()
        if not dxva2.GetCapabilitiesStringLength(h_physical, byref(cap_len)):
            return None

        cap_buf = ctypes.create_string_buffer(cap_len.value + 1)
        if not dxva2.CapabilitiesRequestAndCapabilitiesReply(
            h_physical, cap_buf, cap_len.value + 1
        ):
            return None

        caps = cap_buf.value.decode("ascii", errors="replace")
        # Parse model(...) from capabilities string
        import re

        match = re.search(r"model\((\w+)\)", caps)
        return match.group(1) if match else None
    except Exception as e:
        logger.debug(f"Failed to read monitor capabilities: {e}")
        return None


def _set_vcp(
    h_physical: wintypes.HANDLE,
    code: int,
    value: int,
    timeout: float = 5.0,
    *,
    cleanup_on_timeout: tuple[int, ctypes.Array[PHYSICAL_MONITOR]] | None = None,
) -> tuple[bool, bool]:
    """Set a VCP feature on the monitor with timeout.

    DDC/CI calls can hang if the monitor is mid-transition (e.g. after an
    HDR mode switch). A thread-based timeout prevents blocking the apply.

    Returns:
        Tuple of ``(succeeded, timed_out)``. When ``timed_out`` is True and
        ``cleanup_on_timeout`` was supplied, the worker thread takes ownership
        of destroying the physical monitor handles once ``SetVCPFeature``
        eventually returns, preventing a use-after-free on ``h_physical``.
    """
    result_box: list[bool] = [False]
    timed_out_event = threading.Event()

    def _do_set() -> None:
        try:
            result_box[0] = bool(
                ctypes.windll.dxva2.SetVCPFeature(h_physical, code, value)
            )
        except Exception:
            result_box[0] = False
        finally:
            if timed_out_event.is_set() and cleanup_on_timeout is not None:
                _destroy_physical_monitors(*cleanup_on_timeout)

    t = threading.Thread(target=_do_set, daemon=True)
    t.start()
    t.join(timeout=timeout)
    if t.is_alive():
        timed_out_event.set()
        logger.warning(f"SetVCPFeature 0x{code:02X}={value} timed out after {timeout}s")
        # If the thread finished right as we set the flag, ensure cleanup runs once.
        if not t.is_alive() and cleanup_on_timeout is not None:
            return False, False
        return False, True
    return result_box[0], False


def _destroy_physical_monitors(
    count: int, monitors: ctypes.Array[PHYSICAL_MONITOR],
) -> None:
    """Clean up physical monitor handles."""
    with contextlib.suppress(Exception):
        ctypes.windll.dxva2.DestroyPhysicalMonitors(count, monitors)


def _try_adaptive_sync_toggle(
    enable: bool, controller_override: str | None = None,
) -> dict[str, Any]:
    """Single attempt to toggle Adaptive Sync. Internal helper."""
    result: dict[str, Any] = {"success": False, "error": None}

    try:
        dxva2 = ctypes.windll.dxva2
        user32 = ctypes.windll.user32
    except OSError:
        result["error"] = "dxva2.dll not available"
        result["retryable"] = False
        return result

    _configure_prototypes(user32, dxva2)
    monitors = None
    count = wintypes.DWORD()
    ownership_transferred = False

    try:
        h_monitor = user32.MonitorFromPoint(wintypes.POINT(0, 0), 1)
        if not dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR(h_monitor, byref(count)):
            result["error"] = "Failed to enumerate physical monitors"
            return result

        if count.value == 0:
            result["error"] = "No physical monitors found"
            return result

        monitors = (PHYSICAL_MONITOR * count.value)()
        if not dxva2.GetPhysicalMonitorsFromHMONITOR(h_monitor, count.value, monitors):
            result["error"] = "Failed to get physical monitor handles"
            return result

        h_physical = monitors[0].hPhysicalMonitor

        # Detect controller model and select VCP profile
        model = controller_override or _detect_controller_model(h_physical)
        vcp_profile = ADAPTIVE_SYNC_VCP_PROFILES.get(model) if model else None

        if vcp_profile is None:
            result["error"] = (
                f"Unknown monitor controller: {model or 'undetected'}. "
                "Set ddci.controller_override in abso.yaml to your controller model "
                f"(supported: {', '.join(ADAPTIVE_SYNC_VCP_PROFILES.keys())})"
            )
            result["retryable"] = False
            return result

        logger.info(
            f"Monitor controller: {model or 'unknown'}, "
            f"{'enabling' if enable else 'disabling'} Adaptive Sync"
        )

        # Execute the VCP sequence
        sequence = vcp_profile["enable_sequence" if enable else "disable_sequence"]
        for code, value in sequence:
            ok, timed_out = _set_vcp(
                h_physical,
                code,
                value,
                cleanup_on_timeout=(count.value, monitors),
            )
            if timed_out:
                ownership_transferred = True
            if not ok:
                result["error"] = f"SetVCPFeature 0x{code:02X}={value} timed out or failed"
                return result

        result["success"] = True
        return result

    except Exception as e:
        result["error"] = str(e)
        return result
    finally:
        if monitors is not None and not ownership_transferred:
            _destroy_physical_monitors(count.value, monitors)


def set_monitor_adaptive_sync(
    enable: bool,
    retries: int = 3,
    retry_delay: float = 3.0,
    controller_override: str | None = None,
) -> dict[str, Any]:
    """Toggle the primary monitor's Adaptive Sync via DDC/CI.

    Retries with a delay if the monitor is unresponsive (e.g. during an
    HDR mode switch the display briefly resets and DDC/CI hangs).

    Args:
        enable: True to enable Adaptive Sync, False to disable.
        retries: Number of attempts before giving up.
        retry_delay: Seconds to wait between retries.
        controller_override: Force a specific VCP profile (e.g., "CVTE").

    Returns:
        Dict with 'success' bool and optional 'error' string.
    """
    last_result: dict[str, Any] = {"success": False, "error": "No attempts made"}

    for attempt in range(retries):
        last_result = _try_adaptive_sync_toggle(enable, controller_override)
        if last_result["success"]:
            return last_result
        if last_result.get("retryable") is False:
            return last_result
        if attempt < retries - 1:
            logger.info(
                f"Monitor DDC/CI attempt {attempt + 1} failed, "
                f"retrying in {retry_delay}s..."
            )
            time.sleep(retry_delay)

    logger.warning(f"Monitor Adaptive Sync toggle failed after {retries} attempts")
    return last_result
