"""Profile settings snapshot test.

Captures the exact handler list, settings dict, and in-game guidance every
profile produces. Used as a safety net during refactoring - any diff means the
refactor changed behavior.

Usage:
    pytest tests/test_snapshot.py -v
    python tests/test_snapshot.py --update
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

# Force canonical import order so this test passes when collected first.
# The applier -> catalog -> profile_bases -> settings -> core -> applier
# cycle raises ImportError otherwise. The production CLI side-steps it
# via abso.main entry order.
import abso.main  # noqa: F401

GOLDEN_FILE = Path(__file__).parent / "snapshot_golden.json"


def _build_snapshot() -> dict[str, Any]:
    """Build the current snapshot of all built-in profile settings hermetically."""
    import os
    import tempfile
    from unittest.mock import patch

    from abso.profiles.catalog import get_profile_classes
    from abso.profiles.yaml_loader import YAMLProfileLoader

    orig_dir = YAMLProfileLoader.USER_PROFILES_DIR
    saved_env = {k: os.environ.get(k) for k in ("APPDATA", "LOCALAPPDATA", "USERPROFILE", "HOME")}
    with (
        tempfile.TemporaryDirectory(prefix="abso_snapshot_") as tmp,
        patch("abso.core.vrr.detect_primary_refresh_rate_hz", return_value=300),
    ):
        YAMLProfileLoader.USER_PROFILES_DIR = Path(tmp) / "__nonexistent_user_profiles__"
        for k in saved_env:
            os.environ[k] = tmp
        try:
            profile_classes = get_profile_classes()
            snapshot: dict[str, Any] = {}
            for pid, cls in sorted(profile_classes.items()):
                profile = cls()
                handlers = [type(h).__name__ for h in profile.get_handlers()]
                settings: dict[str, Any] = {}
                for handler_name in handlers:
                    settings[handler_name] = _make_serializable(profile.get_settings(handler_name))

                snapshot[pid] = {
                    "handlers": handlers,
                    "settings": settings,
                    "in_game_settings": _make_serializable(profile.get_in_game_settings()),
                    "display_name": profile.display_name,
                    "optimization_target": profile.optimization_target,
                    "application_scope": profile.application_scope,
                    "is_online_profile": profile.is_online_profile,
                    "is_emulator_profile": profile.is_emulator_profile,
                    "requires_reflex": profile.requires_reflex,
                    "is_sdr_only": profile.is_sdr_only,
                    "network_scope": profile.network_scope,
                    "graphics_api": profile.graphics_api,
                    "allows_aggressive_settings": profile.allows_aggressive_settings,
                    "include_legacy_tweaks": profile.include_legacy_tweaks,
                }
        finally:
            YAMLProfileLoader.USER_PROFILES_DIR = orig_dir
            for k, val in saved_env.items():
                if val is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = val
    return snapshot


def _make_serializable(obj: Any) -> Any:
    """Convert non-JSON-serializable values for snapshot comparison."""
    if isinstance(obj, dict):
        return {k: _make_serializable(v) for k, v in obj.items()}
    if isinstance(obj, list | tuple):
        return [_make_serializable(v) for v in obj]
    if isinstance(obj, str | int | float | bool) or obj is None:
        return obj
    return str(obj)


def test_profile_settings_snapshot() -> None:
    """Verify all profile settings match the golden snapshot."""
    current = _build_snapshot()

    if not GOLDEN_FILE.exists():
        pytest.fail(
            f"Golden snapshot file missing: {GOLDEN_FILE}. "
            "Run 'python tests/test_snapshot.py --update' to generate it."
        )

    golden = json.loads(GOLDEN_FILE.read_text(encoding="utf-8"))

    current_ids = set(current.keys())
    golden_ids = set(golden.keys())
    assert current_ids == golden_ids, (
        f"Profile ID mismatch.\n"
        f"  Added: {current_ids - golden_ids}\n"
        f"  Removed: {golden_ids - current_ids}"
    )

    diffs: list[str] = []
    for pid in sorted(current_ids):
        cur = current[pid]
        gld = golden[pid]

        if cur["handlers"] != gld["handlers"]:
            diffs.append(
                f"{pid}: handlers changed\n"
                f"  was:  {gld['handlers']}\n"
                f"  now:  {cur['handlers']}"
            )

        for handler in set(cur["settings"]) | set(gld.get("settings", {})):
            cur_s = cur["settings"].get(handler, {})
            gld_s = gld.get("settings", {}).get(handler, {})
            if cur_s != gld_s:
                all_keys = set(cur_s) | set(gld_s)
                for key in sorted(all_keys):
                    cur_value = cur_s.get(key)
                    golden_value = gld_s.get(key)
                    if cur_value != golden_value:
                        diffs.append(f"{pid}.{handler}.{key}: {golden_value!r} -> {cur_value!r}")

        if cur.get("in_game_settings") != gld.get("in_game_settings"):
            diffs.append(f"{pid}.in_game_settings changed")

        for key in [
            "display_name",
            "optimization_target",
            "application_scope",
            "is_online_profile",
            "is_emulator_profile",
            "requires_reflex",
            "is_sdr_only",
            "network_scope",
            "graphics_api",
            "allows_aggressive_settings",
            "include_legacy_tweaks",
        ]:
            if cur.get(key) != gld.get(key):
                diffs.append(f"{pid}.{key}: {gld.get(key)!r} -> {cur.get(key)!r}")

    assert not diffs, (
        f"Profile settings changed ({len(diffs)} diff(s)):\n"
        + "\n".join(f"  {diff}" for diff in diffs)
    )


def test_profile_count() -> None:
    """Verify the expected number of profiles are loaded."""
    from abso.profiles.catalog import get_profile_classes

    classes = get_profile_classes()
    assert len(classes) >= 22, f"Expected at least 22 profiles, got {len(classes)}"


if __name__ == "__main__":
    if "--update" in sys.argv:
        snapshot = _build_snapshot()
        GOLDEN_FILE.write_text(
            json.dumps(snapshot, indent=2, sort_keys=True, default=str),
            encoding="utf-8",
        )
        print(f"Golden file updated: {GOLDEN_FILE} ({len(snapshot)} profiles)")
    else:
        snapshot = _build_snapshot()
        print(json.dumps(snapshot, indent=2, sort_keys=True, default=str))
