"""NIP profile generation utilities."""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from .presets import NVIDIA_PRESETS, NvidiaSettingDecimalIDs, NvidiaSettingValues

logger = logging.getLogger(__name__)


def generate_preset_profile(preset_name: str, preset: dict[str, Any] | None = None) -> Path:
    """Generate a .nip profile file from a preset configuration.

    Args:
        preset_name: Name of the preset.
        preset: Preset configuration dict. If None, looks up from NVIDIA_PRESETS.

    Returns:
        Path to the generated .nip file.
    """
    if preset is None:
        preset = NVIDIA_PRESETS.get(preset_name, {})
    settings = preset.get("settings", {})
    return generate_custom_profile(settings, f"abso_{preset_name}")


def generate_custom_profile(settings: dict[str, Any], profile_name: str = "abso_custom") -> Path:
    """Generate a minimal .nip profile with specified settings.

    NPI .nip files use UTF-16 XML with decimal setting IDs and values.
    This targets the global "Base Profile" - use generate_game_profile()
    for per-game profiles.

    Args:
        settings: Dictionary of setting names to values.
        profile_name: Name for the profile.

    Returns:
        Path to the generated .nip file.
    """
    # Build settings XML using shared helper
    settings_xml = _build_settings_xml(settings)

    nip_content = f'''<?xml version="1.0" encoding="utf-16"?>
<ArrayOfProfile>
  <Profile>
    <ProfileName>Base Profile</ProfileName>
    <Executeables />
    <Settings>
      {settings_xml}
    </Settings>
  </Profile>
</ArrayOfProfile>
'''

    # Write to temp file with UTF-16 encoding (with BOM)
    temp_dir = Path(tempfile.gettempdir()) / "abso_nvidia"
    temp_dir.mkdir(parents=True, exist_ok=True)

    profile_path = temp_dir / f"{profile_name}.nip"
    profile_path.write_text(nip_content, encoding="utf-16")

    logger.debug(f"Generated NIP profile at: {profile_path}")
    return profile_path


def generate_game_profile(
    settings: dict[str, Any],
    executables: list[str],
    game_name: str = "ABSO Game"
) -> Path:
    """Generate a per-game .nip profile with specific executables.

    Unlike generate_custom_profile which targets the global "Base Profile",
    this function creates a profile that applies only to specified executables.

    Args:
        settings: Dictionary of Nvidia settings to apply.
        executables: List of executable names (e.g., ["Game.exe", "Game-Shipping.exe"]).
        game_name: Human-readable game name for the profile.

    Returns:
        Path to the generated .nip file.
    """
    # Build settings XML (reuse existing logic)
    xml_settings = _build_settings_xml(settings)

    # Build executables XML
    executables_xml = _build_executables_xml(executables)

    # Use game-specific profile name
    profile_name = f"ABSO - {game_name}"
    # Sanitize filename: remove/replace characters that are invalid in filenames
    safe_filename = game_name.lower()
    for char in [" ", ":", "/", "\\", "<", ">", "|", "?", "*", "\"", "'"]:
        safe_filename = safe_filename.replace(char, "_")
    # Collapse multiple underscores
    while "__" in safe_filename:
        safe_filename = safe_filename.replace("__", "_")
    safe_filename = safe_filename.strip("_")

    # Construct NIP XML with executables
    nip_content = f'''<?xml version="1.0" encoding="utf-16"?>
<ArrayOfProfile>
  <Profile>
    <ProfileName>{xml_escape(profile_name)}</ProfileName>
    <Executeables>
      {executables_xml}
    </Executeables>
    <Settings>
      {xml_settings}
    </Settings>
  </Profile>
</ArrayOfProfile>
'''

    # Write to temp file with UTF-16 encoding (with BOM)
    temp_dir = Path(tempfile.gettempdir()) / "abso_nvidia"
    temp_dir.mkdir(parents=True, exist_ok=True)

    profile_path = temp_dir / f"abso_game_{safe_filename}.nip"
    profile_path.write_text(nip_content, encoding="utf-16")

    logger.debug(f"Generated per-game NIP profile at: {profile_path}")
    logger.debug(f"Profile targets executables: {executables}")
    return profile_path


def _build_settings_xml(settings: dict[str, Any]) -> str:
    """Build XML string for settings list."""
    from .nvapi_drs import DRSProfileManager

    xml_settings = []

    if "low_latency_mode" in settings:
        for name, value in DRSProfileManager.low_latency_native_settings(settings["low_latency_mode"]).items():
            if value is None:
                raise ValueError("NIP export cannot remove a Low Latency Mode override")
            xml_settings.append(_make_setting_xml(DRSProfileManager.SETTING_IDS[name], value))

    if "power_management" in settings:
        value = get_setting_value(settings["power_management"], "power")
        xml_settings.append(_make_setting_xml(NvidiaSettingDecimalIDs.POWER_MANAGEMENT, value))

    if "vsync" in settings:
        value = get_setting_value(settings["vsync"], "vsync")
        xml_settings.append(_make_setting_xml(NvidiaSettingDecimalIDs.VSYNC, value))

    tear_control = settings.get("vsync_tear_control")
    sync_mode = str(settings.get("vsync", "")).lower()
    if sync_mode in DRSProfileManager.VSYNC_COMPANION_TEAR and tear_control is None:
        tear_control = DRSProfileManager.VSYNC_COMPANION_TEAR[sync_mode]
    if tear_control is not None:
        _, value = DRSProfileManager()._resolve_setting("vsync_tear_control", tear_control)
        xml_settings.append(_make_setting_xml(NvidiaSettingDecimalIDs.VSYNC_TEAR_CONTROL, value))

    if "max_frame_rate" in settings:
        value = get_setting_value(settings["max_frame_rate"], "framerate")
        xml_settings.append(_make_setting_xml(NvidiaSettingDecimalIDs.MAX_FRAME_RATE, value))

    if "shader_cache" in settings:
        value = get_setting_value(settings["shader_cache"], "shader_cache")
        xml_settings.append(_make_setting_xml(NvidiaSettingDecimalIDs.SHADER_CACHE, value))

    if "threaded_optimization" in settings:
        value = get_setting_value(settings["threaded_optimization"], "threaded")
        xml_settings.append(_make_setting_xml(NvidiaSettingDecimalIDs.THREADED_OPTIMIZATION, value))

    if "vrr_app_override" in settings:
        value = get_setting_value(settings["vrr_app_override"], "vrr_app_override")
        xml_settings.append(_make_setting_xml(NvidiaSettingDecimalIDs.VRR_APP_OVERRIDE, value))

    if "triple_buffering" in settings:
        value = get_setting_value(settings["triple_buffering"], "triple_buffering")
        xml_settings.append(_make_setting_xml(NvidiaSettingDecimalIDs.TRIPLE_BUFFERING, value))

    if "vulkan_present_method" in settings:
        value = get_setting_value(settings["vulkan_present_method"], "vulkan_present_method")
        xml_settings.append(_make_setting_xml(NvidiaSettingDecimalIDs.VULKAN_PRESENT_METHOD, value))

    return "\n      ".join(xml_settings)


def _build_executables_xml(executables: list[str]) -> str:
    """Build XML string for executables list."""
    if not executables:
        return ""
    return "\n      ".join(f"<string>{xml_escape(exe)}</string>" for exe in executables)


def _make_setting_xml(setting_id: int, value: int) -> str:
    """Create XML for a single setting using decimal format."""
    return f'''<ProfileSetting>
        <SettingID>{setting_id}</SettingID>
        <SettingValue>{value}</SettingValue>
      </ProfileSetting>'''


def get_setting_value(value: str, setting_type: str) -> int:
    """Convert setting string to decimal value.

    Args:
        value: Human-readable setting value.
        setting_type: Type of setting for value mapping.

    Returns:
        Decimal value for the setting.
    """
    if setting_type == "low_latency":
        mapping = {"off": 0, "on": 1, "ultra": 2}
        return mapping.get(value.lower(), 0)

    elif setting_type == "power":
        mapping = {"adaptive": 0, "prefer_max_performance": 1, "optimal": 2}
        return mapping.get(value.lower(), 1)

    elif setting_type == "vsync":
        from .nvapi_drs import DRSProfileManager

        return DRSProfileManager.VSYNC_VALUES.get(value.lower(), NvidiaSettingValues.VSYNC_OFF)

    elif setting_type == "framerate":
        if value.lower() == "off":
            return 0
        try:
            return int(value)
        except ValueError:
            return 0

    elif setting_type == "shader_cache":
        from .nvapi_drs import DRSProfileManager

        _, enabled = DRSProfileManager()._resolve_setting("shader_cache", value)
        # A NIP value cannot express deleting an override; use the SDK's
        # enabled default. Native DRS apply deletes it for "default".
        return NvidiaSettingValues.SHADER_CACHE_ENABLED_DEFAULT if enabled is None else enabled

    elif setting_type == "threaded":
        mapping = {"auto": 0, "on": 1, "off": 2}
        return mapping.get(value.lower(), 0)

    elif setting_type == "vrr_app_override":
        # G-Sync per-application override
        mapping = {
            "allow": 0,           # Enable G-Sync (default)
            "force_off": 1,       # Force G-Sync OFF
            "disallow": 2,        # Disallow VRR
            "ulmb": 3,            # Use ULMB instead
            "fixed_refresh": 4,   # Fixed refresh rate
        }
        return mapping.get(value.lower(), 0)

    elif setting_type == "vulkan_present_method":
        mapping = {
            "native": 0,
            "prefer_native": 0,
            "dxgi_swapchain": 1,
            "prefer_layered_dxgi": 1,
            "auto": 2,
        }
        return mapping.get(value.lower(), 2)

    elif setting_type == "triple_buffering":
        mapping = {"off": 0, "on": 1}
        return mapping.get(value.lower(), 0)

    return 0
