"""User bug reports: scrubbed diagnostics saved locally plus a GitHub Issues link.

Reports are no longer sent to a bundled Discord webhook. Instead, computa saves
a scrubbed diagnostic report to the local reports folder and builds a pre-filled
GitHub Issues URL against the release repository so the user can review and file
the issue directly.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import urllib.parse
from datetime import datetime
from pathlib import Path

from abso.__version__ import __version__
from abso.core.app_paths import app_data_dir, app_state_file
from abso.core.updater import DEFAULT_UPDATE_REPO, resolve_update_repo

logger = logging.getLogger(__name__)

_LOG_LINES = 400
_LOG_CHARS = 200_000
_ISSUE_TITLE_CHARS = 120
_ISSUE_BODY_CHARS = 1200


def github_issues_base_url() -> str:
    """Return the validated GitHub new-issue URL for the release repository."""
    try:
        repo = resolve_update_repo()
    except ValueError:
        repo = DEFAULT_UPDATE_REPO
    return f"https://github.com/{repo}/issues/new"


def scrub(text: str) -> str:
    """Remove the Windows user name, computer name and e-mail addresses."""
    # Any profile folder, however its separators are written or escaped.
    text = re.sub(r"(?i)([a-z]:[\\/]+Users[\\/]+)[^\\/\r\n\"']+", r"\1<user>", text)
    for name, label in (
        (os.environ.get("USERNAME", ""), "<user>"),
        (os.environ.get("COMPUTERNAME", ""), "<computer>"),
    ):
        # Very short names would blank out ordinary words.
        if len(name) >= 3:
            text = re.sub(rf"(?i)(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])", label, text)
    return re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "<email>", text)


def _hardware_lines() -> list[str]:
    from abso.core.detector import HardwareDetector
    from abso.utils.os_release import detect_os_release

    hardware = HardwareDetector().detect_all()
    release = detect_os_release()
    gpu = hardware.get("gpu") or {}
    cpu = hardware.get("cpu") or {}
    lines = [
        f"Windows: build {release.build}.{release.ubr}",
        f"GPU: {gpu.get('name', 'unknown')} (driver {gpu.get('driver_version', 'unknown')})",
        f"CPU: {cpu.get('name', 'unknown')}",
        f"RAM: {(hardware.get('ram') or {}).get('total_gb', 'unknown')} GB",
    ]
    for monitor in hardware.get("monitors") or []:
        lines.append(
            f"Display: {monitor.get('resolution')} @ {monitor.get('refresh_rate')} Hz, "
            f"VRR {monitor.get('vrr_type') or monitor.get('vrr_supported')}"
            f"{', primary' if monitor.get('is_primary') else ''}"
        )
    return lines


def build_report() -> str:
    """Everything collected besides the user's message, already scrubbed."""
    lines = [f"computa {__version__}", f"Created: {datetime.now().isoformat(timespec='seconds')}"]
    try:
        lines += _hardware_lines()
    except Exception as e:  # a PC we cannot inspect is exactly what we want to hear about
        lines.append(f"Hardware detection failed: {e}")

    try:
        state = json.loads(app_state_file().read_text(encoding="utf-8-sig"))
        lines.append(f"Active profile: {state.get('current_profile') or 'none'}")
    except (OSError, ValueError):
        lines.append("Active profile: unknown")

    log_path = Path(tempfile.gettempdir()) / "abso_tray.log"
    try:
        if log_path.is_symlink() or not log_path.is_file():
            log = ["(no tray log)"]
        else:
            log = log_path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError:
        log = ["(no tray log)"]
    errors = [line for line in log if "[ERROR]" in line][-5:]
    lines += ["", "Recent errors:", *(errors or ["(none)"])]
    lines += ["", f"Tray log (last {_LOG_LINES} lines):", "\n".join(log[-_LOG_LINES:])[-_LOG_CHARS:]]
    return scrub("\n".join(lines))


def build_issue_url(scrubbed_message: str, report: str, saved_filename: str) -> str:
    """Build a pre-filled, scrubbed GitHub Issues URL within browser URL limits."""
    first_line = next(
        (line.strip() for line in scrubbed_message.splitlines() if line.strip()),
        "Bug report",
    )
    title = f"[Bug] {first_line}"[:_ISSUE_TITLE_CHARS]
    summary_lines = [
        line
        for line in report.splitlines()
        if line.startswith(("computa ", "Windows:", "GPU:", "CPU:", "RAM:", "Display:", "Active profile:"))
    ]
    body_parts = [
        "### What went wrong",
        scrubbed_message,
        "",
        "### System summary",
        "\n".join(summary_lines) or f"computa {__version__}",
        "",
        f"Full scrubbed report saved locally as `{saved_filename}` (attach if helpful).",
    ]
    body = scrub("\n".join(body_parts))[:_ISSUE_BODY_CHARS]
    query = urllib.parse.urlencode({"title": title, "body": body})
    return f"{github_issues_base_url()}?{query}"


def send_feedback(message: str) -> dict[str, object]:
    """Save a scrubbed diagnostic report and return a pre-filled GitHub Issues URL.

    Returns:
        ``{"sent": False, "mode": "github_issues", "issue_url": ..., "saved_to": ..., "reason": ...}``.
    """
    scrubbed_message = scrub(message)
    report = build_report()

    folder = app_data_dir(create=True) / "reports"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = folder / f"report-{stamp}.txt"
    suffix = 1
    while path.exists():
        path = folder / f"report-{stamp}-{suffix}.txt"
        suffix += 1
    path.write_text(f"{scrubbed_message}\n\n{report}\n", encoding="utf-8")

    issue_url = build_issue_url(scrubbed_message, report, path.name)
    return {
        "sent": False,
        "mode": "github_issues",
        "issue_url": issue_url,
        "saved_to": str(path),
        "reason": "Open the GitHub Issues link to submit your report.",
    }
