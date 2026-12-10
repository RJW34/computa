"""Active-profile state-file read/write helpers."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from abso.core.state_reconcile import parse_state_timestamp
from abso.profiles.catalog import resolve_profile_id
from abso.utils.atomic_io import atomic_write_json

# Written once by `computa setup`; carried across profile applies.
SETUP_STATE_KEYS = ("setup_completed", "baseline_backup_id")


def default_state_snapshot() -> dict[str, Any]:
    """Return the empty active-profile state shape."""
    return {
        "current_profile": None,
        "applied_at": None,
        "reboot_pending": False,
        "reboot_reasons": [],
    }


def sanitize_state_snapshot(state: dict[str, Any]) -> dict[str, Any]:
    """Return the public active-profile state shape with canonical profile id."""
    snapshot = {
        "current_profile": resolve_profile_id(state.get("current_profile")),
        "applied_at": state.get("applied_at"),
        "reboot_pending": bool(state.get("reboot_pending", False)),
        "reboot_reasons": list(state.get("reboot_reasons") or []),
    }
    # reboot_required_at and updated_at are freshness/reconciliation timestamps;
    # the setup keys record the pre-computa baseline that `uninstall` restores
    # and must survive every later rewrite.
    for key in ("reboot_required_at", "updated_at", *SETUP_STATE_KEYS):
        if key in state:
            snapshot[key] = state[key]
    return snapshot


def read_state_file(path: Path) -> dict[str, Any] | None:
    """Read and sanitize one state-file candidate."""
    if not path.exists():
        return None
    try:
        # utf-8-sig tolerates a stray BOM defensively. ABSO writers emit
        # UTF-8 without a BOM, but a state file rewritten by some PowerShell
        # paths can carry one, which plain utf-8 json.loads would reject.
        state = json.loads(path.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, OSError):
        return None
    if not isinstance(state, dict):
        return None
    return sanitize_state_snapshot(state)


def state_sort_value(path: Path, state: dict[str, Any]) -> float:
    """Return a comparable freshness value for a state candidate."""
    timestamps = [
        timestamp for key in ("applied_at", "reboot_required_at", "updated_at")
        if (timestamp := parse_state_timestamp(state.get(key))) is not None
    ]
    if timestamps:
        return max(timestamps)
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def read_state_snapshot(targets: list[Path]) -> dict[str, Any]:
    """Read the newest valid state snapshot from the configured targets."""
    candidates: list[tuple[float, dict[str, Any]]] = []
    for path in targets:
        state = read_state_file(path)
        if state is None:
            continue
        candidates.append((state_sort_value(path, state), state))

    if not candidates:
        return default_state_snapshot()

    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def write_state_snapshot(
    targets: list[Path],
    state: dict[str, Any],
    *,
    writer: Callable[..., None] = atomic_write_json,
) -> list[dict[str, str]]:
    """Write state to the primary target and best-effort mirrors.

    Primary write failures are authoritative and are allowed to raise. Mirror
    failures are returned as structured warnings so callers can decide whether
    to surface them or only log them.
    """
    if not targets:
        raise ValueError("At least one state-file target is required")

    writer(targets[0], state, indent=2)

    mirror_warnings: list[dict[str, str]] = []
    for target in targets[1:]:
        try:
            writer(target, state, indent=2)
        except OSError as exc:
            mirror_warnings.append({"path": str(target), "error": str(exc)})

    return mirror_warnings


def remove_state_targets(targets: list[Path]) -> list[dict[str, str]]:
    """Remove primary and mirrored state files.

    Primary removal failures are authoritative and are allowed to raise. Mirror
    failures are returned as structured warnings.
    """
    mirror_warnings: list[dict[str, str]] = []
    for index, path in enumerate(targets):
        try:
            if path.exists():
                path.unlink()
        except OSError as exc:
            if index == 0:
                raise
            mirror_warnings.append({"path": str(path), "error": str(exc)})
    return mirror_warnings
