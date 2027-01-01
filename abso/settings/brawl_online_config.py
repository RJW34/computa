"""Brawl Online (Project+ netplay) Dolphin configuration handler.

Brawl Online is an Electron launcher that installs its own Dolphin under
``%APPDATA%\\Brawl Online\\netplay`` (portable layout: ``User\\Config`` sits
next to ``Dolphin.exe``). The Dolphin in it is mainline-derived, not
Ishiiruka: its binary (checked 2026-12-15, ``Dolphin.exe`` 5.0-12188) has
``RushFramePresentation``, ``SmoothEarlyPresentation``, ``ShaderCompilationMode``
and ``ImmediateXFBEnable`` and has none of ``TextureScalingType``, ``UseXFB``
or ``SimBumpEnabled``. So this handler manages only keys that build reads.

Differences from the Slippi handler it extends:

- ``GFX.ini`` does not exist until Dolphin has run once, so missing files are
  created holding only the managed keys; Dolphin fills in the rest.
- Dolphin rewrites both ini files when it closes, so apply and restore refuse
  while that ``Dolphin.exe`` runs instead of having the write silently lost.
  Other Dolphin installs (Slippi, a standalone copy) do not block anything.
- No game INI is touched. The bundled ``ID-Project+ Netplay Launcher.ini``
  already sets ``CPUThread = True`` and ``MMU = False``, and it lives under
  ``Sys\\``, which the launcher reinstalls on an update.
- ``EFBScale`` is not managed: internal resolution costs well under a
  millisecond on this GPU and is a visual choice, left to the player.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from abso.core import proc_actions
from abso.core.config_safety import find_ini_section_bounds, read_config_text
from abso.core.models import Issue
from abso.settings.dolphin import DolphinConfigHandler

logger = logging.getLogger(__name__)

DOLPHIN_EXECUTABLE = "dolphin.exe"


class BrawlOnlineConfigHandler(DolphinConfigHandler):
    """Dolphin.ini / GFX.ini targets for Brawl Online's bundled Dolphin."""

    APP_LABEL = "Brawl Online"

    GFX_KEY_MAP: dict[str, tuple[str, str]] = {
        "backend_multithreading": ("BackendMultithreading", "Settings"),
        "vsync": ("VSync", "Hardware"),
        "efb_access_enable": ("EFBAccessEnable", "Hacks"),
        "enable_gpu_texture_decoding": ("EnableGPUTextureDecoding", "Settings"),
        "shader_compilation_mode": ("ShaderCompilationMode", "Settings"),
        "borderless_fullscreen": ("BorderlessFullscreen", "Settings"),
    }

    DOLPHIN_KEY_MAP: dict[str, tuple[str, str]] = {
        "sync_gpu": ("SyncGPU", "Core"),
        "rush_frame_presentation": ("RushFramePresentation", "Core"),
        "smooth_early_presentation": ("SmoothEarlyPresentation", "Core"),
    }

    # Which value is right depends on the profile lane (sync mode), so the
    # lanes own the targets and this handler waives its audit rules.
    AUDIT_RULES: dict = {}
    UNAUDITED_KEYS: dict[str, str] = dict.fromkeys({**GFX_KEY_MAP, **DOLPHIN_KEY_MAP}, "Per-lane target set by the profile.")

    def _write_block_reason(self) -> str | None:
        """Say why the ini files cannot be written now, or None if they can."""
        snapshot = proc_actions.snapshot_running_processes()
        if snapshot is None:
            return "Could not read the process list to confirm Dolphin is closed; Brawl Online's config was not changed."
        paths = [
            proc_actions.get_process_image_path(pid)
            for pid, _parent, name in snapshot
            if name.lower() == DOLPHIN_EXECUTABLE
        ]
        if any(path and Path(path).is_relative_to(self.slippi_base) for path in paths):
            return (
                "Brawl Online's Dolphin is running. It rewrites Dolphin.ini and GFX.ini when it closes, "
                "so close Brawl Online first, then switch profiles. Config was not changed."
            )
        if None in paths:
            return (
                "A Dolphin is running and Windows would not say which one, so it could be Brawl Online's. "
                "Close it, then switch profiles. Config was not changed."
            )
        return None

    def preflight(self, settings: dict[str, Any]) -> dict[str, Any]:
        error = None if self.slippi_base.exists() else f"{self.APP_LABEL} not found"
        error = error or self._write_block_reason()
        return {"success": error is None, "error": error, "warnings": [], "notices": []}

    def apply(self, settings: dict[str, Any]) -> dict[str, Any]:
        if not self.slippi_base.exists():
            return {"success": False, "error": f"{self.APP_LABEL} not found"}
        reason = self._write_block_reason()
        if reason:
            return {"success": False, "error": reason, "changes": []}
        for path in (self.gfx_ini, self.dolphin_ini):
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("", encoding="utf-8")
        return super().apply(settings)

    def restore(self, data: dict[str, Any]) -> bool:
        if not data.get("slippi_installed"):
            return True
        reason = self._write_block_reason()
        if reason:
            logger.error("Brawl Online restore skipped: %s", reason)
            return False
        # A file that did not exist at backup time was created by apply();
        # restore only the managed keys, so leave an empty file to Dolphin.
        return super().restore(data)

    def backup(self) -> dict[str, Any]:
        data = super().backup()
        # A missing file is backed up as empty so restore removes the keys
        # apply() created instead of leaving them behind.
        for key in ("gfx_ini", "dolphin_ini"):
            if data[key] is None and data["slippi_installed"]:
                data[key] = ""
        return data

    def _game_ini_paths(self) -> list[Path]:
        return []

    def audit(self) -> list[Issue]:
        """Surface read-only Dolphin configuration gaps without mutating user choices."""
        issues: list[Issue] = []
        if not self.dolphin_ini.is_file():
            return issues
        try:
            content = read_config_text(self.dolphin_ini)
        except OSError:
            return issues

        lines = content.splitlines(keepends=True)
        bounds = find_ini_section_bounds(lines, "Core")
        backend: str | None = None
        if bounds is not None:
            pattern = re.compile(r"^\s*GFXBackend\s*=\s*(.*)$", re.IGNORECASE)
            for line in lines[bounds[0]:bounds[1]]:
                match = pattern.match(line)
                if match:
                    backend = match.group(1).strip()
                    break

        if not backend:
            issues.append(
                Issue(
                    title="Brawl Online Dolphin video backend is not explicitly set",
                    severity="info",
                    current_value="Default (unset in Dolphin.ini)",
                    optimal_value="Vulkan or D3D12",
                    explanation=(
                        "Brawl Online's Dolphin.ini has no explicit [Core] GFXBackend key. "
                        "If you launch legacy Dolphin instead of Emissary, pick Vulkan or "
                        "Direct3D 12 explicitly in Graphics > General rather than relying on "
                        "a fallback backend."
                    ),
                    category="game_config",
                )
            )

        return issues
