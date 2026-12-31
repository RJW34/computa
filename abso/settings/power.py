"""Power plan settings handler."""

from __future__ import annotations

import logging
import re
import subprocess
import winreg
from typing import Any

from abso.core.models import Issue
from abso.settings.base import SettingsHandler
from abso.utils.proc import no_window_creationflags

logger = logging.getLogger(__name__)


class PowerSettingsHandler(SettingsHandler):
    """Handles Windows power plan settings.

    Manages:
    - Active power plan selection
    - Ultimate Performance plan creation
    - Power-related subgroup settings
    """

    is_critical_verify = True

    # Known power plan GUIDs
    BALANCED_GUID = "381b4222-f694-41f0-9685-ff5bb260df2e"
    HIGH_PERFORMANCE_GUID = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
    # This is the hidden template GUID used to create Ultimate Performance
    ULTIMATE_PERFORMANCE_TEMPLATE_GUID = "e9a42b02-d5df-448d-aa00-03f14749eb61"

    # Power subgroup GUIDs
    USB_SUBGROUP = "2a737441-1930-4402-8d77-b2bebba308a3"
    USB_SELECTIVE_SUSPEND = "48e6b7a6-50f5-4782-a5d4-53bb8f07e226"
    PCIE_SUBGROUP = "501a4d13-42af-4429-9fd1-a8218c268e20"
    PCIE_LINK_STATE = "ee12f906-d277-404b-b6da-e5fa1a576df5"
    PROCESSOR_SUBGROUP = "54533251-82be-4824-96c1-47b60b740d00"
    PROCESSOR_MIN_STATE = "893dee8e-2bef-41e0-89c6-b55d0929964c"
    PROCESSOR_MAX_STATE = "bc5038f7-23e0-4960-96da-33abaf5935ec"
    # Core parking: CPMINCORES = minimum percent of cores kept unparked. 100 =
    # parking fully disabled (every core always available), which removes the
    # core-unpark wake latency that degrades frame-time consistency / 1% lows
    # under a frame cap. Hidden in the powercfg UI but writable by GUID via
    # /setacvalueindex, exactly like the min/max-state values above.
    PROCESSOR_CORE_PARKING_MIN = "0cc5b647-c1df-4637-891a-dec35c318583"

    # Localized Ultimate Performance display names across major Windows UI locales.
    _ULTIMATE_PERFORMANCE_NAMES: tuple[str, ...] = (
        "ultimate performance",
        "ultimative leistung",
        "performances optimales",
        "máximo rendimiento",
        "maximo rendimiento",
        "prestazioni eccellenti",
        "desempenho máximo",
        "desempenho maximo",
        "究極のパフォーマンス",
        "卓越性能",
        "최고의 성능",
        "максимальная производительность",
        "najwyższa wydajność",
        "ultieme prestaties",
    )
    _POWER_SCHEMES_REG_KEY = r"SYSTEM\CurrentControlSet\Control\Power\User\PowerSchemes"

    @classmethod
    def _is_ultimate_performance_plan(cls, guid: str, name: str) -> bool:
        """Return True if *guid*/*name* identifies an Ultimate Performance scheme on any locale."""
        guid_norm = str(guid or "").strip().lower()
        name_norm = str(name or "").strip().lower()
        if guid_norm == cls.ULTIMATE_PERFORMANCE_TEMPLATE_GUID.lower():
            return True
        if any(marker in name_norm for marker in cls._ULTIMATE_PERFORMANCE_NAMES):
            return True
        if guid_norm and cls._GUID_RE.fullmatch(guid_norm):
            try:
                with winreg.OpenKey(
                    winreg.HKEY_LOCAL_MACHINE,
                    f"{cls._POWER_SCHEMES_REG_KEY}\\{guid_norm}",
                    0,
                    winreg.KEY_READ,
                ) as key:
                    friendly, _ = winreg.QueryValueEx(key, "FriendlyName")
                    if "powrprof.dll,-19" in str(friendly).lower():
                        return True
            except OSError:
                pass
        return False

    def detect(self) -> dict[str, Any]:
        """Detect current power settings."""
        # One /list answers both the plan inventory and the Ultimate
        # Performance presence check (same match as _find_ultimate_performance_guid).
        plans = self._list_plans()
        return {
            "active_plan": self._get_active_plan(),
            "available_plans": plans,
            "has_ultimate_performance": any(
                self._is_ultimate_performance_plan(plan["guid"], plan["name"])
                for plan in plans
            ),
        }

    def audit(self) -> list[Issue]:
        """Audit power settings for gaming optimization issues."""
        issues: list[Issue] = []
        current = self.detect()

        active_plan = current.get("active_plan", {})

        # Check if using a performance plan (by name or known GUID)
        if not self._is_performance_plan(active_plan):
            issues.append(
                Issue(
                    title="Not using a performance power plan",
                    severity="warning",
                    current_value=active_plan.get("name", "Unknown"),
                    optimal_value="Ultimate Performance (standard) or High Performance (fallback)",
                    explanation=(
                        "Performance power plans reduce Windows power-saving behavior "
                        "that can matter under load. Benefit depends on CPU, firmware, "
                        "cooling, and OEM policy, and it can increase power and noise."
                    ),
                    category="power",
                )
            )

        # Check if Ultimate Performance is available
        if not current.get("has_ultimate_performance"):
            issues.append(
                Issue(
                    title="Ultimate Performance plan not available",
                    severity="info",
                    current_value="Not installed",
                    optimal_value="Available",
                    explanation=(
                        "Ultimate Performance is an optional Windows power scheme that "
                        "biases toward performance over efficiency. It is not a universal "
                        "FPS gain, but it gives ABSO a consistent high-performance target."
                    ),
                    category="power",
                )
            )

        # Check USB selective suspend on the active power plan (only query
        # powercfg directly when detect() returned a live plan inventory and
        # did not already populate usb_selective_suspend).
        usb_suspend = current.get("usb_selective_suspend")
        if (
            usb_suspend is None
            and "usb_selective_suspend" not in current
            and current.get("available_plans")
        ):
            usb_suspend = self._get_usb_selective_suspend()
        if usb_suspend == 1:
            issues.append(
                Issue(
                    title="USB selective suspend is enabled",
                    severity="warning",
                    current_value="Enabled",
                    optimal_value="Disabled",
                    explanation=(
                        "USB selective suspend allows Windows to put idle USB ports into a "
                        "low-power state, which can add wake-up latency or polling hiccups on "
                        "high-polling mice, wireless dongles, and USB GameCube adapters."
                    ),
                    category="power",
                )
            )

        return issues

    def _get_usb_selective_suspend(self) -> int | None:
        """Query the active power scheme's USB selective suspend AC index."""
        return self._get_power_setting(self.USB_SUBGROUP, self.USB_SELECTIVE_SUSPEND)

    def apply(self, settings: dict[str, Any]) -> dict[str, Any]:
        """Apply power settings."""
        errors: list[str] = []
        skipped: list[str] = []
        applied: list[str] = []
        changed_keys: list[str] = []

        try:
            # Create Ultimate Performance if requested and not present
            if settings.get("ensure_ultimate_performance") and not self._has_ultimate_performance():
                try:
                    self._create_ultimate_performance()
                    changed_keys.append("ensure_ultimate_performance")
                    applied.append("Ultimate Performance plan created")
                except RuntimeError as e:
                    # Modern Standby (S0ix) laptops disallow duplicating Ultimate
                    # Performance; fall back gracefully instead of aborting apply.
                    logger.info(
                        "Ultimate Performance unavailable on this machine (likely Modern Standby): %s",
                        e,
                    )
                    skipped.append(f"Ultimate Performance unavailable ({e})")
            elif settings.get("ensure_ultimate_performance"):
                skipped.append("Ultimate Performance plan already available")

            # Set active plan
            if "active_plan" in settings:
                target_plan = str(settings["active_plan"])
                current_active_plan = self._get_active_plan()

                if self._plan_matches_target(current_active_plan, target_plan):
                    skipped.append(f"Power plan already active: {target_plan}")
                else:
                    plan_id = target_plan
                    resolved_label = target_plan

                    # Handle special names
                    if plan_id == "ultimate_performance":
                        # Find the actual GUID on this system
                        found_guid = self._find_ultimate_performance_guid()
                        if found_guid:
                            plan_id = found_guid
                        else:
                            # Create it if not found; on S0ix laptops where Ultimate
                            # Performance cannot be created, fall back to Balanced AC.
                            try:
                                plan_id = self._create_ultimate_performance()
                            except RuntimeError:
                                available_guids = {
                                    p["guid"].lower() for p in self._list_plans()
                                }
                                if self.HIGH_PERFORMANCE_GUID.lower() in available_guids:
                                    plan_id = self.HIGH_PERFORMANCE_GUID
                                    resolved_label = "high_performance (fallback)"
                                else:
                                    plan_id = self.BALANCED_GUID
                                    resolved_label = "balanced (Modern Standby fallback)"
                    elif plan_id == "high_performance":
                        plan_id = self.HIGH_PERFORMANCE_GUID
                    elif plan_id == "balanced":
                        plan_id = self.BALANCED_GUID

                    self._set_active_plan(plan_id)
                    changed_keys.append("active_plan")
                    applied.append(f"Power plan set: {resolved_label}")

            power_setting_changes = 0

            def set_power_setting_if_needed(
                label: str, subgroup: str, setting: str, value: int
            ) -> None:
                nonlocal power_setting_changes

                target_value = int(value)
                current_value = self._get_power_setting(subgroup, setting)
                if current_value == target_value:
                    skipped.append(f"{label}: already {target_value}")
                    return

                self._set_power_setting(subgroup, setting, target_value, apply_changes=False)
                power_setting_changes += 1
                changed_keys.append(label)
                applied.append(f"{label}: {target_value}")

            # Apply sub-settings for gaming
            if settings.get("disable_usb_suspend"):
                set_power_setting_if_needed(
                    "USB selective suspend", self.USB_SUBGROUP, self.USB_SELECTIVE_SUSPEND, 0
                )

            if settings.get("disable_pcie_power_saving"):
                set_power_setting_if_needed(
                    "PCIe link state power management", self.PCIE_SUBGROUP, self.PCIE_LINK_STATE, 0
                )

            if settings.get("processor_max_performance"):
                set_power_setting_if_needed(
                    "Processor minimum state",
                    self.PROCESSOR_SUBGROUP,
                    self.PROCESSOR_MIN_STATE,
                    settings.get("processor_min_state", 5),
                )
                set_power_setting_if_needed(
                    "Processor maximum state",
                    self.PROCESSOR_SUBGROUP,
                    self.PROCESSOR_MAX_STATE,
                    100,
                )

            if settings.get("disable_core_parking"):
                set_power_setting_if_needed(
                    "CPU core parking (min cores unparked)",
                    self.PROCESSOR_SUBGROUP,
                    self.PROCESSOR_CORE_PARKING_MIN,
                    100,
                )

            if power_setting_changes:
                self._apply_current_scheme()

        except Exception as e:
            errors.append(str(e))

        return {
            "success": len(errors) == 0,
            "error": "; ".join(errors) if errors else None,
            "requires_reboot": False,
            "applied": applied,
            "skipped": skipped,
            "changed": bool(changed_keys),
            "changed_keys": changed_keys,
        }

    def backup(self) -> dict[str, Any]:
        """Backup current power settings."""
        current = self.detect()

        backup_data: dict[str, Any] = {
            "active_plan": current.get("active_plan", {}).get("guid"),
            # Capture the name too so restore can recover when the backed-up
            # GUID no longer exists (e.g. a custom plan deleted in between).
            "active_plan_name": current.get("active_plan", {}).get("name"),
        }

        # Backup power sub-settings via targeted powercfg /qh reads. Measured
        # on real hardware (2026-07-22): five targeted /qh spawns cost ~88 ms
        # total while one full /qh SCHEME_CURRENT dump costs ~438 ms — powercfg
        # pays to enumerate every subgroup, so per-setting queries win here.
        backup_data["processor_min_state"] = self._get_power_setting(
            self.PROCESSOR_SUBGROUP, self.PROCESSOR_MIN_STATE
        )
        backup_data["processor_max_state"] = self._get_power_setting(
            self.PROCESSOR_SUBGROUP, self.PROCESSOR_MAX_STATE
        )
        backup_data["usb_selective_suspend"] = self._get_power_setting(
            self.USB_SUBGROUP, self.USB_SELECTIVE_SUSPEND
        )
        backup_data["pcie_link_state"] = self._get_power_setting(
            self.PCIE_SUBGROUP, self.PCIE_LINK_STATE
        )
        backup_data["core_parking_min"] = self._get_power_setting(
            self.PROCESSOR_SUBGROUP, self.PROCESSOR_CORE_PARKING_MIN
        )

        return backup_data

    def restore(self, data: dict[str, Any]) -> bool:
        """Restore power settings from backup."""
        success = True

        if (
            "active_plan" in data
            and data["active_plan"]
            and not self._restore_active_plan(
                data["active_plan"], data.get("active_plan_name")
            )
        ):
            # Sub-settings below address SCHEME_CURRENT. If switching to the
            # captured plan failed, applying them would corrupt a different
            # plan rather than restoring the backup.
            return False

        # Restore power sub-settings
        setting_map = {
            "processor_min_state": (self.PROCESSOR_SUBGROUP, self.PROCESSOR_MIN_STATE),
            "processor_max_state": (self.PROCESSOR_SUBGROUP, self.PROCESSOR_MAX_STATE),
            "usb_selective_suspend": (self.USB_SUBGROUP, self.USB_SELECTIVE_SUSPEND),
            "pcie_link_state": (self.PCIE_SUBGROUP, self.PCIE_LINK_STATE),
            "core_parking_min": (self.PROCESSOR_SUBGROUP, self.PROCESSOR_CORE_PARKING_MIN),
        }

        for key, (subgroup, setting) in setting_map.items():
            value = data.get(key)
            if value is not None:
                try:
                    self._set_power_setting(subgroup, setting, value)
                except Exception as e:
                    logger.error(f"Failed to restore {key}: {e}")
                    success = False

        return success

    def verify_active(self, settings: dict[str, Any]) -> dict[str, Any]:
        """Verify requested power settings are active."""
        results: dict[str, Any] = {"all_active": True, "settings": {}}
        current = self.detect()
        active_plan = current.get("active_plan", {})

        if settings.get("ensure_ultimate_performance"):
            has_ultimate = current.get("has_ultimate_performance")
            is_active = bool(has_ultimate)
            results["settings"]["ensure_ultimate_performance"] = {
                "target": True,
                "current": has_ultimate,
                "active": is_active,
            }
            if not is_active:
                results["all_active"] = False

        if "active_plan" in settings:
            target_plan = settings["active_plan"]
            is_active = self._plan_matches_target(active_plan, target_plan)
            results["settings"]["active_plan"] = {
                "target": target_plan,
                "current": active_plan.get("guid") or active_plan.get("name"),
                "active": is_active,
            }
            if not is_active:
                results["all_active"] = False

        if settings.get("disable_usb_suspend"):
            current_value = self._get_power_setting(self.USB_SUBGROUP, self.USB_SELECTIVE_SUSPEND)
            is_active = current_value == 0
            results["settings"]["disable_usb_suspend"] = {
                "target": 0,
                "current": current_value,
                "active": is_active,
            }
            if not is_active:
                results["all_active"] = False

        if settings.get("disable_pcie_power_saving"):
            current_value = self._get_power_setting(self.PCIE_SUBGROUP, self.PCIE_LINK_STATE)
            is_active = current_value == 0
            results["settings"]["disable_pcie_power_saving"] = {
                "target": 0,
                "current": current_value,
                "active": is_active,
            }
            if not is_active:
                results["all_active"] = False

        if settings.get("processor_max_performance"):
            target_min = int(settings.get("processor_min_state", 5))
            current_min = self._get_power_setting(self.PROCESSOR_SUBGROUP, self.PROCESSOR_MIN_STATE)
            current_max = self._get_power_setting(self.PROCESSOR_SUBGROUP, self.PROCESSOR_MAX_STATE)

            min_active = current_min == target_min
            max_active = current_max == 100
            results["settings"]["processor_min_state"] = {
                "target": target_min,
                "current": current_min,
                "active": min_active,
            }
            results["settings"]["processor_max_state"] = {
                "target": 100,
                "current": current_max,
                "active": max_active,
            }
            if not min_active or not max_active:
                results["all_active"] = False

        if settings.get("disable_core_parking"):
            current_value = self._get_power_setting(
                self.PROCESSOR_SUBGROUP, self.PROCESSOR_CORE_PARKING_MIN
            )
            is_active = current_value == 100
            results["settings"]["disable_core_parking"] = {
                "target": 100,
                "current": current_value,
                "active": is_active,
            }
            if not is_active:
                results["all_active"] = False

        return results

    # Private helper methods

    def _run_powercfg(self, *args: str) -> subprocess.CompletedProcess:
        """Run powercfg command."""
        return subprocess.run(
            ["powercfg"] + list(args),
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=no_window_creationflags(),
        )

    # Locale-invariant UUID pattern for powercfg output (works across all Windows UI languages).
    _PLAN_LINE_RE = re.compile(
        r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\s*\(([^)]+)\)",
        re.IGNORECASE,
    )
    _GUID_RE = re.compile(
        r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})",
        re.IGNORECASE,
    )

    def _get_active_plan(self) -> dict[str, str]:
        """Get the currently active power plan."""
        try:
            result = self._run_powercfg("/getactivescheme")
            if result.returncode == 0:
                match = self._PLAN_LINE_RE.search(result.stdout)
                if match:
                    return {
                        "guid": match.group(1),
                        "name": match.group(2).strip(),
                    }
        except Exception as e:
            logger.error(f"Failed to get active plan: {e}")

        return {}

    def _list_plans(self) -> list[dict[str, str]]:
        """List all available power plans."""
        plans = []

        try:
            result = self._run_powercfg("/list")
            if result.returncode == 0:
                for match in self._PLAN_LINE_RE.finditer(result.stdout):
                    plans.append(
                        {
                            "guid": match.group(1),
                            "name": match.group(2).strip(),
                        }
                    )
        except Exception as e:
            logger.error(f"Failed to list plans: {e}")

        return plans

    def _restore_active_plan(self, guid: str, name: str | None = None) -> bool:
        """Restore the active power plan, tolerating a now-missing GUID.

        Custom plans (e.g. a duplicated Ultimate Performance) get a fresh GUID
        each time they are created and can be deleted between backup and
        restore. When the backed-up GUID is gone, fall back to activating a
        currently-present plan with the same name.
        """
        # Primary path: activate the backed-up GUID directly.
        if guid:
            try:
                self._set_active_plan(guid)
                return True
            except Exception as e:
                logger.error(f"Failed to restore power plan by GUID: {e}")

        # Fallback: the GUID may have been deleted. Activate a currently-present
        # plan with the same name instead.
        if name:
            target = str(name).strip().lower()
            for plan in self._list_plans():
                if plan["name"].strip().lower() == target:
                    try:
                        self._set_active_plan(plan["guid"])
                        logger.info(
                            "Restored power plan by name '%s' (GUID had changed)", name
                        )
                        return True
                    except Exception as e:
                        logger.error(f"Failed to restore power plan by name: {e}")
                    break

        logger.error(
            "Could not restore power plan (guid=%s, name=%s): no matching plan present",
            guid,
            name,
        )
        return False

    def _has_ultimate_performance(self) -> bool:
        """Check if Ultimate Performance plan is available."""
        return self._find_ultimate_performance_guid() is not None

    def _find_ultimate_performance_guid(self) -> str | None:
        """Find the GUID of an Ultimate Performance plan across any Windows locale."""
        plans = self._list_plans()
        for p in plans:
            if self._is_ultimate_performance_plan(p["guid"], p["name"]):
                return p["guid"]
        return None

    def _is_performance_plan(self, plan: dict[str, str]) -> bool:
        """Check if a plan is a performance-oriented plan."""
        name = plan.get("name", "").lower()
        guid = plan.get("guid", "").lower()

        if self._is_ultimate_performance_plan(guid, name):
            return True

        # Check by name
        if "performance" in name:
            return True

        # Check by known GUIDs
        known_perf_guids = [
            self.HIGH_PERFORMANCE_GUID.lower(),
            self.ULTIMATE_PERFORMANCE_TEMPLATE_GUID.lower(),
        ]
        return guid in known_perf_guids

    def _create_ultimate_performance(self) -> str:
        """Create Ultimate Performance power plan.

        Returns:
            The GUID of the newly created plan.
        """
        result = self._run_powercfg("/duplicatescheme", self.ULTIMATE_PERFORMANCE_TEMPLATE_GUID)
        if result.returncode != 0:
            raise RuntimeError(f"Failed to create Ultimate Performance: {result.stderr}")

        # Parse the new GUID from output (locale-invariant UUID regex)
        match = self._GUID_RE.search(result.stdout)
        if match:
            return match.group(1)

        # Fallback: find it by name
        guid = self._find_ultimate_performance_guid()
        if guid:
            return guid

        raise RuntimeError("Created Ultimate Performance but could not find its GUID")

    def _set_active_plan(self, guid: str) -> None:
        """Set the active power plan."""
        result = self._run_powercfg("/setactive", guid)
        if result.returncode != 0:
            raise RuntimeError(f"Failed to set active plan: {result.stderr}")

    def _set_power_setting(
        self,
        subgroup: str,
        setting: str,
        value: int,
        *,
        apply_changes: bool = True,
    ) -> None:
        """Set a power setting value for the current scheme."""
        result = self._run_powercfg(
            "/setacvalueindex", "SCHEME_CURRENT", subgroup, setting, str(value)
        )
        if result.returncode != 0:
            raise RuntimeError(f"Failed to set power setting: {result.stderr}")

        if apply_changes:
            self._apply_current_scheme()

    def _apply_current_scheme(self) -> None:
        """Apply queued changes to the current power scheme."""
        apply_result = self._run_powercfg("/setactive", "SCHEME_CURRENT")
        if apply_result.returncode != 0:
            logger.warning(f"Failed to apply power setting changes: {apply_result.stderr}")

    def _get_power_setting(self, subgroup: str, setting: str) -> int | None:
        """Get a power setting value for the current scheme via powercfg /qh.

        ``/qh`` (query including hidden) is required, not ``/query``: hidden
        settings such as core parking (CPMINCORES) emit nothing under plain
        ``/query`` — only the scheme header — so the index parse would return
        ``None`` and break backup/verify for them. ``/qh`` is a safe superset
        that also returns the non-hidden min/max-state values.
        """
        try:
            result = self._run_powercfg("/qh", "SCHEME_CURRENT", subgroup, setting)
            if result.returncode == 0:
                # Prefer explicit English AC label when present; fall back to
                # the second-to-last 8-digit hex value because powercfg /qh
                # prints Minimum/Maximum/Increment (0x00000000, 0x00000064, ...)
                # BEFORE Current AC Power Setting Index and Current DC Power
                # Setting Index on every Windows locale. Using index [0] would
                # capture Minimum Possible Setting (0) and throttle the CPU!
                match = re.search(
                    r"Current AC Power Setting Index:\s*0x([0-9a-fA-F]+)", result.stdout
                )
                if match:
                    return int(match.group(1), 16)
                hex_indices = re.findall(r":\s*0x([0-9a-fA-F]{8})\b", result.stdout)
                if len(hex_indices) >= 2:
                    return int(hex_indices[-2], 16)
                if hex_indices:
                    return int(hex_indices[0], 16)
        except Exception as e:
            logger.debug(f"Failed to get power setting {setting}: {e}")
        return None

    def _plan_matches_target(self, active_plan: dict[str, str], target_plan: str) -> bool:
        """Check whether the active plan matches a requested target identifier."""
        target = str(target_plan).strip().lower()
        active_guid = str(active_plan.get("guid", "")).strip().lower()
        active_name = str(active_plan.get("name", "")).strip().lower()

        if not active_guid and not active_name:
            return False

        if target == "ultimate_performance":
            return self._is_ultimate_performance_plan(active_guid, active_name)
        if target == "high_performance":
            return (
                active_guid == self.HIGH_PERFORMANCE_GUID.lower()
                or "high performance" in active_name
            )
        if target == "balanced":
            return active_guid == self.BALANCED_GUID.lower() or "balanced" in active_name

        return active_guid == target
