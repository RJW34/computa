"""Profile coverage invariants.

These guard against the four classes of silent profile bugs the
codebase has historically been at risk of:

1. **Orphan settings (silent drop):** a profile declares settings for
   a handler class name that is not in its ``get_handlers()`` list.
   The settings dict is computed but never reaches a handler. Result:
   the user thinks the setting applies, but it never does.

2. **Unknown NVIDIA preset:** a profile sets
   ``NvidiaSettingsHandler.preset`` to a string that is not a key in
   :data:`NVIDIA_PRESETS`. Result: empty preset settings are applied
   silently and the profile's intent is lost.

3. **Get-settings errors:** a profile's ``get_settings`` path throws an
   exception. Result: that handler's dict is empty and silently skipped.

4. **Unknown keys (likely typo / dead code):** a settings dict carries
   a key the handler's apply path does not consume. Result: silent
   waste — the value never lands anywhere. Most legitimate uses are
   already whitelisted (NVIDIA preset-expanded keys, framework-level
   AUTO_* keys), so any new finding is a real bug.

Today, May 2026, all 30 built-in profiles pass cleanly. These tests
freeze that contract: any future profile addition or refactor that
re-opens one of these gaps fails CI immediately.
"""

from __future__ import annotations

import inspect
import re
from typing import Any

import pytest

# abso.main must be imported first to establish the canonical module-load
# order. The applier -> catalog -> profile_bases -> settings -> core ->
# applier cycle would otherwise raise ImportError when this test module
# is collected first (the production CLI entry side-steps it by going
# through main()).
import abso.main  # noqa: F401
from abso.profiles.catalog import PROFILE_CATALOG, get_profile_instances
from abso.profiles.profile_bases import WebGLBaseProfile
from abso.settings.nvidia.presets import NVIDIA_PRESETS

# Keys consumed by the NVIDIA handler via preset expansion or the
# DRSProfileManager dispatch, which the heuristic source scanner can't
# trace through. Updating this set must remain a deliberate review step.
_NVIDIA_KNOWN_KEYS: frozenset[str] = frozenset(
    {
        "preset",
        "low_latency_mode",
        "power_management",
        "vsync",
        "max_frame_rate",
        "shader_cache",
        "threaded_optimization",
        "triple_buffering",
        "vrr_app_override",
        "vsync_tear_control",
        "vsync_vrr_control",
        "global_vrr_mode",
        "global_gsync_mode",
        "global_gsync",
        "vrr_mode",
        "vrr_request_state",
        "auto_vrr_fps_cap",
        "vrr_cap_policy",
        "vrr_refresh_rate_hz",
        "profile_name",
        "profile_aliases",
        "executables",
        "game_name",
        "texture_filtering",
        "anisotropic_filtering",
        "low_latency_boost",
        "rebar_override",
    }
)


def _handler_known_keys(handler_obj: Any) -> set[str]:
    """Best-effort extraction of every setting key a handler appears to consume.

    Walks the MRO for:
      * MUTABLE_SETTINGS / MUTABLE_SETTINGS_TO_INI / MUTABLE_SETTINGS_TO_PREFS dicts
      * BOOL_SETTINGS sets
      * settings.{get,pop,[..]} accesses in any callable on the class
      * exe_settings.{get,pop,[..]} (helper-method pattern)
      * settings.{get,pop}(self.SOME_CONST) with constant resolution
      * any class attribute ending in ``_KEY`` whose value is a lowercase string
    """
    keys: set[str] = set()
    cls = handler_obj.__class__

    if cls.__name__ == "NvidiaSettingsHandler":
        keys.update(_NVIDIA_KNOWN_KEYS)

    for c in cls.__mro__:
        for attr_name in (
            "MUTABLE_SETTINGS_TO_INI",
            "MUTABLE_SETTINGS",
            "MUTABLE_SETTINGS_TO_PREFS",
        ):
            m = getattr(c, attr_name, None)
            if isinstance(m, dict):
                keys.update(str(k) for k in m)
        bs = getattr(c, "BOOL_SETTINGS", None)
        if isinstance(bs, set | frozenset | list | tuple):
            keys.update(str(k) for k in bs)

        for _name, fn in vars(c).items():
            if not callable(fn):
                continue
            try:
                src = inspect.getsource(fn)
            except (OSError, TypeError):
                continue
            for m in re.finditer(r"""settings\.get\(\s*["']([^"']+)["']""", src):
                keys.add(m.group(1))
            for m in re.finditer(r"""settings\.pop\(\s*["']([^"']+)["']""", src):
                keys.add(m.group(1))
            for m in re.finditer(r"""settings\[\s*["']([^"']+)["']\s*\]""", src):
                keys.add(m.group(1))
            for m in re.finditer(r"""["']([a-zA-Z_][a-zA-Z0-9_]*)["']\s+in\s+settings""", src):
                keys.add(m.group(1))
            for m in re.finditer(r"""\w+_settings\.get\(\s*["']([^"']+)["']""", src):
                keys.add(m.group(1))
            for m in re.finditer(r"""\w+_settings\.pop\(\s*["']([^"']+)["']""", src):
                keys.add(m.group(1))
            for m in re.finditer(r"""\w+_settings\[\s*["']([^"']+)["']\s*\]""", src):
                keys.add(m.group(1))
            for m in re.finditer(r"""settings\.(?:get|pop)\(\s*self\.([A-Z_][A-Z0-9_]*)""", src):
                const_val = getattr(c, m.group(1), None)
                if isinstance(const_val, str):
                    keys.add(const_val)

        for attr_name in dir(c):
            if attr_name.endswith("_KEY") and attr_name.isupper():
                val = getattr(c, attr_name, None)
                if isinstance(val, str) and val.islower():
                    keys.add(val)

    return keys


def _settings_handler_names(profile: Any) -> set[str]:
    """Every handler class name the profile's settings layer references.

    Union of every key seen in ``_settings_overrides``, ``_base_settings``,
    ``_base_overrides``, ``_variant_overrides``, ``_shared_overrides``.
    """
    names: set[str] = set()
    for fn_name in (
        "_settings_overrides",
        "_base_settings",
        "_base_overrides",
        "_variant_overrides",
        "_shared_overrides",
    ):
        fn = getattr(profile, fn_name, None)
        if not callable(fn):
            continue
        try:
            payload = fn()
        except Exception:
            continue
        if isinstance(payload, dict):
            names.update(str(k) for k in payload)
    return names


@pytest.fixture(scope="module")
def profiles_by_id() -> dict[str, Any]:
    return get_profile_instances()


def test_no_orphan_handler_settings(profiles_by_id) -> None:
    """Every handler name the settings map references must be in get_handlers().

    A mismatch means the profile computes a settings dict that no
    handler ever consumes - a silent drop bug. The applier only
    invokes handlers from ``get_handlers()``.
    """
    failures: list[str] = []
    for profile_id, profile in profiles_by_id.items():
        declared = {h.__class__.__name__ for h in profile.get_handlers()}
        referenced = _settings_handler_names(profile)
        for name in referenced:
            if name in declared:
                continue
            settings = profile.get_settings(name) or {}
            if not settings:
                continue
            failures.append(
                f"{profile_id}: declares settings for {name!r} but it is "
                f"not in get_handlers() (silent drop of {sorted(settings.keys())})"
            )
    assert not failures, "Orphan settings detected:\n  " + "\n  ".join(failures)


def test_every_nvidia_preset_name_resolves(profiles_by_id) -> None:
    """``preset`` values passed to NvidiaSettingsHandler must exist in NVIDIA_PRESETS."""
    failures: list[str] = []
    for profile_id, profile in profiles_by_id.items():
        settings = profile.get_settings("NvidiaSettingsHandler") or {}
        preset = settings.get("preset")
        if preset is None:
            continue
        if preset not in NVIDIA_PRESETS:
            failures.append(
                f"{profile_id}: NVIDIA preset {preset!r} is not a key in NVIDIA_PRESETS "
                f"(silently applies empty preset). Known: {sorted(NVIDIA_PRESETS)}"
            )
    assert not failures, "Unknown NVIDIA preset names:\n  " + "\n  ".join(failures)


def test_reflex_profiles_do_not_request_driver_queue_control(profiles_by_id) -> None:
    """Check effective presets, not just explicit keys, for the Reflex contract."""
    for profile_id, profile in profiles_by_id.items():
        if profile_id not in PROFILE_CATALOG or not profile.requires_reflex:
            continue
        requested = profile.get_settings("NvidiaSettingsHandler")
        effective = {**NVIDIA_PRESETS.get(requested.get("preset"), {}), **requested}
        assert effective.get("low_latency_mode", "off") == "off", profile_id


def test_built_in_profiles_omit_unused_mmcss_gpu_priority(profiles_by_id) -> None:
    """Microsoft documents MMCSS GPU Priority as unused, not a GPU boost."""
    for profile_id, profile in profiles_by_id.items():
        if profile_id not in PROFILE_CATALOG:
            continue
        mmcss = profile.get_settings("RegistrySettingsHandler").get("game_priority", {})
        assert "gpu_priority" not in mmcss, profile_id


@pytest.mark.parametrize("refresh, expected", [(144, 141), (240, 237), (299.99, 297)])
def test_ow2_saved_caps_are_static_ceiling_not_reflex_observations(
    profiles_by_id, refresh, expected,
) -> None:
    from abso.core.vrr import get_vrr_fps_cap_for_policy

    for profile_id, profile in profiles_by_id.items():
        if not profile_id.startswith("overwatch2-gsync"):
            continue
        settings = profile.get_settings("OW2ConfigHandler")
        assert settings["auto_vrr_fps_cap"] is True
        assert get_vrr_fps_cap_for_policy(refresh, settings["vrr_cap_policy"]) == expected
        assert settings["expected_reflex_mode"] == 1
        assert settings["accepted_reflex_modes"] == [1, 2]
        driver = profile.get_settings("NvidiaSettingsHandler")
        assert driver["auto_vrr_fps_cap"] is False
        assert driver["max_frame_rate"] == "off"


def test_retired_ow2_streaming_aliases_preserve_capture_apps(profiles_by_id) -> None:
    from abso.profiles.catalog import resolve_profile_id

    for alias in ("overwatch2-gsync-streaming", "overwatch2-gsync-hdr-streaming"):
        profile = profiles_by_id[resolve_profile_id(alias)]
        assert profile.is_capture_safe is True
        assert profile.display_path_requirements.require_overlay_free_path is False


def test_no_get_settings_errors(profiles_by_id) -> None:
    """``profile.get_settings(handler_name)`` must never raise.

    A handler whose settings call raises has its dict silently
    replaced with empty by the applier, defeating the profile.
    """
    failures: list[str] = []
    for profile_id, profile in profiles_by_id.items():
        names = _settings_handler_names(profile) | {
            h.__class__.__name__ for h in profile.get_handlers()
        }
        for name in names:
            try:
                profile.get_settings(name)
            except Exception as exc:
                failures.append(f"{profile_id}: get_settings({name!r}) raised {exc!r}")
    assert not failures, "get_settings raised:\n  " + "\n  ".join(failures)


def test_no_unknown_setting_keys(profiles_by_id) -> None:
    """Every settings key declared by a profile must be consumed by its handler.

    Best-effort but tight: walks the handler's MRO for every
    ``settings.{get,pop,[]}`` access, every ``MUTABLE_SETTINGS*`` /
    ``BOOL_SETTINGS`` attribute, and every ``settings.get(self.SOME_KEY)``
    constant indirection. NVIDIA preset-expanded keys and framework
    AUTO_* keys are whitelisted.

    A miss here means the profile declares a key the handler will not
    read - silent waste. Failure of this test is the typical signal that
    a setting key was renamed in the handler without updating profiles,
    or that a profile uses a key the handler doesn't expose.
    """
    failures: list[str] = []
    for profile_id, profile in profiles_by_id.items():
        declared_handlers = {h.__class__.__name__: h for h in profile.get_handlers()}
        for name, handler in declared_handlers.items():
            settings = profile.get_settings(name) or {}
            if not settings:
                continue
            known = _handler_known_keys(handler)
            if not known:
                # Couldn't introspect — skip rather than false-positive.
                continue
            for key in settings:
                if key in known:
                    continue
                failures.append(
                    f"{profile_id}: {name}[{key!r}] is declared by the profile "
                    f"but {name}.apply (or its helpers) does not appear to consume it"
                )
    assert not failures, "Unknown setting keys:\n  " + "\n  ".join(failures)


def test_hdr_enabled_profiles_set_all_required_windows_keys(profiles_by_id) -> None:
    """Any profile that sets WindowsSettingsHandler.hdr=True must also set the
    other three canonical HDR keys.

    Forgetting one of these in a new HDR variant means Windows is asked to
    turn HDR on but the SDR white level / advanced color / auto-HDR
    decisions inherit from the SDR base, leaving the desktop washed out or
    Auto HDR layered on top of the game's native HDR pipeline.

    Note: the inverse check ("profile_id ends in -hdr implies hdr=True") is
    enforced by ``test_hdr_id_profiles_actually_enable_hdr`` below.
    """
    required = ("hdr", "advanced_color", "auto_hdr", "sdr_white_level_nits")
    failures: list[str] = []
    for profile_id, profile in profiles_by_id.items():
        windows_settings = profile.get_settings("WindowsSettingsHandler") or {}
        if not windows_settings.get("hdr"):
            continue
        for key in required:
            if key not in windows_settings:
                failures.append(f"{profile_id}: sets hdr=True but is missing Windows key {key!r}")
    assert not failures, "HDR profiles missing required keys:\n  " + "\n  ".join(failures)


def test_hdr_id_profiles_actually_enable_hdr(profiles_by_id) -> None:
    """Profiles whose id ends in ``-hdr`` must set WindowsSettingsHandler.hdr=True.

    Catches the inverse of the previous test: a profile name advertises
    HDR but the settings don't actually enable it.
    """
    failures: list[str] = []
    for profile_id, profile in profiles_by_id.items():
        if not profile_id.endswith("-hdr"):
            continue
        windows_settings = profile.get_settings("WindowsSettingsHandler") or {}
        if not windows_settings.get("hdr"):
            failures.append(
                f"{profile_id}: id implies HDR but WindowsSettingsHandler.hdr is not truthy"
            )
    assert not failures, "HDR-named profiles not enabling HDR:\n  " + "\n  ".join(failures)


def test_handler_class_names_match_imported_classes(profiles_by_id) -> None:
    """Each handler in get_handlers() must be a real instance, not a typo string."""
    failures: list[str] = []
    for profile_id, profile in profiles_by_id.items():
        for handler in profile.get_handlers():
            cls = handler.__class__
            # Sanity: handler must be importable from its module
            try:
                mod = __import__(cls.__module__, fromlist=[cls.__name__])
                assert getattr(mod, cls.__name__) is cls
            except Exception as exc:
                failures.append(f"{profile_id}: handler {cls.__name__} not importable: {exc}")
    assert not failures, "Handler class identity failures:\n  " + "\n  ".join(failures)


# ---------------------------------------------------------------------------
# Profile-pair consistency: compositor flags must match the declared profile path
# ---------------------------------------------------------------------------


def test_strict_gaming_profiles_do_not_force_windowed_compositor_flags(profiles_by_id) -> None:
    """Non-borderless gaming profiles must not silently opt into compositor flags."""
    keys = ("windowed_optimizations", "vrr_optimize")
    failures: list[str] = []
    for profile_id, profile in profiles_by_id.items():
        target = (profile.optimization_target or "").lower()
        # Skip non-strict profile families and explicit capture/borderless lanes.
        if target in {"productivity", "browser_game"}:
            continue
        # WebGL / WebView2 auto-battlers run windowed inside a browser shell, so
        # the windowed compositor + VRR path is correct for them (same rationale
        # as the productivity desktop lanes). Their optimization targets
        # ("balanced" / "smooth_framerate") are shared with strict lanes, so key
        # off the base class rather than the target string.
        if isinstance(profile, WebGLBaseProfile):
            continue
        if getattr(profile, "is_capture_safe", False):
            continue

        windows_settings = profile.get_settings("WindowsSettingsHandler") or {}
        nvidia_settings = profile.get_settings("NvidiaSettingsHandler") or {}
        requirements = getattr(profile, "display_path_requirements", None)
        explicit_overlay_free_windowed_vrr = (
            getattr(requirements, "require_overlay_free_path", False) is True
            and str(nvidia_settings.get("global_vrr_mode") or "").strip().lower()
            == "fullscreen_and_windowed"
        )
        for key in keys:
            if key not in windows_settings:
                continue
            if explicit_overlay_free_windowed_vrr:
                continue
            if windows_settings.get(key) is not False:
                failures.append(
                    f"{profile_id}: WindowsSettingsHandler.{key} is "
                    f"{windows_settings.get(key)!r} (strict profiles should "
                    f"leave the windowed compositor path off unless an "
                    f"explicit borderless/capture variant opts in)"
                )
    assert not failures, (
        "Profiles forcing Win11 windowed compositor flags without a matching path:\n  "
        + "\n  ".join(failures)
    )


def test_capture_safe_profiles_enable_windowed_compositor_flags(profiles_by_id) -> None:
    """Capture-safe profiles must configure one coherent borderless/windowed path."""
    failures: list[str] = []
    for profile_id, profile in profiles_by_id.items():
        if not getattr(profile, "is_capture_safe", False):
            continue
        windows_settings = profile.get_settings("WindowsSettingsHandler") or {}
        graphics_settings = profile.get_settings("GraphicsSettingsHandler") or {}
        nvidia_settings = profile.get_settings("NvidiaSettingsHandler") or {}
        if windows_settings.get("windowed_optimizations") is not True:
            failures.append(
                f"{profile_id}: WindowsSettingsHandler.windowed_optimizations is "
                f"{windows_settings.get('windowed_optimizations')!r} (capture-safe "
                "profiles need the windowed presentation path enabled)"
            )
        vrr_is_disabled = (
            nvidia_settings.get("global_vrr_mode") == "off"
            or nvidia_settings.get("vrr_app_override") == "force_off"
        )
        expected_vrr_optimize = not vrr_is_disabled
        if windows_settings.get("vrr_optimize") is not expected_vrr_optimize:
            failures.append(
                f"{profile_id}: WindowsSettingsHandler.vrr_optimize is "
                f"{windows_settings.get('vrr_optimize')!r}, expected "
                f"{expected_vrr_optimize!r} for NVIDIA VRR mode "
                f"{nvidia_settings.get('global_vrr_mode')!r}"
            )
        if graphics_settings.get("disable_global_fso") is not False:
            failures.append(
                f"{profile_id}: GraphicsSettingsHandler.disable_global_fso is "
                f"{graphics_settings.get('disable_global_fso')!r} (capture-safe "
                "profiles must leave the global windowed/FSO path enabled)"
            )
        stale_fso = {
            exe: disabled
            for exe, disabled in profile.fullscreen_optimizations_per_exe.items()
            if disabled is not False
        }
        if stale_fso:
            failures.append(
                f"{profile_id}: per-exe FSO overrides still disable the "
                f"windowed path: {stale_fso!r}"
            )
    assert not failures, (
        "Capture-safe profiles missing Win11 windowed compositor flags:\n  " + "\n  ".join(failures)
    )


def test_capture_safe_profiles_do_not_mutate_obs_configuration(profiles_by_id) -> None:
    """Streaming game switches preserve the user's OBS encoder/output settings."""
    failures: list[str] = []
    for profile_id, profile in profiles_by_id.items():
        if not getattr(profile, "is_capture_safe", False):
            continue
        handler_names = {handler.__class__.__name__ for handler in profile.get_handlers()}
        if "OBSSettingsHandler" in handler_names:
            failures.append(profile_id)

    assert not failures, "Capture-safe profiles must not include OBSSettingsHandler: " + ", ".join(
        failures
    )


def test_requested_streaming_profiles_keep_game_priority_normal(profiles_by_id) -> None:
    """Persistent High game priority can starve OBS; streaming lanes use Normal."""
    requested_streaming_ids = {
        "slippi-melee-capture",
        "slippi-melee-hdr-capture",
        "rivals2-gsync-capture",
        "rivals2-gsync-hdr-capture",
        "fortnite-gsync-capture",
        "fortnite-gsync-hdr-capture",
        "overwatch2-gsync-capture",
        "overwatch2-gsync-hdr-capture",
        "counter-strike-2-gsync-capture",
        "counter-strike-2-gsync-hdr-capture",
    }
    assert requested_streaming_ids <= profiles_by_id.keys()
    for profile_id in requested_streaming_ids:
        settings = profiles_by_id[profile_id].get_settings("ProcessPriorityHandler")
        assert settings["cpu_priority"] == 2, profile_id
        assert settings["io_priority"] == 2, profile_id


def test_requested_streaming_profiles_never_fallback_to_obs_killing_lanes(
    profiles_by_id,
) -> None:
    """The streaming lane is already mixed-refresh safe; fallback must terminate."""
    requested_streaming_ids = {
        "slippi-melee-capture",
        "slippi-melee-hdr-capture",
        "rivals2-gsync-capture",
        "rivals2-gsync-hdr-capture",
        "fortnite-gsync-capture",
        "fortnite-gsync-hdr-capture",
        "overwatch2-gsync-capture",
        "overwatch2-gsync-hdr-capture",
        "counter-strike-2-gsync-capture",
        "counter-strike-2-gsync-hdr-capture",
    }
    assert requested_streaming_ids <= profiles_by_id.keys()
    for profile_id in requested_streaming_ids:
        profile = profiles_by_id[profile_id]
        assert profile.mixed_refresh_safe_fallback_profile_id is None, profile_id


def test_capture_safe_profiles_actually_preserve_capture_stack(profiles_by_id) -> None:
    """Profiles flagged is_capture_safe must NOT include CAPTURE_ALLOWED_IMAGES
    in their launch killset.

    Otherwise the profile name is hypocritical: it advertises "capture-safe"
    while the launch-sweep at game-detect kills Medal, Discord overlay,
    OBS, RTSS, G HUB, iCUE, etc.
    """
    from abso.core.process_janitor import CAPTURE_ALLOWED_IMAGES

    failures: list[str] = []
    capture_profile_ids: list[str] = []
    for profile_id, profile in profiles_by_id.items():
        if not getattr(profile, "is_capture_safe", False):
            continue
        capture_profile_ids.append(profile_id)
        killset = profile.launch_process_killset()
        all_images = {img.lower() for img in killset.always_safe} | {
            img.lower() for img in killset.opt_in
        }
        leaked = all_images & CAPTURE_ALLOWED_IMAGES
        if leaked:
            failures.append(
                f"{profile_id}: killset still contains capture/overlay "
                f"images {sorted(leaked)} despite is_capture_safe=True"
            )

    # Sanity: there must be at least one is_capture_safe profile or this
    # test silently passes when nothing has the trait.
    assert capture_profile_ids, (
        "No profiles flagged is_capture_safe - the trait exists but no "
        "profile uses it. This test would silently pass forever."
    )
    assert not failures, (
        "Capture-safe profiles still killing their own promised stack:\n  " + "\n  ".join(failures)
    )


def test_non_capture_profiles_still_kill_capture_stack(profiles_by_id) -> None:
    """The capture-allowed filter must ONLY apply to is_capture_safe=True.

    Other gaming profiles must continue to stop Medal/OBS/etc for the
    latency win - that's their entire reason for not being marked
    capture-safe.
    """

    failures: list[str] = []
    for profile_id, profile in profiles_by_id.items():
        target = (profile.optimization_target or "").lower()
        if target == "productivity":
            continue
        if getattr(profile, "is_capture_safe", False):
            continue
        killset = profile.launch_process_killset()
        all_images = {img.lower() for img in killset.always_safe} | {
            img.lower() for img in killset.opt_in
        }
        # At least one canonical capture/overlay image MUST be present to
        # prove the filter only fires for capture-safe profiles.
        # We pick a representative trio that should always be in the
        # full killset: Medal, the Discord overlay helper, and RTSS.
        canonical_capture_targets = {
            "medal.exe",
            "discordhookhelper64.exe",
            "rtss.exe",
        }
        present = all_images & canonical_capture_targets
        if not present:
            failures.append(
                f"{profile_id}: not capture-safe but killset is missing all "
                f"of {sorted(canonical_capture_targets)} - is the filter "
                f"leaking outside is_capture_safe=True?"
            )
    assert not failures, "Non-capture profiles missing capture-stack kills:\n  " + "\n  ".join(
        failures
    )


def test_cpu_partition_policy_is_valid_everywhere(profiles_by_id) -> None:
    """Every profile declares a recognized session core-partition policy."""
    from abso.profiles.base import VALID_CPU_PARTITION_POLICIES

    for profile_id, profile in profiles_by_id.items():
        assert profile.cpu_partition_policy in VALID_CPU_PARTITION_POLICIES, (
            f"{profile_id}: invalid cpu_partition_policy "
            f"{profile.cpu_partition_policy!r}"
        )


def test_productivity_profiles_never_partition(profiles_by_id) -> None:
    """Desktop/productivity lanes must not steer anything (the user's apps
    ARE the workload)."""
    for profile_id, profile in profiles_by_id.items():
        if (profile.optimization_target or "").lower() == "productivity":
            assert profile.cpu_partition_policy == "off", profile_id
            assert profile.background_steer_images == (), profile_id


def test_gaming_profiles_partition_fully_by_default(profiles_by_id) -> None:
    """Every non-productivity lane defaults to safe background-only partitioning."""
    for profile_id, profile in profiles_by_id.items():
        if (profile.optimization_target or "").lower() == "productivity":
            continue
        assert profile.cpu_partition_policy in ("background_only", "full"), (
            f"{profile_id}: gaming lane expected 'background_only' or 'full' partition policy, "
            f"got {profile.cpu_partition_policy!r}"
        )


def test_capture_safe_lanes_steer_their_encoders(profiles_by_id) -> None:
    """Capture lanes keep OBS alive, so they must also steer it off the fast
    cores; ordinary lanes kill OBS and must not list it."""
    for profile_id, profile in profiles_by_id.items():
        if profile.cpu_partition_policy not in ("full", "background_only"):
            continue
        images = {i.lower() for i in profile.background_steer_images}
        if profile.is_capture_safe:
            assert "obs64.exe" in images, (
                f"{profile_id}: capture-safe lane missing obs64.exe in "
                "background_steer_images"
            )
        else:
            assert "obs64.exe" not in images, (
                f"{profile_id}: non-capture lane lists obs64.exe (killset "
                "kills it; steering it is dead weight)"
            )


def test_background_steer_never_lists_own_executables(profiles_by_id) -> None:
    """A profile must never steer its own game images to background cores
    (browser-game lanes: the 'game' can be chrome.exe)."""
    for profile_id, profile in profiles_by_id.items():
        hints = {h.lower() for h in profile.executable_hints}
        images = {i.lower() for i in profile.background_steer_images}
        overlap = hints & images
        assert not overlap, f"{profile_id}: steers its own game images {sorted(overlap)}"


def test_background_steer_never_lists_critical_images(profiles_by_id) -> None:
    """The steer lists must stay clear of the hard never-steer floor."""
    from abso.core.partition_steer import NEVER_STEER_IMAGES

    for profile_id, profile in profiles_by_id.items():
        images = {i.lower() for i in profile.background_steer_images}
        overlap = images & NEVER_STEER_IMAGES
        assert not overlap, f"{profile_id}: steer list hits never-steer {sorted(overlap)}"
