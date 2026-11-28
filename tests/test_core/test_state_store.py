"""Tests for active-profile state-file helpers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from abso.core.state_store import read_state_snapshot, write_state_snapshot
from abso.utils.atomic_io import atomic_write_json


def test_read_state_snapshot_prefers_newest_valid_applied_at(tmp_path: Path) -> None:
    """Mirrored state readers should choose the freshest valid state file."""
    primary = tmp_path / "repo" / ".abso_state.json"
    mirror = tmp_path / "local" / ".abso_state.json"
    primary.parent.mkdir(parents=True)
    mirror.parent.mkdir(parents=True)
    primary.write_text(
        json.dumps(
            {
                "current_profile": "deadlock-hdr",
                "applied_at": "2026-05-26T01:00:00",
                "reboot_pending": False,
            }
        ),
        encoding="utf-8",
    )
    mirror.write_text(
        json.dumps(
            {
                "current_profile": "overwatch2-gsync-hdr-capture",
                "applied_at": "2026-05-26T02:00:00",
                "reboot_pending": True,
                "reboot_reasons": ["GraphicsSettingsHandler"],
            }
        ),
        encoding="utf-8",
    )

    state = read_state_snapshot([primary, mirror])

    assert state["current_profile"] == "overwatch2-gsync-hdr-capture"
    assert state["reboot_pending"] is True
    assert state["reboot_reasons"] == ["GraphicsSettingsHandler"]


def test_read_state_snapshot_ignores_invalid_json(tmp_path: Path) -> None:
    """A corrupt mirror should not hide a valid primary state file."""
    primary = tmp_path / "repo" / ".abso_state.json"
    mirror = tmp_path / "local" / ".abso_state.json"
    primary.parent.mkdir(parents=True)
    mirror.parent.mkdir(parents=True)
    primary.write_text(
        json.dumps(
            {
                "current_profile": "overwatch2-gsync-hdr-capture",
                "applied_at": "2026-05-26T02:00:00",
            }
        ),
        encoding="utf-8",
    )
    mirror.write_text("{not-json", encoding="utf-8")

    state = read_state_snapshot([primary, mirror])

    assert state["current_profile"] == "overwatch2-gsync-hdr-capture"
    assert state["reboot_pending"] is False
    assert state["reboot_reasons"] == []


def test_new_targeted_write_is_not_hidden_by_older_mirror(tmp_path: Path) -> None:
    primary, mirror = tmp_path / "primary.json", tmp_path / "mirror.json"
    for path, state in (
        (primary, {
            "current_profile": "overwatch2-gsync-hdr-capture",
            "applied_at": "2026-05-26T01:00:00",
            "reboot_required_at": "2026-05-26T03:00:00",
            "reboot_pending": True,
        }),
        (mirror, {
            "current_profile": "deadlock-hdr",
            "applied_at": "2026-05-26T02:00:00",
            "reboot_pending": False,
        }),
    ):
        path.write_text(json.dumps(state), encoding="utf-8")

    result = read_state_snapshot([mirror, primary])
    assert result["current_profile"] == "overwatch2-gsync-hdr-capture"
    assert result["applied_at"] == "2026-05-26T01:00:00"
    assert result["reboot_required_at"] == "2026-05-26T03:00:00"
    assert result["reboot_pending"] is True


def test_write_state_snapshot_returns_mirror_warnings(tmp_path: Path) -> None:
    """Primary writes are authoritative while mirror write failures are reported."""
    primary = tmp_path / "repo" / ".abso_state.json"
    mirror = tmp_path / "local" / ".abso_state.json"
    state = {
        "current_profile": "overwatch2-gsync-hdr-capture",
        "applied_at": "2026-05-26T02:00:00",
        "reboot_pending": False,
        "reboot_reasons": [],
    }

    def write_or_fail(path: Path, data: dict[str, Any], *, indent: int | None = None) -> None:
        if path == mirror:
            raise OSError("mirror denied")
        atomic_write_json(path, data, indent=indent)

    warnings = write_state_snapshot([primary, mirror], state, writer=write_or_fail)

    assert warnings == [{"path": str(mirror), "error": "mirror denied"}]
    assert json.loads(primary.read_text(encoding="utf-8")) == state
    assert not mirror.exists()


def test_read_state_snapshot_keeps_setup_keys(tmp_path: Path) -> None:
    """Setup's baseline pointer is what `uninstall` restores; reads must not drop it."""
    state_file = tmp_path / ".abso_state.json"
    state_file.write_text(
        json.dumps(
            {
                "current_profile": "overwatch2-gsync-hdr-capture",
                "applied_at": "2026-05-26T02:00:00",
                "setup_completed": True,
                "baseline_backup_id": "2026-07-20_010101",
                "unrelated": "dropped",
            }
        ),
        encoding="utf-8",
    )

    state = read_state_snapshot([state_file])

    assert state["baseline_backup_id"] == "2026-07-20_010101"
    assert state["setup_completed"] is True
    assert "unrelated" not in state
