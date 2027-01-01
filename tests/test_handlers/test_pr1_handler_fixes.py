"""Regression tests for PR-1 critical settings handler fixes."""

from __future__ import annotations

import ctypes
import json
import math
import sys
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from abso.core.models import Issue
from abso.settings.amd import AmdSettingsHandler
from abso.settings.audio import AudioSettingsHandler
from abso.settings.audio_engine import AudioEngineHandler
from abso.settings.color import ColorProfileSettingsHandler
from abso.settings.cpu_affinity import CpuAffinityHandler
from abso.settings.debloat import (
    DebloatHandler,
    RegistryTweak,
    _is_blocked_hkcu_path,
    _is_blocked_hklm_path,
)
from abso.settings.defender_exclusions import DefenderExclusionsHandler
from abso.settings.diablo4_config import Diablo4ConfigHandler, _get_diablo4_local_prefs_path
from abso.settings.diagnostics import DiagnosticsSettingsHandler
from abso.settings.display_range import DisplayColorRangeHandler
from abso.settings.dolphin import DolphinConfigHandler
from abso.settings.graphics import GraphicsSettingsHandler
from abso.settings.memory import MemorySettingsHandler
from abso.settings.mouse import MouseSettingsHandler
from abso.settings.network import NetworkSettingsHandler
from abso.settings.nic_driver import NicDriverHandler
from abso.settings.nvidia import monitor_adaptive_sync
from abso.settings.nvidia.nvapi_display import NvColorSelectionPolicy, NvDynamicRange
from abso.settings.nvidia.nvapi_drs import (
    NVAPIDRS,
    NvAPI_UnicodeString,
    NVAPIError,
    _nvapi_unicode_to_str,
    _str_to_nvapi_unicode,
)
from abso.settings.nvidia.profiles import generate_game_profile
from abso.settings.obs import OBSSettingsHandler
from abso.settings.ow2_config import OW2ConfigHandler, _get_ow2_settings_path
from abso.settings.pagefile import ACK_KEY, PagefileHandler
from abso.settings.process_priority import ProcessPriorityHandler
from abso.settings.registry import RegistrySettingsHandler
from abso.settings.services import ServicesSettingsHandler
from abso.settings.standby_list import StandbyListHandler, StandbyListMonitor
from abso.settings.storage import StorageSettingsHandler
from abso.settings.tasks import TasksSettingsHandler
from abso.settings.ue_game_user_settings import UEGameUserSettingsHandler
from abso.settings.updates import UpdatesSettingsHandler
from abso.settings.vbs_optin import VBSOptInHandler
from abso.settings.visual import VisualSettingsHandler
from abso.settings.windows import WindowsSettingsHandler

# ---------------------------------------------------------------------------
# Color / NVAPI / AMD / Monitor Adaptive Sync / Display Range
# ---------------------------------------------------------------------------


def test_color_nvapi_display_handle_uses_64bit_void_pointer() -> None:
    handler = ColorProfileSettingsHandler()
    handler._nvapi_initialized = True
    recorded_argtypes: list[list[object]] = []

    high_ptr = 0x00007FF812345678

    def fake_get_func(name, _iid, _restype, argtypes):
        recorded_argtypes.append(argtypes)
        if name == "NvAPI_EnumNvidiaDisplayHandle":
            def enum_fn(idx, out_ptr):
                if idx == 0:
                    out_ptr._obj.value = high_ptr
                    return 0
                return -7
            return enum_fn
        return None

    with patch.object(handler, "_nvapi_get_function", side_effect=fake_get_func):
        handles = handler._enumerate_nvidia_display_handles()

    assert len(handles) == 1
    assert isinstance(handles[0], ctypes.c_void_p)
    assert handles[0].value == high_ptr
    assert recorded_argtypes[0][1] is ctypes.POINTER(ctypes.c_void_p)


def test_color_wcs_uses_sdk_enums_and_device_name() -> None:
    handler = ColorProfileSettingsHandler()
    fake_func = MagicMock(return_value=1)
    handler._mscms = SimpleNamespace(WcsSetDefaultColorProfile=fake_func)
    with patch.object(
        handler,
        "_get_primary_monitor_info",
        return_value={"device_name": r"\\.\DISPLAY1", "class_index": "0001"},
    ):
        assert handler._set_icc_via_mscms("sRGB Color Space Profile.icm") is True

    fake_func.assert_called_once_with(
        1, r"\\.\DISPLAY1", 0, 4, 0, "sRGB Color Space Profile.icm"
    )


def test_color_apply_does_not_mutate_caller_dict() -> None:
    handler = ColorProfileSettingsHandler()
    caller_settings = {"icc_profile": "srgb", "digital_vibrance": 55}
    fake_cfg = SimpleNamespace(
        color=SimpleNamespace(
            manage_icc=False,
            icc_profile=None,
            manage_vibrance=False,
            digital_vibrance=None,
        )
    )
    with patch("abso.core.config.get_config", return_value=fake_cfg):
        handler.apply(caller_settings)

    assert caller_settings == {"icc_profile": "srgb", "digital_vibrance": 55}


def test_nvapi_error_handles_unknown_status_code() -> None:
    err = NVAPIError("test", status=-99999)
    assert err.status == -99999
    assert "UNKNOWN(-99999)" in str(err)


def test_nvapi_unicode_handles_surrogate_pairs() -> None:
    arr = NvAPI_UnicodeString()
    text = "Game\U0001F3AE"  # 4 BMP chars + 1 surrogate pair = 6 UTF-16 code units
    _str_to_nvapi_unicode(text, arr)
    assert arr[6] == 0
    assert _nvapi_unicode_to_str(arr).encode("utf-16-le", "surrogatepass").decode("utf-16-le") == text


def test_nvapi_drs_exit_propagates_save_error_and_unloads() -> None:
    drs = NVAPIDRS()
    drs._dirty = True
    with (
        patch.object(drs, "save_settings", side_effect=RuntimeError("save failed")),
        patch.object(drs, "destroy_session") as mock_destroy,
        patch.object(drs, "unload") as mock_unload,
        pytest.raises(RuntimeError, match="save failed"),
    ):
        drs.__exit__(None, None, None)

    mock_destroy.assert_called_once()
    mock_unload.assert_called_once()


def test_monitor_adaptive_sync_skips_retries_on_non_retryable() -> None:
    with (
        patch.object(
            monitor_adaptive_sync,
            "_try_adaptive_sync_toggle",
            return_value={"success": False, "error": "Unknown controller", "retryable": False},
        ) as mock_try,
        patch.object(monitor_adaptive_sync.time, "sleep") as mock_sleep,
    ):
        res = monitor_adaptive_sync.set_monitor_adaptive_sync(True, retries=3, retry_delay=1.0)

    assert res["success"] is False
    assert mock_try.call_count == 1
    mock_sleep.assert_not_called()


def test_monitor_adaptive_sync_defers_cleanup_on_timeout() -> None:
    gate = threading.Event()
    destroyed = threading.Event()

    def slow_set_vcp(_h, _c, _v):
        gate.wait(timeout=2.0)
        return 1

    fake_dxva2 = SimpleNamespace(SetVCPFeature=slow_set_vcp)
    with (
        patch.object(monitor_adaptive_sync.ctypes, "windll", SimpleNamespace(dxva2=fake_dxva2)),
        patch.object(
            monitor_adaptive_sync,
            "_destroy_physical_monitors",
            side_effect=lambda *_a: destroyed.set(),
        ),
    ):
        ok, timed_out = monitor_adaptive_sync._set_vcp(
            1, 0xE6, 1, timeout=0.05, cleanup_on_timeout=(1, MagicMock())
        )
        assert ok is False
        assert timed_out is True
        assert not destroyed.is_set()
        gate.set()
        assert destroyed.wait(timeout=1.0)


def test_display_range_restore_preserves_color_selection_policy() -> None:
    handler = DisplayColorRangeHandler()
    fake_nvdisp = MagicMock()
    fake_nvdisp.enumerate_display_ids.return_value = [101]
    fake_nvdisp.set_dynamic_range.return_value = {"success": True, "changed": True}
    with patch.object(handler, "_ensure_nvapi", return_value=fake_nvdisp):
        ok = handler.restore(
            {
                "displays": [
                    {
                        "display_id": 101,
                        "dynamic_range": int(NvDynamicRange.VESA),
                        "color_selection_policy": int(NvColorSelectionPolicy.DEFAULT),
                    }
                ]
            }
        )
    assert ok is True
    fake_nvdisp.set_dynamic_range.assert_called_once_with(
        101, NvDynamicRange.VESA, policy=NvColorSelectionPolicy.DEFAULT
    )


def test_nvidia_profiles_xml_escapes_special_chars() -> None:
    path = generate_game_profile({}, ["Game&1.exe"], "Dungeons & Dragons <Test>")
    try:
        content = path.read_text(encoding="utf-16")
        assert "Dungeons &amp; Dragons &lt;Test&gt;" in content
        assert "<string>Game&amp;1.exe</string>" in content
    finally:
        path.unlink(missing_ok=True)


def test_amd_ignores_ryzen_igpu_when_nvidia_dgpu_present(monkeypatch) -> None:
    fake_wmi = SimpleNamespace(
        WMI=lambda: SimpleNamespace(
            Win32_VideoController=lambda: [
                SimpleNamespace(Name="AMD Radeon(TM) Graphics"),
                SimpleNamespace(Name="NVIDIA GeForce RTX 4090"),
            ]
        )
    )
    monkeypatch.setitem(sys.modules, "wmi", fake_wmi)
    assert AmdSettingsHandler._detect_amd_gpu() is False


def test_amd_restore_skips_none_driver_values(monkeypatch) -> None:
    monkeypatch.setattr(AmdSettingsHandler, "_amd_present_cached", True)
    writes: list[tuple] = []
    monkeypatch.setattr(
        "abso.settings.amd._write_reg_dword",
        lambda h, s, n, v: writes.append((h, s, n, v)),
    )
    assert (
        AmdSettingsHandler().restore(
            {"enable_ulps": None, "large_page": None, "thermal_throttling": None}
        )
        is True
    )
    assert writes == []


# ---------------------------------------------------------------------------
# Services / Debloat / Pagefile / CPU Affinity / NIC / Diagnostics
# ---------------------------------------------------------------------------


def test_services_sc_config_separates_start_equals_token() -> None:
    with patch("abso.settings.services.subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")
        res = ServicesSettingsHandler()._set_service_start_type("SysMain", 4)
    assert res["success"] is True
    argv = mock_run.call_args.args[0]
    assert argv == ["sc", "config", "SysMain", "start=", "disabled"]


def test_services_restore_restarts_running_and_propagates_failure() -> None:
    handler = ServicesSettingsHandler()
    with (
        patch.object(handler, "_set_service_start_type", return_value={"success": True}),
        patch.object(handler, "_start_service", return_value=True) as mock_start,
    ):
        assert (
            handler.restore(
                {"services": {"SysMain": {"exists": True, "start_type": 2, "state": "running"}}}
            )
            is True
        )
    mock_start.assert_called_once_with("SysMain")

    with patch.object(
        handler, "_set_service_start_type", return_value={"success": False, "error": "denied"}
    ):
        assert (
            handler.restore({"services": {"SysMain": {"exists": True, "start_type": 2}}}) is False
        )


def test_debloat_blocks_real_hklm_hkcu_paths_and_appx_injection() -> None:
    assert _is_blocked_hklm_path(r"SYSTEM\CurrentControlSet\Services\Foo") is True
    assert _is_blocked_hklm_path(r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Schedule\TaskCache") is True
    assert _is_blocked_hklm_path(r"SOFTWARE\Policies\Microsoft\Windows\System\Scripts") is True
    assert _is_blocked_hkcu_path(r"Software\Microsoft\Windows\CurrentVersion\Run") is True

    handler = DebloatHandler(tier=3)
    assert handler.restore_guarantee == "partial"

    with patch("abso.settings.debloat.subprocess.run") as mock_run:
        assert handler._is_appx_installed("Foo'; calc.exe; '") is False
        assert handler._remove_appx_package("Foo'; calc.exe; '") is False
        mock_run.assert_not_called()

    tweak = RegistryTweak(
        name="bad",
        tier=1,
        description="",
        hive="HKCU",
        key=r"Software\Microsoft\Windows\CurrentVersion\Run",
        value="Evil",
        reg_type="SZ",
        desired="calc.exe",
        default="",
    )
    with pytest.raises(ValueError, match="persistence-sensitive HKCU"):
        handler._write_registry_value(tweak, "calc.exe")


def test_pagefile_rejects_injection_and_surfaces_nonzero_exit() -> None:
    handler = PagefileHandler()
    with pytest.raises(ValueError, match="Invalid pagefile path"):
        handler._set_fixed_pagefile(4096, 8192, name='C:\\pagefile.sys"; calc.exe; #')

    with patch("abso.settings.pagefile.subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=1, stdout="", stderr="Access denied")
        res = handler.apply({ACK_KEY: True})
    assert res["success"] is False
    assert "Access denied" in (res["error"] or "")

    # Unreadable backup (automatic_managed=None) must not disable auto pagefile.
    with patch.object(handler, "_set_automatic_managed") as mock_set_auto:
        assert handler.restore({"automatic_managed": None, "pagefiles": []}) is True
        mock_set_auto.assert_not_called()


def test_cpu_affinity_accepts_full_path_and_64bit_mask() -> None:
    handler = CpuAffinityHandler()
    with (
        patch.object(handler, "_set_appcompat_affinity") as mock_set_app,
        patch.object(handler, "_set_running_process_affinity") as mock_set_live,
    ):
        res = handler.apply(
            {"strategy": "custom", "affinity_mask": (1 << 64) - 1, "executables": [r"C:\Games\game.exe"]}
        )
    assert res["success"] is True
    mock_set_app.assert_called_once_with(r"C:\Games\game.exe", (1 << 64) - 1)
    mock_set_live.assert_called_once_with(r"C:\Games\game.exe", (1 << 64) - 1)


def test_nic_driver_batch_restarts_adapter_on_success() -> None:
    handler = NicDriverHandler()
    captured_scripts: list[str] = []

    def fake_run(script: str):
        captured_scripts.append(script)
        return MagicMock(
            returncode=0,
            stdout=json.dumps([{"Keyword": "*EEE", "Success": True, "Error": None}]),
            stderr="",
        )

    with patch.object(handler, "_run_ps", side_effect=fake_run):
        outcomes = handler._set_properties("Ethernet", {"*EEE": "0"})

    assert outcomes["*EEE"]["success"] is True
    assert "Restart-NetAdapter" in captured_scripts[0]


def test_diagnostics_does_not_call_wmic_or_check_system32_dstorage() -> None:
    handler = DiagnosticsSettingsHandler()
    with patch("abso.settings.diagnostics.subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=json.dumps([{"BusType": "NVMe", "FriendlyName": "Samsung 990 PRO"}]),
        )
        assert handler._has_nvme_disk() is True
        assert mock_run.call_args.args[0][0] == "powershell"

    with patch(
        "abso.settings.diagnostics.detect_os_release",
        return_value=SimpleNamespace(at_least=lambda b: b <= 26100),
    ):
        assert handler._directstorage_runtime_present() is True


# ---------------------------------------------------------------------------
# OBS / Defender / Windows / Graphics / System Handlers
# ---------------------------------------------------------------------------


def test_obs_preserves_percent_filename_formatting_and_merges_encoder(tmp_path: Path) -> None:
    profiles_dir = tmp_path / "basic" / "profiles"
    prof = profiles_dir / "Default"
    prof.mkdir(parents=True)
    basic_ini = prof / "basic.ini"
    basic_ini.write_text(
        "[Output]\nFilenameFormatting=%CCYY-%MM-%DD %hh-%mm-%ss\nMode=Advanced\n"
        "[Audio]\nSampleRate=48000\n",
        encoding="utf-8",
    )
    (prof / "streamEncoder.json").write_text(
        json.dumps({"bitrate": 4000, "custom_keep": "yes"}), encoding="utf-8"
    )

    handler = OBSSettingsHandler(obs_path=tmp_path)
    res = handler.apply(
        {
            "profile": "Default",
            "low_latency": True,
            "stream_encoder": {"bitrate": 6000},
        }
    )
    assert res["success"] is True
    updated_ini = basic_ini.read_text(encoding="utf-8")
    assert "FilenameFormatting = %CCYY-%MM-%DD %hh-%mm-%ss" in updated_ini
    assert "SampleRate = 48000" in updated_ini
    assert "LowLatencyEnable = true" in updated_ini

    merged_enc = json.loads((prof / "streamEncoder.json").read_text(encoding="utf-8"))
    assert merged_enc == {"bitrate": 6000, "custom_keep": "yes"}


def test_defender_unreadable_backup_refuses_to_wipe_and_rejects_unsafe_paths() -> None:
    handler = DefenderExclusionsHandler()
    with (
        patch.object(handler, "_run_ps") as mock_ps,
        patch.object(handler, "_current_exclusions", return_value=[r"C:\UserDev"]),
    ):
        assert handler.restore({"exclusion_paths": [], "readable": False}) is True
        mock_ps.assert_not_called()

    with (
        patch.object(handler, "_defender_active", return_value=True),
        patch.object(handler, "_current_exclusions", return_value=[]),
        patch.object(handler, "_run_ps") as mock_ps,
    ):
        res = handler.apply({"exclusion_paths": ["C:\\", r"C:\Games\*"]})
    assert res["success"] is False
    mock_ps.assert_not_called()


def test_windows_restore_skips_none_and_hags_verify_respects_reboot_pending() -> None:
    handler = WindowsSettingsHandler()
    with (
        patch.object(handler, "apply", return_value={"success": True}) as mock_apply,
        patch.object(handler, "_delete_reg_value") as mock_delete,
    ):
        ok = handler.restore(
            {
                "game_mode": True,
                "refresh_rate": None,
                "hags": None,
                "vbs": True,
                "hdr_active": False,
                "max_refresh_rate": 300,
            }
        )
    assert ok is True
    mock_apply.assert_called_once_with({"game_mode": True})
    assert any(call.args[2] == "HwSchMode" for call in mock_delete.call_args_list)

    with patch.object(handler, "_detect_for_verify", return_value={"hags": True}):
        v = handler.verify_active(
            {"hags": True, "_reboot_pending": True, "_reboot_reasons": ["HAGS toggled"]}
        )
    assert v["all_active"] is False
    assert v["settings"]["hags"]["reboot_required"] is True
    assert "hags" in v["pending_reboot_gated_settings"]


def test_graphics_restore_restores_acm() -> None:
    handler = GraphicsSettingsHandler()
    with patch.object(handler, "_restore_auto_color_management") as mock_acm:
        assert (
            handler.restore({"auto_color_management": {"global": True, "per_monitor": {}}})
            is True
        )
    mock_acm.assert_called_once_with({"global": True, "per_monitor": {}})


def test_storage_restore_skips_none_and_trim_prefers_ntfs() -> None:
    handler = StorageSettingsHandler()
    with (
        patch.object(handler, "_set_trim_enabled") as mock_trim,
        patch.object(handler, "_set_8dot3_disabled") as mock_8dot3,
    ):
        assert handler.restore({"trim_enabled": None, "short_names_disabled": None}) is True
        mock_trim.assert_not_called()
        mock_8dot3.assert_not_called()

    with patch("abso.settings.storage.subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout="NTFS DisableDeleteNotify = 1\nReFS DisableDeleteNotify = 0\n",
        )
        assert handler._get_trim_enabled() is False


def test_registry_restore_skips_none_and_missing_appcompat_returns_false() -> None:
    handler = RegistrySettingsHandler()
    with (
        patch.object(handler, "_set_system_responsiveness") as mock_set,
        patch.object(handler, "_delete_reg_value") as mock_delete,
    ):
        assert handler.restore({"system_responsiveness": None}) is True
        mock_set.assert_not_called()
        assert any(call.args[2] == "SystemResponsiveness" for call in mock_delete.call_args_list)

    with patch("abso.settings.registry.winreg.OpenKey", side_effect=FileNotFoundError):
        assert handler._get_fullscreen_optimization(r"C:\Games\game.exe") is False


def test_updates_paused_checks_expiry_timestamp() -> None:
    handler = UpdatesSettingsHandler()
    past = (datetime.now(UTC) - timedelta(days=5)).isoformat()
    future = (datetime.now(UTC) + timedelta(days=5)).isoformat()

    with (
        patch("abso.settings.updates.winreg.OpenKey", return_value=MagicMock()),
        patch("abso.settings.updates.winreg.CloseKey"),
        patch("abso.settings.updates.winreg.QueryValueEx", return_value=(past, 1)),
    ):
        assert handler._get_updates_paused() is False

    with (
        patch("abso.settings.updates.winreg.OpenKey", return_value=MagicMock()),
        patch("abso.settings.updates.winreg.CloseKey"),
        patch("abso.settings.updates.winreg.QueryValueEx", return_value=(future, 1)),
    ):
        assert handler._get_updates_paused() is True


def test_visual_fx_enum_and_menu_show_delay_restore() -> None:
    handler = VisualSettingsHandler()
    with (
        patch("abso.settings.visual.winreg.OpenKey", return_value=MagicMock()),
        patch("abso.settings.visual.winreg.CloseKey"),
        patch("abso.settings.visual.winreg.QueryValueEx", return_value=(2, 4)),
    ):
        assert handler._get_visual_fx_setting() == "best_performance"

    with patch.object(handler, "_set_menu_show_delay") as mock_delay:
        assert handler.restore({"menu_show_delay": "50", "transparency": None}) is True
    mock_delay.assert_called_once_with("50")


def test_audio_engine_prefers_highest_role0_timestamp_among_multiple_active() -> None:
    older = (1000).to_bytes(8, "little")
    newer = (9999).to_bytes(8, "little")

    def fake_open(_hive, path, *_a):
        return path

    def fake_query(key, name):
        if name == "DeviceState":
            return (1, 4)
        if name == "Role:0":
            return (newer if key.endswith("{headset}") else older, 3)
        raise FileNotFoundError(name)

    with (
        patch("abso.settings.audio_engine.winreg.OpenKey", side_effect=fake_open),
        patch("abso.settings.audio_engine.winreg.CloseKey"),
        patch(
            "abso.settings.audio_engine.winreg.EnumKey",
            side_effect=["{hdmi}", "{headset}", OSError("end")],
        ),
        patch("abso.settings.audio_engine.winreg.QueryValueEx", side_effect=fake_query),
    ):
        assert AudioEngineHandler._find_active_device_guid() == "{headset}"


def test_audio_unreadable_snapshot_skips_delete() -> None:
    handler = AudioSettingsHandler()
    with patch("abso.settings.audio.winreg.OpenKey") as mock_open:
        assert handler._restore_audio_task_state({"readable": False, "values": {"Priority": None}}) is True
        mock_open.assert_not_called()


def test_network_detects_dhcp_gateway_and_propagates_all_write_failures() -> None:
    handler = NetworkSettingsHandler()

    def fake_query(_key, name):
        if name == "DefaultGateway":
            raise FileNotFoundError
        if name == "DhcpDefaultGateway":
            return (["192.168.1.1"], 7)
        raise FileNotFoundError

    with (
        patch.object(handler, "_get_interface_guids", return_value=["{dhcp-nic}"]),
        patch("abso.settings.network.winreg.OpenKey", return_value=MagicMock()),
        patch("abso.settings.network.winreg.CloseKey"),
        patch("abso.settings.network.winreg.QueryValueEx", side_effect=fake_query),
    ):
        assert handler._get_active_interface_guids() == ["{dhcp-nic}"]

    with (
        patch.object(handler, "_get_active_interface_guids", return_value=["{nic}"]),
        patch("abso.settings.network.winreg.OpenKey", side_effect=PermissionError("denied")),
        pytest.raises(PermissionError),
    ):
        handler._apply_to_all_interfaces({"TcpAckFrequency": 1})


def test_mouse_set_speed_notifies_win32() -> None:
    handler = MouseSettingsHandler()
    with (
        patch("abso.settings.mouse.winreg.OpenKey", return_value=MagicMock()),
        patch("abso.settings.mouse.winreg.SetValueEx"),
        patch("abso.settings.mouse.winreg.CloseKey"),
        patch.object(handler, "_notify_settings_change") as mock_notify,
    ):
        handler._set_mouse_speed(0)
    mock_notify.assert_called_once()


def test_process_priority_discovery_survives_permission_error() -> None:
    handler = ProcessPriorityHandler()

    def fake_open(_parent, sub, *_a):
        if sub == r"Protected.exe\PerfOptions":
            raise PermissionError("locked")
        return MagicMock()

    with (
        patch("abso.settings.process_priority.winreg.OpenKey", side_effect=fake_open),
        patch("abso.settings.process_priority.winreg.CloseKey"),
        patch(
            "abso.settings.process_priority.winreg.EnumKey",
            side_effect=["Protected.exe", "Game.exe", OSError("end")],
        ),
    ):
        assert handler._discover_configured_executables() == ["Game.exe"]


def test_memory_verify_respects_reboot_pending_and_checks_clear_pagefile() -> None:
    handler = MemorySettingsHandler()
    with patch.object(
        handler,
        "detect",
        return_value={
            "large_system_cache": 0,
            "disable_paging_executive": 1,
            "clear_page_file_at_shutdown": 0,
        },
    ):
        v = handler.verify_active(
            {
                "disable_paging_executive": 1,
                "clear_page_file_at_shutdown": 1,
                "_reboot_pending": True,
                "_reboot_reasons": ["DisablePagingExecutive"],
            }
        )
    assert v["all_active"] is False
    assert v["settings"]["disable_paging_executive"]["reboot_required"] is True
    assert v["settings"]["clear_page_file_at_shutdown"]["active"] is False


def test_standby_list_contract_and_monitor_threshold_alias() -> None:
    handler = StandbyListHandler()
    assert handler.restore_guarantee == "ephemeral"
    with patch.object(handler, "clear_standby_list") as mock_clear:
        assert handler.apply({})["success"] is True
        mock_clear.assert_not_called()

    mon = StandbyListMonitor(threshold_mb=2048)
    assert mon._free_threshold_mb == 2048


def test_tasks_restore_propagates_failure() -> None:
    handler = TasksSettingsHandler()
    task = next(iter(TasksSettingsHandler.GAMING_TASKS))
    with patch.object(
        handler, "_set_task_enabled", return_value={"success": False, "error": "denied"}
    ):
        assert (
            handler.restore(
                {"tasks": {task: {"exists": True, "scheduled_task_state": "Enabled"}}}
            )
            is False
        )


def test_vbs_optin_dism_uses_english_flag() -> None:
    with patch("abso.settings.vbs_optin.subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0, stdout="State : Disabled\n")
        assert VBSOptInHandler()._read_vmp_feature_enabled() is False
    assert "/English" in mock_run.call_args.args[0]


# ---------------------------------------------------------------------------
# Game Config Handlers (Dolphin, OW2, Diablo4, UE)
# ---------------------------------------------------------------------------


def test_dolphin_audit_returns_issues_and_upsert_scopes_section(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path))
    handler = DolphinConfigHandler()
    content = "[Other]\nVSync = False\n\n[Hardware]\nVSync = False\n"
    updated, old, changed = handler._upsert_value(content, "Hardware", "VSync", "True")
    assert changed is True and old == "False"
    assert "[Other]\nVSync = False" in updated
    assert "[Hardware]\nVSync = True" in updated

    # Audit returns Issue objects.
    with patch.object(
        handler,
        "detect",
        return_value={"slippi_installed": True, "current_settings": {"SyncGPU": "True"}},
    ):
        issues = handler.audit()
    assert len(issues) == 1
    assert isinstance(issues[0], Issue)


def test_ow2_onedrive_path_and_fail_closed_auto_vrr(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    od_ini = tmp_path / "OneDrive" / "Documents" / "Overwatch" / "Settings" / "Settings_v0.ini"
    od_ini.parent.mkdir(parents=True)
    od_ini.write_text('[Render.13]\nWindowMode = "1"\n', encoding="utf-8")
    assert _get_ow2_settings_path() == od_ini

    handler = OW2ConfigHandler()
    with patch(
        "abso.settings.nvidia.NvidiaSettingsHandler._detect_primary_refresh_rate",
        return_value=None,
    ):
        res = handler.apply({"auto_vrr_fps_cap": True, "_reboot_pending": False})
        assert res["success"] is False
        ver = handler.verify_active({"auto_vrr_fps_cap": True, "_reboot_pending": False})
        assert ver["all_active"] is False


def test_diablo4_and_ue_reject_bool_and_nonfinite_numbers(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    od_prefs = tmp_path / "OneDrive" / "Documents" / "Diablo IV" / "LocalPrefs.txt"
    od_prefs.parent.mkdir(parents=True)
    od_prefs.write_text('Vsync "0"\n', encoding="utf-8")
    assert _get_diablo4_local_prefs_path() == od_prefs

    d4 = Diablo4ConfigHandler()
    assert d4._convert_value("hdr_white_point", True) is None
    assert d4._convert_value("hdr_white_point", math.nan) is None
    assert d4._convert_value("hdr_white_point", math.inf) is None
    assert d4._convert_value("refresh_rate", True) is None

    ue = UEGameUserSettingsHandler()
    assert ue._convert_value("frame_rate_limit", True) is None
    assert ue._convert_value("frame_rate_limit", math.nan) is None
    assert ue._convert_value("frame_rate_limit", math.inf) is None
