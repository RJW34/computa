"""Tests for DolphinConfigHandler."""

from __future__ import annotations

from pathlib import Path

from abso.settings.dolphin import DolphinConfigHandler


def _write_file(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _prepare_slippi_config(tmp_path: Path) -> tuple[Path, Path]:
    config_dir = tmp_path / "Slippi Launcher" / "netplay" / "User" / "Config"
    gfx_ini = config_dir / "GFX.ini"
    dolphin_ini = config_dir / "Dolphin.ini"

    _write_file(
        gfx_ini,
        "\n".join(
            [
                "[Settings]",
                "EFBScale = 2",
                "BackendMultithreading = True",
                "",
                "[Enhancements]",
                "TextureScalingFactor = 2",
                "UseScalingFilter = True",
                "UseDePosterize = True",
                "",
                "[Hardware]",
                "VSync = False",
                "",
            ]
        ),
    )
    _write_file(
        dolphin_ini,
        "\n".join(
            [
                "[Core]",
                "TimingVariance = 40",
                "RushFramePresentation = True",
                "SmoothEarlyPresentation = False",
                "SyncGPU = False",
                "",
            ]
        ),
    )
    return gfx_ini, dolphin_ini


def test_apply_only_updates_explicit_dolphin_keys(tmp_path: Path, monkeypatch) -> None:
    _prepare_slippi_config(tmp_path)
    monkeypatch.setenv("APPDATA", str(tmp_path))

    handler = DolphinConfigHandler()
    result = handler.apply({"timing_variance": "8"})

    assert result["success"] is True
    content = handler.dolphin_ini.read_text(encoding="utf-8")
    assert "TimingVariance = 8" in content
    # Not explicitly requested: should remain unchanged.
    assert "RushFramePresentation = True" in content
    assert "SmoothEarlyPresentation = False" in content


def test_apply_can_set_dolphin_vsync(tmp_path: Path, monkeypatch) -> None:
    _prepare_slippi_config(tmp_path)
    monkeypatch.setenv("APPDATA", str(tmp_path))

    handler = DolphinConfigHandler()
    result = handler.apply({"vsync": "True"})

    assert result["success"] is True
    content = handler.gfx_ini.read_text(encoding="utf-8")
    assert "VSync = True" in content


def test_managed_dolphin_core_keys_are_ones_dolphin_actually_reads() -> None:
    """Key names come from Dolphin's source, not from option labels.

    The handler used to write ReduceTimingDispersion (exists in no build),
    ImmediateXFBEnable under Dolphin.ini [Core] (mainline keeps it in GFX.ini
    [Hacks]; Ishiiruka has no such key), and RushPresentation /
    SmoothPresentation (really RushFramePresentation /
    SmoothEarlyPresentation). All four were inert on every build while the
    profiles described two of them as latency settings.
    """
    core_keys = {ini_key for ini_key, _section in DolphinConfigHandler.DOLPHIN_KEY_MAP.values()}

    assert core_keys == {
        "CPUThread",
        "SyncGPU",
        "TimingVariance",
        "TimeStretching",
        "SmoothEarlyPresentation",
    }


def test_slippi_profiles_never_touch_rush_frame_presentation(
    tmp_path: Path, monkeypatch
) -> None:
    """A user's own choice of the mainline latency option must survive an apply."""
    from abso.profiles.slippi_melee import SlippiMeleeProfile

    _prepare_slippi_config(tmp_path)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    handler = DolphinConfigHandler()

    result = handler.apply(SlippiMeleeProfile().get_settings("DolphinConfigHandler"))

    assert result["success"] is True
    content = handler.dolphin_ini.read_text(encoding="utf-8")
    assert "RushFramePresentation = True" in content
    for removed in ("ReduceTimingDispersion", "ImmediateXFBEnable", "RushPresentation", "SmoothPresentation"):
        assert f"{removed} =" not in content, removed


def test_every_managed_key_is_audited_or_explicitly_waived() -> None:
    """No managed key may silently skip audit.

    The smooth-presentation key changed in a live config while `abso audit`
    reported clean, because the old hand-written audit() simply did not look at
    it. Adding a key map entry must now force an audit decision.
    """
    managed = set(DolphinConfigHandler.GFX_KEY_MAP) | set(
        DolphinConfigHandler.DOLPHIN_KEY_MAP
    )
    covered = set(DolphinConfigHandler.AUDIT_RULES) | set(
        DolphinConfigHandler.UNAUDITED_KEYS
    )

    assert managed - covered == set(), (
        "Managed Dolphin keys with no audit decision. Add an AUDIT_RULES entry, "
        "or add to UNAUDITED_KEYS with a reason."
    )
    assert covered - managed == set(), "Audit decision for a key that is not managed"
    assert not (
        set(DolphinConfigHandler.AUDIT_RULES)
        & set(DolphinConfigHandler.UNAUDITED_KEYS)
    ), "A key cannot be both audited and waived"


def test_audit_flags_smooth_presentation_enabled(tmp_path: Path, monkeypatch) -> None:
    """The exact live drift that motivated the table-driven audit."""
    _prepare_slippi_config(tmp_path)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    dolphin_ini = tmp_path / "Slippi Launcher" / "netplay" / "User" / "Config" / "Dolphin.ini"
    dolphin_ini.write_text(
        dolphin_ini.read_text(encoding="utf-8").replace(
            "SmoothEarlyPresentation = False", "SmoothEarlyPresentation = True"
        ),
        encoding="utf-8",
    )

    issues = DolphinConfigHandler().audit()

    flagged = {i.title: i for i in issues}
    match = [i for i in issues if "SmoothEarlyPresentation" in i.title]
    assert len(match) == 1
    assert match[0].current_value == "True"
    assert match[0].optimal_value == "False"
    assert match[0].category == "dolphin"
    assert flagged


def test_audit_ignores_profile_dependent_and_absent_keys(
    tmp_path: Path, monkeypatch
) -> None:
    """VSync differs per profile and absent keys are not misconfiguration."""
    _prepare_slippi_config(tmp_path)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    gfx_ini = tmp_path / "Slippi Launcher" / "netplay" / "User" / "Config" / "GFX.ini"
    gfx_ini.write_text(
        gfx_ini.read_text(encoding="utf-8").replace("VSync = False", "VSync = True"),
        encoding="utf-8",
    )

    flagged = {i.title for i in DolphinConfigHandler().audit()}

    # console-parity legitimately wants VSync on.
    assert not any("VSync" in t for t in flagged)
    # Absent from the fixture entirely - apply() inserts it, not an issue.
    assert not any("BorderlessFullscreen" in t for t in flagged)


def test_detect_reports_ishiiruka_lineage(tmp_path: Path, monkeypatch) -> None:
    """Ishiiruka-exclusive GFX keys gate the mainline-only Rush guidance."""
    _prepare_slippi_config(tmp_path)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    gfx_ini = tmp_path / "Slippi Launcher" / "netplay" / "User" / "Config" / "GFX.ini"

    assert DolphinConfigHandler().detect()["build_lineage"] == "mainline"

    gfx_ini.write_text(
        gfx_ini.read_text(encoding="utf-8") + "\nPredictiveFifo = False\n",
        encoding="utf-8",
    )
    assert DolphinConfigHandler().detect()["build_lineage"] == "ishiiruka"


def test_apply_inserts_missing_key_when_absent(tmp_path: Path, monkeypatch) -> None:
    config_dir = tmp_path / "Slippi Launcher" / "netplay" / "User" / "Config"
    gfx_ini = config_dir / "GFX.ini"
    dolphin_ini = config_dir / "Dolphin.ini"
    _write_file(gfx_ini, "[Settings]\nEFBScale = 1\n")
    _write_file(dolphin_ini, "[Core]\nSyncGPU = False\n")

    monkeypatch.setenv("APPDATA", str(tmp_path))
    handler = DolphinConfigHandler()
    result = handler.apply({"vsync": "True"})

    assert result["success"] is True
    content = handler.gfx_ini.read_text(encoding="utf-8")
    assert "[Hardware]" in content
    assert "VSync = True" in content


def test_restore_preserves_renderer_and_other_unmanaged_slippi_choices(
    tmp_path: Path, monkeypatch
) -> None:
    _prepare_slippi_config(tmp_path)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    handler = DolphinConfigHandler()
    backup = handler.backup()

    handler.gfx_ini.write_text(
        "[Settings]\n"
        "EFBScale = 4\n"
        "BackendMultithreading = True\n"
        "BorderlessFullscreen = True\n"
        "UserShaderChoice = current\n"
        "\n"
        "[Hardware]\n"
        "VSync = True\n"
        "\n"
        "[Enhancements]\n"
        "TextureScalingFactor = 3\n"
        "UseScalingFilter = False\n"
        "UseDePosterize = False\n",
        encoding="utf-8",
    )
    handler.dolphin_ini.write_text(
        "[Core]\n"
        "GFXBackend = DX11\n"
        "DefaultISO = C:/current/melee.iso\n"
        "SIDevice0 = 12\n"
        "RushFramePresentation = False\n"
        "SmoothEarlyPresentation = True\n"
        "SyncGPU = True\n"
        "TimingVariance = 99\n"
        "TimeStretching = True\n"
        "\n"
        "[DSP]\n"
        "Backend = WASAPI\n",
        encoding="utf-8",
    )

    assert handler.restore(backup) is True

    restored_gfx = handler.gfx_ini.read_text(encoding="utf-8")
    restored_dolphin = handler.dolphin_ini.read_text(encoding="utf-8")
    assert "EFBScale = 2" in restored_gfx
    assert "UserShaderChoice = current" in restored_gfx
    # Missing in the backup fixture, so the handler-owned live key is removed.
    assert "BorderlessFullscreen" not in restored_gfx
    assert "GFXBackend = DX11" in restored_dolphin
    assert "DefaultISO = C:/current/melee.iso" in restored_dolphin
    assert "SIDevice0 = 12" in restored_dolphin
    assert "Backend = WASAPI" in restored_dolphin
    # Managed: back to the value held in the backup.
    assert "SmoothEarlyPresentation = False" in restored_dolphin
    assert "TimingVariance = 40" in restored_dolphin
    # Not managed: the user's live choice is left as it is.
    assert "RushFramePresentation = False" in restored_dolphin


def test_restore_does_not_recreate_missing_dolphin_files(
    tmp_path: Path, monkeypatch
) -> None:
    _prepare_slippi_config(tmp_path)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    handler = DolphinConfigHandler()
    backup = handler.backup()
    handler.gfx_ini.unlink()
    handler.dolphin_ini.unlink()

    assert handler.restore(backup) is True
    assert not handler.gfx_ini.exists()
    assert not handler.dolphin_ini.exists()


def test_texture_scaling_factor_target_is_within_ishiiruka_range() -> None:
    """Ishiiruka's TextureScalingFactor range is 2-5; 1 is silently clamped.

    Regression: the handler used to target "1". Dolphin rewrote it to 2 on
    every launch, so the audit reported a permanent false mismatch and ABSO
    re-wrote the invalid value on every apply.
    """
    rule = DolphinConfigHandler.AUDIT_RULES["texture_scaling_factor"]
    assert 2 <= int(rule.expected) <= 5


def test_texture_scaling_type_is_managed_and_disabled() -> None:
    """TextureScalingType is the switch that actually enables upscaling."""
    assert "texture_scaling_type" in DolphinConfigHandler.GFX_KEY_MAP
    assert DolphinConfigHandler.GFX_KEY_MAP["texture_scaling_type"] == (
        "TextureScalingType",
        "Enhancements",
    )
    assert DolphinConfigHandler.AUDIT_RULES["texture_scaling_type"].expected == "0"


def test_game_overrides_are_fixed_verified_and_restored(tmp_path: Path, monkeypatch) -> None:
    _prepare_slippi_config(tmp_path)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    handler = DolphinConfigHandler()
    game = handler._game_ini_paths()[0]
    _write_file(game, "[Gecko]\n$My code\n[Core]\nCPUThread = False\nSyncGPU = True\n")
    settings = {"cpu_thread": "True", "sync_gpu": "False", "game_cpu_thread": "True", "game_sync_gpu": "False"}
    backup = handler.backup()

    assert handler.verify_active(settings)["all_active"] is False
    assert handler.apply(settings)["success"] is True
    assert handler.verify_active(settings)["all_active"] is True
    assert "CPUThread = True" in game.read_text()
    assert "SyncGPU = False" in game.read_text()
    game.write_text(game.read_text() + "UserSetting = preserved\n")
    assert handler.restore(backup) is True
    content = game.read_text()
    assert "CPUThread = False" in content and "SyncGPU = True" in content
    assert "$My code" in content and "UserSetting = preserved" in content


def test_missing_game_override_is_not_created(tmp_path: Path, monkeypatch) -> None:
    _prepare_slippi_config(tmp_path)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    handler = DolphinConfigHandler()
    assert handler.apply({"game_cpu_thread": "True", "game_sync_gpu": "False"})["success"]
    assert not any(path.exists() for path in handler._game_ini_paths())
