"""Read-only Counter-Strike 2 (Source 2) configuration audit handler.

Counter-Strike 2 rewrites ``cs2_video.txt`` and ``cs2_machine_convars.vcfg`` on
exit under per-account Steam ``userdata\\<account>\\730\\local\\cfg`` folders,
so ABSO intentionally stays ``system_only`` for CS2 profiles and never mutates
these files.

This audit-only handler inspects those files read-only to surface high-impact
in-game configuration pitfalls:
- Heavy GPU video settings at 1440p+ (4x+ MSAA, High AO, High Particles,
  High Shaders, Quality HDR rendering) while keeping High Shadows out of the
  penalty list because player shadows have competitive visibility value.
- Disabled NVIDIA Reflex (``setting.r_low_latency == 0``).
- Cross-account drift when multiple Steam accounts exist on the same machine
  (e.g., Reflex On on one account vs On + Boost on another).
- Legacy CS:GO network ``rate`` below CS2's 1,000,000 ceiling or extra tick
  buffering (``cl_net_buffer_ticks > 0``).
"""

from __future__ import annotations

import logging
import re
import winreg
from pathlib import Path
from typing import Any

from abso.core.models import Issue
from abso.settings.base import SettingsHandler

logger = logging.getLogger(__name__)

_KV_RE = re.compile(r'^\s*"([^"]+)"\s+"([^"]*)"\s*$')
_CS2_MAX_RATE = 1_000_000
_REFLEX_LABELS = {"0": "Disabled", "1": "Enabled", "2": "Enabled + Boost"}


def _default_steam_userdata_dir() -> Path | None:
    """Resolve ``<SteamPath>/userdata`` from HKCU\\Software\\Valve\\Steam."""
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Valve\Steam",
            0,
            winreg.KEY_READ,
        ) as key:
            raw_path, _ = winreg.QueryValueEx(key, "SteamPath")
            steam_path = Path(str(raw_path))
            userdata = steam_path / "userdata"
            if userdata.is_dir():
                return userdata
    except OSError as exc:
        logger.debug("Steam userdata path lookup failed: %s", exc)
    return None


def _parse_kv_file(path: Path) -> dict[str, str]:
    """Parse Source 2 quoted key-value config files (video.cfg / .vcfg)."""
    values: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        logger.debug("Failed to read %s: %s", path, exc)
        return values

    for line in text.splitlines():
        match = _KV_RE.match(line)
        if match:
            values[match.group(1)] = match.group(2)
    return values


def _as_int(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        return int(value.strip())
    except ValueError:
        return None


class CS2ConfigAuditHandler(SettingsHandler):
    """Audit-only inspection of Steam userdata CS2 video and network configs."""

    def __init__(self, userdata_dir: Path | None = None) -> None:
        self._userdata_dir = userdata_dir

    def _resolve_userdata_dir(self) -> Path | None:
        if self._userdata_dir is not None:
            return self._userdata_dir if self._userdata_dir.is_dir() else None
        return _default_steam_userdata_dir()

    def detect(self) -> dict[str, Any]:
        """Inspect CS2 video and machine convar files across Steam accounts."""
        userdata = self._resolve_userdata_dir()
        if userdata is None:
            return {"steam_found": False, "accounts": []}

        accounts: list[dict[str, Any]] = []
        try:
            subdirs = sorted(p for p in userdata.iterdir() if p.is_dir())
        except OSError as exc:
            logger.debug("Could not list Steam userdata %s: %s", userdata, exc)
            return {"steam_found": True, "accounts": []}

        for account_dir in subdirs:
            cfg_dir = account_dir / "730" / "local" / "cfg"
            if not cfg_dir.is_dir():
                continue
            video_path = cfg_dir / "cs2_video.txt"
            convars_path = cfg_dir / "cs2_machine_convars.vcfg"
            if not video_path.is_file() and not convars_path.is_file():
                continue

            video = _parse_kv_file(video_path) if video_path.is_file() else {}
            all_convars = _parse_kv_file(convars_path) if convars_path.is_file() else {}
            convars = {
                k: all_convars[k]
                for k in ("fps_max", "rate", "cl_net_buffer_ticks")
                if k in all_convars
            }
            accounts.append(
                {
                    "account_id": account_dir.name,
                    "video_path": str(video_path) if video_path.is_file() else None,
                    "video": video,
                    "convars": convars,
                }
            )

        return {"steam_found": True, "accounts": accounts}

    def audit(self) -> list[Issue]:
        """Audit detected CS2 account configs for GPU load, Reflex, drift, and net convars."""
        issues: list[Issue] = []
        current = self.detect()
        accounts: list[dict[str, Any]] = current.get("accounts") or []
        if not accounts:
            return issues

        reflex_by_account: dict[str, str] = {}

        for account in accounts:
            account_id = str(account.get("account_id") or "unknown")
            video: dict[str, str] = account.get("video") or {}
            convars: dict[str, str] = account.get("convars") or {}

            # 1. Heavy GPU video settings (intentionally excludes High Shadows)
            heavy: list[str] = []
            res_w = _as_int(video.get("setting.defaultres"))
            res_h = _as_int(video.get("setting.defaultresheight"))
            msaa = _as_int(video.get("setting.msaa_samples"))
            ao = _as_int(video.get("setting.videocfg_ao_detail"))
            particles = _as_int(video.get("setting.videocfg_particle_detail"))
            shaders = _as_int(video.get("setting.shaderquality"))
            hdr_detail = _as_int(video.get("setting.videocfg_hdr_detail"))

            if msaa is not None and msaa >= 4:
                heavy.append(f"{msaa}x MSAA")
            if ao is not None and ao >= 3:  # 0 disabled, 2 medium, 3 high
                heavy.append("High Ambient Occlusion")
            if particles is not None and particles >= 2:
                heavy.append("High Particle Detail")
            if shaders is not None and shaders >= 1:
                heavy.append("High Shader Detail")
            if hdr_detail == -1:
                heavy.append("HDR Quality mode")

            if heavy:
                is_high_res = (res_h is not None and res_h >= 1440) or (
                    res_w is not None and res_w >= 2560
                )
                severity = (
                    "warning"
                    if (msaa is not None and msaa >= 4 and is_high_res) or len(heavy) >= 3
                    else "info"
                )
                res_label = f"{res_w}x{res_h}" if res_w and res_h else "current resolution"
                issues.append(
                    Issue(
                        title=f"CS2 heavy GPU video settings (Steam account {account_id})",
                        severity=severity,
                        current_value=f"{res_label}: " + ", ".join(heavy),
                        optimal_value=(
                            "CMAA2 or 2x MSAA, AO Disabled/Medium, Low Particles & Shaders, "
                            "HDR Performance (keep High Shadows for visibility)"
                        ),
                        explanation=(
                            "Heavy MSAA, Ambient Occlusion, Particle, and Shader settings at "
                            "high resolution can GPU-bind frame times in smokes and heavy maps "
                            "and raise input latency. ABSO does not edit cs2_video.txt; adjust "
                            "these manually in CS2 > Settings > Video > Advanced Video."
                        ),
                        category="game_config",
                    )
                )

            # 2. Disabled NVIDIA Reflex
            raw_reflex = video.get("setting.r_low_latency")
            if raw_reflex is not None:
                reflex_val = raw_reflex.strip()
                reflex_by_account[account_id] = reflex_val
                if reflex_val == "0":
                    issues.append(
                        Issue(
                            title=f"CS2 NVIDIA Reflex is disabled (Steam account {account_id})",
                            severity="warning",
                            current_value="Disabled (setting.r_low_latency=0)",
                            optimal_value="Enabled (1) or Enabled + Boost (2)",
                            explanation=(
                                "Enabling NVIDIA Reflex in CS2 reduces render queue latency and "
                                "works with G-SYNC + V-Sync to pace frames below refresh."
                            ),
                            category="game_config",
                        )
                    )

            # 3. Network convars (rate / cl_net_buffer_ticks)
            rate = _as_int(convars.get("rate"))
            if rate is not None and 0 < rate < _CS2_MAX_RATE:
                issues.append(
                    Issue(
                        title=f"CS2 network rate below maximum (Steam account {account_id})",
                        severity="info",
                        current_value=f"rate {rate}",
                        optimal_value=f"rate {_CS2_MAX_RATE}",
                        explanation=(
                            "CS2 supports up to rate 1000000 (Unrestricted bandwidth); values "
                            "like 786432 are carried over from CS:GO."
                        ),
                        category="game_config",
                    )
                )

            buffer_ticks = _as_int(convars.get("cl_net_buffer_ticks"))
            if buffer_ticks is not None and buffer_ticks > 0:
                issues.append(
                    Issue(
                        title=f"CS2 extra packet buffering enabled (Steam account {account_id})",
                        severity="info",
                        current_value=f"cl_net_buffer_ticks {buffer_ticks}",
                        optimal_value="cl_net_buffer_ticks 0 (unless mitigating packet loss)",
                        explanation=(
                            "Non-zero cl_net_buffer_ticks adds extra server-update buffering "
                            "latency. Keep at 0 on stable connections."
                        ),
                        category="game_config",
                    )
                )

        # 4. Cross-account Reflex drift when multiple Steam accounts exist
        if len(reflex_by_account) > 1 and len(set(reflex_by_account.values())) > 1:
            summary = ", ".join(
                f"{acct}={_REFLEX_LABELS.get(val, val)}"
                for acct, val in sorted(reflex_by_account.items())
            )
            issues.append(
                Issue(
                    title="CS2 NVIDIA Reflex setting differs across Steam accounts",
                    severity="info",
                    current_value=summary,
                    optimal_value="Consistent Reflex mode across accounts (Enabled or Enabled + Boost)",
                    explanation=(
                        "CS2 stores cs2_video.txt separately per Steam userdata account, so "
                        "switching accounts can silently change Reflex behavior and latency."
                    ),
                    category="game_config",
                )
            )

        return issues

    def apply(self, settings: dict[str, Any]) -> dict[str, Any]:
        """Audit-only: ABSO stays system_only for CS2 and never writes cs2_video.txt."""
        return {
            "success": False,
            "error": (
                "CS2ConfigAuditHandler is audit-only; ABSO does not write CS2's "
                "Steam userdata configs. Adjust CS2 video settings in-game."
            ),
            "requires_reboot": False,
        }

    def backup(self) -> dict[str, Any]:
        """Detect-only handler: capture state for reference, nothing to restore."""
        return self.detect()

    def restore(self, data: dict[str, Any]) -> bool:
        """No-op: this handler never mutated anything."""
        return True

    @property
    def restore_guarantee(self) -> str:
        return "none"
