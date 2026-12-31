"""Tests for legacy registry residue scanner and dry-run-by-default cleaner."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from abso.core import residue_cleanup
from abso.core.residue_cleanup import (
    run_residue_cleanup,
    scan_conflicting_background_daemons,
    scan_or_clean_legacy_system_tweaks,
    strip_affinity_shim_tokens,
)


@pytest.mark.parametrize(
    ("raw", "expected_changed", "expected_cleaned"),
    [
        ("~ PROCESSORAFFINITYMASK=FFFFFFFF", True, None),
        ("PROCESSORAFFINITYMASK=FFFF", True, None),
        (
            "~ DISABLEDXMAXIMIZEDWINDOWEDMODE PROCESSORAFFINITYMASK=FFFFFFFF",
            True,
            "~ DISABLEDXMAXIMIZEDWINDOWEDMODE",
        ),
        (
            "~ HIGHDPIAWARE",
            False,
            "~ HIGHDPIAWARE",
        ),
    ],
)
def test_strip_affinity_shim_tokens(
    raw: str, expected_changed: bool, expected_cleaned: str | None
) -> None:
    changed, cleaned = strip_affinity_shim_tokens(raw)
    assert changed is expected_changed
    assert cleaned == expected_cleaned


def test_scan_legacy_system_tweaks_dry_run_never_writes() -> None:
    def _fake_read(subkey: str, value_name: str) -> int | None:
        if value_name == "DisablePagingExecutive":
            return 1
        if value_name == "Win32PrioritySeparation":
            return 0x2A
        return None

    with (
        patch.object(residue_cleanup, "_read_hklm_dword", side_effect=_fake_read),
        patch.object(residue_cleanup, "_write_hklm_dword") as mock_write,
    ):
        result = scan_or_clean_legacy_system_tweaks(apply=False)

    mock_write.assert_not_called()
    assert len(result["findings"]) == 2
    assert result["changes"] == []
    assert result["errors"] == []


def test_clean_legacy_system_tweaks_apply_resets_dpe_and_optional_scheduler() -> None:
    def _fake_read(subkey: str, value_name: str) -> int | None:
        if value_name == "DisablePagingExecutive":
            return 1
        if value_name == "Win32PrioritySeparation":
            return 0x2A
        return None

    with (
        patch.object(residue_cleanup, "_read_hklm_dword", side_effect=_fake_read),
        patch.object(residue_cleanup, "_write_hklm_dword") as mock_write,
    ):
        result = scan_or_clean_legacy_system_tweaks(apply=True, reset_win32_priority=True)

    assert mock_write.call_count == 2
    assert len(result["changes"]) == 2
    assert result["errors"] == []


def test_scan_conflicting_background_daemons_detects_parsec_and_cortex() -> None:
    snapshot = [
        (4, 0, "System"),
        (19120, 4, "parsecd.exe"),
        (5468, 4, "CortexLauncherService.exe"),
    ]
    with patch.object(
        residue_cleanup.proc_actions,
        "snapshot_running_processes",
        return_value=snapshot,
    ):
        found = scan_conflicting_background_daemons()

    names = [entry["process"] for entry in found]
    assert names == ["cortexlauncherservice.exe", "parsecd.exe"]


def test_run_residue_cleanup_aggregates_subchecks() -> None:
    empty = {"findings": [], "changes": [], "errors": []}
    with (
        patch.object(residue_cleanup, "scan_or_clean_appcompat_shims", return_value=empty),
        patch.object(residue_cleanup, "scan_or_clean_stale_ifeo", return_value=empty),
        patch.object(residue_cleanup, "scan_or_clean_legacy_system_tweaks", return_value=empty),
        patch.object(residue_cleanup, "scan_conflicting_background_daemons", return_value=[]),
    ):
        result = run_residue_cleanup(apply=False)

    assert result["dry_run"] is True
    assert result["success"] is True
    assert result["changes"] == []
    assert result["errors"] == []


def test_stale_ifeo_skips_active_profile_and_unmanaged_executables() -> None:
    fake_ifeo = MagicMock()
    fake_perf = MagicMock()
    enum_side_effects = ["cs2.exe", "Overwatch.exe", "ThirdPartyTool.exe", OSError("end")]

    def _open_key(_hive, path, _res, _access):
        if path == residue_cleanup.IFEO_KEY:
            return fake_ifeo
        if path.endswith("PerfOptions"):
            cm = MagicMock()
            cm.__enter__.return_value = fake_perf
            cm.__exit__.return_value = False
            return cm
        raise FileNotFoundError(path)

    with (
        patch.object(residue_cleanup.winreg, "OpenKey", side_effect=_open_key),
        patch.object(residue_cleanup.winreg, "EnumKey", side_effect=enum_side_effects),
        patch.object(residue_cleanup.winreg, "CloseKey"),
        patch.object(residue_cleanup, "_query_optional_dword", return_value=3),
    ):
        result = residue_cleanup.scan_or_clean_stale_ifeo(
            active_executables=["Overwatch.exe"],
            managed_executables=["cs2.exe", "Overwatch.exe"],
            apply=False,
        )

    assert [f["executable"] for f in result["findings"]] == ["cs2.exe"]


def test_apply_backs_up_first_and_keeps_what_the_active_profile_sets(tmp_path) -> None:
    settings = {
        "CpuAffinityHandler": {"strategy": "p_cores_only"},
        "MemorySettingsHandler": {"disable_paging_executive": 1},
        "RegistrySettingsHandler": {"win32_priority_separation": 0x2A},
    }
    profile = MagicMock(executable_hints=["Game.exe"])
    profile.get_settings.side_effect = settings.get
    empty = {"findings": [], "changes": [], "errors": []}
    with (
        patch.object(residue_cleanup, "_export_registry_backup", return_value=tmp_path) as backup,
        patch.object(residue_cleanup, "scan_or_clean_appcompat_shims", return_value=empty) as shims,
        patch.object(residue_cleanup, "scan_or_clean_stale_ifeo", return_value=empty) as ifeo,
        patch.object(residue_cleanup, "_read_hklm_dword", return_value=1),
        patch.object(residue_cleanup, "_write_hklm_dword") as write,
        patch.object(residue_cleanup, "scan_conflicting_background_daemons", return_value=[]),
    ):
        result = run_residue_cleanup(apply=True, active_profile=profile, reset_win32_priority=True)

    backup.assert_called_once()
    assert result["backup"] == str(tmp_path)
    assert shims.call_args.kwargs["keep_executables"] == ["Game.exe"]
    assert ifeo.call_args.kwargs["active_executables"] == ["Game.exe"]
    write.assert_not_called()


def test_failed_backup_changes_nothing() -> None:
    with (
        patch.object(residue_cleanup, "_export_registry_backup", side_effect=OSError("disk full")),
        patch.object(residue_cleanup, "scan_or_clean_appcompat_shims") as shims,
        pytest.raises(OSError),
    ):
        run_residue_cleanup(apply=True)
    shims.assert_not_called()


def test_browsers_are_never_treated_as_managed_games() -> None:
    managed = residue_cleanup._known_managed_executables()
    assert "cs2.exe" in managed
    assert not managed & {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe"}
