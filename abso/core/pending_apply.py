"""Narrow remediation for verifier-reported pending apply settings."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from abso.core.config import ConfigManager, merge_profile_override_settings
from abso.profiles.catalog import get_profile_instances, resolve_profile_id
from abso.utils.admin import is_admin

SUPPORTED_PENDING_APPLY_SETTINGS = frozenset(
    {
        "GraphicsSettingsHandler.mpo_disabled",
        "GraphicsSettingsHandler.disable_global_fso",
        "GraphicsSettingsHandler.game_dvr_behavior",
        "GraphicsSettingsHandler.disable_auto_color_management",
        "WindowsSettingsHandler.game_mode",
    }
)

# GPU MSI keys carry the device id (``msi:VEN_...``), so they match by prefix.
_MSI_DEVICE_PREFIX = "InterruptModeHandler.msi:"
# Reported instead of a device key when no GPU PCI instance could be resolved.
# There is nothing to write in that state, so it is never a supported action.
_MSI_UNRESOLVED = "InterruptModeHandler.msi_mode"

# Handlers are invoked in this order; each receives only its own actions.
_PENDING_APPLY_HANDLER_ORDER = (
    "GraphicsSettingsHandler",
    "WindowsSettingsHandler",
    "InterruptModeHandler",
)


def build_pending_apply_actions(
    profile_name: str,
    verify_result: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[str], str | None]:
    """Translate verifier pending-apply items into narrow, safe write actions."""
    pending_apply = list(verify_result.get("pending_apply_settings") or [])
    unsupported = [
        str(setting)
        for setting in pending_apply
        if str(setting) not in SUPPORTED_PENDING_APPLY_SETTINGS
        and not str(setting).startswith(_MSI_DEVICE_PREFIX)
    ]

    actions: list[dict[str, Any]] = []
    handler_result = (verify_result.get("handlers") or {}).get("GraphicsSettingsHandler") or {}
    if "GraphicsSettingsHandler.mpo_disabled" in pending_apply:
        setting_info = (handler_result.get("settings") or {}).get("mpo_disabled") or {}
        target = setting_info.get("target")
        if not isinstance(target, bool):
            return (
                [],
                unsupported,
                "Verifier did not provide a boolean MPO target for GraphicsSettingsHandler.mpo_disabled",
            )
        actions.append(
            {
                "profile": profile_name,
                "pending_setting": "GraphicsSettingsHandler.mpo_disabled",
                "handler": "GraphicsSettingsHandler",
                "apply_setting": "disable_mpo",
                "target": target,
                "reboot_gated": True,
                "description": "Write the Windows MPO registry target only",
            }
        )

    if "GraphicsSettingsHandler.disable_global_fso" in pending_apply:
        # The verifier's pending key uses the apply name, but its readback
        # details use global_fso_disabled. Do not infer or coerce a target.
        setting_info = (handler_result.get("settings") or {}).get("global_fso_disabled") or {}
        target = setting_info.get("target")
        if not isinstance(target, bool):
            return (
                [],
                unsupported,
                "Verifier did not provide a boolean global FSO target for "
                "GraphicsSettingsHandler.disable_global_fso",
            )
        actions.append(
            {
                "profile": profile_name,
                "pending_setting": "GraphicsSettingsHandler.disable_global_fso",
                "handler": "GraphicsSettingsHandler",
                "apply_setting": "disable_global_fso",
                "target": target,
                "reboot_gated": False,
                "description": "Write the Windows global fullscreen optimization registry target only",
            }
        )

    if "GraphicsSettingsHandler.game_dvr_behavior" in pending_apply:
        setting_info = (handler_result.get("settings") or {}).get("game_dvr_behavior") or {}
        target = setting_info.get("target")
        if isinstance(target, bool) or not isinstance(target, int):
            return (
                [],
                unsupported,
                "Verifier did not provide an integer Game DVR behavior target for "
                "GraphicsSettingsHandler.game_dvr_behavior",
            )
        actions.append(
            {
                "profile": profile_name,
                "pending_setting": "GraphicsSettingsHandler.game_dvr_behavior",
                "handler": "GraphicsSettingsHandler",
                "apply_setting": "game_dvr_behavior",
                "target": target,
                "reboot_gated": False,
                "description": "Write the Windows Game DVR fullscreen behavior value only",
            }
        )

    if "GraphicsSettingsHandler.disable_auto_color_management" in pending_apply:
        # The readback is reported as auto_color_management/target_enabled;
        # the apply key is its inverse.
        setting_info = (handler_result.get("settings") or {}).get("auto_color_management") or {}
        target_enabled = setting_info.get("target_enabled")
        if not isinstance(target_enabled, bool):
            return (
                [],
                unsupported,
                "Verifier did not provide a boolean Auto Color Management target for "
                "GraphicsSettingsHandler.disable_auto_color_management",
            )
        actions.append(
            {
                "profile": profile_name,
                "pending_setting": "GraphicsSettingsHandler.disable_auto_color_management",
                "handler": "GraphicsSettingsHandler",
                "apply_setting": "disable_auto_color_management",
                "target": not target_enabled,
                "reboot_gated": False,
                "description": "Write the Windows Auto Color Management state only",
            }
        )

    if "WindowsSettingsHandler.game_mode" in pending_apply:
        windows_result = (verify_result.get("handlers") or {}).get("WindowsSettingsHandler") or {}
        setting_info = (windows_result.get("settings") or {}).get("game_mode") or {}
        target = setting_info.get("target")
        if not isinstance(target, bool):
            return (
                [],
                unsupported,
                "Verifier did not provide a boolean Game Mode target for "
                "WindowsSettingsHandler.game_mode",
            )
        actions.append(
            {
                "profile": profile_name,
                "pending_setting": "WindowsSettingsHandler.game_mode",
                "handler": "WindowsSettingsHandler",
                "apply_setting": "game_mode",
                "target": target,
                "reboot_gated": False,
                "description": "Write the per-user Windows Game Mode toggle only",
            }
        )

    if _MSI_UNRESOLVED in pending_apply:
        return (
            [],
            unsupported,
            "GPU MSI mode cannot be repaired by a write: no GPU PCI instance was "
            "resolved (WMI unavailable?). Fix device detection, then verify again.",
        )

    interrupt_settings = (
        (verify_result.get("handlers") or {}).get("InterruptModeHandler") or {}
    ).get("settings") or {}
    for setting in pending_apply:
        if not str(setting).startswith(_MSI_DEVICE_PREFIX):
            continue
        target = (interrupt_settings.get(str(setting).split(".", 1)[1]) or {}).get("target")
        if isinstance(target, bool) or target != 1:
            return (
                [],
                unsupported,
                f"Verifier did not provide an MSI target of 1 for {setting}",
            )
        actions.append(
            {
                "profile": profile_name,
                "pending_setting": str(setting),
                "handler": "InterruptModeHandler",
                # One handler write covers every GPU instance still not in MSI mode.
                "apply_setting": "enable_msi",
                "target": True,
                "reboot_gated": True,
                "description": "Write the GPU MSISupported registry value only",
            }
        )

    return actions, unsupported, None


def apply_pending_profile_settings(
    profile_name: str,
    *,
    dry_run: bool = False,
    applier: Any | None = None,
    is_admin_func: Callable[[], bool] = is_admin,
    set_current_profile_func: Callable[..., None] | None = None,
    graphics_handler_factory: Callable[[], Any] | None = None,
    windows_handler_factory: Callable[[], Any] | None = None,
    interrupt_handler_factory: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Apply narrowly-supported pending verifier fixes without a full transaction."""
    profile_name = resolve_profile_id(profile_name) or profile_name
    if applier is None:
        from abso.core.applier import ProfileApplier

        applier = ProfileApplier()
    verify_result = applier.verify_profile(profile_name)
    pending_apply = list(verify_result.get("pending_apply_settings") or [])
    actions, unsupported, action_error = build_pending_apply_actions(
        profile_name,
        verify_result,
    )

    result: dict[str, Any] = {
        "success": False,
        "profile": profile_name,
        "dry_run": dry_run,
        "pending_apply_settings": pending_apply,
        "supported_pending_settings": [action["pending_setting"] for action in actions],
        "unsupported_pending_settings": unsupported,
        "actions": actions,
        "changed": False,
        "changed_settings": [],
        "requires_reboot": False,
        "reboot_reasons": [],
        "handler_results": {},
        "verify_before": verify_result,
        "verify_after": None,
        "notices": [],
        "warnings": [],
        "error": None,
    }

    if action_error:
        result["error"] = action_error
        return result

    if unsupported:
        result["error"] = "Unsupported pending apply setting(s): " + ", ".join(unsupported)
        return result

    if not pending_apply:
        result["success"] = True
        result["notices"].append("No pending apply settings found.")
        return result

    if not actions:
        result["error"] = "No supported pending apply actions were found."
        return result

    if dry_run:
        result["success"] = True
        result["notices"].append("Dry run only; no settings were written.")
        return result

    # Only require admin elevation when at least one planned action touches
    # HKLM/machine-wide settings; HKCU-only repairs (Game Mode, global FSO,
    # Game DVR behavior) can apply cleanly without elevation.
    needs_admin = any(
        action["pending_setting"]
        in {
            "GraphicsSettingsHandler.mpo_disabled",
            "GraphicsSettingsHandler.disable_auto_color_management",
        }
        or action["handler"] == "InterruptModeHandler"
        for action in actions
    )
    if needs_admin and not is_admin_func():
        result["error"] = "Admin privileges required to apply pending profile settings"
        return result

    def _handler_factory(handler_name: str) -> Callable[[], Any]:
        if handler_name == "GraphicsSettingsHandler":
            if graphics_handler_factory is not None:
                return graphics_handler_factory
            from abso.settings.graphics import GraphicsSettingsHandler

            return GraphicsSettingsHandler
        if handler_name == "InterruptModeHandler":
            if interrupt_handler_factory is not None:
                return interrupt_handler_factory
            from abso.settings.interrupt_mode import InterruptModeHandler

            return InterruptModeHandler
        if windows_handler_factory is not None:
            return windows_handler_factory
        from abso.settings.windows import WindowsSettingsHandler

        return WindowsSettingsHandler

    failure: str | None = None
    for handler_name in _PENDING_APPLY_HANDLER_ORDER:
        handler_settings = {
            action["apply_setting"]: action["target"]
            for action in actions
            if action["handler"] == handler_name
        }
        if not handler_settings:
            continue
        try:
            handler_result = _handler_factory(handler_name)().apply(handler_settings)
        except Exception as exc:  # noqa: BLE001 - preserve earlier handler reboot/change state
            result["handler_results"][handler_name] = {
                "success": False,
                "error": str(exc),
            }
            failure = f"{handler_name}: {exc}"
            break
        result["handler_results"][handler_name] = handler_result

        changed_keys = list(handler_result.get("changed_keys") or [])
        result["changed_settings"].extend(f"{handler_name}.{key}" for key in changed_keys)
        if handler_result.get("requires_reboot", False):
            result["requires_reboot"] = True
            # MSI verification looks for its own reason string, so prefer the
            # handler's reasons over the bare handler name.
            result["reboot_reasons"].extend(
                handler_result.get("reboot_reasons") or [handler_name]
            )
        result["notices"].extend(str(item) for item in (handler_result.get("notices") or []))
        result["warnings"].extend(str(item) for item in (handler_result.get("warnings") or []))
        if not handler_result.get("success", False):
            failure = handler_result.get("error") or f"{handler_name} failed"
            break
    result["changed"] = bool(result["changed_settings"])

    # A handler can change MPO and then fail a later FSO write. Preserve
    # those effects and the reboot requirement even though the action failed.
    # Persist before readback so verification sees the new reboot gate.
    if result["requires_reboot"] and set_current_profile_func is not None:
        set_current_profile_func(
            profile_name,
            requires_reboot=True,
            reboot_reasons=result["reboot_reasons"],
        )

    if failure:
        result["error"] = failure
        return result

    try:
        verify_after = applier.verify_profile(profile_name)
    except Exception as exc:
        result["error"] = f"Pending apply verification failed: {exc}"
        return result
    result["verify_after"] = verify_after
    if not isinstance(verify_after, dict):
        result["error"] = "Pending apply verification returned an invalid result"
        return result
    result["pending_apply_settings_after"] = list(
        verify_after.get("pending_apply_settings") or []
    )
    result["pending_reboot_gated_settings_after"] = list(
        verify_after.get("pending_reboot_gated_settings") or []
    )

    # Handler success is not proof that its writes took effect. Confirm the
    # requested pending keys cleared, without requiring unrelated settings,
    # manual steps, or reboot-gated activation to be resolved here.
    verification_error = verify_after.get("error")
    for handler_name in result["handler_results"]:
        if verification_error:
            break
        handler_verification = (verify_after.get("handlers") or {}).get(handler_name) or {}
        verification_error = handler_verification.get("error")
    if verification_error:
        result["error"] = f"Pending apply verification failed: {verification_error}"
        return result
    remaining = [
        action["pending_setting"]
        for action in actions
        if action["pending_setting"] in result["pending_apply_settings_after"]
    ]
    if remaining:
        result["error"] = "Pending apply settings remain after remediation: " + ", ".join(remaining)
        return result

    result["success"] = True
    return result


def repair_game_mode(
    profile_name: str,
    *,
    config_manager: Any | None = None,
    windows_handler_factory: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Set Windows Game Mode back to what the profile asks for, and nothing else.

    Recording software switches Game Mode off when it starts, so the setting
    drifts after every sign-in. Unlike ``apply_pending_profile_settings`` this
    runs no profile verification: that read-back queries display and driver
    state, which an unattended tray check must not do. The only system access
    here is one registry read and, on a mismatch, one registry write.
    """
    canonical = resolve_profile_id(profile_name) or profile_name
    result: dict[str, Any] = {
        "success": False,
        "profile": canonical,
        "target": None,
        "changed": False,
        "detail": None,
        "error": None,
    }

    profile = get_profile_instances().get(canonical)
    if profile is None:
        result["error"] = f"Unknown profile: {profile_name}"
        return result

    handler_name = "WindowsSettingsHandler"
    if config_manager is None:
        config_manager = ConfigManager()
    settings = profile.get_settings(handler_name) or {}
    overrides = config_manager.get_profile_overrides(canonical)
    if overrides:
        settings = merge_profile_override_settings(settings, handler_name, overrides)

    target = settings.get("game_mode")
    if not isinstance(target, bool) or config_manager.is_handler_disabled(handler_name):
        result["success"] = True
        result["detail"] = "This profile does not manage Game Mode."
        return result
    result["target"] = target

    if windows_handler_factory is None:
        from abso.settings.windows import WindowsSettingsHandler

        windows_handler_factory = WindowsSettingsHandler
    handler_result = windows_handler_factory().apply({"game_mode": target})

    result["success"] = bool(handler_result.get("success"))
    result["changed"] = "game_mode" in (handler_result.get("changed_keys") or [])
    result["detail"] = "; ".join(handler_result.get("applied") or []) or None
    result["error"] = handler_result.get("error")
    return result
