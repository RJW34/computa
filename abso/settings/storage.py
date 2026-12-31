"""Storage and filesystem settings handler."""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import winreg
from typing import Any

from abso.core.models import Issue
from abso.settings.base import SettingsHandler
from abso.utils.proc import no_window_creationflags

logger = logging.getLogger(__name__)


class StorageSettingsHandler(SettingsHandler):
    """Handles storage and filesystem optimization settings.

    Manages:
    - Last Access Time updates (disablelastaccess)
    - 8.3 Short Filename creation (disable8dot3)
    - TRIM notification (disabledeletenotify)

    Uses fsutil for configuration.

    Technical notes:
    - DisableLastAccess: Prevents updating file access timestamps on every read.
      Reduces disk writes, especially beneficial for HDDs.
    - Disable8dot3: Stops creating legacy short filenames (FILENA~1.TXT).
      Minor performance improvement, may break very old software.
    - TRIM: Should be enabled (disabledeletenotify=0) for SSDs to maintain
      performance over time.
    """

    LOW_FREE_SPACE_THRESHOLD_PCT = 15.0

    def detect(self) -> dict[str, Any]:
        """Detect current storage settings."""
        short_names_raw = self._get_8dot3_raw()
        short_names_disabled: bool | None = None
        if short_names_raw == 1:
            short_names_disabled = True
        elif short_names_raw in (0, 2, 3):
            short_names_disabled = False
        return {
            "last_access_disabled": self._get_last_access_disabled(),
            "last_access_raw": self._get_last_access_raw(),
            "short_names_disabled": short_names_disabled,
            "short_names_raw": short_names_raw,
            "trim_enabled": self._get_trim_enabled(),
            "system_drive_free_pct": self._get_system_drive_free_percent(),
        }

    def audit(self) -> list[Issue]:
        """Audit storage settings for gaming optimization issues."""
        issues: list[Issue] = []
        current = self.detect()

        # Check Last Access Time
        if not current.get("last_access_disabled"):
            issues.append(Issue(
                title="Last Access Time updates are enabled",
                severity="info",
                current_value="Enabled",
                optimal_value="Disabled",
                explanation=(
                    "Windows updates file access timestamps on every read. "
                    "Disabling reduces disk writes and improves I/O performance."
                ),
                category="storage",
            ))

        # Check TRIM (should be enabled for SSDs)
        trim_enabled = current.get("trim_enabled")
        if trim_enabled is False:
            issues.append(Issue(
                title="TRIM is disabled",
                severity="warning",
                current_value="Disabled",
                optimal_value="Enabled",
                explanation=(
                    "TRIM helps SSDs maintain performance by notifying about deleted blocks. "
                    "Should be enabled for any SSD."
                ),
                category="storage",
            ))

        # Check system drive free space for NVMe/SSD SLC-cache headroom
        free_pct = current.get("system_drive_free_pct")
        if free_pct is not None and free_pct < self.LOW_FREE_SPACE_THRESHOLD_PCT:
            issues.append(Issue(
                title="System drive free space is low",
                severity="warning",
                current_value=f"{free_pct:.1f}% free",
                optimal_value=f">= {self.LOW_FREE_SPACE_THRESHOLD_PCT:.0f}% free",
                explanation=(
                    "Keeping less than 15% free space on an NVMe/SSD shrinks its dynamic "
                    "SLC write cache and increases garbage-collection overhead, which can "
                    "cause shader-cache and asset-streaming stutters."
                ),
                category="storage",
            ))

        return issues

    def apply(self, settings: dict[str, Any]) -> dict[str, Any]:
        """Apply storage optimization settings.

        Settings format:
        {
            "disable_last_access": True,
            "disable_8dot3": True,
            "enable_trim": True,
        }

        Or use preset:
        {
            "preset": "gaming"  # Applies all optimizations
        }
        """
        errors: list[str] = []
        requires_reboot = False

        try:
            current = self.detect()

            if settings.get("preset") == "gaming":
                # Apply all optimizations
                current_la = current.get("last_access_disabled")
                result = self._set_last_access_disabled(True)
                if not result["success"]:
                    errors.append(result.get("error", "Failed to disable last access"))
                elif current_la is not True:
                    requires_reboot = True

                result = self._set_8dot3_disabled(True)
                if not result["success"]:
                    errors.append(result.get("error", "Failed to disable 8.3 names"))

                result = self._set_trim_enabled(True)
                if not result["success"]:
                    errors.append(result.get("error", "Failed to enable TRIM"))

            else:
                if "disable_last_access" in settings:
                    current_la = current.get("last_access_disabled")
                    result = self._set_last_access_disabled(settings["disable_last_access"])
                    if not result["success"]:
                        errors.append(result.get("error", "Failed to set last access"))
                    elif current_la != settings["disable_last_access"]:
                        requires_reboot = True

                if "disable_8dot3" in settings:
                    result = self._set_8dot3_disabled(settings["disable_8dot3"])
                    if not result["success"]:
                        errors.append(result.get("error", "Failed to set 8.3 names"))

                if "enable_trim" in settings:
                    result = self._set_trim_enabled(settings["enable_trim"])
                    if not result["success"]:
                        errors.append(result.get("error", "Failed to set TRIM"))

        except Exception as e:
            errors.append(str(e))

        return {
            "success": len(errors) == 0,
            "error": "; ".join(errors) if errors else None,
            "requires_reboot": requires_reboot,
        }

    def backup(self) -> dict[str, Any]:
        """Backup current storage settings."""
        return self.detect()

    def restore(self, data: dict[str, Any]) -> bool:
        """Restore storage settings from backup.

        Prefers the exact ``last_access_raw`` value (0-3) so user-only (1) and
        system-managed (2) states round-trip faithfully instead of being
        rewritten to 0/3. Legacy backups without the raw value fall back to the
        boolean behavior.
        """
        try:
            all_ok = True
            raw = data.get("last_access_raw")
            if raw is not None:
                res = self._set_last_access_value(str(raw))
                if isinstance(res, dict) and not res.get("success", True):
                    all_ok = False
            elif data.get("last_access_disabled") is not None:
                res = self._set_last_access_disabled(bool(data["last_access_disabled"]))
                if isinstance(res, dict) and not res.get("success", True):
                    all_ok = False
            short_raw = data.get("short_names_raw")
            if short_raw is not None:
                res = self._set_8dot3_value(str(short_raw))
                if isinstance(res, dict) and not res.get("success", True):
                    all_ok = False
            elif data.get("short_names_disabled") is not None:
                res = self._set_8dot3_disabled(bool(data["short_names_disabled"]))
                if isinstance(res, dict) and not res.get("success", True):
                    all_ok = False
            if data.get("trim_enabled") is not None:
                res = self._set_trim_enabled(bool(data["trim_enabled"]))
                if isinstance(res, dict) and not res.get("success", True):
                    all_ok = False
            return all_ok
        except Exception as e:
            logger.error(f"Failed to restore storage settings: {e}")
            return False

    # Private helper methods

    _FILESYSTEM_KEY = r"SYSTEM\CurrentControlSet\Control\FileSystem"

    @staticmethod
    def _get_system_drive_free_percent() -> float | None:
        """Return free-space percentage on the Windows system drive, or None."""
        drive = (os.environ.get("SYSTEMDRIVE") or "C:").rstrip("\\/") + "\\"
        try:
            usage = shutil.disk_usage(drive)
        except OSError as exc:
            logger.debug("Failed to query disk usage for %s: %s", drive, exc)
            return None
        if usage.total <= 0:
            return None
        return round((usage.free / usage.total) * 100.0, 1)

    @classmethod
    def _read_filesystem_dword(cls, value_name: str) -> int | None:
        """Read a locale-invariant NTFS behavior DWORD from the registry."""
        try:
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE, cls._FILESYSTEM_KEY, 0, winreg.KEY_READ
            ) as key:
                value, _ = winreg.QueryValueEx(key, value_name)
                return int(value)
        except (OSError, ValueError, TypeError):
            return None

    def _get_last_access_disabled(self) -> bool | None:
        """Check if Last Access Time updates are disabled."""
        raw = self._get_last_access_raw()
        if raw in (1, 3):
            return True
        if raw in (0, 2):
            return False
        return None

    def _get_last_access_raw(self) -> int | None:
        """Return the raw disablelastaccess value (0-3), or None if unknown.

        Capturing the exact value lets restore round-trip user-only (1) and
        system-managed (2) states instead of collapsing them to 0/3.
        """
        try:
            result = subprocess.run(
                ["fsutil", "behavior", "query", "disablelastaccess"],
                capture_output=True,
                text=True,
                timeout=10,
                creationflags=no_window_creationflags(),
            )
            if result.returncode == 0:
                match = re.search(r"(?:=|:\s*|set to\s*)\s*([0-3])\b", result.stdout.lower())
                if match:
                    return int(match.group(1))
                # Locale-invariant fallback when fsutil succeeded with non-English output
                reg_val = self._read_filesystem_dword("NtfsDisableLastAccessUpdate")
                if reg_val is not None:
                    return reg_val & 0x3
        except subprocess.TimeoutExpired:
            logger.warning("Timeout querying disablelastaccess")
        except Exception as e:
            logger.debug(f"Failed to get disablelastaccess raw value: {e}")
        return None

    def _set_last_access_disabled(self, disabled: bool) -> dict[str, Any]:
        """Enable or disable Last Access Time updates.

        Value 3 = disabled for both user and system; 0 = enabled for both.
        Use :meth:`_set_last_access_value` to write a specific 0-3 state.
        """
        return self._set_last_access_value("3" if disabled else "0")

    def _set_last_access_value(self, value: str) -> dict[str, Any]:
        """Set disablelastaccess to an explicit fsutil value (0-3)."""
        try:
            result = subprocess.run(
                ["fsutil", "behavior", "set", "disablelastaccess", str(value)],
                capture_output=True,
                text=True,
                timeout=10,
                creationflags=no_window_creationflags(),
            )

            if result.returncode == 0:
                return {"success": True}
            else:
                error_msg = result.stderr.strip() or result.stdout.strip()
                return {"success": False, "error": error_msg}

        except subprocess.TimeoutExpired:
            return {"success": False, "error": "Timeout setting disablelastaccess"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def _get_8dot3_raw(self) -> int | None:
        """Return raw disable8dot3 value (0-3), or None if unknown.

        Value 1 = disabled on all volumes; 0 = enabled on all volumes;
        2 = per-volume (Win10/11 default); 3 = disabled except system volume.
        """
        try:
            result = subprocess.run(
                ["fsutil", "behavior", "query", "disable8dot3"],
                capture_output=True,
                text=True,
                timeout=10,
                creationflags=no_window_creationflags(),
            )
            if result.returncode == 0:
                output = result.stdout.lower()
                match = re.search(r"(?:=|:\s*|set to\s*)\s*([0-3])\b", output)
                if match:
                    return int(match.group(1))
                reg_val = self._read_filesystem_dword("NtfsDisable8dot3NameCreation")
                if reg_val in (0, 1, 2, 3):
                    return reg_val
        except subprocess.TimeoutExpired:
            logger.warning("Timeout querying disable8dot3")
        except Exception as e:
            logger.debug(f"Failed to get disable8dot3 raw value: {e}")
        return None

    def _get_8dot3_disabled(self) -> bool | None:
        """Check if 8.3 short filename creation is disabled."""
        raw = self._get_8dot3_raw()
        if raw == 1:
            return True
        if raw in (0, 2, 3):
            return False
        return None

    def _set_8dot3_disabled(self, disabled: bool) -> dict[str, Any]:
        """Enable or disable 8.3 short filename creation."""
        return self._set_8dot3_value("1" if disabled else "0")

    def _set_8dot3_value(self, value: str) -> dict[str, Any]:
        """Set disable8dot3 to an explicit fsutil value (0-3)."""
        try:
            result = subprocess.run(
                ["fsutil", "behavior", "set", "disable8dot3", str(value)],
                capture_output=True,
                text=True,
                timeout=10,
                creationflags=no_window_creationflags(),
            )

            if result.returncode == 0:
                return {"success": True}
            else:
                error_msg = result.stderr.strip() or result.stdout.strip()
                return {"success": False, "error": error_msg}

        except subprocess.TimeoutExpired:
            return {"success": False, "error": "Timeout setting disable8dot3"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def _get_trim_enabled(self) -> bool | None:
        """Check if TRIM is enabled (disabledeletenotify = 0)."""
        try:
            result = subprocess.run(
                ["fsutil", "behavior", "query", "disabledeletenotify"],
                capture_output=True,
                text=True,
                timeout=10,
                creationflags=no_window_creationflags(),
            )

            if result.returncode == 0:
                lines = [ln.strip().lower() for ln in result.stdout.splitlines() if ln.strip()]
                # Prefer the NTFS line when Windows emits both NTFS and ReFS lines
                # so ReFS=0 never masks a disabled NTFS TRIM (NTFS=1).
                target_lines = [ln for ln in lines if "ntfs" in ln] or lines
                output = "\n".join(target_lines)
                # disabledeletenotify = 0 means TRIM is ENABLED
                match = re.search(r"(?:=|:\s*|set to\s*)\s*([01])\b", output)
                if match:
                    return match.group(1) == "0"
                reg_val = self._read_filesystem_dword("DisableDeleteNotification")
                if reg_val is not None:
                    return reg_val == 0

        except subprocess.TimeoutExpired:
            logger.warning("Timeout querying disabledeletenotify")
        except Exception as e:
            logger.debug(f"Failed to get disabledeletenotify: {e}")

        return None

    def _set_trim_enabled(self, enabled: bool) -> dict[str, Any]:
        """Enable or disable TRIM."""
        try:
            # disabledeletenotify = 0 means TRIM is enabled
            value = "0" if enabled else "1"
            result = subprocess.run(
                ["fsutil", "behavior", "set", "disabledeletenotify", value],
                capture_output=True,
                text=True,
                timeout=10,
                creationflags=no_window_creationflags(),
            )

            if result.returncode == 0:
                return {"success": True}
            else:
                error_msg = result.stderr.strip() or result.stdout.strip()
                return {"success": False, "error": error_msg}

        except subprocess.TimeoutExpired:
            return {"success": False, "error": "Timeout setting TRIM"}
        except Exception as e:
            return {"success": False, "error": str(e)}
