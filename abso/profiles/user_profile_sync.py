"""User YAML profile drift inspection and safe sync against bundled examples.

User profiles live in ``%USERPROFILE%\\.abso\\profiles\\`` and are copied from
``docs/examples/user-profiles/``. When the repository updates an example (for
example adding ``EmissaryConfigHandler`` or ``MeleeUnlockedConfigHandler``, or
adding a sibling lane such as ``melee-unlocked-uncapped-hdr.yaml``), existing
copies in ``~/.abso/profiles/`` can silently go stale.

This helper compares installed copies against the bundled examples, reports
outdated files and missing sibling lanes in dry-run mode, and backs up any
existing user file to ``~/.abso/profile-backups/`` before overwriting when
``apply=True``. Custom user profiles that do not match an example filename are
never touched.
"""

from __future__ import annotations

import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from abso.profiles.yaml_loader import YAMLProfileLoader
from abso.utils.atomic_io import atomic_write_text

_TRAY_GROUP_RE = re.compile(r'^\s*tray_group\s*:\s*["\']?([a-z0-9_-]+)["\']?\s*$', re.IGNORECASE)


def default_examples_dir() -> Path:
    """Return the bundled ``docs/examples/user-profiles`` directory."""
    return Path(__file__).resolve().parents[2] / "docs" / "examples" / "user-profiles"


def default_user_profiles_dir() -> Path:
    """Return the active user profiles directory (``~/.abso/profiles``)."""
    return YAMLProfileLoader.USER_PROFILES_DIR


def default_profile_backups_dir(user_profiles_dir: Path) -> Path:
    """Return sibling ``profile-backups`` directory next to ``user_profiles_dir``."""
    return user_profiles_dir.parent / "profile-backups"


def _normalize_yaml_text(text: str) -> str:
    return "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").splitlines()).strip()


def _extract_group_key(path: Path, text: str) -> str:
    """Extract ``tray_group`` or fall back to the leading two slug tokens."""
    for line in text.splitlines():
        match = _TRAY_GROUP_RE.match(line)
        if match:
            return match.group(1).lower()
    parts = path.stem.lower().split("-")
    return "-".join(parts[:2]) if len(parts) >= 2 else path.stem.lower()


def sync_user_profile_examples(
    *,
    examples_dir: Path | None = None,
    user_profiles_dir: Path | None = None,
    backups_dir: Path | None = None,
    apply: bool = False,
    include_all: bool = False,
) -> dict[str, Any]:
    """Compare and optionally sync user YAML profiles against bundled examples.

    Args:
        examples_dir: Directory containing bundled example ``*.yaml`` files.
        user_profiles_dir: User's ``~/.abso/profiles`` directory.
        backups_dir: Directory where overwritten user files are backed up.
        apply: Write updates when True; dry-run report only when False.
        include_all: Also install bundled examples from groups the user has
            not installed yet. When False, only already-installed examples and
            missing sibling lanes in the same ``tray_group`` are synced.
    """
    src_dir = examples_dir or default_examples_dir()
    dst_dir = user_profiles_dir or default_user_profiles_dir()
    bkp_dir = backups_dir or default_profile_backups_dir(dst_dir)

    if not src_dir.is_dir():
        return {
            "success": False,
            "dry_run": not apply,
            "error": f"Examples directory not found: {src_dir}",
            "up_to_date": [],
            "outdated": [],
            "missing_siblings": [],
            "skipped_uninstalled": [],
            "updated": [],
            "installed": [],
            "backups": [],
        }

    example_files = sorted(src_dir.glob("*.yaml"))
    installed_names = {p.name.lower(): p for p in dst_dir.glob("*.yaml")} if dst_dir.is_dir() else {}

    # Track which tray groups the user already has installed so sibling lanes
    # (e.g. melee-unlocked-uncapped-hdr.yaml next to melee-unlocked-gsync-hdr.yaml)
    # are surfaced automatically.
    installed_groups: set[str] = set()
    for installed_path in installed_names.values():
        try:
            installed_text = installed_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            installed_text = ""
        installed_groups.add(_extract_group_key(installed_path, installed_text))

    up_to_date: list[str] = []
    outdated: list[str] = []
    missing_siblings: list[str] = []
    skipped_uninstalled: list[str] = []
    updated: list[str] = []
    installed: list[str] = []
    backups: list[str] = []

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    for example_path in example_files:
        example_text = example_path.read_text(encoding="utf-8")
        example_group = _extract_group_key(example_path, example_text)
        target_path = installed_names.get(example_path.name.lower())

        if target_path is not None and target_path.is_file():
            current_text = target_path.read_text(encoding="utf-8", errors="replace")
            if _normalize_yaml_text(current_text) == _normalize_yaml_text(example_text):
                up_to_date.append(example_path.name)
                continue

            outdated.append(example_path.name)
            if apply:
                bkp_dir.mkdir(parents=True, exist_ok=True)
                backup_path = bkp_dir / f"{target_path.stem}.{timestamp}.yaml"
                shutil.copy2(target_path, backup_path)
                backups.append(str(backup_path))
                atomic_write_text(target_path, example_text)
                updated.append(example_path.name)
        elif include_all or example_group in installed_groups:
            missing_siblings.append(example_path.name)
            if apply:
                dst_dir.mkdir(parents=True, exist_ok=True)
                dest = dst_dir / example_path.name
                atomic_write_text(dest, example_text)
                installed.append(example_path.name)
        else:
            skipped_uninstalled.append(example_path.name)

    return {
        "success": True,
        "dry_run": not apply,
        "examples_dir": str(src_dir),
        "user_profiles_dir": str(dst_dir),
        "up_to_date": up_to_date,
        "outdated": outdated,
        "missing_siblings": missing_siblings,
        "skipped_uninstalled": skipped_uninstalled,
        "updated": updated,
        "installed": installed,
        "backups": backups,
    }
