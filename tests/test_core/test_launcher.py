"""Tests for profile launch orchestration."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, call, patch

from abso.core.applier import ApplyResult
from abso.core.backup import BackupRestoreSummary
from abso.core.launcher import (
    LaunchResult,
    LaunchTarget,
    _restore_launch_backup,
    launch_profile,
    launch_profile_without_apply,
)


def test_launch_profile_uses_transaction_fallback_profile_for_target(tmp_path: Path) -> None:
    """A fallback apply should launch and report the profile that actually committed."""
    fallback_chain = [
        {
            "from": "strict-profile",
            "to": "safe-profile",
            "reason": "strict display path blocked",
        }
    ]
    tx = MagicMock()
    tx.success = True
    tx.profile_id = "safe-profile"
    tx.fallback_chain = fallback_chain
    tx.backup_id = None
    tx.apply_result = ApplyResult(success=True)

    manager = MagicMock()
    manager.execute.return_value = tx

    target = LaunchTarget(
        profile_id="safe-profile",
        game_name="Test Game",
        platform="manual",
        executable_name="game.exe",
        executable_path=tmp_path / "game.exe",
        source="test",
    )
    process = MagicMock()
    process.pid = 1234

    with patch("abso.core.launcher.resolve_launch_target", return_value=target) as mock_resolve:
        result = launch_profile(
            "strict-profile",
            tmp_path,
            create_backup=False,
            wait=False,
            transaction_manager=manager,
            popen_factory=MagicMock(return_value=process),
        )

    manager.execute.assert_called_once_with(
        profile_id="strict-profile",
        create_backup=False,
    )
    assert mock_resolve.call_args_list == [
        call(profile_id="strict-profile", launch_path=None),
        call(profile_id="safe-profile", launch_path=None),
    ]
    assert result.success is True
    assert result.profile_id == "safe-profile"
    assert result.requested_profile_id == "strict-profile"
    assert result.fallback_chain == fallback_chain
    assert result.to_dict()["fallback_applied"] is True


def test_launch_profile_without_apply_skips_transaction_manager(tmp_path: Path) -> None:
    """Already-active launches should start the game without an apply transaction."""
    target = LaunchTarget(
        profile_id="safe-profile",
        game_name="Test Game",
        platform="manual",
        executable_name="game.exe",
        executable_path=tmp_path / "game.exe",
        source="test",
    )
    process = MagicMock()
    process.pid = 1234

    with patch("abso.core.launcher.resolve_launch_target", return_value=target):
        result = launch_profile_without_apply(
            "safe-profile",
            wait=False,
            popen_factory=MagicMock(return_value=process),
        )

    assert result.success is True
    assert result.profile_id == "safe-profile"
    assert result.transaction.state == "skipped_apply"
    assert result.transaction.apply_result is None
    assert result.to_dict()["transaction"]["state"] == "skipped_apply"
    assert result.process_id == 1234


def _restore_result(summary) -> LaunchResult:
    result = LaunchResult(success=True, profile_id="p", transaction=MagicMock())
    with patch("abso.core.launcher.BackupManager") as manager_cls:
        manager_cls.return_value.restore_backup.return_value = summary
        _restore_launch_backup(result, Path("unused"), "2026-01-01_000000")
    return result


def test_restore_on_exit_succeeds_when_only_unrestorable_handlers_are_skipped() -> None:
    """NVIDIA settings are never restorable; that alone must not fail the restore."""
    summary = BackupRestoreSummary(
        backup_id="2026-01-01_000000",
        restored_components=["WindowsSettingsHandler"],
        skipped_components=[
            {"handler": "NvidiaSettingsHandler", "reason": "backup_unavailable", "blocking": False}
        ],
    )

    result = _restore_result(summary)

    assert result.restored is True
    assert result.restore_error is None
    assert "NvidiaSettingsHandler" in result.warnings[0]


def test_restore_on_exit_fails_when_a_restorable_handler_fails() -> None:
    summary = BackupRestoreSummary(
        backup_id="2026-01-01_000000",
        skipped_components=[
            {"handler": "NvidiaSettingsHandler", "reason": "backup_unavailable", "blocking": False}
        ],
        failed_components=[
            {"handler": "PowerSettingsHandler", "reason": "restore_failed", "blocking": True}
        ],
    )

    result = _restore_result(summary)

    assert result.restored is False
    assert result.restore_error == "Restore incomplete for handlers: PowerSettingsHandler"
