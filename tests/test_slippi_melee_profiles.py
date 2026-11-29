"""Slippi Melee profile behavior: backend detection, Dolphin targets, G-SYNC lanes."""

from __future__ import annotations

from pathlib import Path

import pytest

from abso.core.linter import ProfileLinter
from abso.profiles.slippi_melee import (
    SlippiMeleeConsoleParityProfile,
    SlippiMeleeGSyncCaptureProfile,
    SlippiMeleeGSyncHDRCaptureProfile,
    SlippiMeleeGSyncHDRProfile,
    SlippiMeleeGSyncProfile,
    SlippiMeleeProfile,
)
from abso.settings.dolphin import DolphinConfigHandler

GSYNC_PROFILES = (
    SlippiMeleeGSyncProfile,
    SlippiMeleeGSyncHDRProfile,
    SlippiMeleeGSyncCaptureProfile,
    SlippiMeleeGSyncHDRCaptureProfile,
)


def _write_slippi_config(appdata: Path, *, dolphin_ini: str, gfx_ini: str = "") -> None:
    config_dir = appdata / "Slippi Launcher" / "netplay" / "User" / "Config"
    config_dir.mkdir(parents=True)
    (config_dir / "Dolphin.ini").write_text(dolphin_ini, encoding="utf-8")
    (config_dir / "GFX.ini").write_text(gfx_ini, encoding="utf-8")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("DX11", "dx11"), ("D3D12", "dx12"), ("Vulkan", "vulkan"), ("OGL", "opengl")],
)
def test_backend_detection_reads_dolphin_ini_core(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raw: str, expected: str
) -> None:
    """Dolphin stores GFXBackend in Dolphin.ini [Core], not GFX.ini."""
    _write_slippi_config(
        tmp_path,
        dolphin_ini=f"[Core]\nGFXBackend = {raw}\n",
        gfx_ini="[Settings]\nEFBScale = 1\n",
    )
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert SlippiMeleeProfile()._detect_dolphin_backend() == expected


def test_backend_detection_falls_back_to_gfx_ini(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_slippi_config(
        tmp_path, dolphin_ini="[Core]\nCPUThread = True\n", gfx_ini="GFXBackend = Vulkan\n"
    )
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert SlippiMeleeProfile()._detect_dolphin_backend() == "vulkan"


def test_detected_vulkan_backend_now_reaches_llm_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End-to-end: a real Dolphin.ini layout drives the backend-aware override."""
    _write_slippi_config(tmp_path, dolphin_ini="[Core]\nGFXBackend = Vulkan\n")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    settings = SlippiMeleeProfile().get_settings("NvidiaSettingsHandler")
    assert settings["low_latency_mode"] == "off"


@pytest.mark.parametrize(
    "profile_cls",
    [SlippiMeleeProfile, SlippiMeleeConsoleParityProfile, *GSYNC_PROFILES],
)
def test_texture_targets_match_handler_audit_rules(profile_cls) -> None:
    """Profiles must write values the audit expects, or every apply churns."""
    settings = profile_cls().get_settings("DolphinConfigHandler")
    for key in ("texture_scaling_type", "texture_scaling_factor"):
        assert settings[key] == DolphinConfigHandler.AUDIT_RULES[key].expected, key


def test_guidance_covers_lag_reduction_codes_and_adapter_polling() -> None:
    rows = {row["setting"]: row for row in SlippiMeleeProfile().get_in_game_settings()}
    assert "PD + VB" in rows["Slippi Lag Reduction"]["value"]
    assert "1000 Hz" in rows["GameCube Adapter Polling Rate"]["value"]

    parity = {row["setting"]: row for row in SlippiMeleeConsoleParityProfile().get_in_game_settings()}
    assert "no VB" in parity["Slippi Lag Reduction"]["value"]
    assert "GameCube Adapter Polling Rate" in parity


def test_guidance_rows_are_unique_per_setting() -> None:
    keys = [(row["category"], row["setting"]) for row in SlippiMeleeProfile().get_in_game_settings()]
    assert len(keys) == len(set(keys))


def test_console_parity_keeps_cadence_with_llm_on() -> None:
    nvidia = SlippiMeleeConsoleParityProfile().get_settings("NvidiaSettingsHandler")
    assert nvidia["low_latency_mode"] == "on"
    assert nvidia["vsync"] == "on"
    assert nvidia["global_vrr_mode"] == "off"


@pytest.mark.parametrize("profile_cls", (SlippiMeleeGSyncProfile, SlippiMeleeGSyncHDRProfile))
def test_strict_gsync_lanes_use_fullscreen_only_vrr(profile_cls) -> None:
    profile = profile_cls()
    nvidia = profile.get_settings("NvidiaSettingsHandler")
    dolphin = profile.get_settings("DolphinConfigHandler")
    windows = profile.get_settings("WindowsSettingsHandler")

    assert nvidia["global_vrr_mode"] == "fullscreen_only"
    assert nvidia["vrr_app_override"] == "allow"
    assert nvidia["vsync"] == "on"
    assert nvidia["max_frame_rate"] == "off"
    assert dolphin["vsync"] == "False"
    assert dolphin["borderless_fullscreen"] == "False"
    assert dolphin["smooth_early_presentation"] == "False"
    assert windows["windowed_optimizations"] is False
    assert windows["vrr_optimize"] is False
    assert profile.requires_confirmed_vrr_support is True
    assert profile.uses_fullscreen_only_vrr_path is True
    assert profile.requires_exact_nvidia_binding is True
    assert profile.is_capture_safe is False
    assert all(profile.fullscreen_optimizations_per_exe.values())


@pytest.mark.parametrize(
    "profile_cls", (SlippiMeleeGSyncCaptureProfile, SlippiMeleeGSyncHDRCaptureProfile)
)
def test_gsync_streaming_lanes_use_borderless_windowed_vrr(profile_cls) -> None:
    profile = profile_cls()
    nvidia = profile.get_settings("NvidiaSettingsHandler")
    dolphin = profile.get_settings("DolphinConfigHandler")
    windows = profile.get_settings("WindowsSettingsHandler")
    priority = profile.get_settings("ProcessPriorityHandler")

    assert nvidia["global_vrr_mode"] == "fullscreen_and_windowed"
    assert nvidia["vrr_app_override"] == "allow"
    assert dolphin["borderless_fullscreen"] == "True"
    assert dolphin["vsync"] == "True"
    assert windows["windowed_optimizations"] is True
    assert windows["vrr_optimize"] is True
    assert priority == {"cpu_priority": 2, "io_priority": 2}
    assert profile.is_capture_safe is True
    assert profile.mixed_refresh_safe_fallback_profile_id is None
    assert profile.overlay_compatible_fallback_profile_id is None
    assert not any(profile.fullscreen_optimizations_per_exe.values())

    rows = {row["setting"]: row["value"] for row in profile.get_in_game_settings()}
    assert rows["Fullscreen Mode"] == "Borderless Fullscreen"
    assert rows["VSync"] == "On"
    assert rows["VRR Optimize"] == "On"


def test_gsync_hdr_lanes_enable_windows_hdr() -> None:
    for profile_cls in (SlippiMeleeGSyncHDRProfile, SlippiMeleeGSyncHDRCaptureProfile):
        windows = profile_cls().get_settings("WindowsSettingsHandler")
        assert windows["hdr"] is True
        assert windows["auto_hdr"] is False


def test_hdr_streaming_relabels_hdr_latency_row() -> None:
    settings = [row["setting"] for row in SlippiMeleeGSyncHDRCaptureProfile().get_in_game_settings()]
    assert "Borderless Streaming vs SDR-in-HDR latency" in settings
    assert "Exclusive Fullscreen vs SDR-in-HDR latency" not in settings


@pytest.mark.parametrize("profile_cls", GSYNC_PROFILES)
def test_gsync_guidance_does_not_keep_no_sync_rows(profile_cls) -> None:
    rows = {row["setting"]: row["value"] for row in profile_cls().get_in_game_settings()}
    assert rows["G-SYNC"].startswith("On")
    assert rows["V-SYNC (global/per-game)"] == "On"
    assert rows["Tearing"] == "None while G-SYNC is engaged"


def test_gsync_fallbacks_point_at_existing_slippi_lanes() -> None:
    assert SlippiMeleeGSyncProfile().mixed_refresh_safe_fallback_profile_id == "slippi-melee"
    assert SlippiMeleeGSyncProfile().overlay_compatible_fallback_profile_id == (
        "slippi-melee-gsync-capture"
    )
    assert SlippiMeleeGSyncHDRProfile().mixed_refresh_safe_fallback_profile_id == (
        "slippi-melee-hdr"
    )
    assert SlippiMeleeGSyncHDRProfile().overlay_compatible_fallback_profile_id == (
        "slippi-melee-gsync-hdr-capture"
    )


@pytest.mark.parametrize("profile_cls", GSYNC_PROFILES)
def test_gsync_lanes_pass_profile_linter(profile_cls) -> None:
    result = ProfileLinter().lint(profile_cls())
    assert not result.has_errors, [issue.code for issue in result.errors]
