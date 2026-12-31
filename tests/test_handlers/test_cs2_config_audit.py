"""Tests for read-only CS2ConfigAuditHandler."""

from __future__ import annotations

from pathlib import Path

from abso.settings.cs2_config_audit import CS2ConfigAuditHandler


def _write_account(
    userdata: Path,
    account_id: str,
    *,
    video_lines: list[str] | None = None,
    convar_lines: list[str] | None = None,
) -> Path:
    cfg = userdata / account_id / "730" / "local" / "cfg"
    cfg.mkdir(parents=True, exist_ok=True)
    if video_lines is not None:
        (cfg / "cs2_video.txt").write_text(
            '"video.cfg"\n{\n' + "\n".join(video_lines) + "\n}\n",
            encoding="utf-8",
        )
    if convar_lines is not None:
        (cfg / "cs2_machine_convars.vcfg").write_text(
            '"config"\n{\n\t"convars"\n\t{\n' + "\n".join(convar_lines) + "\n\t}\n}\n",
            encoding="utf-8",
        )
    return cfg


def test_audit_flags_heavy_1440p_gpu_settings_legacy_rate_and_cross_account_drift(
    tmp_path: Path,
) -> None:
    _write_account(
        tmp_path,
        "198232641",
        video_lines=[
            '\t"setting.defaultres"\t\t"2560"',
            '\t"setting.defaultresheight"\t\t"1440"',
            '\t"setting.msaa_samples"\t\t"4"',
            '\t"setting.videocfg_ao_detail"\t\t"2"',
            '\t"setting.videocfg_particle_detail"\t\t"2"',
            '\t"setting.shaderquality"\t\t"1"',
            '\t"setting.videocfg_hdr_detail"\t\t"-1"',
            '\t"setting.videocfg_shadow_quality"\t\t"2"',
            '\t"setting.r_low_latency"\t\t"1"',
        ],
        convar_lines=[
            '\t\t"rate"\t\t"786432"',
            '\t\t"cl_net_buffer_ticks"\t\t"0"',
        ],
    )
    _write_account(
        tmp_path,
        "200121194",
        video_lines=[
            '\t"setting.defaultres"\t\t"2560"',
            '\t"setting.defaultresheight"\t\t"1440"',
            '\t"setting.msaa_samples"\t\t"2"',
            '\t"setting.videocfg_ao_detail"\t\t"0"',
            '\t"setting.videocfg_particle_detail"\t\t"0"',
            '\t"setting.shaderquality"\t\t"0"',
            '\t"setting.videocfg_hdr_detail"\t\t"3"',
            '\t"setting.r_low_latency"\t\t"2"',
        ],
        convar_lines=[
            '\t\t"rate"\t\t"1000000"',
            '\t\t"cl_net_buffer_ticks"\t\t"1"',
        ],
    )

    issues = CS2ConfigAuditHandler(userdata_dir=tmp_path).audit()

    gpu_issues = [i for i in issues if "heavy gpu" in i.title.lower()]
    assert len(gpu_issues) == 1
    assert gpu_issues[0].severity == "warning"
    assert "4x MSAA" in str(gpu_issues[0].current_value)
    assert "High Ambient Occlusion" in str(gpu_issues[0].current_value)
    assert "Shadow" not in str(gpu_issues[0].current_value)

    drift_issues = [i for i in issues if "differs across steam accounts" in i.title.lower()]
    assert len(drift_issues) == 1
    assert "198232641=Enabled" in str(drift_issues[0].current_value)
    assert "200121194=Enabled + Boost" in str(drift_issues[0].current_value)

    assert any("rate" in i.title.lower() and "198232641" in i.title for i in issues)
    assert any("packet buffering" in i.title.lower() and "200121194" in i.title for i in issues)


def test_audit_flags_disabled_reflex_and_stays_quiet_when_optimal(tmp_path: Path) -> None:
    _write_account(
        tmp_path,
        "1001",
        video_lines=[
            '\t"setting.defaultres"\t\t"2560"',
            '\t"setting.defaultresheight"\t\t"1440"',
            '\t"setting.msaa_samples"\t\t"2"',
            '\t"setting.videocfg_ao_detail"\t\t"0"',
            '\t"setting.videocfg_particle_detail"\t\t"0"',
            '\t"setting.shaderquality"\t\t"0"',
            '\t"setting.videocfg_hdr_detail"\t\t"3"',
            '\t"setting.r_low_latency"\t\t"0"',
        ],
        convar_lines=[
            '\t\t"rate"\t\t"1000000"',
            '\t\t"cl_net_buffer_ticks"\t\t"0"',
        ],
    )

    issues = CS2ConfigAuditHandler(userdata_dir=tmp_path).audit()
    assert len(issues) == 1
    assert issues[0].severity == "warning"
    assert "reflex is disabled" in issues[0].title.lower()


def test_handler_is_strictly_read_only(tmp_path: Path) -> None:
    handler = CS2ConfigAuditHandler(userdata_dir=tmp_path / "missing")
    assert handler.detect() == {"steam_found": False, "accounts": []}
    assert handler.audit() == []
    assert handler.apply({})["success"] is False
    assert handler.restore({}) is True
    assert handler.restore_guarantee == "none"
