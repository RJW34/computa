"""Tests for narrow pending-apply remediation."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from abso.core.config import ProfileOverrides
from abso.core.pending_apply import (
    apply_pending_profile_settings,
    build_pending_apply_actions,
    repair_game_mode,
)
from abso.settings.graphics import GraphicsSettingsHandler


def _pending_mpo_verify(target: bool = True) -> dict:
    return {
        "profile": "overwatch2-gsync-hdr-capture",
        "all_active": False,
        "pending_apply_settings": ["GraphicsSettingsHandler.mpo_disabled"],
        "handlers": {
            "GraphicsSettingsHandler": {
                "all_active": False,
                "settings": {"mpo_disabled": {"target": target, "current": not target}},
            }
        },
    }


def test_build_pending_apply_actions_accepts_mpo_only() -> None:
    """A pending MPO action must not also change FSO or other graphics keys."""
    actions, unsupported, error = build_pending_apply_actions(
        "overwatch2-gsync-hdr-capture",
        _pending_mpo_verify(target=True),
    )

    assert unsupported == []
    assert error is None
    assert actions == [
        {
            "profile": "overwatch2-gsync-hdr-capture",
            "pending_setting": "GraphicsSettingsHandler.mpo_disabled",
            "handler": "GraphicsSettingsHandler",
            "apply_setting": "disable_mpo",
            "target": True,
            "reboot_gated": True,
            "description": "Write the Windows MPO registry target only",
        }
    ]


def test_apply_pending_profile_settings_marks_reboot_with_injected_dependencies() -> None:
    """The core path writes only MPO and delegates reboot state persistence."""
    applier = MagicMock()
    applier.verify_profile.side_effect = [
        _pending_mpo_verify(target=True),
        {
            "profile": "overwatch2-gsync-hdr-capture",
            "all_active": True,
            "handlers": {},
        },
    ]
    graphics_handler = MagicMock()
    graphics_handler.apply.return_value = {
        "success": True,
        "changed_keys": ["disable_mpo"],
        "requires_reboot": True,
        "notices": ["MPO registry state changed; reboot before judging display flicker."],
    }
    set_current_profile = MagicMock()

    result = apply_pending_profile_settings(
        "overwatch2-gsync-hdr-capture",
        applier=applier,
        is_admin_func=lambda: True,
        set_current_profile_func=set_current_profile,
        graphics_handler_factory=lambda: graphics_handler,
    )

    assert result["success"] is True
    assert result["changed_settings"] == ["GraphicsSettingsHandler.disable_mpo"]
    assert result["requires_reboot"] is True
    graphics_handler.apply.assert_called_once_with({"disable_mpo": True})
    set_current_profile.assert_called_once_with(
        "overwatch2-gsync-hdr-capture",
        requires_reboot=True,
        reboot_reasons=["GraphicsSettingsHandler"],
    )


def test_apply_pending_profile_settings_rejects_admin_write_without_side_effects() -> None:
    """Non-admin writes should fail before touching the handler or state file."""
    applier = MagicMock()
    applier.verify_profile.return_value = _pending_mpo_verify(target=True)
    graphics_handler_factory = MagicMock()
    set_current_profile = MagicMock()

    result = apply_pending_profile_settings(
        "overwatch2-gsync-hdr-capture",
        applier=applier,
        is_admin_func=lambda: False,
        set_current_profile_func=set_current_profile,
        graphics_handler_factory=graphics_handler_factory,
    )

    assert result["success"] is False
    assert "Admin privileges required" in result["error"]
    graphics_handler_factory.assert_not_called()
    set_current_profile.assert_not_called()


def _pending_fso_verify(target: bool = False, *, include_mpo: bool = False) -> dict:
    verify = _pending_mpo_verify()
    settings = verify["handlers"]["GraphicsSettingsHandler"]["settings"]
    if not include_mpo:
        verify["pending_apply_settings"].clear()
        settings.clear()
    verify["pending_apply_settings"].append("GraphicsSettingsHandler.disable_global_fso")
    settings["global_fso_disabled"] = {"target": target, "current": not target}
    return verify


@pytest.mark.parametrize("target", [False, True])
def test_pending_fso_uses_actual_graphics_verifier_readback_key(target: bool) -> None:
    handler = GraphicsSettingsHandler()
    with patch.object(handler, "detect", return_value={"global_fso_disabled": not target}):
        verified = handler.verify_active({"disable_global_fso": target})
    actions, unsupported, error = build_pending_apply_actions(
        "overwatch2-gsync-hdr-capture",
        {
            "pending_apply_settings": [
                f"GraphicsSettingsHandler.{key}" for key in verified["pending_apply_settings"]
            ],
            "handlers": {"GraphicsSettingsHandler": verified},
        },
    )
    assert error is None
    assert unsupported == []
    assert len(actions) == 1
    assert actions[0]["apply_setting"] == "disable_global_fso"
    assert actions[0]["target"] is target
    assert actions[0]["reboot_gated"] is False


@pytest.mark.parametrize("target", [False, True])
@pytest.mark.parametrize("include_mpo", [False, True])
def test_pending_fso_and_mpo_apply_only_requested_keys(target: bool, include_mpo: bool) -> None:
    applier = MagicMock()
    applier.verify_profile.side_effect = [
        _pending_fso_verify(target, include_mpo=include_mpo),
        {"all_active": not include_mpo, "pending_apply_settings": []},
    ]
    settings = {"disable_global_fso": target}
    if include_mpo:
        settings["disable_mpo"] = True
    handler = MagicMock()
    handler.apply.return_value = {
        "success": True,
        "changed_keys": list(settings),
        "requires_reboot": include_mpo,
    }
    persist = MagicMock()
    result = apply_pending_profile_settings(
        "overwatch2-gsync-hdr-capture", applier=applier, is_admin_func=lambda: True,
        graphics_handler_factory=lambda: handler, set_current_profile_func=persist,
    )
    handler.apply.assert_called_once_with(settings)
    assert result["success"] is True
    assert result["changed"] is True
    assert result["changed_settings"] == [f"GraphicsSettingsHandler.{key}" for key in settings]
    assert result["requires_reboot"] is include_mpo
    assert result["pending_apply_settings_after"] == []
    if include_mpo:
        persist.assert_called_once_with(
            "overwatch2-gsync-hdr-capture", requires_reboot=True,
            reboot_reasons=["GraphicsSettingsHandler"],
        )
    else:
        persist.assert_not_called()


@pytest.mark.parametrize("target", [None, "false", 0, 1])
def test_invalid_fso_target_fails_closed_before_any_mpo_write(target: object) -> None:
    verify = _pending_fso_verify(include_mpo=True)
    verify["handlers"]["GraphicsSettingsHandler"]["settings"]["global_fso_disabled"]["target"] = target
    applier = MagicMock()
    applier.verify_profile.return_value = verify
    factory = MagicMock()
    persist = MagicMock()
    result = apply_pending_profile_settings(
        "overwatch2-gsync-hdr-capture", applier=applier, is_admin_func=lambda: True,
        graphics_handler_factory=factory, set_current_profile_func=persist,
    )
    assert result["success"] is False
    assert "boolean global FSO target" in result["error"]
    assert result["actions"] == []
    factory.assert_not_called()
    persist.assert_not_called()


@pytest.mark.parametrize("dry_run", [False, True])
def test_pending_fso_obeys_privilege_and_dry_run_without_writes(dry_run: bool) -> None:
    applier = MagicMock()
    applier.verify_profile.return_value = _pending_fso_verify(include_mpo=True)
    factory = MagicMock()
    persist = MagicMock()
    result = apply_pending_profile_settings(
        "overwatch2-gsync-hdr-capture", dry_run=dry_run, applier=applier,
        is_admin_func=lambda: False, graphics_handler_factory=factory,
        set_current_profile_func=persist,
    )
    assert result["success"] is dry_run
    assert len(result["actions"]) == 2
    assert result["changed"] is False
    assert result["requires_reboot"] is False
    if not dry_run:
        assert "Admin privileges required" in result["error"]
    factory.assert_not_called()
    persist.assert_not_called()
    applier.verify_profile.assert_called_once()


def test_unsupported_pending_key_blocks_supported_graphics_writes() -> None:
    verify = _pending_fso_verify(include_mpo=True)
    verify["pending_apply_settings"].append("NetworkSettingsHandler.nagle_disabled")
    applier = MagicMock()
    applier.verify_profile.return_value = verify
    factory = MagicMock()
    result = apply_pending_profile_settings(
        "overwatch2-gsync-hdr-capture", applier=applier, is_admin_func=lambda: True,
        graphics_handler_factory=factory,
    )
    assert result["success"] is False
    assert result["unsupported_pending_settings"] == ["NetworkSettingsHandler.nagle_disabled"]
    assert "Unsupported pending apply" in result["error"]
    factory.assert_not_called()


def test_partial_graphics_failure_preserves_mpo_change_and_reboot_state() -> None:
    """Real handler can commit MPO before a later FSO setter is denied."""
    applier = MagicMock()
    applier.verify_profile.return_value = _pending_fso_verify(False, include_mpo=True)
    persist = MagicMock()
    handler = GraphicsSettingsHandler()
    with (
        patch.object(handler, "detect", return_value={
            "mpo_disabled": False, "global_fso_disabled": True,
        }),
        patch.object(handler, "_set_mpo_disabled") as set_mpo,
        patch.object(handler, "_set_global_fso_disabled", side_effect=PermissionError("FSO denied")) as set_fso,
    ):
        result = apply_pending_profile_settings(
            "overwatch2-gsync-hdr-capture", applier=applier, is_admin_func=lambda: True,
            graphics_handler_factory=lambda: handler, set_current_profile_func=persist,
        )
    assert result["success"] is False
    assert "FSO denied" in result["error"]
    assert result["changed"] is True
    assert result["changed_settings"] == ["GraphicsSettingsHandler.disable_mpo"]
    assert result["requires_reboot"] is True
    assert result["reboot_reasons"] == ["GraphicsSettingsHandler"]
    assert any("MPO registry state changed" in notice for notice in result["notices"])
    persist.assert_called_once_with(
        "overwatch2-gsync-hdr-capture", requires_reboot=True,
        reboot_reasons=["GraphicsSettingsHandler"],
    )
    set_mpo.assert_called_once_with(True)
    set_fso.assert_called_once_with(False)
    applier.verify_profile.assert_called_once()


def test_pending_fso_fails_when_setter_claims_success_but_readback_still_pending() -> None:
    applier = MagicMock()
    applier.verify_profile.return_value = _pending_fso_verify(False)
    handler = MagicMock()
    handler.apply.return_value = {"success": True, "changed_keys": ["disable_global_fso"]}
    result = apply_pending_profile_settings(
        "overwatch2-gsync-hdr-capture", applier=applier, is_admin_func=lambda: True,
        graphics_handler_factory=lambda: handler,
    )
    assert result["success"] is False
    assert result["changed"] is True  # Reported writes remain visible despite failed readback.
    assert result["pending_apply_settings_after"] == ["GraphicsSettingsHandler.disable_global_fso"]
    assert "remain after remediation" in result["error"]
    assert "GraphicsSettingsHandler.disable_global_fso" in result["error"]
    handler.apply.assert_called_once_with({"disable_global_fso": False})


@pytest.mark.parametrize("readback", [
    {"error": "Readback unavailable"},
    {"all_active": False, "handlers": {"GraphicsSettingsHandler": {"error": "Readback unavailable"}}},
    RuntimeError("Readback unavailable"),
    None,
])
def test_pending_apply_readback_errors_fail_without_discarding_mpo_reboot(readback: object) -> None:
    applier = MagicMock()
    applier.verify_profile.side_effect = [_pending_fso_verify(include_mpo=True), readback]
    handler = MagicMock()
    handler.apply.return_value = {
        "success": True, "changed_keys": ["disable_mpo", "disable_global_fso"],
        "requires_reboot": True,
    }
    persist = MagicMock()
    result = apply_pending_profile_settings(
        "overwatch2-gsync-hdr-capture", applier=applier, is_admin_func=lambda: True,
        graphics_handler_factory=lambda: handler, set_current_profile_func=persist,
    )
    assert result["success"] is False
    assert "verification" in result["error"]
    assert result["changed_settings"] == [
        "GraphicsSettingsHandler.disable_mpo", "GraphicsSettingsHandler.disable_global_fso",
    ]
    assert result["requires_reboot"] is True
    persist.assert_called_once()


def test_pending_apply_success_allows_unrelated_mismatches_manual_steps_and_reboot() -> None:
    applier = MagicMock()
    applier.verify_profile.side_effect = [
        _pending_fso_verify(include_mpo=True),
        {
            "all_active": False,
            "pending_apply_settings": ["GraphicsSettingsHandler.disable_auto_color_management"],
            "pending_reboot_gated_settings": ["GraphicsSettingsHandler.mpo_disabled"],
            "manual_steps": [{"handler": "Ow2ConfigHandler", "message": "Check native Reflex"}],
            "handlers": {
                "GraphicsSettingsHandler": {"all_active": False},
                "OtherHandler": {"all_active": False, "error": "Unrelated readback unavailable"},
            },
        },
    ]
    handler = MagicMock()
    handler.apply.return_value = {"success": True, "changed_keys": ["disable_global_fso"]}
    result = apply_pending_profile_settings(
        "overwatch2-gsync-hdr-capture", applier=applier, is_admin_func=lambda: True,
        graphics_handler_factory=lambda: handler,
    )
    assert result["success"] is True
    assert result["error"] is None
    assert result["verify_after"]["all_active"] is False
    assert result["pending_apply_settings_after"] == ["GraphicsSettingsHandler.disable_auto_color_management"]
    assert result["pending_reboot_gated_settings_after"] == ["GraphicsSettingsHandler.mpo_disabled"]


def _pending_game_mode_verify(target: object = True) -> dict:
    return {
        "profile": "overwatch2-gsync-hdr-capture",
        "all_active": False,
        "pending_apply_settings": ["WindowsSettingsHandler.game_mode"],
        "handlers": {
            "WindowsSettingsHandler": {
                "all_active": False,
                "settings": {"game_mode": {"target": target, "current": False}},
            }
        },
    }


@pytest.mark.parametrize("target", [True, False])
def test_pending_game_mode_writes_only_game_mode_without_reboot(target: bool) -> None:
    """Game Mode drift is repaired through the Windows handler alone."""
    applier = MagicMock()
    applier.verify_profile.side_effect = [
        _pending_game_mode_verify(target),
        {"profile": "overwatch2-gsync-hdr-capture", "all_active": True, "handlers": {}},
    ]
    windows_handler = MagicMock()
    windows_handler.apply.return_value = {
        "success": True,
        "changed_keys": ["game_mode"],
        "requires_reboot": False,
    }
    graphics_handler_factory = MagicMock()
    set_current_profile = MagicMock()

    result = apply_pending_profile_settings(
        "overwatch2-gsync-hdr-capture",
        applier=applier,
        is_admin_func=lambda: True,
        set_current_profile_func=set_current_profile,
        graphics_handler_factory=graphics_handler_factory,
        windows_handler_factory=lambda: windows_handler,
    )

    assert result["success"] is True
    assert result["changed_settings"] == ["WindowsSettingsHandler.game_mode"]
    assert result["requires_reboot"] is False
    windows_handler.apply.assert_called_once_with({"game_mode": target})
    graphics_handler_factory.assert_not_called()
    set_current_profile.assert_not_called()


def test_pending_game_mode_invalid_target_fails_closed() -> None:
    """A non-boolean verifier target must not reach the Windows handler."""
    applier = MagicMock()
    applier.verify_profile.return_value = _pending_game_mode_verify("undetectable")
    windows_handler_factory = MagicMock()

    result = apply_pending_profile_settings(
        "overwatch2-gsync-hdr-capture",
        applier=applier,
        is_admin_func=lambda: True,
        windows_handler_factory=windows_handler_factory,
    )

    assert result["success"] is False
    assert "Game Mode target" in result["error"]
    windows_handler_factory.assert_not_called()


@pytest.mark.parametrize(
    ("current", "expected_pending"),
    [(False, ["game_mode"]), (True, None), (None, None)],
)
def test_windows_verify_reports_game_mode_drift_as_pending_apply(
    current: bool | None, expected_pending: list[str] | None
) -> None:
    """Only a readable, wrong Game Mode value is offered for targeted repair."""
    from abso.settings.windows import WindowsSettingsHandler

    handler = WindowsSettingsHandler()
    with patch.object(handler, "_detect_for_verify", return_value={"game_mode": current}):
        result = handler.verify_active({"game_mode": True})

    assert result.get("pending_apply_settings") == expected_pending
    assert result["all_active"] is (expected_pending is None)


def _graphics_actions(detected: dict, settings: dict) -> tuple[list, list, str | None]:
    """Build actions from the real graphics verifier's output for a given readback."""
    handler = GraphicsSettingsHandler()
    with patch.object(handler, "detect", return_value=detected):
        verified = handler.verify_active(settings)
    return build_pending_apply_actions(
        "overwatch2-gsync-hdr-capture",
        {
            "pending_apply_settings": [
                f"GraphicsSettingsHandler.{key}" for key in verified["pending_apply_settings"]
            ],
            "handlers": {"GraphicsSettingsHandler": verified},
        },
    )


def test_pending_game_dvr_behavior_uses_actual_graphics_verifier_readback() -> None:
    actions, unsupported, error = _graphics_actions(
        {"game_dvr_behavior": 0}, {"game_dvr_behavior": 2}
    )

    assert error is None
    assert unsupported == []
    assert [(a["apply_setting"], a["target"], a["reboot_gated"]) for a in actions] == [
        ("game_dvr_behavior", 2, False)
    ]


@pytest.mark.parametrize("disable", [True, False])
def test_pending_auto_color_management_inverts_the_verifier_target(disable: bool) -> None:
    """The verifier reports target_enabled; the apply key is disable_*."""
    live_enabled = disable  # live state is the opposite of what the profile wants
    actions, unsupported, error = _graphics_actions(
        {"auto_color_management": {"global": live_enabled, "per_monitor": {"MON1": live_enabled}}},
        {"disable_auto_color_management": disable},
    )

    assert error is None
    assert unsupported == []
    assert [(a["apply_setting"], a["target"], a["reboot_gated"]) for a in actions] == [
        ("disable_auto_color_management", disable, False)
    ]


def test_pending_auto_color_management_writes_only_that_key() -> None:
    applier = MagicMock()
    applier.verify_profile.side_effect = [
        {
            "all_active": False,
            "pending_apply_settings": ["GraphicsSettingsHandler.disable_auto_color_management"],
            "handlers": {
                "GraphicsSettingsHandler": {
                    "all_active": False,
                    "settings": {"auto_color_management": {"target_enabled": False}},
                }
            },
        },
        {"all_active": True, "handlers": {}},
    ]
    handler = MagicMock()
    handler.apply.return_value = {
        "success": True,
        "changed_keys": ["disable_auto_color_management"],
        "requires_reboot": False,
    }
    persist = MagicMock()

    result = apply_pending_profile_settings(
        "overwatch2-gsync-hdr-capture", applier=applier, is_admin_func=lambda: True,
        graphics_handler_factory=lambda: handler, set_current_profile_func=persist,
    )

    handler.apply.assert_called_once_with({"disable_auto_color_management": True})
    assert result["success"] is True
    assert result["changed_settings"] == [
        "GraphicsSettingsHandler.disable_auto_color_management"
    ]
    assert result["requires_reboot"] is False
    persist.assert_not_called()


@pytest.mark.parametrize(
    ("pending", "setting_key", "info", "message"),
    [
        ("game_dvr_behavior", "game_dvr_behavior", {"target": True}, "Game DVR behavior target"),
        ("game_dvr_behavior", "game_dvr_behavior", {"target": "2"}, "Game DVR behavior target"),
        ("game_dvr_behavior", "game_dvr_behavior", {}, "Game DVR behavior target"),
        (
            "disable_auto_color_management",
            "auto_color_management",
            {"target_enabled": 0},
            "Auto Color Management target",
        ),
        (
            "disable_auto_color_management",
            "auto_color_management",
            {},
            "Auto Color Management target",
        ),
    ],
)
def test_invalid_new_graphics_targets_fail_closed_without_writes(
    pending: str, setting_key: str, info: dict, message: str
) -> None:
    applier = MagicMock()
    applier.verify_profile.return_value = {
        "all_active": False,
        "pending_apply_settings": [f"GraphicsSettingsHandler.{pending}"],
        "handlers": {"GraphicsSettingsHandler": {"settings": {setting_key: info}}},
    }
    factory = MagicMock()

    result = apply_pending_profile_settings(
        "overwatch2-gsync-hdr-capture", applier=applier, is_admin_func=lambda: True,
        graphics_handler_factory=factory,
    )

    assert result["success"] is False
    assert message in result["error"]
    assert result["actions"] == []
    factory.assert_not_called()


_GPU = r"PCI\VEN_10DE&DEV_2786&SUBSYS_00000000&REV_A1\4&1234"
_GPU_KEY = "msi:VEN_10DE&DEV_2786&SUBSYS_00000000&REV_A1"


def _pending_msi_verify() -> dict:
    """Output of the real MSI verifier for one GPU whose registry value is not 1."""
    from abso.settings.interrupt_mode import InterruptModeHandler

    handler = InterruptModeHandler()
    with patch.object(handler, "detect", return_value={"gpu_msi": {_GPU: 0}}):
        verified = handler.verify_active({"enable_msi": True, "_reboot_reasons": []})
    return {
        "all_active": False,
        "pending_apply_settings": [
            f"InterruptModeHandler.{key}" for key in verified["pending_apply_settings"]
        ],
        "handlers": {"InterruptModeHandler": verified},
    }


def test_pending_msi_writes_through_interrupt_handler_and_records_its_reboot_reason() -> None:
    """MSI is reboot-gated like MPO, and its verifier keys on its own reason string."""
    before = _pending_msi_verify()
    assert before["pending_apply_settings"] == [f"InterruptModeHandler.{_GPU_KEY}"]
    applier = MagicMock()
    applier.verify_profile.side_effect = [
        before,
        {
            "all_active": False,
            "pending_reboot_gated_settings": [f"InterruptModeHandler.{_GPU_KEY}"],
            "handlers": {"InterruptModeHandler": {"all_active": False}},
        },
    ]
    interrupt_handler = MagicMock()
    interrupt_handler.apply.return_value = {
        "success": True,
        "changed_keys": ["VEN_10DE&DEV_2786&SUBSYS_00000000&REV_A1"],
        "requires_reboot": True,
        "reboot_reasons": ["InterruptModeHandler.msi_mode"],
    }
    graphics_factory = MagicMock()
    persist = MagicMock()

    result = apply_pending_profile_settings(
        "deadlock-gsync", applier=applier, is_admin_func=lambda: True,
        graphics_handler_factory=graphics_factory,
        interrupt_handler_factory=lambda: interrupt_handler,
        set_current_profile_func=persist,
    )

    interrupt_handler.apply.assert_called_once_with({"enable_msi": True})
    graphics_factory.assert_not_called()
    assert result["success"] is True
    assert result["requires_reboot"] is True
    assert result["actions"][0]["reboot_gated"] is True
    persist.assert_called_once_with(
        "deadlock-gsync",
        requires_reboot=True,
        reboot_reasons=["InterruptModeHandler.msi_mode"],
    )


def test_pending_msi_with_unresolved_gpu_fails_closed_before_any_write() -> None:
    """With no GPU instance resolved there is nothing a write could repair."""
    from abso.settings.interrupt_mode import InterruptModeHandler

    handler = InterruptModeHandler()
    with patch.object(handler, "detect", return_value={"gpu_msi": {}}):
        verified = handler.verify_active({"enable_msi": True})
    verify = _pending_game_mode_verify(True)
    verify["pending_apply_settings"].append("InterruptModeHandler.msi_mode")
    verify["handlers"]["InterruptModeHandler"] = verified
    applier = MagicMock()
    applier.verify_profile.return_value = verify
    windows_factory = MagicMock()
    interrupt_factory = MagicMock()

    result = apply_pending_profile_settings(
        "deadlock-gsync", applier=applier, is_admin_func=lambda: True,
        windows_handler_factory=windows_factory,
        interrupt_handler_factory=interrupt_factory,
    )

    assert verified["pending_apply_settings"] == ["msi_mode"]
    assert result["success"] is False
    assert "no GPU PCI instance" in result["error"]
    assert result["actions"] == []
    windows_factory.assert_not_called()
    interrupt_factory.assert_not_called()


@pytest.mark.parametrize("target", [0, True, None, "1"])
def test_pending_msi_requires_a_verifier_target_of_one(target: object) -> None:
    verify = _pending_msi_verify()
    verify["handlers"]["InterruptModeHandler"]["settings"][_GPU_KEY]["target"] = target
    applier = MagicMock()
    applier.verify_profile.return_value = verify
    interrupt_factory = MagicMock()

    result = apply_pending_profile_settings(
        "deadlock-gsync", applier=applier, is_admin_func=lambda: True,
        interrupt_handler_factory=interrupt_factory,
    )

    assert result["success"] is False
    assert "MSI target of 1" in result["error"]
    interrupt_factory.assert_not_called()


def _game_mode_config(*, overrides: object = None, disabled: bool = False) -> MagicMock:
    config = MagicMock()
    config.get_profile_overrides.return_value = overrides
    config.is_handler_disabled.return_value = disabled
    return config


def _game_mode_handler(*, changed: bool) -> MagicMock:
    handler = MagicMock()
    handler.apply.return_value = {
        "success": True,
        "error": None,
        "applied": ["Game Mode: enabled" if changed else "Game Mode: already enabled"],
        "changed_keys": ["game_mode"] if changed else [],
    }
    return handler


@pytest.mark.parametrize("changed", [True, False])
def test_repair_game_mode_writes_only_game_mode_and_never_verifies(changed: bool) -> None:
    """The unattended repair asks the Windows handler for Game Mode alone.

    It must not build a ProfileApplier: profile verification reads display and
    driver state, which the tray is not allowed to trigger by itself.
    """
    handler = _game_mode_handler(changed=changed)

    with patch("abso.core.applier.ProfileApplier") as applier_class:
        result = repair_game_mode(
            "overwatch2-gsync-hdr-capture",
            config_manager=_game_mode_config(),
            windows_handler_factory=lambda: handler,
        )

    applier_class.assert_not_called()
    handler.apply.assert_called_once_with({"game_mode": True})
    assert result["success"] is True
    assert result["profile"] == "overwatch2-gsync-hdr-capture"
    assert result["target"] is True
    assert result["changed"] is changed
    assert result["error"] is None


def test_repair_game_mode_follows_a_profile_override() -> None:
    """A Game Mode override in abso.yaml wins, as it does for a full apply."""
    handler = _game_mode_handler(changed=False)

    result = repair_game_mode(
        "overwatch2-gsync-hdr-capture",
        config_manager=_game_mode_config(overrides=ProfileOverrides(windows={"game_mode": False})),
        windows_handler_factory=lambda: handler,
    )

    handler.apply.assert_called_once_with({"game_mode": False})
    assert result["target"] is False


def test_repair_game_mode_leaves_a_disabled_handler_alone() -> None:
    """Apply skips handlers disabled in abso.yaml, so the repair must too."""
    handler_factory = MagicMock()

    result = repair_game_mode(
        "overwatch2-gsync-hdr-capture",
        config_manager=_game_mode_config(disabled=True),
        windows_handler_factory=handler_factory,
    )

    handler_factory.assert_not_called()
    assert result["success"] is True
    assert result["target"] is None
    assert result["changed"] is False


def test_repair_game_mode_leaves_a_profile_without_a_target_alone() -> None:
    profile = MagicMock()
    profile.get_settings.return_value = {"hags": True}
    handler_factory = MagicMock()

    with patch(
        "abso.core.pending_apply.get_profile_instances",
        return_value={"overwatch2-gsync-hdr-capture": profile},
    ):
        result = repair_game_mode(
            "overwatch2-gsync-hdr-capture",
            config_manager=_game_mode_config(),
            windows_handler_factory=handler_factory,
        )

    handler_factory.assert_not_called()
    assert result["success"] is True
    assert result["target"] is None


def test_repair_game_mode_reports_an_unknown_profile_without_writing() -> None:
    handler_factory = MagicMock()

    result = repair_game_mode(
        "no-such-profile",
        config_manager=_game_mode_config(),
        windows_handler_factory=handler_factory,
    )

    handler_factory.assert_not_called()
    assert result["success"] is False
    assert "no-such-profile" in result["error"]


def test_repair_game_mode_reports_a_failed_write() -> None:
    handler = MagicMock()
    handler.apply.return_value = {
        "success": False,
        "error": "Game Mode: access denied",
        "applied": [],
        "changed_keys": [],
    }

    result = repair_game_mode(
        "overwatch2-gsync-hdr-capture",
        config_manager=_game_mode_config(),
        windows_handler_factory=lambda: handler,
    )

    assert result["success"] is False
    assert result["changed"] is False
    assert result["error"] == "Game Mode: access denied"


def test_repair_game_mode_reaches_nothing_but_the_game_mode_registry_value() -> None:
    """With the real Windows handler, the repair is one read and one write.

    Every display-facing read is replaced with a failure, so this test breaks
    if the Game Mode path ever starts querying HDR, refresh rate or the full
    detect() sweep.
    """
    from abso.settings.windows import WindowsSettingsHandler

    display_reads = (
        "detect",
        "_get_advanced_color",
        "_get_hdr_state_summary",
        "_get_sdr_white_level",
        "_get_refresh_rate_info",
    )
    with (
        patch.object(WindowsSettingsHandler, "_get_game_mode", return_value=False) as read,
        patch.object(WindowsSettingsHandler, "_set_game_mode") as write,
    ):
        for name in display_reads:
            patch.object(
                WindowsSettingsHandler, name, side_effect=AssertionError(f"{name} was called")
            ).start()
        try:
            result = repair_game_mode(
                "overwatch2-gsync-hdr-capture",
                config_manager=_game_mode_config(),
            )
        finally:
            patch.stopall()

    read.assert_called_once_with()
    write.assert_called_once_with(True)
    assert result["success"] is True
    assert result["changed"] is True
