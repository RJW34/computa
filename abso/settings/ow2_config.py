"""Overwatch 2 game config handler.

Manages OW2's Settings_v0.ini to pre-configure latency-critical render
settings before launch.  OW2 uses a quoted INI format inside versioned
``[Render.X]`` sections::

    [Render.13]
    WindowMode = "1"
    VerticalSyncEnabled = "1"

This handler uses custom extract/upsert helpers (following the Dolphin
handler pattern) instead of ``config_safety.apply_ini_key_patch`` because
the latter does not preserve OW2's quoted-value format.
"""

from __future__ import annotations

import logging
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from abso.core.config_safety import validate_allowed_keys
from abso.core.models import Issue
from abso.settings.base import SettingsHandler
from abso.utils.atomic_io import atomic_write_text

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Module-level helper
# ---------------------------------------------------------------------------

def _get_known_documents_dir() -> Path | None:
    """Resolve the Windows Known Folder Documents path via SHGetKnownFolderPath."""
    try:
        import ctypes
        import uuid

        class _GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", ctypes.c_ulong),
                ("Data2", ctypes.c_ushort),
                ("Data3", ctypes.c_ushort),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        folder_id = uuid.UUID("FDD39AD0-238F-46AF-ADB4-6C85480369C7")
        guid = _GUID.from_buffer_copy(folder_id.bytes_le)
        shell32 = ctypes.WinDLL("shell32")
        ole32 = ctypes.WinDLL("ole32")
        shell32.SHGetKnownFolderPath.argtypes = [
            ctypes.POINTER(_GUID),
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_wchar_p),
        ]
        shell32.SHGetKnownFolderPath.restype = ctypes.c_long
        ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        path_ptr = ctypes.c_wchar_p()
        hr = shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(path_ptr))
        if hr == 0 and path_ptr.value:
            try:
                return Path(path_ptr.value)
            finally:
                ole32.CoTaskMemFree(path_ptr)
    except Exception:
        pass
    return None


def _iter_ow2_settings_dirs() -> list[Path]:
    """Return candidate OW2 Settings directories in standard Documents roots."""
    import os

    userprofile = os.environ.get("USERPROFILE")
    if not userprofile:
        return []

    rel = Path("Overwatch") / "Settings"
    candidates = [
        Path(userprofile) / "Documents" / rel,
        Path(userprofile) / "OneDrive" / "Documents" / rel,
    ]
    try:
        real_home = Path.home().resolve()
        if Path(userprofile).resolve() == real_home:
            known_docs = _get_known_documents_dir()
            if known_docs is not None:
                candidates.append(known_docs / rel)
    except OSError:
        pass
    return candidates


def _get_ow2_existing_settings_dir() -> Path | None:
    """Return an existing OW2 Settings directory, or *None* if absent."""
    for settings_dir in _iter_ow2_settings_dirs():
        if settings_dir.is_dir():
            return settings_dir
    return None


def _get_ow2_settings_path() -> Path | None:
    """Return the path to OW2's Settings_v0.ini, or *None* if not found.

    Supports standard ``%USERPROFILE%\\Documents``, OneDrive Known Folder Move
    (``%USERPROFILE%\\OneDrive\\Documents``), and redirected Windows Documents
    folders via ``SHGetKnownFolderPath(FOLDERID_Documents)``.
    """
    for settings_dir in _iter_ow2_settings_dirs():
        candidate = settings_dir / "Settings_v0.ini"
        if candidate.is_file():
            return candidate
    return None


# ---------------------------------------------------------------------------
# Handler
# ---------------------------------------------------------------------------

class OW2ConfigHandler(SettingsHandler):
    """Enforces OW2 render settings for ABSO profiles.

    Patches values inside the ``[Render.X]`` section of
    ``%USERPROFILE%\\Documents\\Overwatch\\Settings\\Settings_v0.ini``.
    """

    is_critical_verify = True
    AUTO_VRR_FPS_CAP_KEY = "auto_vrr_fps_cap"
    VRR_CAP_POLICY_KEY = "vrr_cap_policy"

    # ReflexMode is the in-game NVIDIA Reflex toggle. ABSO deliberately leaves
    # this choice to the user in-game, but it lives in the [Render.X] section
    # ABSO already parses,
    # so it can be read back to confirm the user's manual Reflex step. A profile
    # declares the expected mode via ``expected_reflex_mode`` and verify surfaces
    # a non-blocking manual-step confirmation.
    EXPECTED_REFLEX_MODE_KEY = "expected_reflex_mode"
    ACCEPTED_REFLEX_MODES_KEY = "accepted_reflex_modes"
    REFLEX_MODE_INI_KEY = "ReflexMode"
    REFLEX_MODE_LABELS = {0: "Disabled", 1: "Enabled", 2: "Enabled + Boost"}

    # Matches versioned render section headers like [Render.13]
    RENDER_SECTION_RE = re.compile(r"^\[Render\.\d+\]$")

    # Matches any Key = "value" pair inside a section
    _KV_RE = re.compile(r'^\s*([A-Za-z0-9_]+)\s*=\s*"([^"]*)"\s*$')

    # Profile snake_case key -> INI key inside [Render.X]
    MUTABLE_SETTINGS: dict[str, str] = {
        "window_mode": "WindowMode",
        "fullscreen_window": "FullscreenWindow",
        "fullscreen_window_enabled": "FullscreenWindowEnabled",
        "windowed_fullscreen": "WindowedFullscreen",
        # LimitToRefresh is a different/legacy key, not proof of the VSync
        # toggle. Preserve it as unowned rather than guessing its meaning.
        "vsync": "VerticalSyncEnabled",
        "reduce_buffering": "CpuForceSyncEnabled",
        "dynamic_render_scale": "UseGPUScale",
        "dynamic_render_scale_v2": "DynamicRenderScale",
        "frame_rate_cap": "FrameRateCap",
        "use_custom_frame_rates": "UseCustomFrameRates",
        "render_scale": "RenderScale",
        "gfx_preset": "GFXPresetLevel",
        "effects_quality": "EffectsQuality",
        "texture_detail": "TextureDetail",
        "model_quality": "ModelQuality",
        "aa_detail": "AADetail",
        "upscaling": "HighQualityUpsample",
        "triple_buffering": "TripleBufferingEnabled",
        "show_fps": "ShowFPSCounter",
        "show_latency": "ShowIND",
        "hdr": "HDR",
    }

    # Settings that accept bool-like input and are stored as "0"/"1" in the INI.
    # Kept as a class constant so new boolean keys only need one addition.
    BOOL_SETTINGS: frozenset[str] = frozenset({
        "vsync", "reduce_buffering", "dynamic_render_scale", "dynamic_render_scale_v2",
        "use_custom_frame_rates",
        "fullscreen_window", "fullscreen_window_enabled", "windowed_fullscreen",
        "upscaling", "triple_buffering", "show_fps", "show_latency",
        "hdr",
    })

    RECENT_TDR_DAYS = 30

    # Keys that must never be mutated by automation.
    PROTECTED_INI_KEYS: set[str] = {
        "MouseSensitivity",
        "MouseSensitivityY",
        "MouseSensitivityHero",
        "KeyBinds",
        "KeyBindsV2",
        "CrosshairSettings",
        "CrosshairSettingsV2",
        REFLEX_MODE_INI_KEY,
    }

    # ------------------------------------------------------------------
    # SettingsHandler interface
    # ------------------------------------------------------------------

    def detect(self) -> dict[str, Any]:
        """Detect current OW2 render settings."""
        ini_path = _get_ow2_settings_path()
        if not ini_path:
            return {"config_found": False}

        result: dict[str, Any] = {"config_found": True, "config_path": str(ini_path)}

        try:
            content = ini_path.read_text(encoding="utf-8", errors="replace")
            lines = content.splitlines()
            render_values = self._parse_render_section(lines)

            # Map INI keys back to snake_case profile keys
            ini_to_profile = {v: k for k, v in self.MUTABLE_SETTINGS.items()}
            for ini_key, raw_value in render_values.items():
                profile_key = ini_to_profile.get(ini_key)
                if profile_key is not None:
                    result[profile_key] = self._coerce_detected(raw_value)

            # Read-only diagnostics (never in MUTABLE_SETTINGS).
            if "PhysicsQuality" in render_values:
                result["physics_quality"] = self._coerce_detected(
                    render_values["PhysicsQuality"]
                )
            if "LastTDR" in render_values:
                result["last_tdr"] = self._coerce_detected(render_values["LastTDR"])
            if "MaxTonemapLuminance" in render_values:
                result["max_tonemap_luminance"] = self._coerce_detected(
                    render_values["MaxTonemapLuminance"]
                )
            # ReflexMode is read-only (never in MUTABLE_SETTINGS), surfaced so the
            # manual in-game Reflex toggle can be confirmed.
            if self.REFLEX_MODE_INI_KEY in render_values:
                result["reflex_mode"] = self._coerce_detected(
                    render_values[self.REFLEX_MODE_INI_KEY]
                )
        except Exception as e:
            logger.error("Failed to read OW2 config: %s", e)

        return result

    def audit(self) -> list[Issue]:
        """Check for OW2 config settings that conflict with ABSO profiles."""
        issues: list[Issue] = []
        current = self.detect()

        if not current.get("config_found"):
            return issues

        # VSync is profile-dependent: borderless G-SYNC uses the native toggle,
        # whereas no-sync lanes disable it. verify_active checks that contract.
        # Reduce Buffering is also a profile policy, not a universally optimal
        # toggle. Verify the requested value without a generic On/Off warning.

        if current.get("triple_buffering") == 1:
            issues.append(Issue(
                title="OW2 Triple Buffering enabled",
                severity="warning",
                current_value="On",
                optimal_value="Off",
                explanation=(
                    "ABSO profiles disable this extra buffering option; its latency effect "
                    "depends on the active synchronization and presentation path."
                ),
                category="game_config",
            ))

        physics = current.get("physics_quality")
        gfx_preset = current.get("gfx_preset")
        if (
            isinstance(physics, int)
            and physics >= 3
            and (gfx_preset is None or (isinstance(gfx_preset, int) and gfx_preset <= 1))
        ):
            issues.append(Issue(
                title="OW2 Physics Quality is High on a Low graphics preset",
                severity="info",
                current_value=f"PhysicsQuality={physics}",
                optimal_value="PhysicsQuality=1 (Low)",
                explanation=(
                    "Physics Quality is left at High while other render settings target Low. "
                    "Lowering Physics Quality reduces CPU spikes during chaotic teamfights."
                ),
                category="game_config",
            ))

        last_tdr = current.get("last_tdr")
        # A Unix timestamp the game never clears, so only a recent one is news.
        if isinstance(last_tdr, int) and 0 <= time.time() - last_tdr < self.RECENT_TDR_DAYS * 86400:
            issues.append(Issue(
                title="OW2 recorded a previous GPU driver timeout (LastTDR)",
                severity="info",
                current_value=f"Last timeout {datetime.fromtimestamp(last_tdr):%Y-%m-%d}",
                optimal_value="No recent GPU driver resets",
                explanation=(
                    "Settings_v0.ini records that Overwatch 2 recently "
                    "experienced a GPU driver timeout/reset. If timeouts recur, "
                    "check GPU driver stability, overclocks, or Insider display updates."
                ),
                category="game_config",
            ))

        if current.get("dynamic_render_scale") == 1:
            issues.append(Issue(
                title="OW2 Dynamic Render Scale enabled",
                severity="info",
                current_value="On",
                optimal_value="Off",
                explanation=(
                    "ABSO profiles use fixed render resolution. Dynamic scaling changes "
                    "resolution in response to load, so compare it separately if needed."
                ),
                category="game_config",
            ))

        return issues

    def apply(self, settings: dict[str, Any]) -> dict[str, Any]:
        """Apply OW2 render settings to Settings_v0.ini."""
        settings = dict(settings)  # Don't mutate caller's dict

        settings = {k: v for k, v in settings.items() if not k.startswith("_")}

        # ReflexMode is advisory-only — strip it before allowed-key validation
        # so the manual-step declaration never reaches the writer.
        settings, _expected_reflex, _accepted_reflex = self._pop_expected_reflex_mode(settings)
        auto_vrr_requested = bool(settings.get(self.AUTO_VRR_FPS_CAP_KEY, False))
        settings = self._resolve_auto_vrr_fps_cap(settings)
        if auto_vrr_requested and "frame_rate_cap" not in settings:
            return {
                "success": False,
                "error": (
                    "Primary display refresh rate could not be detected; "
                    "cannot compute auto_vrr_fps_cap for OW2."
                ),
                "requires_reboot": False,
            }

        invalid = validate_allowed_keys(
            set(settings.keys()),
            set(self.MUTABLE_SETTINGS.keys()),
        )
        if invalid:
            return {
                "success": False,
                "error": (
                    "Unsupported OW2 config keys requested: "
                    + ", ".join(invalid)
                ),
                "requires_reboot": False,
            }

        ini_path = _get_ow2_settings_path()
        if not ini_path:
            return {
                "success": True,
                "error": None,
                "requires_reboot": False,
                "skipped": "OW2 settings file not found (game may not be installed)",
            }

        try:
            content = ini_path.read_text(encoding="utf-8", errors="replace")
            lines = content.splitlines()

            # Snapshot protected keys before mutation
            original_protected = self._snapshot_protected(lines)

            replacements = self._build_replacements(settings)
            lines, changed_keys, appended_keys = self._apply_to_render_section(
                lines, replacements,
            )

            # Verify protected keys are untouched
            new_protected = self._snapshot_protected(lines)
            mutations = [
                k for k in self.PROTECTED_INI_KEYS
                if original_protected.get(k) != new_protected.get(k)
            ]
            if mutations:
                return {
                    "success": False,
                    "error": (
                        "Protected OW2 keys were modified: "
                        + ", ".join(sorted(mutations))
                    ),
                    "requires_reboot": False,
                }

            if changed_keys or appended_keys:
                atomic_write_text(ini_path, "\n".join(lines) + "\n")
                logger.info(
                    "Updated OW2 config: %s (%d changed, %d appended)",
                    ini_path,
                    len(changed_keys),
                    len(appended_keys),
                )

            notices: list[str] = []
            drift = self._detect_post_apply_drift(ini_path, replacements)
            if drift:
                notices.extend(drift)
                logger.warning("OW2 config drift after write: %s", "; ".join(drift))

            result: dict[str, Any] = {
                "success": True,
                "error": None,
                "requires_reboot": False,
                "applied": sorted(changed_keys | appended_keys),
            }
            if notices:
                result["notices"] = notices
            return result
        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "requires_reboot": False,
            }

    def verify_active(self, settings: dict[str, Any]) -> dict[str, Any]:
        """Verify requested OW2 config values are active."""
        settings = {k: v for k, v in settings.items() if not k.startswith("_")}
        settings, expected_reflex, accepted_reflex = self._pop_expected_reflex_mode(settings)
        auto_vrr_requested = bool(settings.get(self.AUTO_VRR_FPS_CAP_KEY, False))
        current = self.detect()
        results: dict[str, Any] = {"all_active": True, "settings": {}}

        # Manual confirmation stays visible even before the game has created
        # its config. A missing/unreadable value means unknown, not satisfied.
        if expected_reflex is not None:
            current_reflex = current.get("reflex_mode")
            expected_label = " or ".join(
                self.REFLEX_MODE_LABELS[mode] for mode in accepted_reflex
            )
            results["manual_steps"] = [{
                "key": "reflex_mode",
                "label": "NVIDIA Reflex (in-game)",
                "current": current_reflex,
                "current_label": self.REFLEX_MODE_LABELS.get(current_reflex, "unknown"),
                "expected": expected_reflex,
                "accepted": list(accepted_reflex),
                "expected_label": expected_label,
                "satisfied": current_reflex in accepted_reflex,
                "instruction": (
                    "In Overwatch 2, open Options > Video > General > NVIDIA Reflex: "
                    f"choose {expected_label}. Save/apply if prompted. "
                    "Restart only if the game asks. "
                    "ABSO checks the saved choice but does not change this setting."
                ),
            }]

        settings = self._resolve_auto_vrr_fps_cap(settings)
        if auto_vrr_requested and "frame_rate_cap" not in settings:
            results["all_active"] = False
            results["settings"][self.AUTO_VRR_FPS_CAP_KEY] = {
                "target": True,
                "current": None,
                "active": False,
                "status": "unverifiable",
                "note": (
                    "Primary display refresh could not be detected; "
                    "cannot verify auto_vrr_fps_cap."
                ),
            }
        replacements = self._build_replacements(settings)
        ini_to_profile = {v: k for k, v in self.MUTABLE_SETTINGS.items()}

        for ini_key, target_str in replacements.items():
            profile_key = ini_to_profile.get(ini_key)
            if profile_key is None:
                continue

            current_value = current.get(profile_key)
            target_value = self._coerce_detected(target_str)
            is_active = current_value == target_value
            results["settings"][profile_key] = {
                "target": target_value,
                "current": current_value,
                "active": is_active,
            }
            if not is_active:
                results["all_active"] = False

        return results

    def _pop_expected_reflex_mode(
        self, settings: dict[str, Any]
    ) -> tuple[dict[str, Any], int | None, tuple[int, ...]]:
        """Split off read-only Reflex guidance, preserving exact custom targets.

        ReflexMode is never written by ABSO (not in MUTABLE_SETTINGS), so this
        key must be removed before apply's allowed-key validation and before
        verify builds its replacements. Returns the cleaned settings and the
        parsed expected mode and accepted alternatives. Without valid alternatives,
        an existing single-mode target still requires that exact saved choice.
        Malformed alternatives must not silently satisfy a disabled Reflex value.
        """
        settings = dict(settings)
        raw = settings.pop(self.EXPECTED_REFLEX_MODE_KEY, None)
        alternatives = settings.pop(self.ACCEPTED_REFLEX_MODES_KEY, None)
        try:
            expected = int(raw) if not isinstance(raw, bool) else None
        except (TypeError, ValueError):
            expected = None
        if expected not in self.REFLEX_MODE_LABELS:
            expected = None
        accepted = (expected,) if expected is not None else ()
        if (
            isinstance(alternatives, (list, tuple))
            and alternatives
            and all(type(mode) is int and mode in self.REFLEX_MODE_LABELS for mode in alternatives)
        ):
            accepted = tuple(dict.fromkeys(alternatives))
            if expected not in accepted:
                expected = accepted[0]
        return settings, expected, accepted

    def backup(self) -> dict[str, Any]:
        """Capture Settings_v0.ini; restore only owns managed render settings."""
        ini_path = _get_ow2_settings_path()
        if not ini_path:
            return {"config_found": False}

        try:
            content = ini_path.read_text(encoding="utf-8", errors="replace")
            return {
                "config_found": True,
                "config_path": str(ini_path),
                "file_content": content,
            }
        except Exception as e:
            logger.error("Failed to backup OW2 config: %s", e)
            return {"config_found": False}

    def restore(self, data: dict[str, Any]) -> bool:
        """Restore managed render values without reverting other live choices.

        Baselines can predate manual graphics, controls, audio and calibration
        changes. For an existing file, restore only MUTABLE_SETTINGS, including
        removal of owned keys absent in the backup. Whole-file recovery is
        reserved for a missing live file and never resurrects manual Reflex.
        """
        if not data.get("config_found"):
            return True  # Nothing to restore

        file_content = data.get("file_content")
        if not isinstance(file_content, str):
            logger.error("Cannot restore OW2 config: missing or invalid file content")
            return False

        ini_path = _get_ow2_settings_path()
        if not ini_path:
            # Never trust an arbitrary config_path from user-writable backup JSON.
            # Allow missing-file recovery only inside an already-existing live OW2
            # Settings directory.
            settings_dir = _get_ow2_existing_settings_dir()
            if settings_dir is None:
                logger.debug("Skipping OW2 config restore: live Settings directory not found")
                return True
            ini_path = settings_dir / "Settings_v0.ini"

        try:
            from abso.core.updater import _has_reparse_point

            if _has_reparse_point(ini_path.parent) or _has_reparse_point(ini_path):
                logger.warning("Refusing OW2 config restore through symlink/reparse path: %s", ini_path)
                return False
            # Validate before touching the live file.
            self._validated_owned_render_values(file_content)
            current_content: str | None = None
            if ini_path.exists():
                current_content = ini_path.read_text(encoding="utf-8", errors="replace")
                restored_content = self._restore_owned_render_values(
                    file_content, current_content,
                )
            else:
                restored_content = self._merge_protected_values(file_content, "")
            if restored_content != current_content:
                atomic_write_text(ini_path, restored_content)
            return True
        except (OSError, ValueError) as e:
            logger.error("Failed to restore OW2 config: %s", e)
            return False

    # ------------------------------------------------------------------
    # INI parsing helpers (OW2 quoted format)
    # ------------------------------------------------------------------

    def _validated_owned_render_values(self, content: str) -> dict[str, str]:
        """Reject an unusable baseline instead of interpreting it as key absence."""
        lines = content.splitlines()
        bounds = self._find_render_section(lines)
        if bounds is None:
            raise ValueError("OW2 backup has no versioned Render section")
        owned_keys = set(self.MUTABLE_SETTINGS.values())
        values: dict[str, str] = {}
        for line in lines[bounds[0] + 1:bounds[1]]:
            assignment = re.match(r"^\s*([A-Za-z0-9_]+)\s*=", line)
            if assignment is None or assignment.group(1) not in owned_keys:
                continue
            pair = self._KV_RE.match(line)
            if pair is None or pair.group(1) in values:
                raise ValueError("OW2 backup has malformed or duplicate managed values")
            values[pair.group(1)] = pair.group(2)
        return values

    def _restore_owned_render_values(self, backup_content: str, current_content: str) -> str:
        """Merge baseline-owned values into live sections, preserving everything else."""
        baseline = self._validated_owned_render_values(backup_content)
        owned_keys = set(self.MUTABLE_SETTINGS.values())
        lines = current_content.splitlines()
        bounds = self._find_render_section(lines)
        if bounds is None:
            if not baseline:
                return current_content
            backup_lines = backup_content.splitlines()
            backup_bounds = self._find_render_section(backup_lines)
            assert backup_bounds is not None  # Validated above.
            if lines and lines[-1]:
                lines.append("")
            lines.append(backup_lines[backup_bounds[0]])
            bounds = len(lines) - 1, len(lines)

        start, end = bounds
        restored_lines = lines[:start + 1]
        restored_keys: set[str] = set()
        for line in lines[start + 1:end]:
            assignment = re.match(r"^\s*([A-Za-z0-9_]+)\s*=", line)
            key = assignment.group(1) if assignment else None
            if key not in owned_keys:
                restored_lines.append(line)
            elif key in baseline and key not in restored_keys:
                pair = self._KV_RE.match(line)
                restored_lines.append(
                    line if pair and pair.group(2) == baseline[key]
                    else f'{key} = "{baseline[key]}"'
                )
                restored_keys.add(key)
        for key, value in baseline.items():
            if key not in restored_keys:
                restored_lines.append(f'{key} = "{value}"')
        restored_lines.extend(lines[end:])
        trailing_newline = "\n" if current_content.endswith("\n") else ""
        restored = "\n".join(restored_lines) + trailing_newline
        if self._validated_owned_render_values(restored) != baseline:
            raise ValueError("OW2 managed restore did not match its baseline")
        return restored

    def _extract_value(self, line: str, key: str) -> str | None:
        """Extract the unquoted value for *key* from a single INI line.

        Handles OW2's ``Key = "value"`` format.
        """
        match = re.match(
            rf"^\s*{re.escape(key)}\s*=\s*\"([^\"]*)\"\s*$", line,
        )
        return match.group(1) if match else None

    def _upsert_value(
        self,
        lines: list[str],
        render_start: int,
        render_end: int,
        key: str,
        value: str,
    ) -> tuple[list[str], bool, bool]:
        """Replace *key* in place or append it at section end.

        Returns ``(lines, was_changed, was_appended)``.
        """
        for i in range(render_start + 1, render_end):
            existing = self._extract_value(lines[i], key)
            if existing is not None:
                if existing == value:
                    return lines, False, False
                lines[i] = f'{key} = "{value}"'
                return lines, True, False

        # Key not found — append before section end
        lines.insert(render_end, f'{key} = "{value}"')
        return lines, False, True

    def _find_render_section(self, lines: list[str]) -> tuple[int, int] | None:
        """Return (start, end) line indices for the first ``[Render.X]`` section."""
        start: int | None = None
        for i, line in enumerate(lines):
            stripped = line.strip()
            if self.RENDER_SECTION_RE.match(stripped):
                start = i
            elif start is not None and stripped.startswith("["):
                return start, i
        if start is not None:
            return start, len(lines)
        return None

    def _parse_render_section(self, lines: list[str]) -> dict[str, str]:
        """Parse all ``Key = "value"`` pairs from the ``[Render.X]`` section."""
        bounds = self._find_render_section(lines)
        if not bounds:
            return {}

        start, end = bounds
        result: dict[str, str] = {}
        for i in range(start + 1, end):
            m = self._KV_RE.match(lines[i])
            if m:
                result[m.group(1)] = m.group(2)
        return result

    def _apply_to_render_section(
        self,
        lines: list[str],
        replacements: dict[str, str],
    ) -> tuple[list[str], set[str], set[str]]:
        """Apply all *replacements* to the ``[Render.X]`` section.

        Returns ``(lines, changed_keys, appended_keys)``.
        """
        bounds = self._find_render_section(lines)
        if not bounds:
            return lines, set(), set()

        changed: set[str] = set()
        appended: set[str] = set()

        for ini_key, value in replacements.items():
            # Re-find bounds each iteration since appends shift indices
            bounds = self._find_render_section(lines)
            if not bounds:
                break
            start, end = bounds
            lines, was_changed, was_appended = self._upsert_value(
                lines, start, end, ini_key, value,
            )
            if was_changed:
                changed.add(ini_key)
            if was_appended:
                appended.add(ini_key)

        return lines, changed, appended

    def _detect_post_apply_drift(
        self,
        ini_path: Path,
        replacements: dict[str, str],
    ) -> list[str]:
        """Re-read the INI and list any keys that didn't land as requested.

        OW2 can overwrite Settings_v0.ini on exit (and on some multi-monitor
        configurations it reverts ``WindowMode`` back to borderless on launch).
        Surface a clear notice so the caller can tell the user instead of
        silently accepting drift the next time they wonder why their cap is
        cap-bound but they're still GPU-bound.
        """
        try:
            content = ini_path.read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            return [
                f"OW2 config could not be re-read after write ({e}); "
                "unable to verify values landed - re-apply and check OW2 "
                "in-game Display settings before launch."
            ]

        actual = self._parse_render_section(content.splitlines())
        if not actual:
            return [
                "OW2 config had no [Render.X] section after write; "
                "the file may have been truncated or overwritten - "
                "close OW2 and re-apply."
            ]

        ini_to_profile = {v: k for k, v in self.MUTABLE_SETTINGS.items()}
        drift: list[str] = []
        for ini_key, target_value in replacements.items():
            current_value = actual.get(ini_key)
            if current_value is None or current_value == target_value:
                continue
            profile_key = ini_to_profile.get(ini_key, ini_key)
            drift.append(
                f"OW2 {profile_key} drifted to {current_value!r} "
                f"(expected {target_value!r}) - close OW2 and re-apply, "
                f"or verify in-game Display Mode matches this profile."
            )
        return drift

    def _snapshot_protected(self, lines: list[str]) -> dict[str, str | None]:
        """Capture current values of protected keys across all sections."""
        snapshot: dict[str, str | None] = {}
        for key in self.PROTECTED_INI_KEYS:
            for line in lines:
                val = self._extract_value(line, key)
                if val is not None:
                    snapshot[key] = val
                    break
            else:
                snapshot[key] = None
        return snapshot

    def _merge_protected_values(
        self,
        backup_content: str,
        current_content: str,
    ) -> str:
        """Preserve current controls and the manual-only Reflex value or absence."""
        backup_lines = backup_content.splitlines()
        current_lines = current_content.splitlines()
        current_protected = self._snapshot_protected(current_lines)

        for key, current_value in current_protected.items():
            if current_value is None:
                if key == self.REFLEX_MODE_INI_KEY:
                    # Unlike control recovery, Reflex is advisory-only. An
                    # older backup must not synthesize a manual setting that
                    # this installation/user no longer has in the live file.
                    backup_lines = [
                        line for line in backup_lines
                        if self._extract_value(line, key) is None
                    ]
                continue
            backup_lines = self._replace_or_append_protected_value(
                backup_lines, key, current_value,
            )

        trailing_newline = "\n" if backup_content.endswith("\n") else ""
        return "\n".join(backup_lines) + trailing_newline

    def _replace_or_append_protected_value(
        self,
        lines: list[str],
        key: str,
        value: str,
    ) -> list[str]:
        """Replace a protected key in backup lines, or append near current section."""
        for i, line in enumerate(lines):
            if self._extract_value(line, key) is not None:
                lines[i] = f'{key} = "{value}"'
                return lines

        # Missing from the backup but present live: append to the render
        # section when possible so user controls survive stale baseline
        # restores even after OW2 adds new keybind storage keys.
        bounds = self._find_render_section(lines)
        insert_at = bounds[1] if bounds else len(lines)
        lines.insert(insert_at, f'{key} = "{value}"')
        return lines

    def _build_replacements(self, settings: dict[str, Any]) -> dict[str, str]:
        """Convert profile settings dict to ``{INI_key: quoted_value_str}``."""
        replacements: dict[str, str] = {}

        for profile_key, value in settings.items():
            ini_key = self.MUTABLE_SETTINGS.get(profile_key)
            if ini_key is None:
                continue
            replacements[ini_key] = self._to_ini_value(profile_key, value)

        return replacements

    def _resolve_auto_vrr_fps_cap(self, settings: dict[str, Any]) -> dict[str, Any]:
        """Expand ``auto_vrr_fps_cap`` into concrete OW2 INI settings.

        Apply and verify must share this path. Otherwise health/state checks can
        report the profile active while OW2's actual FrameRateCap has drifted.

        Uses the default Blur Busters G-SYNC 101 ``refresh - 3`` convention
        unless the profile declares a narrower policy such as OW2's
        Reflex/G-SYNC cap.
        """
        resolved = dict(settings)
        cap_policy = resolved.pop(self.VRR_CAP_POLICY_KEY, None)

        if resolved.pop(self.AUTO_VRR_FPS_CAP_KEY, False):
            try:
                from abso.core.vrr import get_vrr_fps_cap_for_policy
                from abso.settings.nvidia import NvidiaSettingsHandler

                refresh_hz = NvidiaSettingsHandler()._detect_primary_refresh_rate()
                if refresh_hz and refresh_hz > 0:
                    resolved["frame_rate_cap"] = get_vrr_fps_cap_for_policy(
                        refresh_hz,
                        cap_policy,
                    )
                    logger.info(
                        "OW2 auto VRR FPS cap: %d (from %d Hz, policy=%s)",
                        resolved["frame_rate_cap"], refresh_hz, cap_policy or "static",
                    )
            except Exception as e:
                logger.warning("OW2 auto VRR FPS cap detection failed: %s", e)

        # OW2 ignores FrameRateCap unless UseCustomFrameRates is "1".
        # Automatically enable it whenever we set a custom cap.
        if "frame_rate_cap" in resolved and "use_custom_frame_rates" not in resolved:
            resolved["use_custom_frame_rates"] = True

        return resolved

    def _to_ini_value(self, profile_key: str, value: Any) -> str:
        """Convert a single profile value to its INI string representation."""
        if profile_key in self.BOOL_SETTINGS:
            if isinstance(value, bool):
                return "1" if value else "0"
            return str(int(bool(value)))

        # Everything else (window_mode, frame_rate_cap, gfx_preset, etc.)
        return str(int(value))

    @staticmethod
    def _coerce_detected(raw: str) -> int | str:
        """Coerce a raw INI string to int if possible, else return as-is."""
        try:
            return int(raw)
        except (ValueError, TypeError):
            return raw
