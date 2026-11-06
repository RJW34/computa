"""Slippi Melee (Super Smash Bros. Melee via Dolphin) profile."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from abso.profiles.profile_bases import (
    EmulatorLatencyBaseProfile,
    fso_overrides,
    merge_settings_map,
)

if TYPE_CHECKING:
    from abso.settings.base import SettingsHandler


# Dolphin/Slippi renders SDR; the HDR variants run the game as SDR-in-HDR via
# Windows HDR composition for users who prefer that desktop appearance.
# ABSO has not measured a latency difference from the SDR lane; HDR siblings
# inherit the other settings from their SDR parents.
_HDR_OVERRIDES: dict[str, dict[str, Any]] = {
    "WindowsSettingsHandler": {
        "hdr": True,
        "advanced_color": True,  # Win11 24H2+ WCG pairing
        "auto_hdr": False,  # Dolphin renders true SDR; Auto HDR would inject fake HDR
        # 200 nits paper-white is the standard OLED / Mini-LED starting point
        # for SDR-in-HDR. Driver installs reset this slider; asserting it
        # restores correct tone-mapping so Dolphin doesn't render blown-out.
        "sdr_white_level_nits": 200,
    },
    "GraphicsSettingsHandler": {
        # Keep ACM off so the HDR path tone-maps from the source gamut rather
        # than being clamped to sRGB system-wide by Win11 24H2+ Auto Color
        # Management.
        "disable_auto_color_management": True,
    },
    "ColorProfileSettingsHandler": {
        # Match the OW2-HDR convention: native (no explicit sRGB association).
        # Why native and not srgb? On the OLED panel class this profile was
        # tuned against, applying the sRGB ICC clamp triggered the panel's
        # internal sRGB-simulation picture mode and read as muted. Native
        # passes color through Windows HDR's gamut mapper instead. On a
        # different panel the right choice may be "srgb" — override via
        # ``profile_overrides.<profile-id>.color.icc_profile: srgb`` in
        # abso.yaml if your OLED renders native as oversaturated rather than
        # neutral. Also: the abso.yaml ``color.manage_icc: false`` knob
        # disables ICC management entirely for users who calibrate manually.
        "icc_profile": "native",
        # Restore neutral vibrance on the HDR path — the SDR base
        # applies a -5 compensation for wide-gamut SDR-on-OLED, but
        # Windows HDR composition owns gamut mapping and an extra
        # NVCP pull-down would fight it.
        "digital_vibrance": 50,
    },
}

_STREAMING_OVERRIDES: dict[str, dict[str, Any]] = {
    "WindowsSettingsHandler": {
        "windowed_optimizations": True,
        "vrr_optimize": False,
    },
    "GraphicsSettingsHandler": {
        "disable_global_fso": False,
    },
    "DolphinConfigHandler": {
        "borderless_fullscreen": "True",
    },
    "ProcessPriorityHandler": {
        "cpu_priority": 2,
        "io_priority": 2,
    },
}


# G-SYNC lane. Melee is a fixed 59.94 fps title, far below the panel's VRR
# ceiling, so each frame starts a full-speed scanout the moment it is
# presented: average scanout latency matches the no-sync lane, without the
# tear line or its per-frame timing jitter. Dolphin paces itself, so no FPS
# cap is needed; driver VSync On is only a ceiling safety net.
_GSYNC_OVERRIDES: dict[str, dict[str, Any]] = {
    "NvidiaSettingsHandler": {
        "vsync": "on",
        "vsync_tear_control": "disable",
        "global_vrr_mode": "fullscreen_only",
        # Explicit allow so switching from a no-sync lane (force_off) really
        # re-enables VRR for Slippi instead of relying on the global flip.
        "vrr_app_override": "allow",
        "max_frame_rate": "off",
    },
    "DolphinConfigHandler": {
        # The driver owns sync on the exclusive-fullscreen path.
        "vsync": "False",
        "cpu_thread": "True",
        "game_cpu_thread": "True",
        "game_sync_gpu": "False",
    },
}

# Borderless G-SYNC streaming lanes: windowed VRR plus the Win11 windowed
# optimizations that move Ishiiruka's D3D11 swap chain onto a flip-model path.
_GSYNC_STREAMING_OVERRIDES: dict[str, dict[str, Any]] = {
    "WindowsSettingsHandler": {
        "windowed_optimizations": True,
        "vrr_optimize": True,
    },
    "GraphicsSettingsHandler": {
        "disable_global_fso": False,
    },
    "NvidiaSettingsHandler": {
        "global_vrr_mode": "fullscreen_and_windowed",
    },
    "DolphinConfigHandler": {
        "borderless_fullscreen": "True",
        # Native VSync supplies the windowed presentation path.
        "vsync": "True",
    },
    "ProcessPriorityHandler": {
        "cpu_priority": 2,
        "io_priority": 2,
    },
}

_ADAPTER_POLLING_ROW: dict[str, str] = {
    "category": "Controller",
    "setting": "GameCube Adapter Polling Rate",
    "value": "Consider a 1000 Hz adapter overclock (manual, third-party)",
    "reason": (
        "The official and Mayflash-style GameCube adapters poll at 125 Hz by "
        "default, so input can be up to ~8 ms stale before Dolphin reads it - "
        "more than any OS or driver setting in this profile. Overclocking the "
        "adapter to 1000 Hz is common competitive practice. It needs a "
        "third-party driver tool, some of which change driver-signing "
        "settings; computa does not install or verify it."
    ),
}


def _lag_reduction_code_rows(*, include_visual_buffer: bool) -> list[dict[str, str]]:
    """Guidance for Slippi's lag-reduction Gecko codes (not managed by computa)."""
    if include_visual_buffer:
        value = "Lag Reduction code: PD + VB (performance) for lowest latency"
        reason = (
            "Slippi ships optional Lag Reduction Gecko codes for Melee. PD fixes "
            "controller polling drift; VB removes a frame of visual buffering "
            "(~16.7 ms), which outweighs every OS and driver setting here. VB "
            "makes timing differ from console. Online modes apply Slippi's own "
            "required code set, so this choice mainly matters for offline and "
            "local play. computa does not edit Gecko codes."
        )
    else:
        value = "Lag Reduction code: PD only (no VB)"
        reason = (
            "For console-parity practice keep the polling-drift fix (PD) but "
            "skip VB: VB removes a frame of visual buffering that console Melee "
            "has, so it would break the console timing this profile targets. "
            "computa does not edit Gecko codes."
        )
    return [
        {
            "category": "Game Settings (Gecko Codes)",
            "setting": "Slippi Lag Reduction",
            "value": value,
            "reason": reason,
        }
    ]


def _gsync_display_rows(
    rows: list[dict[str, str]], *, borderless: bool
) -> list[dict[str, str]]:
    """Rewrite the no-sync presentation guidance for the G-SYNC lanes."""
    patched: list[dict[str, str]] = [
        {
            "category": "G-SYNC profile",
            "setting": "Overview",
            "value": "G-SYNC On, driver VSync On, no FPS cap",
            "reason": (
                "Melee runs a fixed 59.94 fps, well inside the VRR range. Each frame "
                "starts a full-speed scanout as soon as it is presented, so average "
                "scanout latency matches the no-sync lane while removing the "
                "crawling tear line and its per-frame timing jitter. Confirm G-SYNC "
                "engages (monitor refresh readout should sit near 60 Hz in-game)."
            ),
        },
    ]
    for row in rows:
        setting = row.get("setting")
        if setting == "G-SYNC":
            row = {
                **row,
                "value": "On" if not borderless else "On (fullscreen and windowed)",
                "reason": (
                    "Enable G-SYNC / G-SYNC Compatible. computa sets the global VRR "
                    "mode and an explicit per-app allow for Slippi Dolphin."
                ),
            }
        elif setting == "V-SYNC (global/per-game)":
            row = {
                **row,
                "value": "On",
                "reason": (
                    "Ceiling safety net only. Dolphin presents at 59.94 fps, far below "
                    "the refresh ceiling, so driver VSync never adds a wait here."
                ),
            }
        elif setting == "Max Frame Rate":
            row = {
                **row,
                "reason": (
                    "Dolphin's emulation clock already paces frames at 59.94 fps; a "
                    "second limiter adds nothing."
                ),
            }
        elif setting == "VSync" and row.get("category") == "Graphics":
            row = {
                **row,
                "value": "On" if borderless else "Off",
                "reason": (
                    "Borderless lane: Dolphin VSync supplies the windowed flip "
                    "presentation path that windowed G-SYNC needs."
                    if borderless
                    else "Exclusive-fullscreen lane: the driver owns sync."
                ),
            }
        elif setting == "Fullscreen Mode":
            if borderless:
                row = {
                    **row,
                    "value": "Borderless Fullscreen",
                    "reason": (
                        "Streaming lane: borderless windowed G-SYNC so OBS and "
                        "overlays can stay running."
                    ),
                }
            else:
                row = {
                    **row,
                    "reason": (
                        "Exclusive fullscreen is the most dependable G-SYNC path for "
                        "Ishiiruka's D3D11 renderer. Use a streaming lane for borderless."
                    ),
                }
        elif setting == "VRR Optimize" and borderless:
            row = {
                **row,
                "value": "On",
                "reason": (
                    "Borderless G-SYNC lane: Windows' windowed-game optimizations move "
                    "Dolphin onto a flip-model path so windowed VRR can engage."
                ),
            }
        elif setting == "High refresh benefit":
            row = {
                **row,
                "value": "Fast scanout per frame (G-SYNC at full panel speed)",
                "reason": (
                    "With G-SYNC each 59.94 fps frame is scanned out at the panel's "
                    "maximum speed (3.3 ms at 300 Hz) instead of 16.7 ms at 60 Hz."
                ),
            }
        elif setting == "Tearing":
            row = {
                **row,
                "value": "None while G-SYNC is engaged",
                "reason": (
                    "Frames are presented on their own refresh cycle. Tearing returns "
                    "only if VRR fails to engage - check the monitor refresh readout."
                ),
            }
        elif setting == "Exclusive Fullscreen vs SDR-in-HDR latency" and borderless:
            row = {
                **row,
                "setting": "Borderless Streaming vs SDR-in-HDR latency",
                "value": "Use Borderless Fullscreen",
            }
        patched.append(row)
    patched.append(
        {
            "category": "Display",
            "setting": "OLED VRR flicker",
            "value": "Watch loading screens and rollback hitches",
            "reason": (
                "At a steady 59.94 fps VRR is stable. Frame-time spikes (loading, "
                "heavy rollback) change the refresh interval and can show as brief "
                "brightness flicker on OLED panels. If that bothers you, use the "
                "no-sync lane."
            ),
        }
    )
    return patched


def _hdr_in_game_guidance() -> list[dict[str, str]]:
    """Manual setup notes specific to running Dolphin/Slippi as SDR-in-HDR."""
    return [
        {
            "category": "Windows HDR",
            "setting": "Use HDR (Settings > System > Display)",
            "value": "On",
            "reason": (
                "Dolphin/Slippi renders SDR. With Windows HDR on, the OS tone-maps "
                "Dolphin's SDR output through the HDR pipeline, which is what gives "
                "the preferred look. Leave HDR enabled at the OS level before launching Slippi."
            ),
        },
        {
            "category": "Windows HDR",
            "setting": "SDR content brightness",
            "value": "Tune until Dolphin matches your preferred SDR brightness",
            "reason": (
                "ABSO sets the SDR-in-HDR paper-white slider to 200 nits as a starting "
                "point. Move it up or down until the Dolphin window looks right for your "
                "panel and ambient light. This is the slider that controls how bright "
                "Dolphin appears inside the HDR desktop."
            ),
        },
        {
            "category": "Windows HDR",
            "setting": "Auto HDR",
            "value": "Off",
            "reason": (
                "Auto HDR forces a fake HDR expansion on SDR content. Dolphin already runs "
                "fine through native SDR-in-HDR tone-mapping; leaving Auto HDR off keeps "
                "color accurate."
            ),
        },
        {
            "category": "Display",
            "setting": "Exclusive Fullscreen vs SDR-in-HDR latency",
            "value": "Compare HDR and SDR frame times on this setup",
            "reason": (
                "SDR output is displayed within the Windows HDR desktop. ABSO "
                "has not measured a latency penalty or benefit on this path. "
                "Compare the SDR sibling on the same OS, driver, and display "
                "when choosing between visual preference and performance."
            ),
        },
    ]


def _streaming_display_mode_rows(
    rows: list[dict[str, str]],
) -> list[dict[str, str]]:
    """Patch strict Slippi presentation guidance for the streaming lanes."""
    patched: list[dict[str, str]] = []
    for row in rows:
        if row.get("setting") == "Fullscreen Mode":
            row = {
                **row,
                "value": "Borderless Fullscreen",
                "reason": (
                    "Streaming lane: uses Dolphin's borderless fullscreen mode "
                    "and Windows windowed optimizations so OBS and overlays can "
                    "stay running."
                ),
            }
        elif row.get("setting") == "Exclusive Fullscreen vs SDR-in-HDR latency":
            row = {
                **row,
                "setting": "Borderless Streaming vs SDR-in-HDR latency",
                "value": "Use Borderless Fullscreen",
                "reason": (
                    "Dolphin renders SDR through Windows HDR on this lane. The "
                    "presentation cost varies by OS, driver, and display and is "
                    "not measured by ABSO."
                ),
            }
        patched.append(row)
    return patched


class SlippiMeleeProfile(EmulatorLatencyBaseProfile):
    """Profile for Super Smash Bros. Melee via Slippi Dolphin.

    Focus: latency-focused no-sync settings for competitive play.
    """

    @property
    def profile_id(self) -> str:
        return "slippi-melee"

    @property
    def display_name(self) -> str:
        return "Super Smash Bros. Melee (Slippi)"

    @property
    def description(self) -> str:
        return "Latency-focused no-sync profile for competitive Melee"

    @property
    def optimization_target(self) -> str:
        return "minimum_latency"

    @property
    def executable_hints(self) -> list[str]:
        return ["Slippi Dolphin.exe", "Dolphin.exe"]

    @property
    def nvidia_binding_executables(self) -> list[str]:
        """Target the Slippi build directly for NVIDIA profile ownership."""
        return ["Slippi Dolphin.exe"]

    @property
    def fullscreen_optimizations_per_exe(self) -> dict[str, bool]:
        # Slippi runs exclusive fullscreen for lowest scanout latency. Disable
        # FSO per-exe so Dolphin is not silently bumped into the composited
        # borderless path for the strict no-sync profile.
        return fso_overrides(self.executable_hints)

    @property
    def allow_unverified_nvidia_profile_reuse(self) -> bool:
        """Allow safe reuse of stable ABSO-managed Slippi driver profiles."""
        return True

    @property
    def nvidia_profile_name(self) -> str | None:
        return "Super Smash Bros. Melee (Slippi)"

    @property
    def nvidia_profile_aliases(self) -> list[str]:
        return [
            "Super Smash Bros. Melee (Slippi Universal)",
            "Super Smash Bros. Melee (Slippi Console-Parity)",
        ]

    # === Validation Metadata Overrides ===

    @property
    def graphics_api(self) -> Literal["dx11", "dx12", "vulkan", "opengl", "unknown"]:
        """Backend is user's choice - Vulkan or DX12 both work well."""
        return "unknown"

    def _additional_handlers(self) -> list[SettingsHandler]:
        from abso.settings.dolphin import DolphinConfigHandler

        return [DolphinConfigHandler()]

    def _settings_overrides(self) -> dict[str, dict[str, Any]]:
        return {
            "WindowsSettingsHandler": {
                # Use max refresh rate for lower scanout time.
                "max_refresh_rate": True,
            },
            "NvidiaSettingsHandler": {
                # No-sync presentation path for fixed-60 emulator play.
                # Per rollback.md canonical spec for Slippi/SSBM
                "low_latency_mode": "on",  # ON recommended; Ultra optional (test both)
                "vsync": "off",  # OFF - removes sync latency entirely
                "vsync_tear_control": "disable",  # Explicit tear control off with VSync OFF
                # VRR off here is a tearing-visibility choice, NOT a latency one.
                # At ~59.94fps on a high-refresh panel VRR is latency-neutral vs
                # no-sync (the VSync-on fallback that costs latency only engages
                # near the refresh ceiling, which fixed-60 content never reaches).
                # This lane keeps VRR off so the presentation path stays a single
                # untouched no-sync pipeline; see the G-SYNC in-game note.
                "vrr_app_override": "force_off",
                "global_vrr_mode": "off",  # Enforce global VRR off for clean no-sync transitions
                "power_management": "prefer_max_performance",
                "shader_cache": "on",
                "threaded_optimization": "off",  # OFF - emulator stability (per canonical spec)
                "max_frame_rate": "off",  # OFF - no artificial limiting
                "triple_buffering": "off",  # OFF - only works with VSync
                # Backend: Experiment with Vulkan and DX12 - both work well.
                # Vulkan often best on NVIDIA/AMD. DX12 + HAGS can also achieve low latency.
                # High refresh still helps via reduced scanout latency even without VRR.
            },
            "DolphinConfigHandler": {
                # Fix Slippi Dolphin configs that get overwritten by Slippi Launcher
                # These are applied every time the profile is activated
                "efb_scale": "1",  # Native resolution keeps GPU work low.
                # TextureScalingType=0 is what disables upscaling. Ishiiruka
                # clamps the factor to 2-5, so 2 is the valid floor; writing 1
                # was clamped back on every run and re-reported as a change.
                "texture_scaling_type": "0",
                "texture_scaling_factor": "2",
                "use_scaling_filter": "False",  # No scaling filter
                "use_deposterize": "False",  # No post-processing
                "backend_multithreading": "False",
                "vsync": "False",
                "reduce_timing_dispersion": "True",  # Ishiiruka-specific: tighter frame timing
                "timing_variance": "8",
                "immediate_xfb_enable": "True",
                "rush_presentation": "False",
                "smooth_presentation": "False",
                "sync_gpu": "False",
                "time_stretching": "False",
                # Previously documented in get_in_game_settings() but never
                # enforced. Slippi Launcher rewrites these configs, which is the
                # whole reason this handler exists, so anything we recommend has
                # to actually be written.
                "efb_access_enable": "False",
                "enable_gpu_texture_decoding": "True",
                "borderless_fullscreen": "False",
            },
        }

    def _detect_dolphin_backend(self) -> Literal["dx11", "dx12", "vulkan", "opengl"] | None:
        """Best-effort detection of the active Dolphin backend.

        Dolphin stores ``GFXBackend`` under ``Dolphin.ini [Core]``. GFX.ini is
        only a fallback for older layouts; reading it alone made detection
        always return None on real Slippi installs, silently disabling every
        backend-aware override below.
        """
        appdata = os.environ.get("APPDATA")
        if not appdata:
            return None

        config_dir = Path(appdata) / "Slippi Launcher" / "netplay" / "User" / "Config"
        match = None
        for ini_name in ("Dolphin.ini", "GFX.ini"):
            ini_path = config_dir / ini_name
            if not ini_path.exists():
                continue
            try:
                content = ini_path.read_text(encoding="utf-8")
            except OSError:
                continue
            match = re.search(r"^GFXBackend\s*=\s*(.+)$", content, re.MULTILINE)
            if match:
                break
        if not match:
            return None

        raw = match.group(1).strip().lower()
        if "d3d11" in raw or "dx11" in raw:
            return "dx11"
        if "d3d12" in raw or "dx12" in raw:
            return "dx12"
        if "vulkan" in raw:
            return "vulkan"
        if "opengl" in raw or raw.startswith("ogl"):
            return "opengl"
        return None

    def get_settings(self, handler_name: str) -> dict[str, Any]:
        """Get handler settings with backend-aware adaptive overrides."""
        settings = super().get_settings(handler_name).copy()
        backend = self._detect_dolphin_backend()

        if handler_name == "NvidiaSettingsHandler" and backend in {"vulkan", "opengl"}:
            # NVIDIA added DX12 support for Low Latency Mode in the 551.23
            # driver family, but Vulkan/OpenGL still do not expose the same
            # driver queue control path.
            settings["low_latency_mode"] = "off"

        if handler_name == "WindowsSettingsHandler":
            # HAGS behavior is backend-dependent for emulators.
            if backend in {"dx11", "opengl"}:
                settings["hags"] = False
            elif backend in {"dx12", "vulkan"}:
                settings["hags"] = True

        return settings

    def get_in_game_settings(self) -> list[dict[str, str]]:
        """Get recommended Dolphin and NVCP settings.

        Latency-focused no-sync settings for competitive Melee.
        Key notes:
        - Backend: Experiment with Vulkan and DX12 (Vulkan often best on NVIDIA/AMD)
        - HAGS: Generally helps with DX12; results vary by system
        - LLM: On recommended; Ultra may work but test for your setup
        - Lower internal resolution reduces GPU work and can reduce render time
        - G-Sync/VSync disabled - a tearing-visibility choice; VRR is
          latency-neutral at fixed 60fps, not a latency regression
        - Results vary by system - always test configurations
        """
        return [
            # === WINDOWS SETTINGS ===
            {
                "category": "Windows Settings",
                "setting": "Hardware Accelerated GPU Scheduling (HAGS)",
                "value": "Backend-aware (DX11/OpenGL: Off, DX12/Vulkan: On)",
                "reason": (
                    "HAGS is adapted to Dolphin backend: disable for DX11/OpenGL paths, "
                    "enable for DX12/Vulkan paths."
                ),
            },
            {
                "category": "Windows Settings",
                "setting": "VRR Optimize",
                "value": "Off (critical!)",
                "reason": (
                    "VRROptimizeEnable=1 keeps Windows compositor logic in the path. "
                    "Disabling may reduce latency for fixed-framerate emulators."
                ),
            },
            # === NVIDIA CONTROL PANEL SETTINGS ===
            {
                "category": "Nvidia Control Panel",
                "setting": "G-SYNC",
                "value": "Off (a tearing tradeoff, not a latency one)",
                "reason": (
                    "This profile disables VRR so the no-sync presentation path stays a "
                    "single untouched pipeline. Be clear on why: at ~59.94fps on a "
                    "high-refresh panel, G-SYNC is latency-NEUTRAL versus VSync-off, not "
                    "worse. The 'VRR adds lag' result comes from running at or near the "
                    "refresh ceiling where the driver's VSync-on fallback engages, which "
                    "fixed-60 content never reaches. What you trade by leaving it off is "
                    "tearing: 59.94fps against a non-integer-multiple refresh makes the "
                    "tear line crawl the panel on a slow cycle. If tearing bothers you "
                    "more than a ~1ms timing difference, enabling G-SYNC costs you "
                    "essentially nothing here."
                ),
            },
            {
                "category": "Nvidia Control Panel",
                "setting": "V-SYNC (global/per-game)",
                "value": "Off",
                "reason": (
                    "Disabling V-SYNC avoids the VSync queueing path and may cause tearing."
                ),
            },
            {
                "category": "Nvidia Control Panel",
                "setting": "Low Latency Mode",
                "value": "Backend-aware (DX11/DX12: On, Vulkan/OpenGL: Off)",
                "reason": (
                    "Driver LLM is most predictable on DX11. DX12 behavior is more "
                    "driver/game dependent; Vulkan/OpenGL paths do not expose the same "
                    "queue-control benefit."
                ),
            },
            {
                "category": "Nvidia Control Panel",
                "setting": "Threaded Optimization",
                "value": "Off",
                "reason": "Reduces driver threading overhead for emulation workloads.",
            },
            {
                "category": "Nvidia Control Panel",
                "setting": "Triple Buffering",
                "value": "Off",
                "reason": "Only works with VSync and adds latency.",
            },
            {
                "category": "Nvidia Control Panel",
                "setting": "Max Frame Rate",
                "value": "Off",
                "reason": "No artificial frame limiting.",
            },
            # === DOLPHIN GRAPHICS SETTINGS ===
            {
                "category": "Graphics",
                "setting": "Backend",
                "value": "Keep your current backend (D3D11 baseline on Ishiiruka builds)",
                "reason": (
                    "The Slippi netplay build is Ishiiruka-derived and its Windows backend "
                    "order starts with D3D11 — the compatibility baseline (2026-08-12 audit). "
                    "Mainline Dolphin's Vulkan-first advice does not transfer to the older "
                    "fork backends; Vulkan/D3D12 are A/B benchmark candidates, not automatic "
                    "upgrades. computa preserves whatever backend you have configured."
                ),
            },
            {
                "category": "Graphics",
                "setting": "VSync",
                "value": "Off",
                "reason": "Disable Dolphin's V-SYNC for the no-sync path (tearing acceptable).",
            },
            {
                "category": "Graphics",
                "setting": "Fullscreen Mode",
                "value": "Exclusive Fullscreen",
                "reason": "Matches the strict fullscreen path this profile configures.",
            },
            {
                "category": "Graphics",
                "setting": "Internal Resolution",
                "value": "Native (1x) or 2x max",
                "reason": (
                    "Lower resolution reduces GPU work and can reduce render time. "
                    "Melee is a 2001 game; native or modest scaling is the safer "
                    "latency-focused default."
                ),
            },
            # === DOLPHIN CONFIG FILES (Ishiiruka/Stable) ===
            # These settings are in GFX.ini and Dolphin.ini
            {
                "category": "GFX.ini [Settings]",
                "setting": "EFBScale",
                "value": "1 (Native)",
                "reason": (
                    "Native resolution keeps GPU work low. Higher EFB scales add render work."
                ),
            },
            {
                "category": "GFX.ini [Settings]",
                "setting": "BackendMultithreading",
                "value": "False",
                "reason": "Reduces driver threading overhead.",
            },
            {
                "category": "GFX.ini [Enhancements]",
                "setting": "UseScalingFilter",
                "value": "False",
                "reason": "Scaling adds GPU overhead.",
            },
            {
                "category": "GFX.ini [Enhancements]",
                "setting": "UseDePosterize",
                "value": "False",
                "reason": "Post-processing adds GPU overhead.",
            },
            {
                "category": "GFX.ini [Enhancements]",
                "setting": "TextureScalingType",
                "value": "0",
                "reason": "0 disables texture upscaling, which adds GPU overhead.",
            },
            {
                "category": "GFX.ini [Enhancements]",
                "setting": "TextureScalingFactor",
                "value": "2 (inert while TextureScalingType = 0)",
                "reason": (
                    "Ishiiruka accepts 2-5 and clamps lower values back to 2, so 2 is "
                    "the stable floor. The factor does nothing while scaling is off."
                ),
            },
            {
                "category": "GFX.ini [Hacks]",
                "setting": "EFBAccessEnable",
                "value": "False",
                "reason": "EFB access is slow - disable for performance.",
            },
            {
                "category": "GFX.ini [Hacks]",
                "setting": "EnableGPUTextureDecoding",
                "value": "True",
                "reason": "Offloads texture decoding to GPU.",
            },
            {
                "category": "Dolphin.ini [Core]",
                "setting": "TimingVariance",
                "value": "8",
                "reason": "Ishiiruka-specific: reduces frame timing variance.",
            },
            {
                "category": "Dolphin.ini [Core]",
                "setting": "ReduceTimingDispersion",
                "value": "True",
                "reason": "Ishiiruka-specific: tighter frame timing.",
            },
            {
                "category": "Dolphin.ini [Core]",
                "setting": "SyncGPU",
                "value": "False",
                "reason": "GPU sync adds latency - disable.",
            },
            {
                "category": "Dolphin.ini [Core]",
                "setting": "ImmediateXFBEnable",
                "value": "True (default for Melee)",
                "reason": "Immediately Present XFB - skips frame buffer queue for lower latency.",
            },
            {
                "category": "Dolphin.ini [Core]",
                "setting": "RushPresentation",
                "value": "Mainline Dolphin only - check your build first",
                "reason": (
                    "Rush Frame Presentation shipped in MAINLINE Dolphin 2512 (Dec 2025). "
                    "Slippi Launcher's netplay Dolphin is historically Ishiiruka-based and "
                    "does NOT have it. ABSO writes the RushPresentation key regardless, so "
                    "seeing it in Dolphin.ini proves nothing - confirm the option actually "
                    "exists under Graphics > Advanced before expecting any effect. Where it "
                    "IS available it is a real latency win worth A/B testing; this profile "
                    "keeps it off by default so the no-sync path stays deterministic."
                ),
            },
            {
                "category": "Dolphin.ini [Core]",
                "setting": "SmoothPresentation",
                "value": "False (enforced)",
                "reason": (
                    "Smooth Frame Presentation deliberately delays presentation by ~1-2ms, "
                    "using previous frame times to even out pacing. It exists to stop poorly "
                    "paced games falling out of a VRR window - it is a pacing aid that COSTS "
                    "latency, not a latency feature. Wrong choice for a no-sync profile. "
                    "Slippi Launcher has been observed re-enabling this, so ABSO now audits it."
                ),
            },
            {
                "category": "Dolphin.ini [Core]",
                "setting": "TimeStretching",
                "value": "False",
                "reason": "Audio time stretching adds processing overhead.",
            },
            {
                "category": "Game Settings (GALE01.ini)",
                "setting": "MMU",
                "value": "False",
                "reason": "Memory Management Unit emulation adds overhead - not needed for Melee.",
            },
            {
                "category": "Game Settings (GALE01.ini)",
                "setting": "FPRF",
                "value": "False",
                "reason": "Floating point result flags add CPU overhead - not needed for Melee.",
            },
            *_lag_reduction_code_rows(include_visual_buffer=True),
            # === AUDIO SETTINGS ===
            {
                "category": "Audio",
                "setting": "Backend",
                "value": "Exclusive WASAPI (Ishiiruka) / Cubeb (Mainline)",
                "reason": "Exclusive mode bypasses the Windows audio mixer and can reduce audio path latency.",
            },
            {
                "category": "Audio",
                "setting": "Latency",
                "value": "Lowest stable setting",
                "reason": "Lower is better, but too low causes crackling.",
            },
            # === CONTROLLER SETTINGS ===
            {
                "category": "Controller",
                "setting": "Adapter Mode",
                "value": "Wii U / Switch mode",
                "reason": "Not PC mode. Native adapter support has lower latency.",
            },
            {
                "category": "Controller",
                "setting": "Background Input",
                "value": "On",
                "reason": "Allows input when alt-tabbed.",
            },
            _ADAPTER_POLLING_ROW,
            # === WHY HIGH REFRESH HELPS WITHOUT VRR ===
            {
                "category": "Display Info",
                "setting": "High refresh benefit",
                "value": "Reduced scanout latency (no G-Sync needed)",
                "reason": (
                    "60fps @ 60Hz = ~17ms scanout, 60fps @ 240Hz = ~4ms scanout. "
                    "This benefit is from faster pixel refresh, NOT from VRR. "
                    "Use your monitor's max refresh rate with G-Sync/VSync OFF for the no-sync path."
                ),
            },
            {
                "category": "Display Info",
                "setting": "Tearing",
                "value": "One slow-crawling tear line",
                "reason": (
                    "Melee is 59.94fps, not 60. Against a refresh rate that is not an exact "
                    "integer multiple of it, the tear line drifts a fraction of the screen "
                    "height per frame and crawls the panel on a repeating cycle - it does not "
                    "sit still, and it is not 'small and fast-moving'. Most players stop "
                    "noticing it; if you do not, G-SYNC removes it at no meaningful latency cost."
                ),
            },
            # === IMPORTANT DISCLAIMER ===
            {
                "category": "Important",
                "setting": "System Variance Disclaimer",
                "value": "Results vary by system",
                "reason": (
                    "Latency improvements depend on your specific GPU, CPU, drivers, and settings. "
                    "Always test configurations rather than assuming one setting is universally best. "
                    "The settings above are starting points - experiment to find what works for you."
                ),
            },
        ]

    def get_post_apply_notes(self) -> list[str]:
        return [
            (
                "Slippi manual: confirm Dolphin backend and controller adapter; "
                "keep your current backend (D3D11 baseline on Ishiiruka builds; "
                "Vulkan/D3D12 are A/B candidates), VSync Off for no-sync."
            )
        ]


class SlippiMeleeUniversalProfile(SlippiMeleeProfile):
    """No-sync Slippi profile with fixed HAGS (initial change may require reboot).

    Unlike the base slippi-melee profile which toggles HAGS based on
    Dolphin backend (DX11/OpenGL: off, DX12/Vulkan: on), this profile
    keeps HAGS always enabled. Applying this profile never requires a
    system restart, matching how Overwatch 2 and other modern titles
    treat HAGS as a fixed system-level setting.

    Tuned for the competitive no-sync path while keeping HAGS fixed.
    Dolphin's own latency features (Immediately Present XFB, Rush Frame
    Presentation) provide far greater latency reduction than any HAGS
    toggle, so fixing HAGS=True avoids unnecessary reboots with no
    meaningful latency penalty.
    """

    @property
    def profile_id(self) -> str:
        return "slippi-melee-universal"

    @property
    def display_name(self) -> str:
        return "Super Smash Bros. Melee (Slippi Universal)"

    @property
    def description(self) -> str:
        return "No-sync competitive path with HAGS fixed on to avoid reapply reboots"

    @property
    def optimization_target(self) -> str:
        return "minimum_latency"

    def get_settings(self, handler_name: str) -> dict[str, Any]:
        """Get handler settings with fixed HAGS, no MPO toggle, and backend-aware LLM.

        HAGS is always True and MPO is never toggled, so applying this
        profile never triggers a reboot requirement. LLM is still adapted
        per-backend since it is a runtime driver setting.
        """
        settings = super().get_settings(handler_name).copy()

        if handler_name == "WindowsSettingsHandler":
            # Fixed HAGS=True - no backend-dependent toggling.
            # Avoids reboot requirement when switching Dolphin backends.
            # HAGS benefit on DX12/Vulkan outweighs marginal DX11/OpenGL cost.
            settings["hags"] = True

        return settings

    def get_in_game_settings(self) -> list[dict[str, str]]:
        base = super().get_in_game_settings()
        # Replace the HAGS entry with fixed-value guidance
        updated = []
        for entry in base:
            if entry.get("setting") == "Hardware Accelerated GPU Scheduling (HAGS)":
                updated.append({
                    "category": "Windows Settings",
                    "setting": "Hardware Accelerated GPU Scheduling (HAGS)",
                    "value": "On (initial change may require reboot)",
                    "reason": (
                        "HAGS is fixed to True regardless of Dolphin backend. An initial "
                        "change or an external HAGS change may still require a reboot. "
                        "ABSO has not measured which HAGS state has lower latency on this setup."
                    ),
                })
            else:
                updated.append(entry)
        return updated


class SlippiMeleeConsoleParityProfile(SlippiMeleeProfile):
    """Console-parity style profile for offline Melee practice on modern displays.

    SYSTEM-WIDE BEHAVIOR WARNING: This profile drops the active display to
    60 Hz via Windows ChangeDisplaySettingsEx. Windows has no per-application
    refresh-rate scoping, so every other app on that display also runs at
    60 Hz until you switch back to a max-refresh profile (every other ABSO
    profile sets ``max_refresh_rate: True``, so switching automatically
    restores your panel's native rate). Do not stay on Console Parity while
    actively using high-refresh apps in parallel.
    """

    @property
    def profile_id(self) -> str:
        return "slippi-melee-console-parity"

    @property
    def display_name(self) -> str:
        return "Super Smash Bros. Melee (Slippi Console-Parity)"

    @property
    def description(self) -> str:
        return (
            "Console-like 60 Hz frame pacing for offline Melee practice. "
            "Drops display to 60 Hz system-wide until you switch profiles."
        )

    @property
    def optimization_target(self) -> str:
        return "balanced"

    def _settings_overrides(self) -> dict[str, dict[str, Any]]:
        return {
            "WindowsSettingsHandler": {
                # Strict console-style pacing is 60 Hz output cadence.
                # NOTE: this is SYSTEM-WIDE — Windows has no per-app refresh
                # scoping. Every other ABSO profile sets max_refresh_rate=True,
                # so switching profiles restores the panel's native rate.
                "refresh_rate": 60,
            },
            "NvidiaSettingsHandler": {
                # Console-parity: fixed 60 Hz VSync cadence. LLM On caps the
                # render queue if back-pressure ever builds; it does not change
                # cadence, so leaving it Off only risked extra queued frames.
                "low_latency_mode": "on",
                "vsync": "on",
                "vsync_tear_control": "disable",
                "vrr_app_override": "force_off",
                "global_vrr_mode": "off",  # Fixed-refresh cadence; VRR lives in the G-SYNC lanes
                "power_management": "prefer_max_performance",
                "shader_cache": "on",
                "threaded_optimization": "off",
                "max_frame_rate": "off",
                "triple_buffering": "off",
            },
            "DolphinConfigHandler": {
                # Keep visual overhead minimal but avoid aggressive presentation shortcuts.
                "efb_scale": "1",
                "texture_scaling_type": "0",
                "texture_scaling_factor": "2",
                "use_scaling_filter": "False",
                "use_deposterize": "False",
                "backend_multithreading": "False",
                "vsync": "True",
                "reduce_timing_dispersion": "True",
                "timing_variance": "8",
                "immediate_xfb_enable": "True",
                "sync_gpu": "False",
                "rush_presentation": "False",
                "smooth_presentation": "False",
                "time_stretching": "False",
                "efb_access_enable": "False",
                "enable_gpu_texture_decoding": "True",
                "borderless_fullscreen": "False",
            },
        }

    def get_in_game_settings(self) -> list[dict[str, str]]:
        return [
            {
                "category": "Profile Goal",
                "setting": "Target",
                "value": "Console-like pacing and feel (offline)",
                "reason": (
                    "Use this when you want closer console-like presentation cadence on an LCD/OLED, "
                    "not the aggressive no-sync path."
                ),
            },
            {
                "category": "Nvidia Control Panel",
                "setting": "V-SYNC (global/per-game)",
                "value": "On",
                "reason": (
                    "Keeps presentation cadence stable and tear-free for practice sessions where feel "
                    "consistency is preferred over the no-sync latency-focused path."
                ),
            },
            {
                "category": "Nvidia Control Panel",
                "setting": "Low Latency Mode",
                "value": "On",
                "reason": (
                    "Caps the driver render queue if VSync back-pressure ever builds. It does "
                    "not change the 60 Hz cadence this profile targets, so it costs nothing."
                ),
            },
            {
                "category": "Windows Display",
                "setting": "Desktop Refresh Rate",
                "value": "60 Hz",
                "reason": (
                    "The profile forces 60 Hz output for stricter console-style cadence on flat panels. "
                    "Switch back to high refresh when using the competitive profile."
                ),
            },
            {
                "category": "Graphics",
                "setting": "Dolphin VSync",
                "value": "On",
                "reason": "Keep VSync enabled in Dolphin for stable, console-style frame presentation.",
            },
            {
                "category": "Dolphin.ini [Core]",
                "setting": "RushPresentation",
                "value": "False",
                "reason": (
                    "Disables aggressive latency-cutting presentation path to preserve a more console-like feel."
                ),
            },
            {
                "category": "Dolphin.ini [Core]",
                "setting": "ImmediateXFBEnable",
                "value": "True (Slippi default)",
                "reason": (
                    "Keep Slippi defaults unless you are running controlled local tests and explicitly "
                    "understand the compatibility/latency tradeoff."
                ),
            },
            {
                "category": "Display",
                "setting": "G-SYNC / VRR",
                "value": "Off (this profile targets console pacing, not minimum latency)",
                "reason": (
                    "Deliberate: 60Hz + VSync reproduces console-style cadence, which is the "
                    "point of this profile. Worth knowing what it costs - 60Hz VSync means "
                    "~16.7ms scanout plus up to a frame of sync wait, where G-SYNC at your "
                    "panel's native refresh would be tear-free at a fraction of that and "
                    "would not require dropping the whole desktop to 60Hz. If you want "
                    "tear-free play rather than console parity specifically, the Slippi "
                    "G-SYNC profile is the better trade."
                ),
            },
            {
                "category": "Display",
                "setting": "59.94 vs 60 Hz cadence",
                "value": "Expect one repeated frame about every 17 seconds",
                "reason": (
                    "Melee runs at 59.94 fps but this profile sets a 60 Hz mode, so with "
                    "VSync On a frame repeats roughly every 16.7 s. Console on a CRT ran at "
                    "59.94 Hz natively. The Slippi G-SYNC profile matches the 59.94 fps "
                    "cadence exactly, without the 60 Hz scanout."
                ),
            },
            *_lag_reduction_code_rows(include_visual_buffer=False),
            _ADAPTER_POLLING_ROW,
        ]

    def get_post_apply_notes(self) -> list[str]:
        return [
            (
                "Slippi manual: use Dolphin VSync On and 60Hz output for "
                "console-parity testing; confirm controller adapter settings."
            )
        ]


class SlippiMeleeHDRProfile(SlippiMeleeProfile):
    """Competitive Slippi profile with Windows HDR on for the preferred HDR desktop appearance.

    Dolphin/Slippi renders SDR; this variant runs the game as SDR-in-HDR via
    Windows HDR composition. Every latency choice from the base
    SlippiMeleeProfile is preserved (VSync OFF, backend-aware LLM, exclusive
    fullscreen, native EFB). The only difference is that Windows HDR is
    enabled and ACM is disabled for the preferred HDR desktop look. A latency
    difference from the SDR path has not been measured by ABSO.
    """

    @property
    def profile_id(self) -> str:
        return "slippi-melee-hdr"

    @property
    def display_name(self) -> str:
        return "Super Smash Bros. Melee (Slippi HDR)"

    @property
    def description(self) -> str:
        return (
            "Windows HDR composition variant of the competitive Slippi profile. "
            "Same no-sync latency contract; Dolphin renders SDR through Windows HDR."
        )

    @property
    def is_sdr_only(self) -> bool:
        return False

    def _settings_overrides(self) -> dict[str, dict[str, Any]]:
        return merge_settings_map(super()._settings_overrides(), _HDR_OVERRIDES)

    def get_in_game_settings(self) -> list[dict[str, str]]:
        return [*_hdr_in_game_guidance(), *super().get_in_game_settings()]


class _SlippiMeleeStreamingMixin:
    """Shared process and presentation policy for Slippi streaming lanes."""

    @property
    def is_capture_safe(self) -> bool:
        return True

    @property
    def fullscreen_optimizations_per_exe(self) -> dict[str, bool]:
        return fso_overrides(self.executable_hints, disabled=False)

    def _settings_overrides(self) -> dict[str, dict[str, Any]]:
        return merge_settings_map(
            super()._settings_overrides(),  # type: ignore[misc]
            _STREAMING_OVERRIDES,
        )

    def get_in_game_settings(self) -> list[dict[str, str]]:
        return _streaming_display_mode_rows(
            super().get_in_game_settings()  # type: ignore[misc]
        )

    def get_post_apply_notes(self) -> list[str]:
        return [
            "Slippi streaming manual: use Borderless Fullscreen and keep "
            "Dolphin VSync Off for this no-sync lane. OBS and overlay processes "
            "remain available."
        ]


class SlippiMeleeCaptureProfile(_SlippiMeleeStreamingMixin, SlippiMeleeProfile):
    """Competitive Slippi SDR lane that preserves streaming processes."""

    @property
    def profile_id(self) -> str:
        return "slippi-melee-capture"

    @property
    def display_name(self) -> str:
        return "Super Smash Bros. Melee (Slippi SDR Streaming)"

    @property
    def description(self) -> str:
        return (
            "Competitive Slippi SDR lane on the borderless windowed path; "
            "preserves OBS, Medal, RTSS, and overlays and keeps game CPU/I/O "
            "priority at Normal so capture is not starved."
        )


class SlippiMeleeHDRCaptureProfile(
    _SlippiMeleeStreamingMixin,
    SlippiMeleeHDRProfile,
):
    """Competitive Slippi SDR-in-HDR lane that preserves streaming processes."""

    @property
    def profile_id(self) -> str:
        return "slippi-melee-hdr-capture"

    @property
    def display_name(self) -> str:
        return "Super Smash Bros. Melee (Slippi HDR Streaming)"

    @property
    def description(self) -> str:
        return (
            "Competitive Slippi SDR-in-HDR lane on the borderless windowed "
            "path; preserves OBS, Medal, RTSS, and overlays and keeps game "
            "CPU/I/O priority at Normal so capture is not starved."
        )

    def get_post_apply_notes(self) -> list[str]:
        return [
            *super().get_post_apply_notes(),
            "Streaming color: default to SDR Streaming for an SDR destination. "
            "Use HDR Streaming only when OBS/output color space or tone mapping "
            "is already intentionally configured; ABSO does not change OBS settings.",
        ]


class SlippiMeleeUniversalHDRProfile(SlippiMeleeUniversalProfile):
    """Universal (HAGS-fixed) Slippi profile with Windows HDR on.

    Mirrors SlippiMeleeUniversalProfile - HAGS stays True regardless of
    Dolphin backend; an initial HAGS change may still require a reboot. HDR is added on
    top via the standard Windows HDR composition path so the day-to-day
    "flip in and out" workflow keeps the preferred HDR desktop appearance without losing the
    fixed HAGS policy.
    """

    @property
    def profile_id(self) -> str:
        return "slippi-melee-universal-hdr"

    @property
    def display_name(self) -> str:
        return "Super Smash Bros. Melee (Slippi Universal HDR)"

    @property
    def description(self) -> str:
        return (
            "HDR variant of the universal Slippi profile. Fixed HAGS on (initial change may require reboot), "
            "no-sync latency contract, Windows HDR for the preferred HDR desktop appearance."
        )

    @property
    def is_sdr_only(self) -> bool:
        return False

    def _settings_overrides(self) -> dict[str, dict[str, Any]]:
        return merge_settings_map(super()._settings_overrides(), _HDR_OVERRIDES)

    def get_in_game_settings(self) -> list[dict[str, str]]:
        return [*_hdr_in_game_guidance(), *super().get_in_game_settings()]


class SlippiMeleeConsoleParityHDRProfile(SlippiMeleeConsoleParityProfile):
    """Console-parity Slippi profile with Windows HDR on for the preferred HDR desktop appearance.

    Mirrors SlippiMeleeConsoleParityProfile - 60 Hz refresh, VSync on for
    stable cadence, no aggressive presentation shortcuts. HDR is added on
    top via the standard Windows HDR composition path. Best fit for offline
    practice sessions where you want console-like feel plus the preferred
    HDR desktop look.
    """

    @property
    def profile_id(self) -> str:
        return "slippi-melee-console-parity-hdr"

    @property
    def display_name(self) -> str:
        return "Super Smash Bros. Melee (Slippi Console-Parity HDR)"

    @property
    def description(self) -> str:
        return (
            "HDR variant of the console-parity Slippi profile. 60 Hz + VSync on, "
            "Windows HDR for the preferred HDR desktop appearance on offline practice sessions."
        )

    @property
    def is_sdr_only(self) -> bool:
        return False

    def _settings_overrides(self) -> dict[str, dict[str, Any]]:
        return merge_settings_map(super()._settings_overrides(), _HDR_OVERRIDES)

    def get_in_game_settings(self) -> list[dict[str, str]]:
        return [*_hdr_in_game_guidance(), *super().get_in_game_settings()]


class SlippiMeleeGSyncProfile(SlippiMeleeProfile):
    """Tear-free G-SYNC lane for competitive Melee.

    Melee's fixed 59.94 fps sits far below the VRR ceiling, so each frame is
    scanned out at full panel speed the moment it is presented. Average
    scanout latency matches the no-sync lane; the tear line and its per-frame
    timing jitter go away. Every other competitive setting is inherited.
    """

    @property
    def profile_id(self) -> str:
        return "slippi-melee-gsync"

    @property
    def display_name(self) -> str:
        return "Super Smash Bros. Melee (Slippi G-SYNC)"

    @property
    def description(self) -> str:
        return (
            "Tear-free G-SYNC lane for competitive Melee; fixed 59.94 fps stays "
            "inside the VRR range, so latency matches the no-sync lane"
        )

    @property
    def requires_confirmed_vrr_support(self) -> bool:
        return True

    @property
    def overlay_compatible_fallback_profile_id(self) -> str | None:
        return "slippi-melee-gsync-capture"

    @property
    def mixed_refresh_safe_fallback_profile_id(self) -> str | None:
        # Matches the Rivals 2 G-SYNC family: fall back to the no-sync lane
        # rather than a borderless VRR path on mixed-refresh desktops.
        return "slippi-melee"

    # Streaming lanes flip this to rewrite the guidance for borderless VRR.
    _gsync_borderless = False

    def _settings_overrides(self) -> dict[str, dict[str, Any]]:
        return merge_settings_map(super()._settings_overrides(), _GSYNC_OVERRIDES)

    def get_in_game_settings(self) -> list[dict[str, str]]:
        return _gsync_display_rows(
            super().get_in_game_settings(), borderless=self._gsync_borderless
        )

    def get_post_apply_notes(self) -> list[str]:
        return [
            "Slippi G-SYNC manual: run Dolphin in exclusive fullscreen with Dolphin "
            "VSync Off, and confirm the monitor's refresh readout sits near 60 Hz "
            "in-game (G-SYNC engaged)."
        ]


class SlippiMeleeGSyncHDRProfile(SlippiMeleeGSyncProfile):
    """G-SYNC Slippi lane with Windows HDR composition of Dolphin's SDR output."""

    @property
    def profile_id(self) -> str:
        return "slippi-melee-gsync-hdr"

    @property
    def display_name(self) -> str:
        return "Super Smash Bros. Melee (Slippi G-SYNC HDR)"

    @property
    def description(self) -> str:
        return (
            "Windows HDR variant of the Slippi G-SYNC lane. Same tear-free VRR "
            "contract; Dolphin renders SDR through Windows HDR."
        )

    @property
    def is_sdr_only(self) -> bool:
        return False

    @property
    def overlay_compatible_fallback_profile_id(self) -> str | None:
        return "slippi-melee-gsync-hdr-capture"

    @property
    def mixed_refresh_safe_fallback_profile_id(self) -> str | None:
        return "slippi-melee-hdr"

    def _settings_overrides(self) -> dict[str, dict[str, Any]]:
        return merge_settings_map(super()._settings_overrides(), _HDR_OVERRIDES)

    def get_in_game_settings(self) -> list[dict[str, str]]:
        # Rewrite the HDR rows too so the borderless lane relabels them.
        return _gsync_display_rows(
            [*_hdr_in_game_guidance(), *SlippiMeleeProfile.get_in_game_settings(self)],
            borderless=self._gsync_borderless,
        )


class _SlippiMeleeGSyncStreamingMixin:
    """Borderless windowed G-SYNC policy for the Slippi streaming lanes."""

    @property
    def is_capture_safe(self) -> bool:
        return True

    @property
    def overlay_compatible_fallback_profile_id(self) -> str | None:
        return None

    @property
    def mixed_refresh_safe_fallback_profile_id(self) -> str | None:
        return None

    @property
    def fullscreen_optimizations_per_exe(self) -> dict[str, bool]:
        return fso_overrides(self.executable_hints, disabled=False)  # type: ignore[attr-defined]

    def _settings_overrides(self) -> dict[str, dict[str, Any]]:
        return merge_settings_map(
            super()._settings_overrides(),  # type: ignore[misc]
            _GSYNC_STREAMING_OVERRIDES,
        )

    # Read by SlippiMeleeGSyncProfile.get_in_game_settings.
    _gsync_borderless = True

    def get_post_apply_notes(self) -> list[str]:
        return [
            "Slippi G-SYNC streaming manual: use Borderless Fullscreen with Dolphin "
            "VSync On. OBS and overlay processes remain available; confirm the "
            "monitor's refresh readout sits near 60 Hz in-game (G-SYNC engaged)."
        ]


class SlippiMeleeGSyncCaptureProfile(_SlippiMeleeGSyncStreamingMixin, SlippiMeleeGSyncProfile):
    """Borderless SDR G-SYNC Slippi lane that preserves streaming processes."""

    @property
    def profile_id(self) -> str:
        return "slippi-melee-gsync-capture"

    @property
    def display_name(self) -> str:
        return "Super Smash Bros. Melee (Slippi G-SYNC SDR Streaming)"

    @property
    def description(self) -> str:
        return (
            "Slippi SDR G-SYNC on the borderless windowed VRR path; preserves OBS, "
            "Medal, RTSS, and overlays and keeps game CPU/I/O priority at Normal."
        )


class SlippiMeleeGSyncHDRCaptureProfile(
    _SlippiMeleeGSyncStreamingMixin,
    SlippiMeleeGSyncHDRProfile,
):
    """Borderless SDR-in-HDR G-SYNC Slippi lane that preserves streaming processes."""

    @property
    def profile_id(self) -> str:
        return "slippi-melee-gsync-hdr-capture"

    @property
    def display_name(self) -> str:
        return "Super Smash Bros. Melee (Slippi G-SYNC HDR Streaming)"

    @property
    def description(self) -> str:
        return (
            "Slippi SDR-in-HDR G-SYNC on the borderless windowed VRR path; preserves "
            "OBS, Medal, RTSS, and overlays and keeps game CPU/I/O priority at Normal."
        )

    def get_post_apply_notes(self) -> list[str]:
        return [
            *super().get_post_apply_notes(),
            "Streaming color: default to the SDR streaming lane for an SDR destination. "
            "Use HDR streaming only when OBS output color space or tone mapping is "
            "already intentionally configured; computa does not change OBS settings.",
        ]
