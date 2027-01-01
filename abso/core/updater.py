"""Auto-update checker, SHA-256 verifier, and silent upgrade handoff.

Designed for two safe modes:
1. ``computa update --auto --stage --json`` (invoked asynchronously by the tray
   shortly after it starts and then hourly while no game is running):
   - Does nothing if it checked within the last ``AUTO_CHECK_INTERVAL``
     (``update-state.json``). Not tied to Windows boots: with Fast Startup a
     "Shut down" is not a new boot, so a once-per-boot check can go weeks.
   - Queries GitHub Releases ``/releases/latest`` over HTTPS.
   - Requires ``computa-setup.exe``, ``SHA256SUMS.txt``, and
     ``SHA256SUMS.txt.sig`` on trusted GitHub release hosts, verifies the
     Ed25519 signature on ``SHA256SUMS.txt`` against the embedded release
     public key before parsing hashes or downloading the installer, and
     verifies the installer's SHA-256 digest via ``hmac.compare_digest``
     before returning ``ready_to_install``.
   - Never launches an unverified installer; never overwrites a developer source
     checkout automatically.
2. ``computa update [--check] [--yes] [--json]`` (interactive/CLI invocation):
   - Lets users check or trigger a verified upgrade explicitly on demand.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import logging
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from abso.__version__ import __version__
from abso.core.app_paths import app_data_dir, app_install_dir

logger = logging.getLogger(__name__)

DEFAULT_UPDATE_REPO = "RJW34/computa"
UPDATE_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
INSTALLER_ASSET_NAME = "computa-setup.exe"
CHECKSUMS_ASSET_NAME = "SHA256SUMS.txt"
CHECKSUMS_SIG_ASSET_NAME = "SHA256SUMS.txt.sig"
UPDATE_STATE_FILENAME = "update-state.json"
AUTO_CHECK_INTERVAL = timedelta(hours=6)

# Release signing Ed25519 public key (64 lowercase hex chars = 32 bytes).
# Maintainer setup: generate the private key OUTSIDE the git repo via
# `python scripts/sign_release.py keygen --out <path>` and paste the printed
# public key hex here before cutting the signed release. While empty, the
# auto-updater fails closed and refuses to stage or download installers.
UPDATE_SIGNING_PUBLIC_KEY_HEX: str = ""

TRUSTED_DOWNLOAD_HOSTS = frozenset(
    {
        "github.com",
        "api.github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
        "github-releases.githubusercontent.com",
    }
)
MAX_INSTALLER_BYTES = 250 * 1024 * 1024  # 250 MiB hard cap
MAX_CHECKSUMS_BYTES = 512 * 1024  # 512 KiB hard cap
MAX_CHECKSUMS_SIG_BYTES = 4 * 1024  # 4 KiB hard cap
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_ED25519_PUBKEY_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_ED25519_SIG_HEX_RE = re.compile(r"^[0-9a-fA-F]{128}$")


def version_sort_key(version: str) -> tuple[int, ...]:
    """Turn '1.2.3' (or 'v1.2.3-beta1') into a comparable numeric tuple."""
    core = version.strip().lstrip("vV").split("+", 1)[0].split("-", 1)[0]
    parts: list[int] = []
    for chunk in core.split("."):
        match = re.match(r"^(\d+)", chunk.strip())
        parts.append(int(match.group(1)) if match else 0)
    return tuple(parts)


def is_newer_version(candidate: str, current: str) -> bool:
    """Return True if *candidate* is strictly newer than *current* (semver-aware)."""
    cand_key = version_sort_key(candidate)
    curr_key = version_sort_key(current)
    if cand_key != curr_key:
        return cand_key > curr_key
    cand_pre = "-" in candidate.split("+", 1)[0]
    curr_pre = "-" in current.split("+", 1)[0]
    return curr_pre and not cand_pre


_REAL_URLOPEN = urllib.request.urlopen


class _TrustedRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Validate every HTTP redirect target against TRUSTED_DOWNLOAD_HOSTS before connecting."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not is_trusted_download_url(str(newurl)):
            raise ValueError(f"Refusing untrusted redirect URL: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_TRUSTED_OPENER = urllib.request.build_opener(_TrustedRedirectHandler())


def _open_trusted_url(request: urllib.request.Request, *, timeout: float) -> Any:
    """Open *request* with pre-connect redirect validation unless urlopen is patched in tests."""
    if urllib.request.urlopen is _REAL_URLOPEN:
        return _TRUSTED_OPENER.open(request, timeout=timeout)
    return urllib.request.urlopen(request, timeout=timeout)


def resolve_update_repo(repo_override: str | None = None) -> str:
    """Validate and return the GitHub ``owner/repo`` target.

    Installed/frozen runtimes ignore the ``ABSO_UPDATE_REPO`` environment
    variable so an unprivileged process cannot redirect the elevated auto-updater
    to an attacker-controlled GitHub repository via ``HKCU\\Environment``.
    """
    if repo_override is not None:
        repo = repo_override.strip()
    elif getattr(sys, "frozen", False) or is_installed_runtime():
        repo = DEFAULT_UPDATE_REPO
    else:
        repo = os.environ.get("ABSO_UPDATE_REPO", DEFAULT_UPDATE_REPO).strip()
    if not UPDATE_REPO_RE.match(repo) or ".." in repo:
        raise ValueError(f"Invalid ABSO_UPDATE_REPO value: {repo!r} (expected 'owner/repo')")
    return repo


def is_trusted_download_url(url: str) -> bool:
    """Require HTTPS and a known GitHub release asset hostname."""
    if not url:
        return False
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.lower() != "https":
        return False
    host = (parsed.hostname or "").lower()
    return host in TRUSTED_DOWNLOAD_HOSTS


def update_state_path(*, local_appdata: str | Path | None = None) -> Path:
    """Return path to the per-user auto-update state file."""
    return app_data_dir(local_appdata=local_appdata) / UPDATE_STATE_FILENAME


def read_update_state(*, state_path: Path | None = None) -> dict[str, Any]:
    """Load persisted update-check state, returning an empty dict if missing/corrupt."""
    path = state_path or update_state_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def write_update_state(state: dict[str, Any], *, state_path: Path | None = None) -> None:
    """Atomically write persisted update-check state."""
    path = state_path or update_state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def parse_sha256sums(content: str, target_filename: str = INSTALLER_ASSET_NAME) -> str | None:
    """Extract the expected lowercase SHA-256 hex digest for *target_filename*.

    Supports both standard ``sha256sum`` output (``<hex>  <name>`` / ``<hex> *<name>``)
    and ``<hex> <path/name>`` formats.
    """
    wanted = target_filename.lower()
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        digest, name_part = parts[0].strip(), parts[1].strip().lstrip("*").strip()
        if not _SHA256_RE.match(digest):
            continue
        basename = name_part.replace("\\", "/").rsplit("/", 1)[-1].lower()
        if basename == wanted:
            return digest.lower()
    return None


def parse_signed_version(content: str) -> str | None:
    """Return the version from the ``# computa <version>`` line of SHA256SUMS.txt."""
    match = re.search(r"^#\s*computa\s+v?(\S+)\s*$", content, flags=re.MULTILINE)
    return match.group(1) if match else None


def parse_ed25519_signature(raw: bytes) -> bytes | None:
    """Parse an Ed25519 signature asset (raw 64 bytes or 128-char hex text)."""
    if not isinstance(raw, (bytes, bytearray)):
        return None
    data = bytes(raw)
    if len(data) == 64:
        return data
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        return None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if _ED25519_SIG_HEX_RE.match(line):
            return bytes.fromhex(line)
        return None
    return None


def verify_checksums_signature(
    checksums_bytes: bytes,
    signature_bytes: bytes,
    *,
    public_key_hex: str | None = None,
) -> bool:
    """Verify the Ed25519 signature over raw ``SHA256SUMS.txt`` bytes."""
    key_hex = (
        UPDATE_SIGNING_PUBLIC_KEY_HEX if public_key_hex is None else public_key_hex
    ).strip()
    if not _ED25519_PUBKEY_HEX_RE.match(key_hex):
        return False
    signature = parse_ed25519_signature(signature_bytes)
    if signature is None:
        return False
    from abso.core import ed25519

    return ed25519.verify(bytes.fromhex(key_hex), checksums_bytes, signature)


def compute_file_sha256(path: Path) -> str:
    """Return lowercase SHA-256 hex digest of *path*."""
    hasher = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 256)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest().lower()


def _find_asset_url(assets: Any, filename: str) -> str | None:
    if not isinstance(assets, list):
        return None
    wanted = filename.lower()
    for item in assets:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip().lower()
        if name == wanted:
            url = str(item.get("browser_download_url") or "").strip()
            return url or None
    return None


def fetch_latest_release(
    *,
    repo: str | None = None,
    current_version: str | None = None,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """Query GitHub's latest release API and return normalized metadata."""
    resolved_repo = resolve_update_repo(repo)
    installed = (current_version if current_version is not None else __version__).strip()
    url = f"https://api.github.com/repos/{resolved_repo}/releases/latest"
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"computa/{installed}",
        },
    )
    with _open_trusted_url(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))

    latest_tag = str(payload.get("tag_name") or "").strip()
    latest = latest_tag.lstrip("vV")
    update_available = bool(latest) and is_newer_version(latest, installed)
    assets = payload.get("assets") or []

    installer_url = _find_asset_url(assets, INSTALLER_ASSET_NAME)
    checksums_url = _find_asset_url(assets, CHECKSUMS_ASSET_NAME)
    checksums_sig_url = _find_asset_url(assets, CHECKSUMS_SIG_ASSET_NAME)

    return {
        "repo": resolved_repo,
        "installed_version": installed,
        "latest_version": latest or None,
        "latest_tag": latest_tag or None,
        "update_available": update_available,
        "release_url": payload.get("html_url"),
        "installer_url": installer_url,
        "checksums_url": checksums_url,
        "checksums_sig_url": checksums_sig_url,
    }


def _download_bytes_trusted(url: str, *, max_bytes: int, timeout: float = 30.0) -> bytes:
    if not is_trusted_download_url(url):
        raise ValueError(f"Refusing untrusted download URL: {url}")
    request = urllib.request.Request(url, headers={"User-Agent": f"computa/{__version__}"})
    with _open_trusted_url(request, timeout=timeout) as response:
        final_url = getattr(response, "url", None) or url
        if not is_trusted_download_url(final_url):
            raise ValueError(f"Refusing untrusted redirect URL: {final_url}")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = response.read(64 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(f"Download exceeded {max_bytes} byte limit")
            chunks.append(chunk)
        return b"".join(chunks)


def _download_file_verified(
    url: str,
    dest_path: Path,
    *,
    expected_sha256: str,
    max_bytes: int = MAX_INSTALLER_BYTES,
    timeout: float = 90.0,
) -> str:
    if not is_trusted_download_url(url):
        raise ValueError(f"Refusing untrusted installer URL: {url}")
    if not _SHA256_RE.match(expected_sha256):
        raise ValueError("Invalid expected SHA-256 digest")

    if _has_reparse_point(dest_path.parent) or _has_reparse_point(dest_path):
        raise ValueError(f"Refusing reparse/junction path for installer download: {dest_path}")

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if _has_reparse_point(dest_path.parent) or _has_reparse_point(dest_path):
        raise ValueError(f"Refusing reparse/junction path for installer download: {dest_path}")

    # Reuse already-verified copy on disk if its SHA-256 matches exactly.
    if dest_path.is_file():
        existing_hash = compute_file_sha256(dest_path)
        if hmac.compare_digest(existing_hash, expected_sha256.lower()):
            return existing_hash

    part_path = dest_path.with_name(f"{dest_path.name}.{os.getpid()}.part")
    if _has_reparse_point(part_path):
        raise ValueError(f"Refusing reparse/symlinked temp download path: {part_path}")
    request = urllib.request.Request(url, headers={"User-Agent": f"computa/{__version__}"})
    hasher = hashlib.sha256()
    total = 0
    try:
        with _open_trusted_url(request, timeout=timeout) as response:
            final_url = getattr(response, "url", None) or url
            if not is_trusted_download_url(final_url):
                raise ValueError(f"Refusing untrusted installer redirect URL: {final_url}")
            with part_path.open("wb") as fh:
                while True:
                    chunk = response.read(256 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise ValueError(
                            f"Installer exceeded maximum allowed size ({max_bytes} bytes)"
                        )
                    fh.write(chunk)
                    hasher.update(chunk)

        actual_sha256 = hasher.hexdigest().lower()
        if not hmac.compare_digest(actual_sha256, expected_sha256.lower()):
            raise ValueError(
                f"SHA-256 mismatch for {dest_path.name}: expected {expected_sha256.lower()}, "
                f"got {actual_sha256}"
            )
        if _has_reparse_point(dest_path) or _has_reparse_point(part_path):
            raise ValueError(f"Refusing reparse/symlinked installer path during commit: {dest_path}")
        os.replace(part_path, dest_path)
        return actual_sha256
    except Exception:
        with contextlib.suppress(OSError):
            part_path.unlink()
        raise


def is_installed_runtime(executable_path: Path | None = None) -> bool:
    """Return True when running from an installed computa root (not a git dev checkout)."""
    target = (executable_path or Path(sys.executable)).resolve()
    try:
        install_root = app_install_dir(prefer_existing_legacy=False).resolve()
        if target.is_relative_to(install_root):
            return True
    except Exception:
        pass
    try:
        legacy_root = app_data_dir().resolve()
        if target.is_relative_to(legacy_root):
            return True
    except Exception:
        pass
    return False


def _has_reparse_point(path: Path) -> bool:
    """Return True if *path* is a symlink, directory junction, or other NTFS reparse point."""
    if sys.platform == "win32":
        import ctypes

        k32 = ctypes.windll.kernel32
        k32.GetFileAttributesW.argtypes = [ctypes.c_wchar_p]
        k32.GetFileAttributesW.restype = ctypes.c_uint32
        attrs = int(k32.GetFileAttributesW(str(path)))
        if attrs == 0xFFFFFFFF:
            return False
        return bool(attrs & 0x0400)  # FILE_ATTRIBUTE_REPARSE_POINT
    return path.is_symlink()


def _assert_no_reparse_in_chain(path: Path, *, start_at: Path) -> None:
    """Verify no existing component from *start_at* down to *path* is a reparse point/junction."""
    target = Path(os.path.abspath(str(path)))
    base = Path(os.path.abspath(str(start_at)))
    if not target.is_relative_to(base):
        raise ValueError(f"Path {target} is not inside {base}")
    current = base
    if _has_reparse_point(current):
        raise ValueError(f"Refusing reparse/junction directory in update path: {current}")
    for part in target.relative_to(base).parts:
        current = current / part
        if _has_reparse_point(current):
            raise ValueError(f"Refusing reparse/junction component in update path: {current}")


def default_updates_dir() -> Path:
    """Return the staging directory for verified update installers.

    When running elevated in an installed runtime, stage strictly inside an
    admin-only ``%ProgramData%\\computa\\updates`` directory, reject any
    pre-created NTFS junction/reparse point, set Administrators as owner, and
    fail closed if either ``computa`` or ``updates`` cannot be hardened.
    """
    if sys.platform == "win32" and (getattr(sys, "frozen", False) or is_installed_runtime()):
        elevated = False
        try:
            from abso.utils.admin import is_admin

            elevated = bool(is_admin())
        except Exception as exc:
            raise RuntimeError(
                f"Could not verify admin privileges for admin-only updates directory: {exc}"
            ) from exc
        if elevated:
            program_data = Path(os.path.abspath(os.environ.get("PROGRAMDATA") or r"C:\ProgramData"))
            parent_dir = program_data / "computa"
            updates_root = parent_dir / "updates"
            try:
                _assert_no_reparse_in_chain(updates_root, start_at=parent_dir)
                updates_root.mkdir(parents=True, exist_ok=True)
                _assert_no_reparse_in_chain(updates_root, start_at=parent_dir)
            except (OSError, ValueError) as exc:
                raise RuntimeError(
                    f"Could not safely initialize admin-only updates directory {updates_root}: {exc}"
                ) from exc
            if not _harden_admin_dir_acl(parent_dir) or not _harden_admin_dir_acl(updates_root):
                raise RuntimeError(
                    f"Could not harden ACL on admin-only updates directory {updates_root}"
                )
            return updates_root
    return app_data_dir(create=True) / "updates"


def _harden_admin_dir_acl(directory: Path) -> bool:
    """Set Administrators as owner and restrict write permissions to Administrators/SYSTEM."""
    if sys.platform != "win32":
        return True
    if _has_reparse_point(directory):
        logger.warning("Refusing to harden reparse/junction directory %s", directory)
        return False
    try:
        from abso.utils.proc import no_window_creationflags

        icacls = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32" / "icacls.exe"
        # Take ownership first so a standard user who pre-created the folder
        # under C:\ProgramData loses implicit WRITE_DAC / FILE_DELETE_CHILD.
        owner_cmd = subprocess.run(
            [str(icacls), str(directory), "/setowner", "*S-1-5-32-544"],
            capture_output=True,
            timeout=10,
            check=False,
            creationflags=no_window_creationflags(),
        )
        if owner_cmd.returncode != 0:
            logger.warning(
                "icacls could not set owner on %s (exit %s)", directory, owner_cmd.returncode
            )
            return False
        completed = subprocess.run(
            [
                str(icacls),
                str(directory),
                "/inheritance:r",
                "/grant:r",
                # SIDs: group names are translated on non-English Windows.
                "*S-1-5-18:(OI)(CI)F",
                "*S-1-5-32-544:(OI)(CI)F",
                "*S-1-5-32-545:(OI)(CI)RX",
            ],
            capture_output=True,
            timeout=10,
            check=False,
            creationflags=no_window_creationflags(),
        )
        if completed.returncode != 0:
            logger.warning("icacls could not harden %s (exit %s)", directory, completed.returncode)
            return False
        return True
    except Exception as exc:
        logger.debug("Could not harden ACL on %s: %s", directory, exc)
        return False


def stage_update(
    *,
    auto: bool = False,
    check_only: bool = False,
    repo: str | None = None,
    current_version: str | None = None,
    state_path: Path | None = None,
    updates_dir: Path | None = None,
    now: datetime | None = None,
    signing_public_key_hex: str | None = None,
) -> dict[str, Any]:
    """Check for a newer release and optionally verify Ed25519 + SHA-256 and stage installer."""
    installed = (current_version if current_version is not None else __version__).strip()
    checked_at = now or datetime.now(UTC)
    state = read_update_state(state_path=state_path)

    last_auto = str(state.get("last_auto_check_at") or "")
    if auto and last_auto and timedelta() <= checked_at - datetime.fromisoformat(last_auto) < (
        AUTO_CHECK_INTERVAL
    ):
        return {
            "status": "checked_recently",
            "update_available": False,
            "installed_version": installed,
            "latest_version": state.get("last_seen_version"),
            "release_url": state.get("last_release_url"),
        }

    try:
        release = fetch_latest_release(repo=repo, current_version=installed)
    except urllib.error.HTTPError as exc:
        return {
            "status": "network_error",
            "update_available": False,
            "installed_version": installed,
            "error": (
                f"Update check failed: HTTP {exc.code}"
                + (" (no releases published yet?)" if exc.code == 404 else "")
            ),
        }
    except Exception as exc:
        return {
            "status": "network_error",
            "update_available": False,
            "installed_version": installed,
            "error": f"Update check failed: {exc}",
        }

    state["last_checked_at"] = checked_at.isoformat()
    state["last_seen_version"] = release["latest_version"]
    state["last_release_url"] = release["release_url"]

    if not release["update_available"]:
        if auto:
            state["last_auto_check_at"] = checked_at.isoformat()
        write_update_state(state, state_path=state_path)
        return {
            **release,
            "status": "up_to_date",
        }

    if check_only:
        if auto:
            state["last_auto_check_at"] = checked_at.isoformat()
        write_update_state(state, state_path=state_path)
        return {
            **release,
            "status": "update_available",
        }

    installer_url = release.get("installer_url")
    checksums_url = release.get("checksums_url")
    checksums_sig_url = release.get("checksums_sig_url")
    if not installer_url or not checksums_url or not checksums_sig_url:
        if auto:
            state["last_auto_check_at"] = checked_at.isoformat()
        write_update_state(state, state_path=state_path)
        return {
            **release,
            "status": "manual_update_required",
            "error": (
                f"Release v{release['latest_version']} does not publish "
                f"{INSTALLER_ASSET_NAME}, {CHECKSUMS_ASSET_NAME}, and "
                f"{CHECKSUMS_SIG_ASSET_NAME} for signed auto-update."
            ),
        }

    resolved_pubkey_hex = (
        UPDATE_SIGNING_PUBLIC_KEY_HEX
        if signing_public_key_hex is None
        else signing_public_key_hex
    ).strip()
    if not _ED25519_PUBKEY_HEX_RE.match(resolved_pubkey_hex):
        if auto:
            state["last_auto_check_at"] = checked_at.isoformat()
        write_update_state(state, state_path=state_path)
        return {
            **release,
            "status": "manual_update_required",
            "error": (
                "Auto-update signing public key is not configured in this build; "
                "refusing unsigned auto-update (update manually)."
            ),
        }

    try:
        checksums_bytes = _download_bytes_trusted(
            checksums_url, max_bytes=MAX_CHECKSUMS_BYTES
        )
        checksums_sig_bytes = _download_bytes_trusted(
            checksums_sig_url, max_bytes=MAX_CHECKSUMS_SIG_BYTES
        )
        if not verify_checksums_signature(
            checksums_bytes,
            checksums_sig_bytes,
            public_key_hex=resolved_pubkey_hex,
        ):
            raise ValueError(
                f"Ed25519 signature verification failed for {CHECKSUMS_ASSET_NAME}"
            )
        checksums_raw = checksums_bytes.decode("utf-8", errors="replace")
        # The tag is not signed. Without this, an old signed release could be
        # re-published under a newer tag to put back a fixed bug.
        signed_version = parse_signed_version(checksums_raw)
        if signed_version != release["latest_version"]:
            raise ValueError(
                f"{CHECKSUMS_ASSET_NAME} is signed for version {signed_version}, "
                f"not {release['latest_version']}"
            )
        expected_sha256 = parse_sha256sums(checksums_raw, INSTALLER_ASSET_NAME)
        if not expected_sha256:
            raise ValueError(f"{CHECKSUMS_ASSET_NAME} has no entry for {INSTALLER_ASSET_NAME}")

        version_slug = re.sub(r"[^0-9A-Za-z._-]", "_", str(release["latest_version"])).strip(".")
        if not version_slug or ".." in version_slug:
            raise ValueError(f"Invalid release version tag for update staging: {release['latest_version']!r}")
        base_updates = updates_dir or default_updates_dir()
        version_dir = base_updates / version_slug
        installer_path = version_dir / INSTALLER_ASSET_NAME
        _assert_no_reparse_in_chain(installer_path, start_at=base_updates)
        version_dir.mkdir(parents=True, exist_ok=True)
        _assert_no_reparse_in_chain(installer_path, start_at=base_updates)
        from abso.utils.proc import is_elevated_frozen_runtime

        if is_elevated_frozen_runtime() and not _harden_admin_dir_acl(version_dir):
            raise RuntimeError(
                f"Could not harden ACL on admin-only version updates directory {version_dir}"
            )
        verified_sha256 = _download_file_verified(
            installer_url,
            installer_path,
            expected_sha256=expected_sha256,
        )
    except Exception as exc:
        return {
            **release,
            "status": "download_failed",
            "error": str(exc),
        }

    if auto:
        state["last_auto_check_at"] = checked_at.isoformat()
    state["staged_version"] = release["latest_version"]
    state["staged_installer"] = str(installer_path)
    state["staged_sha256"] = verified_sha256
    write_update_state(state, state_path=state_path)

    return {
        **release,
        "status": "ready_to_install",
        "installer_path": str(installer_path),
        "sha256": verified_sha256,
    }


def launch_silent_installer(
    installer_path: Path,
    *,
    expected_sha256: str | None = None,
    allowed_root: Path | None = None,
    relaunch_tray: bool = True,
) -> subprocess.Popen[Any]:
    """Launch a verified Inno Setup installer silently after re-checking integrity."""
    raw_path = Path(installer_path)
    if _has_reparse_point(raw_path):
        raise ValueError(f"Refusing to launch reparse/symlinked installer path: {raw_path}")
    if allowed_root is not None:
        raw_abs = Path(os.path.abspath(str(raw_path)))
        root_abs = Path(os.path.abspath(str(allowed_root)))
        if not raw_abs.is_relative_to(root_abs):
            raise ValueError(
                f"Refusing to launch installer outside trusted staging root {root_abs}: {raw_abs}"
            )
        start_dir = (
            root_abs.parent
            if root_abs.parent.name.lower() in {"computa", "adaptivebattlestationoptimizer"}
            else root_abs
        )
        _assert_no_reparse_in_chain(raw_abs, start_at=start_dir)
    resolved = raw_path.resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"Verified installer not found: {resolved}")
    if allowed_root is not None:
        root_resolved = Path(allowed_root).resolve()
        if not resolved.is_relative_to(root_resolved):
            raise ValueError(
                f"Refusing to launch installer outside trusted staging root {root_resolved}: {resolved}"
            )
    if expected_sha256 is not None:
        if not _SHA256_RE.match(expected_sha256):
            raise ValueError("Invalid expected SHA-256 digest for installer launch")
        actual_sha256 = compute_file_sha256(resolved)
        if not hmac.compare_digest(actual_sha256, expected_sha256.lower()):
            raise ValueError(
                f"Installer SHA-256 changed before launch: expected {expected_sha256.lower()}, "
                f"got {actual_sha256}"
            )
    cmd = [
        str(resolved),
        "/VERYSILENT",
        "/SUPPRESSMSGBOXES",
        "/NORESTART",
        "/SP-",
        "/CLOSEAPPLICATIONS",
    ]
    if relaunch_tray:
        cmd.append("/RELAUNCHTRAY")
    creationflags = 0
    if sys.platform == "win32":
        creationflags = (
            getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
    return subprocess.Popen(cmd, creationflags=creationflags, close_fds=True)
