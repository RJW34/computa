"""NIC driver advanced-property tuning handler.

The active network adapter ships vendor defaults that favor throughput and
power savings over latency. For competitive online play the tail latency of
the receive path matters more than the headline bandwidth, so this handler
tunes the adapter's *driver advanced properties* toward a low-jitter profile:

- ``*InterruptModeration`` -> Disabled - the NIC raises an interrupt per
  packet instead of coalescing, trading a little CPU for lower receive latency.
- ``*RSS`` (Receive Side Scaling) -> Enabled - spreads receive processing
  across CPU cores so one saturated core does not stall the rx queue.
- ``*FlowControl`` (802.3x) -> Disabled - stops the link partner from pausing
  our transmit path, which otherwise injects multi-millisecond stalls.
- ``*EEE`` (Energy Efficient Ethernet) -> Disabled - keeps the PHY out of
  low-power idle so the first packet after an idle gap is not delayed.
- ``EnableGreenEthernet`` / ``PowerSavingMode`` / ``GigaLite`` /
  ``*SelectiveSuspend`` -> Disabled - turns off vendor-specific NIC power-saving
  states (common on Realtek 2.5GbE adapters) that can inject micro-jitter into
  bursty UDP netplay packets.

This is *per-NIC, opt-in* tuning. Advanced-property registry keywords vary by
vendor (Intel, Realtek, Killer, Aquantia all spell them differently), so each
target keyword is matched case-insensitively against a vendor-neutral suffix
and any keyword the adapter does not expose is simply skipped. All writes are
plain driver advanced properties that fully restore and take effect without a
reboot, though setting them may briefly reset the link.
"""

from __future__ import annotations

import base64
import json
import logging
import subprocess
from collections.abc import Mapping
from typing import Any

from abso.core.models import Issue
from abso.settings.base import SettingsHandler
from abso.utils.proc import no_window_creationflags

logger = logging.getLogger(__name__)

_PS_TIMEOUT = 20

# Vendor-neutral keyword suffix -> (human label, optimal RegistryValue string).
# Keywords are matched case-insensitively against the suffix because vendors
# prefix them differently (e.g. ``*InterruptModeration`` vs ``EnableInterrupt
# Moderation``). The leading ``*`` is part of the canonical Windows keyword for
# standardized properties and is preserved when matching by suffix.
_TARGETS: dict[str, tuple[str, str]] = {
    "InterruptModeration": ("Interrupt Moderation", "0"),
    "RSS": ("Receive Side Scaling", "1"),
    "FlowControl": ("Flow Control", "0"),
    "EEE": ("Energy Efficient Ethernet", "0"),
    "GreenEthernet": ("Green Ethernet", "0"),
    "PowerSavingMode": ("Power Saving Mode", "0"),
    "GigaLite": ("Gigabit Lite", "0"),
    "SelectiveSuspend": ("NIC Selective Suspend", "0"),
}


class NicDriverHandler(SettingsHandler):
    """Tune the active network adapter's driver advanced properties for latency."""

    # Opt-in best-effort latency add-on: a verify miss is a WARNING, not a
    # CRITICAL apply failure (apply is best-effort too).
    is_critical_verify = False

    @property
    def restore_guarantee(self) -> str:
        # Drivers can reject keywords; failed reverts are reported to the
        # transaction instead of claiming a complete restore.
        return "partial"

    # -- SettingsHandler contract -----------------------------------------

    def detect(self) -> dict[str, Any]:
        """Detect the active adapter and its targeted advanced-property values.

        Returns:
            ``{"adapter": name|None, "properties": {keyword: registry_value}}``
            where ``properties`` only contains the targeted keywords the
            adapter actually exposes (vendor spelling preserved).
        """
        adapter = self._active_adapter()
        if adapter is None:
            return {"adapter": None, "properties": {}}
        return {"adapter": adapter, "properties": self._targeted_properties(adapter)}

    def audit(self) -> list[Issue]:
        """Flag any targeted advanced property not at its optimal value.

        Emits a single ``info`` issue describing the opt-in, per-NIC tuning so
        it never escalates above the other latency tweaks during a scan.
        """
        issues: list[Issue] = []
        current = self.detect()
        adapter = current.get("adapter")
        properties: dict[str, str] = current.get("properties", {})
        if not adapter or not properties:
            return issues

        suboptimal: list[str] = []
        for keyword, value in properties.items():
            target = self._target_for(keyword)
            if target is not None and str(value) != target[1]:
                suboptimal.append(target[0])

        if suboptimal:
            issues.append(
                Issue(
                    title="NIC driver latency properties are not tuned",
                    severity="info",
                    current_value=f"{adapter}: " + ", ".join(sorted(suboptimal)),
                    optimal_value=(
                        "Interrupt Moderation off, RSS on, Flow Control off, "
                        "EEE and NIC power-saving off"
                    ),
                    explanation=(
                        "Opt-in, per-NIC tuning: disabling interrupt moderation, flow "
                        "control, Energy Efficient Ethernet, and vendor NIC power-saving "
                        "modes (Green Ethernet, Power Saving Mode, Gigabit Lite, Selective "
                        "Suspend) while enabling RSS lowers receive tail latency for online "
                        "play. Applies only to the active adapter and may briefly reset the link."
                    ),
                    category="network",
                )
            )
        return issues

    def apply(self, settings: dict[str, Any]) -> dict[str, Any]:
        """Apply the low-latency driver profile when ``nic_tuning`` is requested.

        Settings:
            nic_tuning: bool - when True, set each targeted keyword the adapter
                exposes to its optimal RegistryValue. Absent keywords are
                skipped. An unavailable adapter/property query is surfaced as
                unverifiable without risking a blind write.
        """
        if not settings.get("nic_tuning"):
            return {
                "success": True,
                "error": None,
                "requires_reboot": False,
                "changed": False,
                "note": "NIC tuning not requested",
            }

        adapter = self._active_adapter()
        if adapter is None:
            return {
                "success": True,
                "error": None,
                "requires_reboot": False,
                "changed": False,
                "changed_keys": [],
                "warnings": ["NIC tuning: no active physical adapter could be verified"],
                "note": "NIC tuning state is unverifiable; no writes attempted",
            }

        properties = self._targeted_properties(adapter)
        if not properties:
            return {
                "success": True,
                "error": None,
                "requires_reboot": False,
                "changed": False,
                "changed_keys": [],
                "warnings": [f"NIC tuning: no targeted properties could be verified on {adapter}"],
                "note": "NIC tuning state is unverifiable; no writes attempted",
            }

        warnings: list[str] = []
        changed_keys: list[str] = []
        pending: dict[str, str] = {}
        for keyword, current_value in properties.items():
            target = self._target_for(keyword)
            if target is None:
                continue
            if str(current_value) != target[1]:
                pending[keyword] = target[1]

        for keyword, outcome in self._set_properties(adapter, pending).items():
            if outcome["success"]:
                changed_keys.append(keyword)
            else:
                detail = outcome.get("error") or "could not be set"
                warnings.append(f"NIC tuning: {keyword} ({detail})")

        # Best-effort: this is an opt-in, per-NIC latency add-on, so a driver
        # rejecting a keyword surfaces as a warning rather than failing (and
        # rolling back) the whole profile apply. verify_active still reports it.
        return {
            "success": True,
            "error": None,
            "requires_reboot": False,
            "changed": bool(changed_keys),
            "changed_keys": changed_keys,
            "warnings": warnings,
            "note": (
                "Adapter may briefly reset while properties are applied"
                if pending
                else "NIC properties already at target; no writes needed"
            ),
        }

    def backup(self) -> dict[str, Any]:
        """Capture the adapter name and the original value of each targeted key.

        Returns:
            ``{"adapter": name|None, "properties": {keyword: registry_value}}``
            mirroring :meth:`detect` so :meth:`restore` can write the exact
            originals back.
        """
        return self.detect()

    def restore(self, data: dict[str, Any]) -> bool:
        """Restore each captured keyword to its original RegistryValue.

        Only keywords present in the backup are considered; matching current
        values are skipped and remaining writes share one PowerShell process.
        Anything the adapter did not expose at backup time is left alone.
        """
        adapter = data.get("adapter")
        raw_properties = data.get("properties", {})
        if not adapter or not isinstance(raw_properties, Mapping) or not raw_properties:
            # Nothing was captured (no active adapter / no targeted keys); the
            # original state is already intact.
            return True

        properties: dict[str, str] = {}
        rejected = False
        for keyword, value in raw_properties.items():
            kw = str(keyword)
            if self._target_for(kw) is None:
                logger.warning("Rejecting untargeted NIC property keyword in backup: %r", kw)
                rejected = True
                continue
            properties[kw] = str(value)

        if not properties:
            return not rejected

        current = self._targeted_properties(str(adapter))
        if not current:
            # Detection failure must not be mistaken for an already-restored
            # adapter. Attempt the captured writes in one batch so the partial
            # restore guarantee remains useful, and surface that verification
            # was unavailable in the log.
            logger.warning(
                "Could not verify current NIC properties on %s before restore; "
                "attempting all captured values",
                adapter,
            )

        pending = {
            keyword: value
            for keyword, value in properties.items()
            if keyword not in current or str(current[keyword]) != value
        }
        outcomes = self._set_properties(str(adapter), pending)
        for keyword, outcome in outcomes.items():
            if not outcome["success"]:
                logger.error(
                    "Failed to restore NIC driver property %s on %s: %s",
                    keyword,
                    adapter,
                    outcome.get("error") or "unknown error",
                )
        return (not rejected) and all(outcome["success"] for outcome in outcomes.values())

    def verify_active(self, settings: dict[str, Any]) -> dict[str, Any]:
        """Confirm each exposed targeted keyword sits at its optimal value."""
        results: dict[str, Any] = {"all_active": True, "settings": {}}
        if not settings.get("nic_tuning"):
            return results

        current = self.detect()
        adapter = current.get("adapter")
        properties: dict[str, str] = current.get("properties", {})
        if not adapter or not properties:
            results["all_active"] = False
            results["settings"]["detection"] = {
                "target": "active adapter with exposed NIC tuning properties",
                "current": "unavailable",
                "active": False,
            }
            return results

        for keyword, value in properties.items():
            target = self._target_for(keyword)
            if target is None:
                continue
            active = str(value) == target[1]
            results["settings"][keyword] = {
                "target": target[1],
                "current": value,
                "active": active,
            }
            if not active:
                results["all_active"] = False
        return results

    # -- PowerShell entry point -------------------------------------------

    def _run_ps(self, script: str) -> subprocess.CompletedProcess:
        """Run a PowerShell script and return the completed process.

        This is the single PowerShell entry point for the handler so tests can
        inject a fake without touching real Get/Set-NetAdapterAdvancedProperty
        cmdlets.

        Args:
            script: The PowerShell command text to execute.

        Returns:
            The :class:`subprocess.CompletedProcess` result.
        """
        return subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            capture_output=True,
            text=True,
            timeout=_PS_TIMEOUT,
            creationflags=no_window_creationflags(),
        )

    # -- helpers ----------------------------------------------------------

    def _active_adapter(self) -> str | None:
        """Return the name of the default-route Up physical adapter, or first Up physical adapter."""
        script = (
            "$phys = @(Get-NetAdapter -Physical | Where-Object Status -eq 'Up'); "
            "$picked = $null; "
            "if ($phys.Count -gt 0) { "
            "try { "
            "$route = Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction Stop "
            "| Sort-Object { $_.RouteMetric + $_.InterfaceMetric } "
            "| Where-Object { $phys.ifIndex -contains $_.InterfaceIndex } "
            "| Select-Object -First 1; "
            "if ($route) { $picked = $phys | Where-Object ifIndex -eq $route.InterfaceIndex | Select-Object -First 1 } "
            "} catch {} "
            "if (-not $picked) { $picked = $phys | Select-Object -First 1 } "
            "}; "
            "if ($picked) { $picked | Select-Object Name | ConvertTo-Json }"
        )
        data = self._run_json(script)
        if isinstance(data, list):
            data = data[0] if data else None
        if isinstance(data, dict):
            name = data.get("Name")
            return str(name) if name else None
        return None

    def _targeted_properties(self, adapter: str) -> dict[str, str]:
        """Return ``{keyword: registry_value}`` for targeted keys on ``adapter``.

        Only keywords whose suffix matches one of :data:`_TARGETS` (case
        insensitively) are returned, preserving the vendor's exact spelling.
        """
        script = (
            f"$adapter = {self._ps_utf8_literal(adapter)}; "
            "Get-NetAdapterAdvancedProperty -Name $adapter | "
            "Select-Object RegistryKeyword,DisplayValue,RegistryValue | ConvertTo-Json"
        )
        data = self._run_json(script)
        rows = self._as_rows(data)

        properties: dict[str, str] = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            keyword = row.get("RegistryKeyword")
            if not keyword or self._target_for(str(keyword)) is None:
                continue
            properties[str(keyword)] = self._coerce_registry_value(row.get("RegistryValue"))
        return properties

    def _set_properties(
        self, adapter: str, properties: Mapping[str, str]
    ) -> dict[str, dict[str, Any]]:
        """Set multiple properties in one PowerShell process.

        Inputs are serialized as JSON and base64 encoded before being embedded
        in the fixed PowerShell program. This prevents adapter names, registry
        keywords, or values from becoming executable PowerShell syntax. Each
        cmdlet invocation still has its own terminating-error boundary, so one
        rejected property does not hide successful siblings.

        Returns:
            A mapping for every requested keyword containing ``success`` and
            ``error`` fields. Missing, malformed, timed-out, or process-level
            output is converted to a failure for each requested property.
        """
        requested = {str(keyword): str(value) for keyword, value in properties.items()}
        if not requested:
            return {}

        payload = {
            "Adapter": str(adapter),
            "Properties": [
                {"Keyword": keyword, "Value": value} for keyword, value in requested.items()
            ],
        }
        encoded = base64.b64encode(json.dumps(payload, ensure_ascii=False).encode("utf-8")).decode(
            "ascii"
        )
        script = (
            "$payloadJson = [Text.Encoding]::UTF8.GetString("
            f"[Convert]::FromBase64String('{encoded}')); "
            "$payload = $payloadJson | ConvertFrom-Json; "
            "$results = @(); "
            "foreach ($item in @($payload.Properties)) { "
            "try { "
            "Set-NetAdapterAdvancedProperty -Name ([string]$payload.Adapter) "
            "-RegistryKeyword ([string]$item.Keyword) "
            "-RegistryValue ([string]$item.Value) -NoRestart -ErrorAction Stop; "
            "$results += [PSCustomObject]@{Keyword=[string]$item.Keyword;Success=$true;Error=$null} "
            "} catch { "
            "$results += [PSCustomObject]@{Keyword=[string]$item.Keyword;Success=$false;"
            "Error=[string]$_.Exception.Message} "
            "} }; "
            "if (@($results | Where-Object { $_.Success }).Count -gt 0) { "
            "try { Restart-NetAdapter -Name ([string]$payload.Adapter) -Confirm:$false -ErrorAction Stop } catch {} "
            "}; "
            "$results | ConvertTo-Json -Compress"
        )

        failure: str | None = None
        try:
            result = self._run_ps(script)
        except subprocess.TimeoutExpired:
            failure = "PowerShell timed out while setting NIC properties"
        except Exception as exc:  # noqa: BLE001 - return granular failures
            failure = f"PowerShell failed while setting NIC properties: {exc}"
        else:
            if result.returncode != 0:
                detail = (result.stderr or result.stdout or "").strip()
                failure = detail or f"PowerShell exited with code {result.returncode}"
            else:
                stdout = (result.stdout or "").strip()
                try:
                    data = json.loads(stdout) if stdout else None
                except (ValueError, TypeError):
                    data = None
                rows = self._as_rows(data)
                outcomes: dict[str, dict[str, Any]] = {}
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    keyword = str(row.get("Keyword") or "")
                    if keyword not in requested or keyword in outcomes:
                        continue
                    success = row.get("Success") is True
                    outcomes[keyword] = {
                        "success": success,
                        "error": None
                        if success
                        else str(row.get("Error") or "property write failed"),
                    }
                for keyword in requested:
                    outcomes.setdefault(
                        keyword,
                        {
                            "success": False,
                            "error": "PowerShell returned no result for this property",
                        },
                    )
                return outcomes

        logger.debug("Batched NIC property write failed on %s: %s", adapter, failure)
        return {keyword: {"success": False, "error": failure} for keyword in requested}

    def _run_json(self, script: str) -> Any:
        """Run a script and parse its stdout as JSON, defensively.

        Returns ``None`` on any failure (non-zero exit, empty output, or
        malformed JSON) so callers degrade gracefully rather than raising.
        """
        try:
            result = self._run_ps(script)
        except subprocess.TimeoutExpired:
            logger.warning("Timeout running PowerShell for NIC driver query")
            return None
        except Exception as exc:  # noqa: BLE001 - detection must never crash
            logger.debug("PowerShell NIC driver query failed: %s", exc)
            return None

        if result.returncode != 0:
            return None
        stdout = (result.stdout or "").strip()
        if not stdout:
            return None
        try:
            return json.loads(stdout)
        except (ValueError, TypeError) as exc:
            logger.debug("Could not parse NIC driver JSON: %s", exc)
            return None

    @staticmethod
    def _as_rows(data: Any) -> list[Any]:
        """Normalize ConvertTo-Json output (object for one item, list for many)."""
        if data is None:
            return []
        if isinstance(data, list):
            return data
        return [data]

    @staticmethod
    def _coerce_registry_value(value: Any) -> str:
        """Coerce a RegistryValue (string, number, or single-element list) to str."""
        if isinstance(value, list):
            value = value[0] if value else ""
        return str(value)

    @staticmethod
    def _target_for(keyword: str) -> tuple[str, str] | None:
        """Return the (label, optimal value) target a keyword maps to, or None."""
        lowered = keyword.lower()
        for suffix, target in _TARGETS.items():
            if lowered.endswith(suffix.lower()):
                return target
        return None

    @staticmethod
    def _ps_utf8_literal(value: str) -> str:
        """Return a non-executable PowerShell expression for a UTF-8 string."""
        encoded = base64.b64encode(str(value).encode("utf-8")).decode("ascii")
        return f"([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{encoded}')))"
