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

It also reports USB 3 devices and hubs that run at USB 2 speed because they
are plugged into a USB 2 port, read per port from the hub driver the way
Microsoft's USBView sample does.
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
  ($_.Class -eq 'HIDClass' -and (
    $_.FriendlyName -like '*game controller*' -or
    ($_.HardwareID -and (($_.HardwareID -join ';') -match 'HID_DEVICE_UP:0001_U:000[45]'))
  ))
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
    hwids = @($_.HardwareID)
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
    # Neighbours on the same hub that are not mice, keyboards or controllers
    # (webcams, drives, capture cards, audio interfaces): these carry the
    # traffic that makes input timing jitter.
    heavy_neighbours: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "vid_pid": self.vid_pid,
            "roles": self.roles,
            "hubs": self.hubs,
            "shared_with": self.shared_with,
            "heavy_neighbours": self.heavy_neighbours,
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
            and (
                "game controller" in str(n.get("name") or "").casefold()
                or any(
                    "hid_device_up:0001_u:0004" in str(h).casefold()
                    or "hid_device_up:0001_u:0005" in str(h).casefold()
                    for h in (n.get("hwids") or ())
                )
            )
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
        neighbours = [
            c
            for c in children.get(str(nearest["id"]).casefold(), [])
            if c is not device
            and _DEVICE_NODE.match(str(c["id"]))
            and str(c.get("container") or "").casefold() not in {hub_container, own_container}
        ]
        placements.append(
            HubPlacement(
                name=label(device),
                vid_pid=vid_pid(device),
                roles=sorted(roles),
                hubs=[f"{label(h)} ({vid_pid(h)})" for h in external],
                shared_with=sorted(label(c) for c in neighbours),
                heavy_neighbours=sorted(
                    label(c) for c in neighbours if str(c["id"]).casefold() not in inputs
                ),
            )
        )
    return sorted(placements, key=lambda p: p.name.casefold())


# USB_NODE_CONNECTION_INFORMATION_EX_V2 flag bits (usbioctl.h).
_AT_SUPERSPEED = 0x1
_SUPERSPEED_CAPABLE = 0x2


def read_port_links() -> list[dict[str, Any]] | None:
    """Ask every USB hub, port by port, whether its device runs at USB 3 speed.

    Uses the same read-only hub IOCTLs as Microsoft's USBView sample and needs
    no elevation. Returns one record per occupied port (``hub`` instance id,
    ``port``, ``vid_pid``, ``flags``), or ``None`` when the hubs cannot be
    listed at all.
    """
    import ctypes
    import struct
    from ctypes import wintypes

    class _Guid(ctypes.Structure):
        _fields_ = [("d1", wintypes.DWORD), ("d2", wintypes.WORD), ("d3", wintypes.WORD),
                    ("d4", ctypes.c_ubyte * 8)]

    class _InterfaceData(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("guid", _Guid), ("flags", wintypes.DWORD),
                    ("reserved", ctypes.c_size_t)]

    class _DevinfoData(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("guid", _Guid), ("devinst", wintypes.DWORD),
                    ("reserved", ctypes.c_size_t)]

    try:
        setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    except (AttributeError, OSError):
        return None
    setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
    setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, wintypes.HWND,
                                              wintypes.DWORD]
    setupapi.SetupDiEnumDeviceInterfaces.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                                     ctypes.c_void_p, wintypes.DWORD,
                                                     ctypes.c_void_p]
    setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                                          ctypes.c_void_p, wintypes.DWORD,
                                                          ctypes.c_void_p, ctypes.c_void_p]
    setupapi.SetupDiGetDeviceInstanceIdW.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                                     wintypes.LPWSTR, wintypes.DWORD,
                                                     ctypes.c_void_p]
    setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                     ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                                     wintypes.HANDLE]
    kernel32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p,
                                         wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                         ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    def ioctl(handle: int, code: int, request: bytes, size: int) -> bytes | None:
        buf = ctypes.create_string_buffer(request, max(size, len(request)))
        got = wintypes.DWORD()
        ok = kernel32.DeviceIoControl(handle, code, buf, len(request), buf, len(buf),
                                      ctypes.byref(got), None)
        return buf.raw[: got.value] if ok else None

    # GUID_DEVINTERFACE_USB_HUB
    hub_guid = _Guid(0xF18A0E88, 0xC30C, 0x11D0,
                     (ctypes.c_ubyte * 8)(0x88, 0x15, 0x00, 0xA0, 0xC9, 0x06, 0xBE, 0xD8))
    devs = setupapi.SetupDiGetClassDevsW(ctypes.byref(hub_guid), None, None, 0x12)
    if not devs or devs == ctypes.c_void_p(-1).value:
        return None
    links: list[dict[str, Any]] = []
    try:
        index = 0
        while True:
            iface = _InterfaceData(cbSize=ctypes.sizeof(_InterfaceData))
            if not setupapi.SetupDiEnumDeviceInterfaces(devs, None, ctypes.byref(hub_guid),
                                                        index, ctypes.byref(iface)):
                break
            index += 1
            need = wintypes.DWORD()
            setupapi.SetupDiGetDeviceInterfaceDetailW(devs, ctypes.byref(iface), None, 0,
                                                      ctypes.byref(need), None)
            detail = ctypes.create_string_buffer(max(need.value, 8))
            # cbSize of SP_DEVICE_INTERFACE_DETAIL_DATA_W: 8 on 64-bit, 6 on 32-bit.
            struct.pack_into("I", detail, 0, 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6)
            info = _DevinfoData(cbSize=ctypes.sizeof(_DevinfoData))
            if not setupapi.SetupDiGetDeviceInterfaceDetailW(devs, ctypes.byref(iface), detail,
                                                             need, None, ctypes.byref(info)):
                continue
            instance = ctypes.create_unicode_buffer(512)
            setupapi.SetupDiGetDeviceInstanceIdW(devs, ctypes.byref(info), instance, 512, None)
            handle = kernel32.CreateFileW(ctypes.wstring_at(ctypes.addressof(detail) + 4),
                                          0x40000000, 0x2, None, 3, 0, None)
            if not handle or handle == wintypes.HANDLE(-1).value:
                continue
            try:
                # IOCTL_USB_GET_NODE_INFORMATION: byte 6 is bNumberOfPorts.
                node = ioctl(handle, 0x220408, bytes(80), 80)
                for port in range(1, (node[6] if node and len(node) > 6 else 0) + 1):
                    # IOCTL_USB_GET_NODE_CONNECTION_INFORMATION_EX: VID/PID from the
                    # device descriptor at offset 12.
                    ex = ioctl(handle, 0x220448, struct.pack("I", port) + bytes(60), 64)
                    # ..._EX_V2: ConnectionIndex, Length, SupportedUsbProtocols, Flags.
                    v2 = ioctl(handle, 0x22045C, struct.pack("IIII", port, 16, 0x7, 0), 16)
                    if not ex or len(ex) < 16 or not v2 or len(v2) < 16:
                        continue
                    vid, pid = struct.unpack_from("HH", ex, 12)
                    if vid:
                        links.append({
                            "hub": instance.value,
                            "port": port,
                            "vid_pid": f"{vid:04X}:{pid:04X}",
                            "flags": struct.unpack_from("I", v2, 12)[0],
                        })
            finally:
                kernel32.CloseHandle(handle)
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(devs)
    return links


@dataclass
class SlowLink:
    """A USB 3 device running at USB 2 speed because of the port it is in."""

    name: str
    vid_pid: str
    is_hub: bool
    port: int
    upstream: str

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "vid_pid": self.vid_pid, "is_hub": self.is_hub,
                "port": self.port, "upstream": self.upstream}


def find_slow_links(nodes: list[dict[str, Any]], links: list[dict[str, Any]]) -> list[SlowLink]:
    """Return USB 3 capable devices that are connected at USB 2 speed.

    Args:
        nodes: Device records from ``_DUMP_SCRIPT``, used for names.
        links: Port records from :func:`read_port_links`.
    """
    by_id = {str(n["id"]).casefold(): n for n in nodes if n.get("id")}
    slow: list[SlowLink] = []
    for link in links:
        flags = int(link.get("flags") or 0)
        if not flags & _SUPERSPEED_CAPABLE or flags & _AT_SUPERSPEED:
            continue
        hub_id = str(link["hub"]).casefold()
        device = next(
            (n for n in nodes
             if str(n.get("parent") or "").casefold() == hub_id
             and (m := _DEVICE_NODE.match(str(n["id"])))
             and f"{m.group(1)}:{m.group(2)}".upper() == link["vid_pid"]),
            None,
        )
        hub = by_id.get(hub_id)
        # The root hub and the board's own hubs are both ports of the PC.
        if hub is None or _ROOT_HUB.match(str(hub["id"])) or hub.get("local") is True:
            upstream = "a USB 2.0 port of the PC"
        else:
            hub_name = str(hub.get("bus_desc") or hub.get("name") or hub["id"]).strip()
            upstream = f"port {link['port']} of {hub_name}"
        name = str((device or {}).get("bus_desc") or (device or {}).get("name") or "").strip()
        is_hub = "hub" in f"{(device or {}).get('name') or ''} {name}".casefold()
        slow.append(SlowLink(
            name=f"USB 3 hub ({link['vid_pid']})" if is_hub
            else name or f"USB device {link['vid_pid']}",
            vid_pid=link["vid_pid"],
            is_hub=is_hub,
            port=int(link["port"]),
            upstream=upstream,
        ))
    return sorted(slow, key=lambda s: s.name.casefold())


class UsbPortsAuditHandler(SettingsHandler):
    """Detect-only: flag input devices behind hubs and USB 3 devices on USB 2 ports."""

    def detect(self) -> dict[str, Any]:
        """Return both findings; either is ``None`` when it could not be read."""
        nodes = self._read_nodes()
        if nodes is None:
            return {"hub_placements": None, "slow_links": None}
        links = self._read_links()
        return {
            "hub_placements": [p.to_dict() for p in find_hub_placements(nodes)],
            "slow_links": None if links is None
            else [s.to_dict() for s in find_slow_links(nodes, links)],
        }

    def audit(self) -> list[Issue]:
        """One issue per misplaced input device and per USB 3 device at USB 2."""
        found = self.detect()
        placements = found.get("hub_placements") or []
        issues: list[Issue] = []
        for s in found.get("slow_links") or []:
            if s["is_hub"]:
                explanation = (
                    "This is a USB 3 hub, but the port it is plugged into only does USB 2, "
                    "so it runs at USB 2 speed (480 Mb/s instead of 5 Gb/s or more) and so "
                    "does everything plugged into it. Mice and keyboards do not need more, "
                    "but drives, capture cards and webcams on it do. Plug the hub into a "
                    "USB 3 port on the PC (usually blue, red or marked SS)."
                )
            else:
                explanation = (
                    "This device can run at USB 3 speed, but the port it is plugged into "
                    "only does USB 2, so it is limited to 480 Mb/s instead of 5 Gb/s or "
                    "more. Drives copy slower and capture cards and webcams may drop to "
                    "lower resolutions or frame rates. Plug it into a USB 3 port on the PC "
                    "(usually blue, red or marked SS)."
                )
            issues.append(
                Issue(
                    title=f"{s['name']} runs at USB 2 speed",
                    severity="info" if s["is_hub"] else "warning",
                    current_value=f"USB 2 link through {s['upstream']}",
                    optimal_value="a USB 3 port",
                    explanation=explanation,
                    category="usb",
                )
            )
        for p in placements:
            path = " -> ".join(reversed(p["hubs"]))
            current = f"through {path}"
            if p["shared_with"]:
                current += f", shared with {', '.join(p['shared_with'])}"
            issues.append(
                Issue(
                    title=f"{p['name']} is plugged in through a USB hub",
                    severity="warning" if p["heavy_neighbours"] else "info",
                    current_value=current,
                    optimal_value="a USB port on the PC itself (rear I/O)",
                    explanation=(
                        "The device reaches the PC through a separate hub (a monitor, dock, "
                        "desk hub or keyboard pass-through port). At 1000 Hz a hub on its "
                        "own adds far less than a millisecond, and other mice and keyboards "
                        "on it add almost no traffic. A webcam, drive, capture card or audio "
                        "interface on the same hub is what makes input timing jitter, and "
                        "monitor and dock hubs drop their devices when they sleep or reset. "
                        "A 4000-8000 Hz device needs a port on the PC. Moving the cable to a "
                        "rear port fixes it; ABSO cannot do that for you."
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

    def _read_links(self) -> list[dict[str, Any]] | None:
        """Per-port link flags; ``None`` when the hubs cannot be read."""
        try:
            return read_port_links()
        except (OSError, ValueError) as exc:
            logger.debug("USB hub port read failed: %s", exc)
            return None
