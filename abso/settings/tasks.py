"""Scheduled tasks settings handler."""

from __future__ import annotations

import logging
import subprocess
from typing import Any, Literal, cast

from abso.core.models import Issue
from abso.settings.base import SettingsHandler
from abso.utils.proc import no_window_creationflags

# Type alias for severity levels
SeverityType = Literal["critical", "warning", "info"]

logger = logging.getLogger(__name__)


class TasksSettingsHandler(SettingsHandler):
    """Handles Windows scheduled task optimization settings.

    Manages telemetry and background tasks that can impact gaming:
    - CompatTelRunner - Application telemetry collection
    - Consolidator - Customer Experience data aggregation
    - UsbCeip - USB telemetry
    - Various maintenance tasks

    Uses schtasks.exe for task management.
    """

    # Tasks to manage for gaming optimization
    GAMING_TASKS = {
        r"\Microsoft\Windows\Application Experience\Microsoft Compatibility Appraiser": {
            "display_name": "Compatibility Appraiser",
            "description": "Collects program telemetry. Can use significant CPU/disk.",
            "optimal_state": "Disabled",
            "severity": "warning",
        },
        r"\Microsoft\Windows\Application Experience\ProgramDataUpdater": {
            "display_name": "Program Data Updater",
            "description": "Collects program telemetry data.",
            "optimal_state": "Disabled",
            "severity": "info",
        },
        r"\Microsoft\Windows\Customer Experience Improvement Program\Consolidator": {
            "display_name": "CEIP Consolidator",
            "description": "Aggregates and uploads Customer Experience data.",
            "optimal_state": "Disabled",
            "severity": "info",
        },
        r"\Microsoft\Windows\Customer Experience Improvement Program\UsbCeip": {
            "display_name": "USB CEIP",
            "description": "Collects USB usage data.",
            "optimal_state": "Disabled",
            "severity": "info",
        },
        r"\Microsoft\Windows\DiskDiagnostic\Microsoft-Windows-DiskDiagnosticDataCollector": {
            "display_name": "Disk Diagnostic Data Collector",
            "description": "Collects disk diagnostic data for Microsoft.",
            "optimal_state": "Disabled",
            "severity": "info",
        },
        r"\Microsoft\Windows\Maintenance\WinSAT": {
            "display_name": "Windows System Assessment Tool",
            "description": "Measures system performance. Can cause CPU spikes.",
            "optimal_state": "Disabled",
            "severity": "info",
        },
        r"\Microsoft\Windows\Power Efficiency Diagnostics\AnalyzeSystem": {
            "display_name": "Power Efficiency Diagnostics",
            "description": "Analyzes system for power efficiency.",
            "optimal_state": "Disabled",
            "severity": "info",
        },
    }

    def detect(self) -> dict[str, Any]:
        """Detect current scheduled task states."""
        result: dict[str, Any] = {
            "tasks": {},
        }

        for task_path in self.GAMING_TASKS:
            task_info = self._get_task_info(task_path)
            result["tasks"][task_path] = task_info

        return result

    def audit(self) -> list[Issue]:
        """Audit scheduled tasks for gaming optimization issues."""
        issues: list[Issue] = []
        current = self.detect()

        for task_path, config in self.GAMING_TASKS.items():
            task_info = current["tasks"].get(task_path, {})

            if not task_info.get("exists"):
                continue  # Task doesn't exist on this system

            state = task_info.get("state", "Unknown")
            optimal_state = config["optimal_state"]

            # Check if task is enabled when it should be disabled
            if state == "Ready" and optimal_state == "Disabled":
                issues.append(Issue(
                    title=f"{config['display_name']} is enabled",
                    severity=cast(SeverityType, config["severity"]),
                    current_value="Enabled",
                    optimal_value="Disabled",
                    explanation=str(config["description"]),
                    category="tasks",
                ))

        return issues

    def apply(self, settings: dict[str, Any]) -> dict[str, Any]:
        """Apply scheduled task settings.

        Settings format:
        {
            "tasks": {
                r"\\Microsoft\\Windows\\...\\TaskName": {"enabled": False},
            }
        }

        Or use preset:
        {
            "preset": "gaming"  # Disables all telemetry/background tasks
        }
        """
        errors: list[str] = []

        try:
            if settings.get("preset") == "gaming":
                # Disable all gaming-related tasks
                for task_path, config in self.GAMING_TASKS.items():
                    if config["optimal_state"] == "Disabled":
                        result = self._set_task_enabled(task_path, False)
                        if (not result["success"]
                                and "does not exist" not in result.get("error", "").lower()):
                            errors.append(result.get("error", f"Failed to disable {task_path}"))

            elif "tasks" in settings:
                for task_path, task_settings in settings["tasks"].items():
                    if "enabled" in task_settings:
                        result = self._set_task_enabled(task_path, task_settings["enabled"])
                        if (not result["success"]
                                and "does not exist" not in result.get("error", "").lower()):
                            errors.append(result.get("error", f"Failed to configure {task_path}"))

        except PermissionError as e:
            errors.append(f"Permission denied (requires admin): {e}")
        except Exception as e:
            errors.append(str(e))

        return {
            "success": len(errors) == 0,
            "error": "; ".join(errors) if errors else None,
            "requires_reboot": False,
        }

    def backup(self) -> dict[str, Any]:
        """Backup current scheduled task settings."""
        return self.detect()

    def restore(self, data: dict[str, Any]) -> bool:
        """Restore scheduled task settings from backup (catalog-allowlisted)."""
        try:
            all_ok = True
            allowed_tasks = {path.lower() for path in self.GAMING_TASKS}
            tasks = data.get("tasks", {})
            for task_path, task_info in tasks.items():
                if str(task_path).lower() not in allowed_tasks:
                    logger.warning(
                        "Refusing to restore unknown scheduled task outside catalog: %s",
                        task_path,
                    )
                    continue
                if task_info.get("exists"):
                    was_enabled = self._was_task_enabled(task_info)
                    res = self._set_task_enabled(task_path, was_enabled)
                    if isinstance(res, dict) and not res.get("success", True):
                        logger.error(
                            "Failed to restore scheduled task %s: %s",
                            task_path,
                            res.get("error"),
                        )
                        all_ok = False
            return all_ok
        except Exception as e:
            logger.error(f"Failed to restore scheduled task settings: {e}")
            return False

    @staticmethod
    def _was_task_enabled(task_info: dict[str, Any]) -> bool:
        """Resolve the backed-up enable state of a task.

        Prefers the authoritative ``Scheduled Task State`` (Enabled/Disabled)
        field. ``Status`` (Ready/Running/Disabled) reflects runtime readiness,
        not the enable flag — a disabled-but-ready task reports
        ``Status: Ready``, so keying off it would wrongly re-enable a task the
        user had disabled. Legacy backups that only captured ``state`` fall
        back to the old Status-based heuristic.
        """
        scheduled_state = task_info.get("scheduled_task_state")
        if scheduled_state is not None:
            return str(scheduled_state).strip().lower() == "enabled"
        return task_info.get("state") == "Ready"

    # Private helper methods

    @staticmethod
    def _parse_task_xml_enabled(xml_text: str) -> bool | None:
        """Extract the task-level <Settings><Enabled> flag from schtasks /XML output.

        Avoids matching <Enabled>false</Enabled> inside individual <Triggers>,
        which would misclassify an enabled task with one disabled trigger as disabled.
        """
        import re
        import xml.etree.ElementTree as ET

        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError:
            settings_match = re.search(
                r"<settings\b[^>]*>(.*?)</settings>",
                xml_text,
                flags=re.IGNORECASE | re.DOTALL,
            )
            if not settings_match:
                return None
            block = settings_match.group(1).lower()
            return "<enabled>false</enabled>" not in block

        for child in root:
            if child.tag.rsplit("}", 1)[-1].lower() != "settings":
                continue
            for setting in child:
                if setting.tag.rsplit("}", 1)[-1].lower() == "enabled":
                    val = (setting.text or "").strip().lower()
                    if val == "false":
                        return False
                    if val == "true":
                        return True
            # Windows Task Scheduler schema defaults <Settings><Enabled> to true when omitted.
            return True
        return None

    def _get_task_info(self, task_path: str) -> dict[str, Any]:
        """Get information about a scheduled task."""
        result: dict[str, Any] = {
            "exists": False,
            "state": None,
            "scheduled_task_state": None,
            "last_run": None,
        }

        try:
            # Use schtasks to query task
            query_result = subprocess.run(
                ["schtasks", "/Query", "/TN", task_path, "/FO", "LIST", "/V"],
                capture_output=True,
                text=True,
                timeout=10,
                creationflags=no_window_creationflags(),
            )

            if query_result.returncode == 0:
                result["exists"] = True
                # Parse output. "Status" is runtime readiness (Ready/Running);
                # "Scheduled Task State" is the authoritative Enabled/Disabled
                # flag used to decide whether restore re-enables the task.
                for line in query_result.stdout.splitlines():
                    if line.startswith("Status:"):
                        result["state"] = line.split(":", 1)[1].strip()
                    elif line.startswith("Scheduled Task State:"):
                        result["scheduled_task_state"] = line.split(":", 1)[1].strip()
                    elif line.startswith("Last Run Time:"):
                        result["last_run"] = line.split(":", 1)[1].strip()

                # Locale-invariant fallback: on non-English Windows (including German,
                # Dutch, and Nordic builds where "Status:" still matches but returns
                # localized values like "Bereit"), "Scheduled Task State:" is absent.
                # Query /XML for authoritative <Settings><Enabled>true|false</Enabled>
                # whenever scheduled_task_state was not parsed.
                if result["scheduled_task_state"] is None:
                    xml_result = subprocess.run(
                        ["schtasks", "/Query", "/TN", task_path, "/XML"],
                        capture_output=True,
                        text=True,
                        timeout=10,
                        creationflags=no_window_creationflags(),
                    )
                    if xml_result.returncode == 0 and xml_result.stdout:
                        task_enabled = self._parse_task_xml_enabled(xml_result.stdout)
                        if task_enabled is False:
                            result["scheduled_task_state"] = "Disabled"
                            result["state"] = "Disabled"
                        elif task_enabled is True:
                            result["scheduled_task_state"] = "Enabled"
                            result["state"] = "Ready"

        except subprocess.TimeoutExpired:
            logger.warning(f"Timeout querying task {task_path}")
        except Exception as e:
            logger.debug(f"Failed to get task info for {task_path}: {e}")

        return result

    def _set_task_enabled(self, task_path: str, enabled: bool) -> dict[str, Any]:
        """Enable or disable a scheduled task."""
        try:
            action = "/Enable" if enabled else "/Disable"
            result = subprocess.run(
                ["schtasks", "/Change", "/TN", task_path, action],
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
            return {"success": False, "error": "Timeout configuring task"}
        except Exception as e:
            return {"success": False, "error": str(e)}
