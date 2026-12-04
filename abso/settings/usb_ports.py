"""USB port placement audit for gaming input devices.

Audit-only. Reads the Plug and Play device tree and reports mice, keyboards,
game controllers and GameCube adapters that reach the PC through an external
USB hub (a monitor hub, a dock, a desk hub, a keyboard pass-through port)
instead of a port on the PC itself. ABSO cannot move a cable, so it only
reports.

How a hub is judged external: Windows puts every device built into the PC,
including the hubs a motherboard uses to feed its own rear and front ports,
in the local machine container (``DEVPKEY_Device_InLocalMachineContainer``).
A hub outside that container is a separate product. A hub that shares the
input device's own container is part of that device and is not counted.

What a hub costs: a full-speed mouse or keyboard behind a USB 2.0 hub goes
through the hub's transaction translator, which it shares with every other
low- and full-speed device on that hub. At 1000 Hz the added delay is small,
but it rises and jitters with traffic on the same hub, and monitor or dock
hubs also drop their devices when the monitor sleeps or the dock resets. A
4000-8000 Hz mouse should always be on a port of the PC.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
from dataclasses import dataclass, field
from typing import Any

from abso.core.models import Issue
from abso.settings.base import SettingsHandler
from abso.utils.proc import no_window_creationflags

logger = logging.getLogger(__name__)

# One read of every present USB node plus the input-class nodes below them,
# with the four properties the audit needs. Windows PowerShell 5.1 is enough.
_DUMP_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
$keys = 'DEVPKEY_Device_Parent','DEVPKEY_Device_ContainerId','DEVPKEY_Device_InLocalMachineContainer','DEVPKEY_Device_BusReportedDeviceDesc'
$devs = @(Get-PnpDevice -PresentOnly | Where-Object {
  $_.InstanceId -like 'USB\*' -or $_.Class -in 'Mouse','Keyboard','XboxComposite','XnaComposite' -or
  ($_.Class -eq 'HIDClass' -and $_.FriendlyName -like '*game controller*')
})
$props = @{}
$devs | Get-PnpDeviceProperty -KeyName $keys | ForEach-Object {
  if (-not $props.ContainsKey($_.InstanceId)) { $props[$_.InstanceId] = @{} }
  $props[$_.InstanceId][$_.KeyName] = $_.Data
}
ConvertTo-Json -Compress -Depth 3 @($devs | ForEach-Object {
  $p = $props[$_.InstanceId]
  [ordered]@{
    id = $_.InstanceId; class = $_.Class; name = $_.FriendlyName
    parent = $p['DEVPKEY_Device_Parent']; container = [string]$p['DEVPKEY_Device_ContainerId']
    local = $p['DEVPKEY_Device_InLocalMachineContainer']; bus_desc = $p['DEVPKEY_Device_BusReportedDeviceDesc']
  }
})
"""

# A whole USB device (not one of its interfaces, which carry &MI_xx).
_DEVICE_NODE = re.compile(r"^USB\\VID_([0-9A-F]{4})&PID_([0-9A-F]{4})\\", re.IGNORECASE)
_ROOT_HUB = re.compile(r"^USB\\ROOT_HUB", re.IGNORECASE)

_ROLE_BY_CLASS = {
    "mouse": "mouse",
    "keyboard": "keyboard",
    "xboxcomposite": "controller",
    "xnacomposite": "controller",
}

# Input devices that are not HID, by VID:PID. The GameCube adapter (Nintendo
# WUP-028, also sold as third-party "Lossless" adapters) runs on WinUSB.
_KNOWN_INPUT = {("057E", "0337"): "controller"}


@dataclass
class HubPlacement:
    """One input device that reaches the PC through external hubs."""

    name: str
    vid_pid: str
    roles: list[str]
    hubs: list[str]  # outermost last, e.g. ["USB2.1 Hub (0BDA:5411)"]
    shared_with: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "vid_pid": self.vid_pid,
            "roles": self.roles,
            "hubs": self.hubs,
            "shared_with": self.shared_with,
        }


def find_hub_placements(nodes: list[dict[str, Any]]) -> list[HubPlacement]:
    """Return every input device that sits behind at least one external hub.

    Args:
        nodes: Device records as written by ``_DUMP_SCRIPT`` (``id``,
            ``class``, ``name``, ``parent``, ``container``, ``local``,
            ``bus_desc``).
    """
    by_id = {str(n["id"]).casefold(): n for n in nodes if n.get("id")}
    children: dict[str, list[dict[str, Any]]] = {}
    for n in by_id.values():
        if n.get("parent"):
            children.setdefault(str(n["parent"]).casefold(), []).append(n)

    def device_node_of(node: dict[str, Any]) -> dict[str, Any] | None:
        """Walk up from an interface or HID collection to its USB device."""
        current: dict[str, Any] | None = node
        for _ in range(8):
            if current is None:
                return None
            if _DEVICE_NODE.match(str(current["id"])):
                return current
            current = by_id.get(str(current.get("parent") or "").casefold())
        return None

    def label(node: dict[str, Any]) -> str:
        return str(node.get("bus_desc") or node.get("name") or node["id"]).strip()

    def vid_pid(node: dict[str, Any]) -> str:
        m = _DEVICE_NODE.match(str(node["id"]))
        return f"{m.group(1).upper()}:{m.group(2).upper()}" if m else "?"

    # Map each input USB device to the roles found under it.
    inputs: dict[str, tuple[dict[str, Any], set[str]]] = {}
    for n in by_id.values():
        role = _ROLE_BY_CLASS.get(str(n.get("class") or "").casefold())
        if (
            role is None
            and str(n.get("class") or "").casefold() == "hidclass"
            and "game controller" in str(n.get("name") or "").casefold()
        ):
            role = "controller"
        m = _DEVICE_NODE.match(str(n["id"]))
        if role is None and m:
            role = _KNOWN_INPUT.get((m.group(1).upper(), m.group(2).upper()))
        if role is None:
            continue
        device = device_node_of(n)
        if device is None:  # PS/2, virtual and Bluetooth devices
            continue
        key = str(device["id"]).casefold()
        inputs.setdefault(key, (device, set()))[1].add(role)

    placements: list[HubPlacement] = []
    for device, roles in inputs.values():
        own_container = str(device.get("container") or "").casefold()
        external: list[dict[str, Any]] = []
        parent = by_id.get(str(device.get("parent") or "").casefold())
        while parent is not None and not _ROOT_HUB.match(str(parent["id"])):
            container = str(parent.get("container") or "").casefold()
            if (
                _DEVICE_NODE.match(str(parent["id"]))
                and parent.get("local") is False
                and container
                and container != own_container
            ):
                external.append(parent)
            parent = by_id.get(str(parent.get("parent") or "").casefold())
        if not external:
            continue

        nearest = external[0]
        hub_container = str(nearest.get("container") or "").casefold()
        shared = sorted(
            label(c)
            for c in children.get(str(nearest["id"]).casefold(), [])
            if c is not device
            and _DEVICE_NODE.match(str(c["id"]))
            and str(c.get("container") or "").casefold() not in {hub_container, own_container}
        )
        placements.append(
            HubPlacement(
                name=label(device),
                vid_pid=vid_pid(device),
                roles=sorted(roles),
                hubs=[f"{label(h)} ({vid_pid(h)})" for h in external],
                shared_with=shared,
            )
        )
    return sorted(placements, key=lambda p: p.name.casefold())


class UsbPortsAuditHandler(SettingsHandler):
    """Detect-only: flag input devices plugged in through an external USB hub."""

    def detect(self) -> dict[str, Any]:
        """Return the input devices behind external hubs, or ``None`` if unreadable."""
        nodes = self._read_nodes()
        if nodes is None:
            return {"hub_placements": None}
        return {"hub_placements": [p.to_dict() for p in find_hub_placements(nodes)]}

    def audit(self) -> list[Issue]:
        """One issue per input device that is not on a port of the PC."""
        placements = self.detect().get("hub_placements") or []
        issues: list[Issue] = []
        for p in placements:
            path = " -> ".join(reversed(p["hubs"]))
            current = f"through {path}"
            if p["shared_with"]:
                current += f", shared with {', '.join(p['shared_with'])}"
            issues.append(
                Issue(
                    title=f"{p['name']} is plugged in through a USB hub",
                    severity="warning" if p["shared_with"] or len(p["hubs"]) > 1 else "info",
                    current_value=current,
                    optimal_value="a USB port on the PC itself (rear I/O)",
                    explanation=(
                        "The device reaches the PC through a separate hub (a monitor, dock, "
                        "desk hub or keyboard pass-through port). Every low- and full-speed "
                        "device on a USB 2.0 hub shares its transaction translator, so input "
                        "timing jitters with the other traffic there, and monitor or dock "
                        "hubs disconnect their devices when they sleep or reset. At 1000 Hz "
                        "the cost is small; at 4000-8000 Hz the device needs a port on the "
                        "PC. Moving the cable to a rear port fixes it; ABSO cannot do that "
                        "for you."
                    ),
                    category="usb",
                )
            )
        return issues

    def apply(self, settings: dict[str, Any]) -> dict[str, Any]:
        """Audit-only: a cable has to be moved by hand."""
        return {
            "success": False,
            "error": "UsbPortsAuditHandler is audit-only; move the cable to a port on the PC.",
            "requires_reboot": False,
        }

    def backup(self) -> dict[str, Any]:
        """Nothing to back up: this handler never changes anything."""
        return {}

    def restore(self, data: dict[str, Any]) -> bool:
        """No-op: this handler never mutated anything."""
        return True

    @property
    def restore_guarantee(self) -> str:
        return "none"

    def _read_nodes(self) -> list[dict[str, Any]] | None:
        """Run the device-tree dump; ``None`` when it cannot be read."""
        try:
            result = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", _DUMP_SCRIPT],
                capture_output=True,
                text=True,
                timeout=30,
                creationflags=no_window_creationflags(),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.debug("USB device-tree dump failed: %s", exc)
            return None
        if result.returncode != 0 or not result.stdout.strip():
            logger.debug("USB device-tree dump returned %s: %s", result.returncode, result.stderr)
            return None
        try:
            data = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            logger.debug("USB device-tree dump was not JSON: %s", exc)
            return None
        return data if isinstance(data, list) else [data]
