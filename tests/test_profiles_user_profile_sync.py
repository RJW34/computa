"""Tests for user YAML profile example drift detection and syncing."""

from __future__ import annotations

from pathlib import Path

from abso.profiles.user_profile_sync import sync_user_profile_examples


def test_dry_run_detects_outdated_profile_and_missing_sibling_lane(tmp_path: Path) -> None:
    examples = tmp_path / "examples"
    user_dir = tmp_path / "user" / "profiles"
    backups = tmp_path / "user" / "profile-backups"
    examples.mkdir(parents=True)
    user_dir.mkdir(parents=True)

    (examples / "melee-unlocked-gsync-hdr.yaml").write_text(
        'profile_id: "melee-unlocked-gsync-hdr"\ntray_group: "melee-unlocked"\n# updated\n',
        encoding="utf-8",
    )
    (examples / "melee-unlocked-uncapped-hdr.yaml").write_text(
        'profile_id: "melee-unlocked-uncapped-hdr"\ntray_group: "melee-unlocked"\n',
        encoding="utf-8",
    )
    (examples / "other-game.yaml").write_text(
        'profile_id: "other-game"\ntray_group: "other-game"\n',
        encoding="utf-8",
    )

    # User has an older copy of gsync-hdr and a custom unrelated profile
    (user_dir / "melee-unlocked-gsync-hdr.yaml").write_text(
        'profile_id: "melee-unlocked-gsync-hdr"\ntray_group: "melee-unlocked"\n# old\n',
        encoding="utf-8",
    )
    (user_dir / "my-custom.yaml").write_text(
        'profile_id: "my-custom"\ntray_group: "my-custom"\n',
        encoding="utf-8",
    )

    result = sync_user_profile_examples(
        examples_dir=examples,
        user_profiles_dir=user_dir,
        backups_dir=backups,
        apply=False,
    )

    assert result["success"] is True
    assert result["dry_run"] is True
    assert result["outdated"] == ["melee-unlocked-gsync-hdr.yaml"]
    assert result["missing_siblings"] == ["melee-unlocked-uncapped-hdr.yaml"]
    assert result["skipped_uninstalled"] == ["other-game.yaml"]
    assert result["updated"] == []
    assert not (user_dir / "melee-unlocked-uncapped-hdr.yaml").exists()


def test_apply_backs_up_outdated_file_installs_sibling_and_preserves_custom(
    tmp_path: Path,
) -> None:
    examples = tmp_path / "examples"
    user_dir = tmp_path / "user" / "profiles"
    backups = tmp_path / "user" / "profile-backups"
    examples.mkdir(parents=True)
    user_dir.mkdir(parents=True)

    new_content = 'profile_id: "melee-unlocked-gsync-hdr"\ntray_group: "melee-unlocked"\n# new\n'
    sibling_content = 'profile_id: "melee-unlocked-uncapped-hdr"\ntray_group: "melee-unlocked"\n'
    old_content = 'profile_id: "melee-unlocked-gsync-hdr"\ntray_group: "melee-unlocked"\n# old\n'
    custom_content = 'profile_id: "my-custom"\n'

    (examples / "melee-unlocked-gsync-hdr.yaml").write_text(new_content, encoding="utf-8")
    (examples / "melee-unlocked-uncapped-hdr.yaml").write_text(sibling_content, encoding="utf-8")
    (user_dir / "melee-unlocked-gsync-hdr.yaml").write_text(old_content, encoding="utf-8")
    (user_dir / "my-custom.yaml").write_text(custom_content, encoding="utf-8")

    result = sync_user_profile_examples(
        examples_dir=examples,
        user_profiles_dir=user_dir,
        backups_dir=backups,
        apply=True,
    )

    assert result["success"] is True
    assert result["updated"] == ["melee-unlocked-gsync-hdr.yaml"]
    assert result["installed"] == ["melee-unlocked-uncapped-hdr.yaml"]
    assert len(result["backups"]) == 1
    assert Path(result["backups"][0]).read_text(encoding="utf-8") == old_content
    assert (user_dir / "melee-unlocked-gsync-hdr.yaml").read_text(encoding="utf-8") == new_content
    assert (user_dir / "melee-unlocked-uncapped-hdr.yaml").read_text(encoding="utf-8") == sibling_content
    assert (user_dir / "my-custom.yaml").read_text(encoding="utf-8") == custom_content

    # Re-running is idempotent
    second = sync_user_profile_examples(
        examples_dir=examples,
        user_profiles_dir=user_dir,
        backups_dir=backups,
        apply=False,
    )
    assert second["outdated"] == []
    assert second["missing_siblings"] == []
    assert len(second["up_to_date"]) == 2
