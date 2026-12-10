"""Generic hardware-calibrated gaming profiles for any game.

These profiles tune system-level Windows, display, GPU, and background-load
policies without assuming a specific game's config files, executable name,
or author-specific monitor calibration.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from abso.profiles.base import BaseProfile, DisplayPathRequirements
from abso.profiles.profile_bases import (
    NEUTRAL_VIBRANCE,
    build_standard_handlers,
    merged_handler_settings,
    preserve_baseline_system_policy,
)

if TYPE_CHECKING:
    from abso.settings.base import SettingsHandler


class _GenericGamingBaseProfile(BaseProfile):
    """Shared base for game-agnostic system-level gaming profiles."""

    _gsync: bool = False
    _capture: bool = False

    @property
    def optimization_target(self) -> str:
        return "balanced" if self._gsync else "minimum_latency"

    @property
    def is_online_profile(self) -> bool:
        # Conservative online-safe posture so generic lanes work safely with
        # online anti-cheat titles without tripping RollbackGuard.
        return True

    @property
    def is_sdr_only(self) -> bool:
        # Leave the user's current SDR/HDR mode untouched on generic lanes.
        return False

    @property
    def is_capture_safe(self) -> bool:
        return self._capture

    @property
    def requires_confirmed_vrr_support(self) -> bool:
        return self._gsync

    @property
    def executable_hints(self) -> list[str]:
        return []

    @property
    def nvidia_binding_executables(self) -> list[str]:
        return []

    @property
    def xbox_mode(self) -> Literal["off", "on", "leave"]:
        return "off"

    @property
    def ai_agents(self) -> Literal["off", "on", "leave"]:
        return "off"

    @property
    def display_path_requirements(self) -> DisplayPathRequirements:
        return DisplayPathRequirements(
            require_overlay_free_path=self._gsync and not self._capture,
        )

    @property
    def overlay_compatible_fallback_profile_id(self) -> str | None:
        return "gaming-streaming" if self._gsync and not self._capture else None

    @property
    def mixed_refresh_safe_fallback_profile_id(self) -> str | None:
        return "gaming-nosync" if self._gsync and not self._capture else None

    def get_handlers(self) -> list[SettingsHandler]:
        handlers = build_standard_handlers(
            self,
            include_mouse=True,
            include_cpu_affinity=False,
        )
        # Generic profiles do not bind per-game IFEO priorities.
        return [
            handler
            for handler in handlers
            if handler.__class__.__name__ != "ProcessPriorityHandler"
        ]

    def _base_settings(self) -> dict[str, dict[str, Any]]:
        windows: dict[str, Any] = {
            "game_mode": True,
            "game_bar": False,
            "game_dvr": False,
            "hags": True,
            "max_refresh_rate": True,
            "windowed_optimizations": self._capture,
            "vrr_optimize": self._capture,
        }
        nvidia: dict[str, Any] = {
            "low_latency_mode": "on",
            "vsync": "on" if self._gsync else "off",
            "vsync_tear_control": "disable",
            "vsync_vrr_control": "enable" if self._gsync else "disable",
            "vrr_app_override": "allow" if self._gsync else "force_off",
            "global_vrr_mode": (
                "fullscreen_and_windowed"
                if self._capture
                else "fullscreen_only"
                if self._gsync
                else "off"
            ),
            "max_frame_rate": "off",
            "auto_vrr_fps_cap": self._gsync,
        }
        settings: dict[str, dict[str, Any]] = {
            "WindowsSettingsHandler": windows,
            "PowerSettingsHandler": {},
            "RegistrySettingsHandler": {},
            "NvidiaSettingsHandler": nvidia,
            "NetworkSettingsHandler": {
                "disable_nagle": False,
                "preset": "default",
            },
            "MouseSettingsHandler": {
                "disable_acceleration": True,
                "set_linear_curve": True,
            },
            "GraphicsSettingsHandler": {
                "disable_global_fso": False,
            },
            "ColorProfileSettingsHandler": {
                "digital_vibrance": NEUTRAL_VIBRANCE,
                "show_osd_guidance": False,
                "game_type": "balanced" if self._gsync else "competitive_fps",
            },
            "DisplayColorRangeHandler": {
                "dynamic_range": "full",
            },
        }
        return preserve_baseline_system_policy(settings)

    def _settings_overrides(self) -> dict[str, dict[str, Any]]:
        return {}

    def get_settings(self, handler_name: str) -> dict[str, Any]:
        return merged_handler_settings(self, handler_name)

    def get_in_game_settings(self) -> list[dict[str, str]]:
        if self._capture:
            return [
                {
                    "category": "Display",
                    "setting": "Display Mode",
                    "value": "Borderless Windowed",
                    "reason": "Keeps OBS, Medal, RTSS, and overlays available on the windowed VRR path.",
                },
                {
                    "category": "Display",
                    "setting": "Frame Rate Cap",
                    "value": "In-game cap at refresh - 3 (or let driver ceiling hold)",
                    "reason": "Keeps frame pacing inside the monitor's VRR range without hitting VSync latency.",
                },
            ]
        if self._gsync:
            return [
                {
                    "category": "Display",
                    "setting": "Display Mode",
                    "value": "Fullscreen (Exclusive)",
                    "reason": "Smooth tear-free delivery on the fullscreen-only VRR path.",
                },
                {
                    "category": "Display",
                    "setting": "NVIDIA Reflex / AMD Anti-Lag",
                    "value": "Enable in-game if available",
                    "reason": "Native low-latency pacing lowers render-queue delay when GPU-bound.",
                },
            ]
        return [
            {
                "category": "Display",
                "setting": "VSync",
                "value": "Off",
                "reason": "No-sync lane prioritizes raw input latency and allows tearing.",
            },
            {
                "category": "Display",
                "setting": "NVIDIA Reflex / AMD Anti-Lag",
                "value": "Enable in-game if available",
                "reason": "Reduces render-queue latency when GPU-bound.",
            },
        ]


class GamingGSyncProfile(_GenericGamingBaseProfile):
    """Generic VRR / G-SYNC gaming profile for any PC game."""

    _gsync = True
    _capture = False

    @property
    def profile_id(self) -> str:
        return "gaming-gsync"

    @property
    def display_name(self) -> str:
        return "Generic Gaming - G-SYNC / VRR"

    @property
    def description(self) -> str:
        return (
            "Hardware-calibrated VRR / G-SYNC gaming profile for any game. "
            "Sets max refresh rate, refresh - 3 VRR ceiling, Game Mode, and "
            "linear mouse input while preserving monitor color calibration."
        )


class GamingNoSyncProfile(_GenericGamingBaseProfile):
    """Generic minimum-latency no-sync gaming profile for any PC game."""

    _gsync = False
    _capture = False

    @property
    def profile_id(self) -> str:
        return "gaming-nosync"

    @property
    def display_name(self) -> str:
        return "Generic Gaming - No Sync"

    @property
    def description(self) -> str:
        return (
            "Hardware-calibrated no-sync gaming profile for any game. "
            "Disables VSync and VRR for minimum latency, sets max refresh rate "
            "and linear mouse input while preserving monitor color calibration."
        )


class GamingStreamingProfile(_GenericGamingBaseProfile):
    """Generic capture-safe VRR gaming profile for streaming and recording."""

    _gsync = True
    _capture = True

    @property
    def profile_id(self) -> str:
        return "gaming-streaming"

    @property
    def display_name(self) -> str:
        return "Generic Gaming - Streaming / Capture"

    @property
    def description(self) -> str:
        return (
            "Capture-safe borderless VRR gaming profile for any game. "
            "Keeps OBS, Medal, RTSS, and overlays running while optimizing "
            "Windows and GPU pacing."
        )
