"""Tests for the committed tray profile catalog cache."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from abso.profiles.catalog import get_profile_aliases, get_profile_manifest

TRAY_DIR = Path(__file__).resolve().parents[1] / "abso" / "tray"
CACHE_PATH = TRAY_DIR / "profile-catalog-cache.json"
CATALOG_TRAY_SCRIPT = TRAY_DIR / "ABSO-Catalog.ps1"


def test_tray_profile_catalog_cache_matches_live_manifest() -> None:
    """Committed tray cache should mirror the live Python profile manifest."""
    payload = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    assert payload["profiles"] == get_profile_manifest()


def test_tray_profile_catalog_cache_includes_alias_map() -> None:
    """Cache must ship the retired-id alias map so the tray can normalize tray-config.json."""
    payload = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    assert "aliases" in payload, "Cache must expose an 'aliases' map for tray normalization"
    assert payload["aliases"] == get_profile_aliases()


def _run_tray_cache_write(tmp_path: Path, *, existing: dict | None, entries: list[dict]):
    """Run the tray's own Write-ProfileCatalogCache in Windows PowerShell on a temp cache.

    The function is lifted out of ABSO-Tray.ps1 by name, so this exercises the
    shipped code rather than a description of it. Only the temp folder is
    touched.
    """
    cache = tmp_path / "profile-catalog-cache.json"
    if existing is not None:
        cache.write_text(json.dumps(existing), encoding="utf-8")

    def quoted(path: Path) -> str:
        return "'" + str(path).replace("'", "''") + "'"

    script = tmp_path / "write-cache.ps1"
    script.write_text(
        "\n".join(
            [
                "$ErrorActionPreference = 'Stop'",
                "$tokens = $null; $errors = $null",
                "$ast = [System.Management.Automation.Language.Parser]::ParseFile("
                f"{quoted(CATALOG_TRAY_SCRIPT)}, [ref]$tokens, [ref]$errors)",
                "$wanted = 'Read-ProfileCatalogCacheEntries', 'Read-ProfileAliasMapFromCache',"
                " 'Write-ProfileCatalogCache'",
                "$defs = $ast.FindAll({ param($node)"
                " $node -is [System.Management.Automation.Language.FunctionDefinitionAst]"
                " -and $wanted -contains $node.Name }, $true)",
                "if (@($defs).Count -ne 3) { throw 'tray cache functions not found' }",
                "foreach ($def in $defs) { . ([scriptblock]::Create($def.Extent.Text)) }",
                "function Write-TrayLog { param([string]$Message, [string]$Level) }",
                f"$script:ProfileCatalogCacheFile = {quoted(cache)}",
                "$entries = @'",
                json.dumps(entries),
                "'@ | ConvertFrom-Json",
                "$wrote = Write-ProfileCatalogCache -Entries @($entries) -Aliases @{} -ThrowOnFailure",
                "\"wrote=$([bool]$wrote)\"",
            ]
        ),
        encoding="utf-8",
    )
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        capture_output=True,
        text=True,
        check=False,
    )
    return cache, completed


def test_tray_updates_an_existing_catalog_cache_when_profiles_change(tmp_path: Path) -> None:
    """A new profile (for example a user YAML one) must reach the tray's cache.

    The write staged a temp file and then failed to swap it in whenever a cache
    already existed, so the tray kept its old profile list.
    """
    existing = {"version": 2, "profiles": [{"id": "built-in"}], "aliases": {}}
    entries = [{"id": "built-in"}, {"id": "my-own-game"}]

    cache, completed = _run_tray_cache_write(tmp_path, existing=existing, entries=entries)

    assert completed.returncode == 0, completed.stderr
    assert "wrote=True" in completed.stdout
    assert [p["id"] for p in json.loads(cache.read_text(encoding="utf-8"))["profiles"]] == [
        "built-in",
        "my-own-game",
    ]
    assert not list(tmp_path.glob("*.tmp")), "staged file left behind"


def test_tray_creates_the_catalog_cache_when_none_exists(tmp_path: Path) -> None:
    cache, completed = _run_tray_cache_write(tmp_path, existing=None, entries=[{"id": "built-in"}])

    assert completed.returncode == 0, completed.stderr
    assert "wrote=True" in completed.stdout
    assert json.loads(cache.read_text(encoding="utf-8"))["profiles"] == [{"id": "built-in"}]


def test_tray_leaves_an_unchanged_catalog_cache_alone(tmp_path: Path) -> None:
    existing = {"version": 2, "profiles": [{"id": "built-in"}], "aliases": {}}
    cache, completed = _run_tray_cache_write(
        tmp_path, existing=existing, entries=[{"id": "built-in"}]
    )

    assert completed.returncode == 0, completed.stderr
    assert "wrote=False" in completed.stdout
    assert json.loads(cache.read_text(encoding="utf-8")) == existing
