"""Shared NVAPI DLL discovery, loading, and version helpers.

Centralizes ``nvapi64.dll`` lookup and timeout-guarded loading so
``nvapi_drs.py``, ``nvapi_display.py``, and ``color.py`` share one
canonical implementation instead of duplicating DLL search logic.
"""

from __future__ import annotations

import concurrent.futures
import ctypes
import logging
import os
from ctypes import c_uint32, c_void_p
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def make_nvapi_version(struct_cls: type, version: int) -> int:
    """Compute the NVAPI ``MAKE_NVAPI_VERSION(struct, version)`` value."""
    return ctypes.sizeof(struct_cls) | (version << 16)


def find_nvapi_dll() -> Path | None:
    """Locate ``nvapi64.dll`` in System32 or the NVIDIA DriverStore repository."""
    system32 = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32"
    candidate = system32 / "nvapi64.dll"
    if candidate.exists():
        return candidate

    driver_store = system32 / "DriverStore" / "FileRepository"
    if driver_store.exists():
        try:
            for folder in driver_store.iterdir():
                if folder.is_dir() and folder.name.lower().startswith("nv"):
                    maybe = folder / "nvapi64.dll"
                    if maybe.exists():
                        return maybe
        except OSError:
            return None
    return None


def load_nvapi_dll(nvapi_path: Path | None = None, *, timeout_seconds: float = 5.0) -> ctypes.WinDLL | None:
    """Load ``nvapi64.dll`` with a bounded timeout to guard against driver hangs."""
    resolved = nvapi_path or find_nvapi_dll()
    if resolved is None:
        return None

    executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        future = executor.submit(ctypes.WinDLL, str(resolved))
        try:
            return future.result(timeout=timeout_seconds)
        except concurrent.futures.TimeoutError:
            logger.warning("nvapi64.dll load timed out after %.1fs", timeout_seconds)
            return None
        except OSError as exc:
            logger.debug("nvapi64.dll load failed: %s", exc)
            return None
    finally:
        executor.shutdown(wait=False)


def bind_nvapi_function(
    dll: ctypes.WinDLL,
    interface_id: int,
    restype: Any,
    argtypes: list[Any],
) -> Any | None:
    """Resolve one NVAPI interface entry point by ID via ``nvapi_QueryInterface``."""
    query = dll.nvapi_QueryInterface
    query.restype = c_void_p
    query.argtypes = [c_uint32]
    ptr = query(interface_id)
    if not ptr:
        return None
    return ctypes.CFUNCTYPE(restype, *argtypes)(ptr)
