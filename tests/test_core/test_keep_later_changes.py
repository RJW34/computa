"""A profile switch undoes the last profile, never what was changed after it.

Real backup and transaction code on memory-only handlers: nothing here reads or
writes this machine's settings. The values are those of the 2027-01-01 finding,
where a switch would have restored a backup older than the owner's own changes.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from abso.core.applier import ApplyResult
from abso.core.backup import BackupManager
from abso.core.transaction import ProfileTransactionManager

OLD = {
    "PowerSettingsHandler": {"active_plan": "ultimate", "usb_selective_suspend": 0, "core_parking_min": 100},
    "MouseSettingsHandler": {"mouse_sensitivity": 11, "smooth_mouse_x_curve": [0, 1]},
    "NicDriverHandler": {"adapter": "Ethernet 2", "properties": {"*RSS": "1", "GigaLite": "1", "PowerSavingMode": "1"}},
    "MemorySettingsHandler": {"disable_paging_executive": 1},
    "ProcessPriorityHandler": {"processes": {"cs2.exe": {"cpu_priority": 3}, "Overwatch.exe": {"cpu_priority": 3}}},
    "WindowsSettingsHandler": {"vrr_optimize": False},
}
# What the owner set afterwards, outside computa.
MINE = {
    "PowerSettingsHandler": {"active_plan": "balanced", "usb_selective_suspend": 0, "core_parking_min": 4},
    "MouseSettingsHandler": {"mouse_sensitivity": 10, "smooth_mouse_x_curve": [0, 1]},
    "NicDriverHandler": {"adapter": "Ethernet 2", "properties": {"*RSS": "1", "GigaLite": "0", "PowerSavingMode": "0"}},
    "MemorySettingsHandler": {"disable_paging_executive": 0},
    "ProcessPriorityHandler": {"processes": {"Overwatch.exe": {"cpu_priority": 2}}},
}


class FakePC:
    """One memory-only handler per component; ``restores`` lists those written to."""

    def __init__(self, folder: Path, state: dict, monkeypatch) -> None:
        self.folder = folder
        self.state = copy.deepcopy(state)
        self.restores: list[str] = []
        monkeypatch.setenv("ABSO_BACKUP_SCAN_WORKERS", "1")
        monkeypatch.setattr(
            "abso.core.backup._get_backup_handlers", lambda: [self._handler(name) for name in self.state]
        )
        monkeypatch.setattr("abso.core.transaction.get_config", lambda: SimpleNamespace(max_backups=20))

    def _handler(self, name: str):
        def restore(_handler, data) -> bool:
            self.restores.append(name)
            self.state[name] = copy.deepcopy(data)
            return True

        return type(name, (), {"backup": lambda _h: copy.deepcopy(self.state[name]), "restore": restore})()

    def set(self, changes: dict) -> None:
        self.state.update(copy.deepcopy(changes))

    def switch(self, profile_id: str, changes: dict, *, success: bool = True):
        """Switch to a profile that sets *changes*, with a fresh list of restores."""
        self.restores.clear()

        def apply(_profile_id):
            self.set(changes)
            return ApplyResult(success=success, error=None if success else "late failure", changed_settings=["x"])

        applier = MagicMock()
        applier.PROFILES = {profile_id: object()}
        applier.validate_profile_prerequisites.return_value = None
        applier._get_profile.return_value = SimpleNamespace(get_handlers=lambda: [])
        applier.apply_profile.side_effect = apply
        applier.verify_profile.return_value = {"all_active": True, "handlers": {}}
        compliance = MagicMock()
        compliance.evaluate.return_value = SimpleNamespace(has_critical=False, warnings=[])
        return ProfileTransactionManager(
            self.folder, applier=applier, compliance_engine=compliance
        ).execute(profile_id)


@pytest.fixture
def pc(tmp_path: Path, monkeypatch) -> FakePC:
    return FakePC(tmp_path, OLD, monkeypatch)


OVERWATCH = {"WindowsSettingsHandler": {"vrr_optimize": True}}


def test_switch_keeps_later_changes_and_undoes_the_last_profile(pc: FakePC) -> None:
    assert pc.switch("overwatch2", OVERWATCH).success is True
    pc.set(MINE)

    assert pc.switch("productivity", {}).success is True

    assert pc.state == {**MINE, "WindowsSettingsHandler": {"vrr_optimize": False}}
    # Settings already right are not rewritten: no network drop, no screen blink.
    assert pc.restores == ["WindowsSettingsHandler"]


def test_later_changes_survive_a_chain_of_switches(pc: FakePC) -> None:
    pc.switch("overwatch2", OVERWATCH)
    pc.set(MINE)
    pc.switch("rivals2-nosync", {"MouseSettingsHandler": {"mouse_sensitivity": 6, "smooth_mouse_x_curve": [0, 1]}})
    assert pc.state["MouseSettingsHandler"]["mouse_sensitivity"] == 6

    pc.switch("productivity", {})

    assert pc.state == {**MINE, "WindowsSettingsHandler": {"vrr_optimize": False}}


def test_backup_from_an_older_version_is_kept_but_not_used_by_a_switch(pc: FakePC) -> None:
    old_id = BackupManager(pc.folder).create_backup(profile_id="brawl-online", backup_type="pre_apply")
    pc.set({**MINE, **OVERWATCH})

    tx = pc.switch("productivity", {})

    assert tx.success is True
    assert pc.state == {**MINE, **OVERWATCH}
    assert pc.restores == []
    assert any(cp.phase == "baseline_restore" and cp.status == "skipped" for cp in tx.checkpoints)
    # It still restores in full when asked for by name.
    BackupManager(pc.folder).restore_backup(old_id)
    assert pc.state == OLD


def test_failed_switch_does_not_become_the_next_baseline(pc: FakePC) -> None:
    good = pc.switch("overwatch2", OVERWATCH)
    pc.set(MINE)
    before = copy.deepcopy(pc.state)

    failed = pc.switch("brawl-online", {"MemorySettingsHandler": {"disable_paging_executive": 7}}, success=False)

    assert failed.rollback_performed is True
    assert pc.state == before
    assert BackupManager(pc.folder).get_baseline_backup().name == good.backup_id


def test_pruning_spares_the_backup_the_next_switch_needs(pc: FakePC) -> None:
    needed = pc.switch("overwatch2", OVERWATCH).backup_id
    manager = BackupManager(pc.folder)
    for _ in range(3):
        manager.create_backup(backup_type="pre_reapply")

    manager.prune(max_backups=1)

    assert manager.get_baseline_backup().name == needed


def test_setting_missing_from_the_record_is_left_alone(pc: FakePC) -> None:
    tx = pc.switch("overwatch2", OVERWATCH)
    record = pc.folder / tx.backup_id / "applied-state.json"
    state = json.loads(record.read_text(encoding="utf-8"))
    del state["WindowsSettingsHandler"]
    record.write_text(json.dumps(state), encoding="utf-8")

    pc.switch("productivity", {})

    assert pc.state["WindowsSettingsHandler"] == {"vrr_optimize": True}


def test_apply_still_succeeds_when_the_record_cannot_be_written(pc: FakePC, monkeypatch) -> None:
    monkeypatch.setattr(BackupManager, "record_applied_state", MagicMock(side_effect=OSError("disk full")))

    tx = pc.switch("overwatch2", OVERWATCH)

    assert tx.success is True
    assert any(cp.phase == "applied_state" and cp.status == "warn" for cp in tx.checkpoints)
