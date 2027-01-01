"""Regressions for the faults found reviewing the 2026-12-31 findings branch."""

from __future__ import annotations

import winreg
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from abso.core import updater
from abso.core.backup import BackupManager
from abso.main import cli
from abso.settings.nvidia.nvapi_drs import DRSProfileManager, NVAPIError, NvAPIStatus
from abso.settings.registry import RegistrySettingsHandler
from abso.settings.windows import WindowsSettingsHandler


class _FakeKey:
    def __init__(self, name: str) -> None:
        self.name = name

    def __enter__(self) -> _FakeKey:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None


class _FakeRegistry:
    """In-memory registry; ``unreadable`` names raise PermissionError."""

    def __init__(self, values: dict[str, object], unreadable: set[str] = frozenset()) -> None:
        self.values = dict(values)
        self.unreadable = set(unreadable)

    def query(self, _key: object, name: str) -> tuple[object, int]:
        if name in self.unreadable:
            raise PermissionError(name)
        if name not in self.values:
            raise FileNotFoundError(name)
        return self.values[name], winreg.REG_DWORD

    def delete(self, _key: object, name: str) -> None:
        self.values.pop(name)

    def write(self, _key: object, name: str, _reserved: int, _kind: int, value: object) -> None:
        self.values[name] = value


@pytest.fixture
def fake_registry(monkeypatch: pytest.MonkeyPatch):
    def install(values: dict[str, object], unreadable: set[str] = frozenset()) -> _FakeRegistry:
        reg = _FakeRegistry(values, unreadable)
        monkeypatch.setattr(winreg, "OpenKey", lambda _h, sub, *_a, **_k: _FakeKey(sub))
        monkeypatch.setattr(winreg, "CreateKeyEx", lambda _h, sub, *_a, **_k: _FakeKey(sub))
        monkeypatch.setattr(winreg, "CloseKey", lambda _k: None)
        monkeypatch.setattr(winreg, "QueryValueEx", reg.query)
        monkeypatch.setattr(winreg, "DeleteValue", reg.delete)
        monkeypatch.setattr(winreg, "SetValueEx", reg.write)
        return reg

    return install


def test_registry_restore_never_deletes_a_value_that_was_unreadable(fake_registry) -> None:
    reg = fake_registry(
        {"SystemResponsiveness": 20, "Priority": 2},
        unreadable={"SystemResponsiveness", "GPU Priority"},
    )
    handler = RegistrySettingsHandler()
    with patch.object(handler, "_enumerate_fullscreen_optimizations", return_value={}):
        backup = handler.backup()
    backup.pop("fullscreen_optimizations")

    assert "system_responsiveness" not in backup  # unreadable: unknown
    assert backup["network_throttling"] is None  # proven missing
    assert backup["game_priority"] == {"scheduling_category": None}

    reg.unreadable.clear()
    reg.values |= {"NetworkThrottlingIndex": 10, "Scheduling Category": "High", "GPU Priority": 8}
    with patch.object(handler, "_set_game_priority"):
        assert handler.restore(backup) is True
    assert reg.values == {"SystemResponsiveness": 20, "Priority": 2, "GPU Priority": 8}


def _windows_handler() -> WindowsSettingsHandler:
    handler = WindowsSettingsHandler()
    handler.detect = lambda: {  # type: ignore[method-assign]
        "game_mode": None,
        "hags": None,
        "auto_hdr": None,
        "vrr_optimize": None,
    }
    return handler


def test_windows_backup_keeps_companion_values_and_skips_unreadable_ones(fake_registry) -> None:
    reg = fake_registry(
        {"AllowAutoGameMode": 0, "DirectXUserGlobalSettings": "VRROptimizeEnable=7"},
        unreadable={"HwSchMode"},
    )
    handler = _windows_handler()
    backup = handler.backup()

    assert "hags" not in backup
    assert "vrr_optimize" not in backup  # present, but not a value computa understands
    assert backup["game_mode"] is None and backup["auto_hdr"] is None
    assert backup["allow_auto_game_mode"] == 0
    assert backup["swap_effect_upgrade_cache"] is None

    reg.unreadable.clear()
    reg.values |= {"AutoGameModeEnabled": 1, "AllowAutoGameMode": 1, "HwSchMode": 2}
    reg.values["SwapEffectUpgradeCache"] = 1
    assert handler.restore(backup) is True
    assert reg.values == {
        "AllowAutoGameMode": 0,
        "HwSchMode": 2,
        "DirectXUserGlobalSettings": "VRROptimizeEnable=7",
    }


def test_restore_of_older_backup_leaves_unrecorded_companion_values(fake_registry) -> None:
    reg = fake_registry({"AutoGameModeEnabled": 1, "AllowAutoGameMode": 0})
    assert _windows_handler().restore({"game_mode": None}) is True
    assert reg.values == {"AllowAutoGameMode": 0}


def _summary(active: bool) -> dict:
    return {
        "per_target": [
            {"adapter_low_part": 1, "adapter_high_part": 0, "target_id": 7, "hdr_active": active}
        ]
    }


@pytest.mark.parametrize(
    ("live", "writes", "ok"),
    [
        ([True], 0, True),  # already right: no write, so no blink
        ([False, True], 1, True),
        ([False, False], 1, False),  # nothing changed: the recovery path decides
    ],
)
def test_hdr_restore_writes_only_when_needed_and_checks_the_result(
    live: list[bool], writes: int, ok: bool
) -> None:
    handler = WindowsSettingsHandler()
    row = _summary(True)["per_target"][0] | {"hdr_supported": True}
    luid = SimpleNamespace(LowPart=1, HighPart=0)
    with (
        patch.object(handler, "_get_active_display_targets", return_value=[(luid, 7)]),
        patch.object(handler, "_get_hdr_state_summary", side_effect=[_summary(v) for v in live]),
        patch.object(handler, "_set_target_hdr_state", return_value=True) as setter,
        patch.object(handler, "_set_hdr", return_value={"success": False}) as recover,
        patch("abso.settings.windows.time.sleep"),
    ):
        assert handler._restore_hdr_per_target([row]) is ok
    assert setter.call_count == writes
    assert recover.call_count == (0 if ok else 1)


def test_profile_switch_leaves_nvidia_settings_alone_but_full_restore_undoes_them(
    tmp_path, monkeypatch
) -> None:
    class NvidiaSettingsHandler:
        restore_guarantee = "partial"

        def __init__(self) -> None:
            self.restored = 0

        def backup(self) -> dict:
            return {"success": True, "backend": "nvapi_drs"}

        def restore(self, _data: dict) -> bool:
            self.restored += 1
            return True

    handler = NvidiaSettingsHandler()
    manager = BackupManager(tmp_path)
    monkeypatch.setattr(BackupManager, "handlers", [handler])
    backup_id = manager.create_backup(profile_id="overwatch2", backup_type="pre_switch")

    switch = manager.restore_backup(backup_id, native_config_handlers=set())
    assert handler.restored == 0
    assert switch.preserved_components == ["NvidiaSettingsHandler"]
    assert switch.complete

    assert manager.restore_backup(backup_id).complete
    assert handler.restored == 1


def test_nvidia_snapshot_omits_settings_it_could_not_read() -> None:
    unreadable = DRSProfileManager.SETTING_IDS["low_latency_mode"]
    unset = DRSProfileManager.SETTING_IDS["vsync_mode"]

    def get_info(_handle: object, setting_id: int) -> dict | None:
        if setting_id == unreadable:
            raise NVAPIError("private", NvAPIStatus.NOT_SUPPORTED)
        return None

    snapshot = DRSProfileManager._read_profile_snapshot(
        SimpleNamespace(get_setting_info=get_info), object(), is_base=False
    )
    assert "low_latency_mode" not in snapshot
    assert snapshot["vsync_mode"] == {"setting_id": unset, "present": False, "value": None}


def test_cpu_balance_treats_an_online_profile_as_online_without_the_flag() -> None:
    balancer = MagicMock()
    with (
        patch("abso.core.cpu_balancer.CpuBalancer", balancer),
        patch("abso.core.cpu_balancer._gather_extra_excluded", return_value=set()),
        patch(
            "abso.core.cpu_balancer._resolve_partition",
            return_value={"enable_cpu_sets": True, "steer_game": True},
        ),
    ):
        result = CliRunner().invoke(
            cli, ["cpu-balance", "--pid", "4242", "--profile", "overwatch2-gsync-hdr-capture"]
        )
    assert result.exit_code == 0, result.output
    assert balancer.call_args.kwargs["is_online"] is True
    assert balancer.call_args.kwargs["steer_game"] is False


def test_update_refuses_an_old_signed_release_under_a_newer_tag(tmp_path, monkeypatch) -> None:
    from abso.core import ed25519

    seed, public_key = ed25519.generate_keypair()
    sums = f"# computa 1.0.0\n{'a' * 64}  computa-setup.exe\n".encode()
    signature = ed25519.sign(seed, sums)
    base = "https://github.com/RJW34/computa/releases/download/v9.0.0/"
    monkeypatch.setattr(
        updater,
        "fetch_latest_release",
        lambda **_k: {
            "latest_version": "9.0.0",
            "release_url": base,
            "update_available": True,
            "installer_url": base + "computa-setup.exe",
            "checksums_url": base + "SHA256SUMS.txt",
            "checksums_sig_url": base + "SHA256SUMS.txt.sig",
        },
    )
    monkeypatch.setattr(updater, "is_installed_runtime", lambda *_a: True)
    monkeypatch.setattr(
        updater,
        "_download_bytes_trusted",
        lambda url, **_k: signature if url.endswith(".sig") else sums,
    )
    download = MagicMock()
    monkeypatch.setattr(updater, "_download_file_verified", download)
    result = updater.stage_update(
        current_version="2.0.0",
        state_path=tmp_path / "state.json",
        updates_dir=tmp_path / "updates",
        signing_public_key_hex=public_key.hex(),
    )
    assert "signed for version 1.0.0" in str(result.get("error"))
    download.assert_not_called()
