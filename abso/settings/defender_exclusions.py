"""Windows Defender game-folder exclusion handler.

Real-time AV scanning of shader-cache / pak writes during play causes I/O
spikes and stutter. Adding the game's install directory to Defender's
``ExclusionPath`` stops those scans. This is gated on Microsoft Defender being
the *active* antivirus (a third-party AV owns its own exclusions, and
``Add-MpPreference`` is meaningless or disabled then).

Backup/restore semantics: ``backup`` snapshots the current exclusion list;
``restore`` reverts to that snapshot by removing any exclusion added since
(i.e. ``current - backup``). It never clears the whole list.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
from pathlib import Path
from typing import Any

from abso.core.models import Issue
from abso.settings.base import SettingsHandler
from abso.utils.proc import no_window_creationflags

logger = logging.getLogger(__name__)

_PS_TIMEOUT = 20


class DefenderExclusionsHandler(SettingsHandler):
    """Manage Microsoft Defender path exclusions for game install folders."""

    # Opt-in latency feature, not core system state: a verify miss is a WARNING.
    is_critical_verify = False

    def _run_ps(self, script: str) -> subprocess.CompletedProcess:
        """Single PowerShell entry point (injected/mocked in tests)."""
        return subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            timeout=_PS_TIMEOUT,
            creationflags=no_window_creationflags(),
        )

    def _defender_active(self) -> bool | None:
        """Return whether Microsoft Defender is the active real-time AV."""
        try:
            result = self._run_ps(
                "(Get-MpComputerStatus | "
                "Select-Object AMRunningMode,RealTimeProtectionEnabled | ConvertTo-Json)"
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.debug("Get-MpComputerStatus failed: %s", exc)
            return None
        if result.returncode != 0:
            return None
        try:
            data = json.loads(result.stdout or "{}")
        except json.JSONDecodeError:
            return None
        mode = str(data.get("AMRunningMode", "")).strip().lower()
        # "Normal" = Defender is the primary AV. "Passive"/"EDR Block Mode"/"SxS
        # Passive" mean a third-party AV is primary, so our exclusions are inert.
        return mode == "normal"

    def _current_exclusions(self) -> list[str] | None:
        """Return Defender's current ExclusionPath list, or None if unreadable.

        Distinguishing an unreadable/failed query (``None``) from a legitimately
        empty list (``[]``) prevents ``restore()`` from wiping pre-existing user
        exclusions when ``backup()`` ran without Defender read permission.
        """
        try:
            result = self._run_ps(
                "(Get-MpPreference | Select-Object -ExpandProperty ExclusionPath | ConvertTo-Json)"
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.debug("Get-MpPreference failed: %s", exc)
            return None
        if result.returncode != 0:
            return None
        stdout = (result.stdout or "").strip()
        if not stdout or stdout.lower() == "null":
            return []
        try:
            data = json.loads(stdout)
        except json.JSONDecodeError:
            return None
        if isinstance(data, str):
            return [data]
        if isinstance(data, list):
            return [str(p) for p in data if p]
        return []

    @staticmethod
    def _normalize_path(path: str) -> str:
        """Normalize a Windows path for case-insensitive set comparison."""
        cleaned = os.path.normpath(str(path).strip())
        if len(cleaned) > 3:
            cleaned = cleaned.rstrip("\\/")
        return cleaned.lower()

    @staticmethod
    def _is_safe_exclusion_path(path: str) -> bool:
        """Reject wildcards, relative paths, and bare drive roots (e.g. ``C:\\``)."""
        if not path or any(ch in path for ch in ("*", "?", "\n", "\r")):
            return False
        try:
            p = Path(path.strip())
        except Exception:
            return False
        if not p.is_absolute():
            return False
        # Reject bare volume roots like C:\ or C:
        parts = [part for part in p.parts if part not in ("\\", "/")]
        return len(parts) >= 2

    def detect(self) -> dict[str, Any]:
        """Detect Defender active state + current path exclusions."""
        exclusions = self._current_exclusions()
        return {
            "defender_active": self._defender_active(),
            "exclusion_paths": exclusions if exclusions is not None else [],
            "readable": exclusions is not None,
        }

    def audit(self) -> list[Issue]:
        """Info-only note that game folders can be excluded (when Defender is active)."""
        issues: list[Issue] = []
        current = self.detect()
        if current.get("defender_active"):
            issues.append(
                Issue(
                    title="Game folders can be excluded from Defender real-time scans",
                    severity="info",
                    current_value=f"{len(current.get('exclusion_paths') or [])} exclusion(s) set",
                    optimal_value="Game install dirs excluded during play",
                    explanation=(
                        "Microsoft Defender is the active AV. Excluding a game's install "
                        "directory stops real-time scans of shader-cache writes mid-match. "
                        "Opt-in: ABSO only adds the paths a profile supplies."
                    ),
                    category="windows",
                )
            )
        return issues

    def apply(self, settings: dict[str, Any]) -> dict[str, Any]:
        """Add the supplied exclusion paths (only when Defender is the active AV).

        Settings:
            exclusion_paths: list[str] - directories to exclude.
        """
        paths = [str(p) for p in (settings.get("exclusion_paths") or []) if p]
        if not paths:
            return {"success": True, "error": None, "requires_reboot": False, "changed": False}

        if self._defender_active() is not True:
            return {
                "success": True,
                "error": None,
                "requires_reboot": False,
                "changed": False,
                "skipped": "Microsoft Defender is not the active AV; exclusions not applied.",
            }

        current_list = self._current_exclusions()
        existing = {self._normalize_path(p) for p in (current_list or [])}
        errors: list[str] = []
        added: list[str] = []
        for path in paths:
            if not self._is_safe_exclusion_path(path):
                errors.append(f"{path}: refused unsafe exclusion path (wildcard or drive root)")
                continue
            if self._normalize_path(path) in existing:
                continue
            try:
                result = self._run_mp_preference_path("Add-MpPreference", path)
                if result.returncode == 0:
                    added.append(path)
                else:
                    errors.append(f"{path}: {(result.stderr or '').strip()[:120]}")
            except (OSError, subprocess.SubprocessError) as exc:
                errors.append(f"{path}: {exc}")

        return {
            "success": len(errors) == 0,
            "error": "; ".join(errors) if errors else None,
            "requires_reboot": False,
            "changed": bool(added),
            "changed_keys": added,
        }

    def backup(self) -> dict[str, Any]:
        """Snapshot the current exclusion list for revert-to-snapshot restore."""
        exclusions = self._current_exclusions()
        if exclusions is None:
            return {"exclusion_paths": [], "readable": False}
        return {"exclusion_paths": exclusions, "readable": True}

    def restore(self, data: dict[str, Any]) -> bool:
        """Revert to the backed-up exclusion set by removing exclusions added since.

        Removes ``current - backup`` only; never clears pre-existing exclusions.
        Refuses to delete anything if the backup snapshot was unreadable
        (``readable: False``) or the current exclusion list cannot be read.
        """
        try:
            if data.get("readable") is False:
                logger.warning(
                    "DefenderExclusionsHandler backup snapshot was unreadable; "
                    "skipping exclusion removal to avoid wiping user exclusions"
                )
                return True
            current = self._current_exclusions()
            if current is None:
                logger.warning(
                    "DefenderExclusionsHandler cannot read current exclusions; skipping restore"
                )
                return False
            backed_up = {
                self._normalize_path(str(p)) for p in (data.get("exclusion_paths") or []) if p
            }
            to_remove = [p for p in current if self._normalize_path(p) not in backed_up]
            ok = True
            for path in to_remove:
                try:
                    result = self._run_mp_preference_path("Remove-MpPreference", path)
                    if result.returncode != 0:
                        ok = False
                        logger.warning("Failed to remove Defender exclusion %s", path)
                except (OSError, subprocess.SubprocessError) as exc:
                    ok = False
                    logger.warning("Failed to remove Defender exclusion %s: %s", path, exc)
            return ok
        except Exception as exc:  # noqa: BLE001 - restore must be non-fatal
            logger.error("Failed to restore Defender exclusions: %s", exc)
            return False

    def verify_active(self, settings: dict[str, Any]) -> dict[str, Any]:
        """Verify the requested exclusion paths are present (when Defender active)."""
        results: dict[str, Any] = {"all_active": True, "settings": {}}
        paths = [str(p) for p in (settings.get("exclusion_paths") or []) if p]
        if not paths or self._defender_active() is not True:
            return results
        current_list = self._current_exclusions()
        current = {self._normalize_path(p) for p in (current_list or [])}
        for path in paths:
            active = self._normalize_path(path) in current
            results["settings"][path] = {"target": "excluded", "active": active}
            if not active:
                results["all_active"] = False
        return results

    def _run_mp_preference_path(self, cmdlet: str, path: str) -> subprocess.CompletedProcess[str]:
        """Invoke Add/Remove-MpPreference with *path* passed via Base64-JSON (no quote interpolation)."""
        import base64
        import json as _json

        if cmdlet not in ("Add-MpPreference", "Remove-MpPreference"):
            raise ValueError(f"Unsupported Defender cmdlet: {cmdlet}")
        encoded = base64.b64encode(_json.dumps(path).encode("utf-8")).decode("ascii")
        script = (
            f"$p = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{encoded}')) | ConvertFrom-Json; "
            f"{cmdlet} -ExclusionPath $p"
        )
        return self._run_ps(script)

    @staticmethod
    def _escape(path: str) -> str:
        """Escape single quotes (ASCII and PowerShell Unicode smart quotes)."""
        escaped = path
        for q in ("'", "\u2018", "\u2019", "\u201a", "\u201b"):
            escaped = escaped.replace(q, q + q)
        return escaped
