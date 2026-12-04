"""Hermetic tests for UsbPortsAuditHandler (audit-only, device tree mocked).

The fixture follows a real tree: one xHCI root hub, a motherboard hub in the
local machine container feeding a GameCube adapter and an external hub, and a
mouse and keyboard on that external hub. Serials are made up.
"""

from __future__ import annotations

import json
import subprocess
from unittest.mock import patch

import pytest

from abso.settings.usb_ports import (
    UsbPortsAuditHandler,
    find_hub_placements,
    find_slow_links,
)

PC = "{00000000-0000-0000-FFFF-FFFFFFFFFFFF}"
ROOT = r"USB\ROOT_HUB30\4&1&0&0"
BOARD_HUB = r"USB\VID_05E3&PID_0608\5&2&0&5"
EXT_HUB = r"USB\VID_0BDA&PID_5411\6&3&0&1"
MOUSE = r"USB\VID_046D&PID_C08B\111"
KEYBOARD = r"USB\VID_1532&PID_022A\7&4&1&1"


@pytest.fixture(autouse=True)
def _no_live_hub_reads():
    """Never open this PC's real hubs; tests that need links patch over this."""
    with patch.object(UsbPortsAuditHandler, "_read_links", return_value=[]):
        yield


def _node(id_, parent, container, local, cls="USB", name=None, bus=None):
    return {
        "id": id_, "class": cls, "name": name, "parent": parent,
        "container": container, "local": local, "bus_desc": bus,
    }


def _tree():
    return [
        _node(ROOT, r"PCI\VEN_8086&DEV_7A60\3&1", PC, True),
        _node(BOARD_HUB, ROOT, PC, True, bus="USB2.0 Hub"),
        _node(r"USB\VID_057E&PID_0337\1", BOARD_HUB, "{gc}", False, "USBDevice",
              bus="Lossless adapter"),
        _node(EXT_HUB, BOARD_HUB, "{hub}", False, bus="USB2.1 Hub"),
        # The hub's own vendor HID function shares the hub's container.
        _node(r"USB\VID_0BDA&PID_1100\7&4&1&4", EXT_HUB, "{hub}", False, "HIDClass"),
        _node(MOUSE, EXT_HUB, "{mouse}", False, bus="G502 HERO Gaming Mouse"),
        _node(MOUSE.replace(r"\111", r"&MI_00\8&1"), MOUSE, "{mouse}", False, "HIDClass",
              name="USB Input Device"),
        _node(r"HID\VID_046D&PID_C08B&MI_00\9&1", MOUSE.replace(r"\111", r"&MI_00\8&1"),
              "{mouse}", False, "Mouse", name="HID-compliant mouse"),
        _node(KEYBOARD, EXT_HUB, "{kb}", False, bus="Razer Cynosa Chroma"),
        _node(KEYBOARD.replace(r"\7&4&1&1", r"&MI_00\8&2"), KEYBOARD, "{kb}", False, "HIDClass",
              name="USB Input Device"),
        _node(r"HID\VID_1532&PID_022A&MI_00\9&2", KEYBOARD.replace(r"\7&4&1&1", r"&MI_00\8&2"),
              "{kb}", False, "Keyboard", name="HID Keyboard Device"),
        _node(r"USB\VID_3537&PID_1073\222", ROOT, "{pad}", False, "XboxComposite",
              bus="GameSir controller"),
        # PS/2 mouse: no USB device above it, never reported.
        _node(r"ACPI\PNP0F03\0", r"PCI\VEN_8086&DEV_7A06\3&1", PC, True, "Mouse"),
    ]


def test_mouse_and_keyboard_on_external_hub_are_reported():
    placements = {p.name: p for p in find_hub_placements(_tree())}
    assert set(placements) == {"G502 HERO Gaming Mouse", "Razer Cynosa Chroma"}
    mouse = placements["G502 HERO Gaming Mouse"]
    assert mouse.vid_pid == "046D:C08B"
    assert mouse.roles == ["mouse"]
    assert mouse.hubs == ["USB2.1 Hub (0BDA:5411)"]
    # The hub's own HID function is not counted as a neighbour.
    assert mouse.shared_with == ["Razer Cynosa Chroma"]


def test_board_hub_and_direct_ports_are_not_reported():
    names = {p.name for p in find_hub_placements(_tree())}
    assert "Lossless adapter" not in names  # behind the motherboard's own hub
    assert "GameSir controller" not in names  # on the root hub


def test_gamecube_adapter_on_external_hub_is_reported():
    tree = _tree()
    for n in tree:
        if n["id"].startswith(r"USB\VID_057E"):
            n["parent"] = EXT_HUB
    placement = {p.name: p for p in find_hub_placements(tree)}["Lossless adapter"]
    assert placement.roles == ["controller"]


def test_hub_in_the_devices_own_container_is_not_external():
    tree = _tree()
    for n in tree:
        if n["id"] == EXT_HUB:
            n["container"] = "{mouse}"
    names = {p.name for p in find_hub_placements(tree)}
    assert "G502 HERO Gaming Mouse" not in names
    assert "Razer Cynosa Chroma" in names


def test_unknown_container_flag_stays_silent():
    tree = _tree()
    for n in tree:
        if n["id"] == EXT_HUB:
            n["local"] = None
    assert find_hub_placements(tree) == []


def test_ids_match_case_insensitively():
    tree = _tree()
    for n in tree:
        if n["parent"] == EXT_HUB:
            n["parent"] = EXT_HUB.lower()
    assert len(find_hub_placements(tree)) == 2


def test_audit_mouse_and_keyboard_alone_on_a_hub_is_info():
    with patch.object(UsbPortsAuditHandler, "_read_nodes", return_value=_tree()):
        issues = UsbPortsAuditHandler().audit()
    assert [i.severity for i in issues] == ["info", "info"]
    assert issues[0].category == "usb"
    assert issues[0].current_value == (
        "through USB2.1 Hub (0BDA:5411), shared with Razer Cynosa Chroma"
    )


def test_audit_webcam_on_the_same_hub_is_a_warning():
    tree = _tree() + [_node(r"USB\VID_046D&PID_085E\444", EXT_HUB, "{cam}", False,
                            "USB", bus="BRIO 4K Stream Edition")]
    [mouse] = [p for p in find_hub_placements(tree) if p.name.startswith("G502")]
    assert mouse.heavy_neighbours == ["BRIO 4K Stream Edition"]
    assert mouse.shared_with == ["BRIO 4K Stream Edition", "Razer Cynosa Chroma"]
    with patch.object(UsbPortsAuditHandler, "_read_nodes", return_value=tree):
        issues = UsbPortsAuditHandler().audit()
    assert [i.severity for i in issues] == ["warning", "warning"]


def test_unreadable_tree_reports_nothing():
    with patch.object(UsbPortsAuditHandler, "_read_nodes", return_value=None):
        handler = UsbPortsAuditHandler()
        assert handler.detect() == {"hub_placements": None, "slow_links": None}
        assert handler.audit() == []


def test_read_nodes_parses_powershell_json():
    done = subprocess.CompletedProcess([], 0, stdout=json.dumps(_tree()[0]), stderr="")
    with patch("abso.settings.usb_ports.subprocess.run", return_value=done):
        assert UsbPortsAuditHandler()._read_nodes() == [_tree()[0]]
    failed = subprocess.CompletedProcess([], 1, stdout="", stderr="boom")
    with patch("abso.settings.usb_ports.subprocess.run", return_value=failed):
        assert UsbPortsAuditHandler()._read_nodes() is None


def _links(hub_flags=2, drive_flags=3):
    return [
        {"hub": BOARD_HUB, "port": 1, "vid_pid": "0BDA:5411", "flags": hub_flags},
        {"hub": EXT_HUB, "port": 2, "vid_pid": "046D:C08B", "flags": 0},
        {"hub": ROOT, "port": 17, "vid_pid": "0BC2:AC41", "flags": drive_flags},
    ]


def _tree_with_drive():
    return _tree() + [
        _node(r"USB\VID_0BC2&PID_AC41\333", ROOT, "{drive}", False, "SCSIAdapter",
              bus="One Touch HDD"),
    ]


def test_usb3_hub_on_board_usb2_port_is_a_slow_link():
    tree = _tree_with_drive()
    for n in tree:
        if n["id"] == EXT_HUB:
            n["name"] = "Generic USB Hub"
    [slow] = find_slow_links(tree, _links())
    assert slow.is_hub is True
    assert slow.name == "USB 3 hub (0BDA:5411)"
    assert slow.upstream == "a USB 2.0 port of the PC"  # board hub is in the PC container


def test_device_at_superspeed_or_not_capable_is_fine():
    assert find_slow_links(_tree_with_drive(), _links(hub_flags=3)) == []
    assert find_slow_links(_tree_with_drive(), _links(hub_flags=0)) == []


def test_drive_at_usb2_behind_external_hub_is_a_warning():
    tree = _tree_with_drive()
    for n in tree:
        if n["id"].startswith(r"USB\VID_0BC2"):
            n["parent"] = EXT_HUB
    links = [{"hub": EXT_HUB, "port": 3, "vid_pid": "0BC2:AC41", "flags": 2}]
    [slow] = find_slow_links(tree, links)
    assert (slow.name, slow.is_hub, slow.upstream) == (
        "One Touch HDD", False, "port 3 of USB2.1 Hub"
    )
    with patch.object(UsbPortsAuditHandler, "_read_nodes", return_value=tree), \
            patch.object(UsbPortsAuditHandler, "_read_links", return_value=links):
        issues = [i for i in UsbPortsAuditHandler().audit() if "USB 2 speed" in i.title]
    assert [(i.severity, i.current_value) for i in issues] == [
        ("warning", "USB 2 link through port 3 of USB2.1 Hub")
    ]


def test_unreadable_hub_ports_keep_hub_placement_findings():
    with patch.object(UsbPortsAuditHandler, "_read_nodes", return_value=_tree()), \
            patch.object(UsbPortsAuditHandler, "_read_links", return_value=None):
        found = UsbPortsAuditHandler().detect()
    assert found["slow_links"] is None
    assert len(found["hub_placements"]) == 2


def test_never_mutates():
    handler = UsbPortsAuditHandler()
    assert handler.apply({})["success"] is False
    assert handler.backup() == {}
    assert handler.restore({}) is True
    assert handler.restore_guarantee == "none"
