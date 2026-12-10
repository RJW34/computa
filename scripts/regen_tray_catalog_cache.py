"""Regenerate the committed tray profile catalog cache from the live Python catalog.

Usage:
    python scripts/regen_tray_catalog_cache.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import abso.main  # noqa: E402, F401 - canonical import order
from abso.profiles.catalog import get_profile_aliases, get_profile_manifest  # noqa: E402
from abso.profiles.yaml_loader import YAMLProfileLoader  # noqa: E402

CACHE_PATH = REPO_ROOT / "abso" / "tray" / "profile-catalog-cache.json"


def main() -> int:
    # Only include built-in profiles so personal ~/.abso/profiles/*.yaml files
    # on a developer workstation never leak into the committed tray cache.
    YAMLProfileLoader.USER_PROFILES_DIR = REPO_ROOT / "__nonexistent_user_profiles__"
    payload = {
        "version": 2,
        "profiles": get_profile_manifest(),
        "aliases": get_profile_aliases(),
    }
    CACHE_PATH.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(payload['profiles'])} profiles and {len(payload['aliases'])} aliases to {CACHE_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
