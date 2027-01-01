"""AMD GPU detection and settings handler.

Manages AMD Radeon driver-level and Radeon Software settings for gaming
optimization. Reads/writes registry keys under the AMD display driver class
and HKCU AMD Software paths.
"""

from __future__ import annotations

import contextlib
import logging
import re
import winreg
from typing import Any

from abso.core.models import EvidenceTier, Issue
from abso.settings.base import SettingsHandler

logger = logging.getLogger(__name__)

# Display class registry base and default fallback subkey
_DISPLAY_CLASS_ROOT = (
    r"SYSTEM\CurrentControlSet\Control\Class"
    r"\{4d36e968-e325-11ce-bfc1-08002be10318}"
)
_AMD_DRIVER_KEY = f"{_DISPLAY_CLASS_ROOT}\\0000"
_AMD_DRIVER_KEY_RE = re.compile(
    r"^SYSTEM\\CurrentControlSet\\Control\\Class\\"
    r"\{4d36e968-e325-11ce-bfc1-08002be10318\}\\\d{4}$",
    re.IGNORECASE,
)

# Radeon Software user-level registry paths
_AMD_DVR_KEY = r"Software\AMD\DVR"
_AMD_CN_KEY = r"Software\AMD\CN"


def amd_settings_from_nvidia_intent(
    nvidia_settings: dict[str, Any],
) -> dict[str, Any]:
    """Translate a profile's NVIDIA driver intent into Radeon settings.

    Profiles declare GPU intent once, in the NVIDIA settings map (presets like
    ``reflex_game``, or explicit latency-oriented keys). Rather than making
    every profile carry a parallel AMD block, the shared merge pipeline derives
    the Radeon competitive baseline from that intent on AMD machines.

    A gaming intent is recognized by any of: a named preset, ``prefer max
    performance`` power management, or an active Low Latency Mode. Profiles
    without one (e.g. Desktop/Productivity, which deliberately runs stock
    driver pacing) derive nothing, leaving Radeon software untouched.
    """
    if not nvidia_settings:
        return {}

    preset = str(nvidia_settings.get("preset") or "")
    power = str(nvidia_settings.get("power_management") or "").lower()
    llm = str(nvidia_settings.get("low_latency_mode") or "").lower()
    gaming_intent = (
        bool(preset)
        or power == "prefer_max_performance"
        or llm in {"on", "ultra"}
    )
    if not gaming_intent:
        return {}

    return {
        # ULPS power-gating is a documented multi-monitor micro-stutter source.
        "disable_ulps": True,
        # Anti-Lag is the Radeon analog of the profile's Reflex/LLM latency intent.
        "anti_lag": True,
        # Enhanced Sync adds a frame queue; VRR lanes use FreeSync and no-sync
        # lanes want the raw path, so it stays off across gaming lanes.
        "enhanced_sync": False,
        # Chill (activity-based fps governor) and Boost (dynamic resolution)
        # both trade latency consistency for other goals — off for gaming.
        "radeon_chill": False,
        "radeon_boost": False,
    }


def _read_reg_dword(
    hive: int,
    subkey: str,
    value_name: str,
) -> int | None:
    """Read a REG_DWORD from the registry.

    Returns:
        The integer value, or None if the key/value does not exist or
        cannot be read.
    """
    try:
        key = winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ)
        try:
            val, regtype = winreg.QueryValueEx(key, value_name)
            if regtype == winreg.REG_DWORD:
                return val
            return val
        except FileNotFoundError:
            return None
        finally:
            winreg.CloseKey(key)
    except (PermissionError, FileNotFoundError, OSError) as exc:
        logger.debug("Failed to read %s\\%s: %s", subkey, value_name, exc)
        return None


def _write_reg_dword(
    hive: int,
    subkey: str,
    value_name: str,
    value: int,
) -> None:
    """Write a REG_DWORD to the registry.

    Raises:
        PermissionError: If the caller lacks write access.
        OSError: If the key cannot be opened/created or the write fails.
    """
    # CreateKeyEx opens the key or creates it when missing. Radeon Software
    # keys (HKCU\Software\AMD\CN, DVR) frequently do not exist until Radeon
    # Software writes them, so a plain OpenKey would raise FileNotFoundError
    # and the tweak could never be applied on a fresh install.
    key = winreg.CreateKeyEx(hive, subkey, 0, winreg.KEY_ALL_ACCESS)
    try:
        winreg.SetValueEx(key, value_name, 0, winreg.REG_DWORD, value)
    finally:
        winreg.CloseKey(key)


class AmdSettingsHandler(SettingsHandler):
    """Handles AMD Radeon GPU driver and software settings.

    Manages:
    - ULPS (Ultra Low Power State) — causes micro-stutters on multi-monitor
    - Large page support (KMD_EnableInternalLargePage)
    - Thermal auto-throttling
    - Anti-Lag (Radeon Software)
    - Radeon Chill min/max FPS
    - Radeon Boost
    - Enhanced Sync
    """

    # backup() reaches WMI for GPU presence detection; keep it on the main
    # thread during the concurrent backup scan (see SettingsHandler).
    backup_requires_main_thread = True

    # --- AMD GPU presence detection -------------------------------------------

    _amd_present_cached: bool | None = None

    @classmethod
    def is_amd_gpu_present(cls) -> bool:
        """Detect whether an AMD/Radeon GPU is installed.

        The result is cached after the first call so subsequent checks are
        free.

        Returns:
            True if at least one AMD GPU was found via WMI.
        """
        if cls._amd_present_cached is not None:
            return cls._amd_present_cached

        cls._amd_present_cached = cls._detect_amd_gpu()
        return cls._amd_present_cached

    @staticmethod
    def _is_integrated_amd_name(name: str) -> bool:
        """Heuristic: distinguish Ryzen integrated graphics from discrete Radeon GPUs."""
        upper = name.upper()
        if any(tok in upper for tok in ("RX ", "RADEON PRO", "VEGA ", "R9 ", "R7 ", "W6", "W7")):
            return False
        return "RADEON(TM) GRAPHICS" in upper or upper.endswith("RADEON GRAPHICS")

    @classmethod
    def _find_amd_driver_key(cls) -> str | None:
        """Scan display class subkeys for an AMD/Radeon (PCI\\VEN_1002) adapter."""
        fallback_match: str | None = None
        try:
            root = winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE, _DISPLAY_CLASS_ROOT, 0, winreg.KEY_READ
            )
        except (PermissionError, FileNotFoundError, OSError):
            return None

        try:
            idx = 0
            while True:
                try:
                    sub_name = winreg.EnumKey(root, idx)
                except OSError:
                    break
                idx += 1
                if not sub_name.isdigit():
                    continue
                sub_path = f"{_DISPLAY_CLASS_ROOT}\\{sub_name}"
                try:
                    sub = winreg.OpenKey(
                        winreg.HKEY_LOCAL_MACHINE, sub_path, 0, winreg.KEY_READ
                    )
                except (PermissionError, FileNotFoundError, OSError):
                    continue
                try:
                    matching_id = ""
                    provider = ""
                    driver_desc = ""
                    for field_name in ("MatchingDeviceId", "ProviderName", "DriverDesc"):
                        try:
                            val, _ = winreg.QueryValueEx(sub, field_name)
                        except FileNotFoundError:
                            val = ""
                        if field_name == "MatchingDeviceId":
                            matching_id = str(val or "").upper()
                        elif field_name == "ProviderName":
                            provider = str(val or "").upper()
                        else:
                            driver_desc = str(val or "")

                    is_amd = (
                        "VEN_1002" in matching_id
                        or "ADVANCED MICRO DEVICES" in provider
                        or "AMD" in provider
                    )
                    if not is_amd:
                        continue
                    if not cls._is_integrated_amd_name(driver_desc):
                        return sub_path
                    if fallback_match is None:
                        fallback_match = sub_path
                finally:
                    winreg.CloseKey(sub)
        finally:
            winreg.CloseKey(root)

        return fallback_match

    def _resolve_driver_key(self) -> str:
        """Resolve the HKLM display class subkey for the AMD adapter."""
        resolved = self._find_amd_driver_key()
        return resolved if resolved is not None else _AMD_DRIVER_KEY

    @classmethod
    def _detect_amd_gpu(cls) -> bool:
        """Query WMI Win32_VideoController for AMD/Radeon GPUs.

        On hybrid systems pairing a Ryzen integrated GPU with a discrete NVIDIA
        or Intel Arc GPU, ignore the AMD iGPU so AMD registry writes do not
        interfere with the primary discrete GPU setup.
        """
        try:
            import wmi  # type: ignore[import-untyped]

            conn = wmi.WMI()
            amd_names: list[str] = []
            has_other_discrete = False
            for gpu in conn.Win32_VideoController():
                name: str = gpu.Name or ""
                upper = name.upper()
                if "AMD" in upper or "RADEON" in upper:
                    amd_names.append(name)
                elif "NVIDIA" in upper or "INTEL" in upper and "ARC" in upper:
                    has_other_discrete = True

            if not amd_names:
                return False

            has_discrete_amd = any(
                not cls._is_integrated_amd_name(n) for n in amd_names
            )
            if has_other_discrete and not has_discrete_amd:
                logger.info(
                    "Ignoring AMD integrated GPU (%s) because a discrete non-AMD GPU is present",
                    amd_names[0],
                )
                return False

            logger.info("AMD GPU detected: %s", amd_names[0])
            return True
        except ImportError:
            logger.debug("wmi package not available; falling back to registry check")
            return cls._find_amd_driver_key() is not None
        except Exception as exc:
            logger.debug("WMI GPU detection failed: %s", exc)

        return False

    # --- SettingsHandler interface --------------------------------------------

    @property
    def restore_guarantee(self) -> str:
        """Radeon restore is best-effort.

        Values that did not exist at backup time (fresh Radeon installs often
        lack the HKCU keys until Radeon Software writes them) are skipped on
        restore rather than deleted, so a restore can leave an ABSO-created
        key behind.
        """
        return "partial"

    def is_applicable(self) -> bool:
        """Every method here is a no-op without a Radeon GPU."""
        return self.is_amd_gpu_present()

    def detect(self) -> dict[str, Any]:
        """Detect AMD GPU presence and current driver/software settings.

        Returns:
            Dictionary containing ``is_amd_present`` and, when True, all
            readable driver-level and Radeon Software settings.
        """
        if not self.is_amd_gpu_present():
            return {"is_amd_present": False}

        driver_settings = self._detect_driver_settings()
        software_settings = self._detect_software_settings()

        return {
            "is_amd_present": True,
            **driver_settings,
            **software_settings,
        }

    def audit(self) -> list[Issue]:
        """Audit AMD settings for gaming optimization issues.

        Returns:
            List of issues found. Empty list if no AMD GPU is present.
        """
        if not self.is_amd_gpu_present():
            return []

        issues: list[Issue] = []
        current = self.detect()

        # ULPS enabled — known to cause micro-stutters on multi-monitor setups
        ulps = current.get("enable_ulps")
        if ulps is not None and ulps != 0:
            issues.append(Issue(
                title="AMD ULPS (Ultra Low Power State) is enabled",
                severity="warning",
                current_value=str(ulps),
                optimal_value="0 (disabled)",
                explanation=(
                    "ULPS aggressively power-gates idle GPUs and is a documented "
                    "source of micro-stutters, black screens, and clock recovery "
                    "delays on multi-monitor AMD setups. Disabling it keeps the "
                    "GPU in a ready state at the cost of slightly higher idle power."
                ),
                category="amd",
                evidence_tier=EvidenceTier.VERIFIED,
            ))

        # Enhanced Sync enabled — adds latency compared to no sync
        enhanced_sync = current.get("enhanced_sync")
        if enhanced_sync is not None and enhanced_sync != 0:
            issues.append(Issue(
                title="AMD Enhanced Sync is enabled",
                severity="warning",
                current_value="Enabled",
                optimal_value="Disabled",
                explanation=(
                    "Enhanced Sync adds a frame queue that reduces tearing but "
                    "increases input latency compared to running uncapped with "
                    "no sync. Disable for competitive/latency-sensitive games."
                ),
                category="amd",
                evidence_tier=EvidenceTier.VERIFIED,
            ))

        # Anti-Lag not enabled — inform the user it exists
        anti_lag = current.get("anti_lag")
        if anti_lag is not None and anti_lag == 0:
            issues.append(Issue(
                title="AMD Anti-Lag is not enabled",
                severity="info",
                current_value="Disabled",
                optimal_value="Enabled (per-game)",
                explanation=(
                    "AMD Anti-Lag reduces input-to-display latency by aligning "
                    "CPU work closer to GPU consumption. Enable per-game in "
                    "Radeon Software for supported titles."
                ),
                category="amd",
                evidence_tier=EvidenceTier.VERIFIED,
            ))

        # Radeon Chill enabled — harmful for competitive profiles
        chill_enabled = current.get("radeon_chill_enabled")
        if chill_enabled is not None and chill_enabled != 0:
            issues.append(Issue(
                title="Radeon Chill is enabled",
                severity="warning",
                current_value="Enabled",
                optimal_value="Disabled",
                explanation=(
                    "Radeon Chill dynamically caps frame rate based on user "
                    "activity, which adds variable latency. Disable for "
                    "competitive or latency-sensitive games."
                ),
                category="amd",
                evidence_tier=EvidenceTier.VERIFIED,
            ))

        return issues

    def apply(self, settings: dict[str, Any]) -> dict[str, Any]:
        """Apply AMD-specific settings.

        Supported keys:
        - ``disable_ulps`` (bool): Disable Ultra Low Power State.
        - ``anti_lag`` (bool): Enable/disable Anti-Lag.
        - ``enhanced_sync`` (bool): Enable/disable Enhanced Sync.
        - ``radeon_chill`` (bool): Enable/disable Radeon Chill.
        - ``large_page`` (bool): Enable/disable large page support.
        - ``thermal_throttling`` (bool): Enable/disable thermal auto-throttle.
        - ``radeon_boost`` (bool): Enable/disable Radeon Boost.

        Args:
            settings: Dictionary of AMD settings to apply.

        Returns:
            Result dict with ``success``, optional ``error``, ``applied``,
            and ``requires_reboot`` keys.
        """
        if not self.is_amd_gpu_present():
            logger.info("No AMD GPU detected — skipping AMD settings apply")
            return {
                "success": True,
                "error": None,
                "applied": [],
                "note": "No AMD GPU detected; no settings applied.",
                "requires_reboot": False,
            }

        errors: list[str] = []
        applied: list[str] = []
        driver_applied: list[str] = []
        driver_key = self._resolve_driver_key()

        # Driver-level settings (HKLM)
        if "disable_ulps" in settings:
            self._apply_driver_setting(
                "EnableUlps",
                0 if settings["disable_ulps"] else 1,
                "ULPS",
                applied,
                errors,
                driver_key=driver_key,
                driver_applied=driver_applied,
            )

        if "large_page" in settings:
            self._apply_driver_setting(
                "KMD_EnableInternalLargePage",
                1 if settings["large_page"] else 0,
                "LargePage",
                applied,
                errors,
                driver_key=driver_key,
                driver_applied=driver_applied,
            )

        if "thermal_throttling" in settings:
            self._apply_driver_setting(
                "PP_ThermalAutoThrottlingEnable",
                1 if settings["thermal_throttling"] else 0,
                "ThermalThrottling",
                applied,
                errors,
                driver_key=driver_key,
                driver_applied=driver_applied,
            )

        # Radeon Software settings (HKCU)
        if "anti_lag" in settings:
            self._apply_software_setting(
                _AMD_CN_KEY,
                "AntiLag",
                1 if settings["anti_lag"] else 0,
                "AntiLag",
                applied,
                errors,
            )

        if "enhanced_sync" in settings:
            self._apply_software_setting(
                _AMD_CN_KEY,
                "EnhancedSync",
                1 if settings["enhanced_sync"] else 0,
                "EnhancedSync",
                applied,
                errors,
            )

        if "radeon_chill" in settings:
            self._apply_software_setting(
                _AMD_CN_KEY,
                "ChillEnabled",
                1 if settings["radeon_chill"] else 0,
                "RadeonChill",
                applied,
                errors,
            )

        if "radeon_boost" in settings:
            self._apply_software_setting(
                _AMD_CN_KEY,
                "BoostEnabled",
                1 if settings["radeon_boost"] else 0,
                "RadeonBoost",
                applied,
                errors,
            )

        # Log summary
        if applied:
            logger.info(
                "AMD: Applied %d settings: %s", len(applied), ", ".join(applied)
            )
        if errors:
            logger.warning("AMD: %d errors: %s", len(errors), "; ".join(errors))

        return {
            "success": len(errors) == 0,
            "error": "; ".join(errors) if errors else None,
            "applied": applied,
            "requires_reboot": bool(driver_applied),
        }

    def verify_active(self, settings: dict[str, Any]) -> dict[str, Any]:
        """Verify that requested AMD driver/software settings match registry readback."""
        if not settings or not self.is_amd_gpu_present():
            return {"all_active": True, "settings": {}}

        current = self.detect()
        verified: dict[str, dict[str, Any]] = {}
        all_active = True

        target_map: dict[str, tuple[str, int]] = {}
        if "disable_ulps" in settings:
            target_map["disable_ulps"] = ("enable_ulps", 0 if settings["disable_ulps"] else 1)
        if "large_page" in settings:
            target_map["large_page"] = ("large_page", 1 if settings["large_page"] else 0)
        if "thermal_throttling" in settings:
            target_map["thermal_throttling"] = (
                "thermal_throttling",
                1 if settings["thermal_throttling"] else 0,
            )
        if "anti_lag" in settings:
            target_map["anti_lag"] = ("anti_lag", 1 if settings["anti_lag"] else 0)
        if "enhanced_sync" in settings:
            target_map["enhanced_sync"] = ("enhanced_sync", 1 if settings["enhanced_sync"] else 0)
        if "radeon_chill" in settings:
            target_map["radeon_chill"] = (
                "radeon_chill_enabled",
                1 if settings["radeon_chill"] else 0,
            )
        if "radeon_boost" in settings:
            target_map["radeon_boost"] = ("radeon_boost", 1 if settings["radeon_boost"] else 0)

        for setting_name, (detect_key, expected_val) in target_map.items():
            actual = current.get(detect_key)
            is_active = actual == expected_val
            if not is_active:
                all_active = False
            verified[setting_name] = {
                "active": is_active,
                "current": actual,
                "target": expected_val,
            }

        return {"all_active": all_active, "settings": verified}

    def backup(self) -> dict[str, Any]:
        """Export current AMD settings for backup.

        Returns:
            Dictionary of all detectable AMD settings, suitable for passing
            back to :meth:`restore`.
        """
        return self.detect()

    def restore(self, data: dict[str, Any]) -> bool:
        """Restore AMD settings from backup data.

        Args:
            data: Previously backed-up settings from :meth:`backup`.

        Returns:
            True if all restorable settings were written successfully.
        """
        if not self.is_amd_gpu_present():
            logger.info("No AMD GPU detected — skipping AMD settings restore")
            return True

        success = True

        raw_driver_key = data.get("driver_key")
        if raw_driver_key:
            if not isinstance(raw_driver_key, str) or not _AMD_DRIVER_KEY_RE.fullmatch(
                raw_driver_key
            ):
                logger.warning("Rejecting invalid AMD driver_key in backup: %r", raw_driver_key)
                return False
            driver_key = raw_driver_key
        else:
            driver_key = self._resolve_driver_key()

        # Driver-level settings (HKLM)
        driver_restore_map: dict[str, str] = {
            "enable_ulps": "EnableUlps",
            "large_page": "KMD_EnableInternalLargePage",
            "thermal_throttling": "PP_ThermalAutoThrottlingEnable",
        }
        for data_key, reg_name in driver_restore_map.items():
            if data_key not in data:
                continue
            try:
                if data[data_key] is not None:
                    _write_reg_dword(
                        winreg.HKEY_LOCAL_MACHINE,
                        driver_key,
                        reg_name,
                        data[data_key],
                    )
                else:
                    self._delete_reg_value(winreg.HKEY_LOCAL_MACHINE, driver_key, reg_name)
            except (PermissionError, OSError) as exc:
                logger.error("Failed to restore AMD driver %s: %s", reg_name, exc)
                success = False

        # Software settings (HKCU)
        software_restore_map: dict[str, tuple[str, str]] = {
            "anti_lag": (_AMD_CN_KEY, "AntiLag"),
            "enhanced_sync": (_AMD_CN_KEY, "EnhancedSync"),
            "radeon_chill_enabled": (_AMD_CN_KEY, "ChillEnabled"),
            "radeon_chill_min_fps": (_AMD_CN_KEY, "ChillMinFPS"),
            "radeon_chill_max_fps": (_AMD_CN_KEY, "ChillMaxFPS"),
            "radeon_boost": (_AMD_CN_KEY, "BoostEnabled"),
        }
        for data_key, (subkey, reg_name) in software_restore_map.items():
            if data_key not in data:
                continue
            try:
                if data[data_key] is not None:
                    _write_reg_dword(
                        winreg.HKEY_CURRENT_USER,
                        subkey,
                        reg_name,
                        data[data_key],
                    )
                else:
                    self._delete_reg_value(winreg.HKEY_CURRENT_USER, subkey, reg_name)
            except (PermissionError, OSError) as exc:
                logger.error(
                    "Failed to restore AMD software %s: %s", reg_name, exc
                )
                success = False

        return success

    # --- Private helpers ------------------------------------------------------

    def _detect_driver_settings(self) -> dict[str, Any]:
        """Read AMD driver-level registry values from HKLM."""
        driver_key = self._resolve_driver_key()
        return {
            "large_page": _read_reg_dword(
                winreg.HKEY_LOCAL_MACHINE,
                driver_key,
                "KMD_EnableInternalLargePage",
            ),
            "enable_ulps": _read_reg_dword(
                winreg.HKEY_LOCAL_MACHINE,
                driver_key,
                "EnableUlps",
            ),
            "thermal_throttling": _read_reg_dword(
                winreg.HKEY_LOCAL_MACHINE,
                driver_key,
                "PP_ThermalAutoThrottlingEnable",
            ),
        }

    def _detect_software_settings(self) -> dict[str, Any]:
        """Read Radeon Software settings from HKCU."""
        return {
            "anti_lag": _read_reg_dword(
                winreg.HKEY_CURRENT_USER,
                _AMD_CN_KEY,
                "AntiLag",
            ),
            "radeon_chill_enabled": _read_reg_dword(
                winreg.HKEY_CURRENT_USER,
                _AMD_CN_KEY,
                "ChillEnabled",
            ),
            "radeon_chill_min_fps": _read_reg_dword(
                winreg.HKEY_CURRENT_USER,
                _AMD_CN_KEY,
                "ChillMinFPS",
            ),
            "radeon_chill_max_fps": _read_reg_dword(
                winreg.HKEY_CURRENT_USER,
                _AMD_CN_KEY,
                "ChillMaxFPS",
            ),
            "radeon_boost": _read_reg_dword(
                winreg.HKEY_CURRENT_USER,
                _AMD_CN_KEY,
                "BoostEnabled",
            ),
            "enhanced_sync": _read_reg_dword(
                winreg.HKEY_CURRENT_USER,
                _AMD_CN_KEY,
                "EnhancedSync",
            ),
        }

    @staticmethod
    def _delete_reg_value(hive: int, subkey: str, reg_name: str) -> None:
        """Delete a registry value if present (used when backup recorded None)."""
        # Probe read-only first so absent values never trigger unnecessary
        # KEY_SET_VALUE access (e.g. non-admin environments or untouched keys).
        try:
            with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ) as rkey:
                winreg.QueryValueEx(rkey, reg_name)
        except (FileNotFoundError, PermissionError, OSError):
            return
        try:
            with (
                winreg.OpenKey(hive, subkey, 0, winreg.KEY_SET_VALUE) as key,
                contextlib.suppress(FileNotFoundError),
            ):
                winreg.DeleteValue(key, reg_name)
        except FileNotFoundError:
            pass

    def _apply_driver_setting(
        self,
        reg_name: str,
        value: int,
        label: str,
        applied: list[str],
        errors: list[str],
        *,
        driver_key: str | None = None,
        driver_applied: list[str] | None = None,
    ) -> None:
        """Write a single AMD driver registry DWORD (marking reboot only if changed)."""
        target_key = driver_key or self._resolve_driver_key()
        try:
            current_val = _read_reg_dword(
                winreg.HKEY_LOCAL_MACHINE, target_key, reg_name
            )
            if current_val == value:
                logger.debug("AMD driver %s already %d; skipping write", reg_name, value)
                return
            _write_reg_dword(
                winreg.HKEY_LOCAL_MACHINE, target_key, reg_name, value
            )
            applied.append(label)
            if driver_applied is not None:
                driver_applied.append(label)
            logger.info("Set AMD driver %s = %d", reg_name, value)
        except PermissionError as exc:
            msg = f"{label}: Permission denied; run as administrator ({exc})"
            errors.append(msg)
            logger.error("Failed to set AMD driver %s: %s", reg_name, exc)
        except OSError as exc:
            msg = f"{label}: {exc}"
            errors.append(msg)
            logger.error("Failed to set AMD driver %s: %s", reg_name, exc)

    def _apply_software_setting(
        self,
        subkey: str,
        reg_name: str,
        value: int,
        label: str,
        applied: list[str],
        errors: list[str],
    ) -> None:
        """Write a single Radeon Software registry DWORD."""
        try:
            _write_reg_dword(
                winreg.HKEY_CURRENT_USER, subkey, reg_name, value
            )
            applied.append(label)
            logger.info("Set AMD software %s = %d", reg_name, value)
        except PermissionError as exc:
            msg = f"{label}: Permission denied ({exc})"
            errors.append(msg)
            logger.error("Failed to set AMD software %s: %s", reg_name, exc)
        except OSError as exc:
            msg = f"{label}: {exc}"
            errors.append(msg)
            logger.error("Failed to set AMD software %s: %s", reg_name, exc)
