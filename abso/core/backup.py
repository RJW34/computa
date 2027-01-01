"""Backup and restore system."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from abso.core.exceptions import (
    BackupCorruptedError,
    BackupNotFoundError,
)
from abso.utils.atomic_io import atomic_write_json, cleanup_partial

if TYPE_CHECKING:
    from abso.settings.base import SettingsHandler

logger = logging.getLogger(__name__)

DEFAULT_MAX_BACKUPS = 20

# Saved inside a pre_apply backup once its profile is in place: every handler's
# values right after the apply. Comparing them with the live values tells what
# was changed since, by the user or another program.
APPLIED_STATE_FILE = "applied-state.json"
_ABSENT = object()


def _undo_profile_values(before: Any, applied: Any, current: Any) -> Any:
    """Return *before* where the profile's value is still live, else *current*.

    Dicts are compared key by key; any other value (lists, file contents) as a
    whole. A key missing from one side counts as a value of its own.
    """
    if isinstance(before, dict) and isinstance(applied, dict) and isinstance(current, dict):
        merged = {
            key: _undo_profile_values(
                before.get(key, _ABSENT), applied.get(key, _ABSENT), current.get(key, _ABSENT)
            )
            for key in {**before, **current}
        }
        return {key: value for key, value in merged.items() if value is not _ABSENT}
    return before if applied == current else current

# Handler backup() scans are independent read-only state exports dominated by
# subprocess/IO waits, so they overlap safely. Override with
# ABSO_BACKUP_SCAN_WORKERS (1 forces the sequential in-thread path).
DEFAULT_BACKUP_SCAN_WORKERS = 8

# Handlers declaring this restore_guarantee cannot be restored end-to-end
# (e.g. timer resolution reverts on process exit, so there is nothing to
# restore). Their skip/fail in a restore summary is not a blocking issue.
_NON_BLOCKING_GUARANTEES = frozenset({"none", "ephemeral"})

_BACKUP_ID_TIMESTAMP_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}_\d{6})(?:-(\d+))?$")


def _backup_id_sort_key(backup_id: str) -> tuple[int, str, int, str]:
    """Return a chronological sort key with numeric collision-suffix ordering."""
    match = _BACKUP_ID_TIMESTAMP_RE.match(backup_id)
    if match:
        return (1, match.group(1), int(match.group(2) or 0), backup_id)
    return (0, backup_id, 0, backup_id)


def _commit_staged_backup(staging_path: Path, final_path: Path) -> None:
    """Rename a staged backup directory, retrying transient Windows denials."""
    for attempt in range(5):
        try:
            os.replace(staging_path, final_path)
            return
        except PermissionError:
            if attempt == 4 or final_path.exists():
                raise
            time.sleep(0.05 * (attempt + 1))


@dataclass
class BackupRestoreSummary:
    """Summary of a backup restore attempt."""

    backup_id: str
    restored_components: list[str] = field(default_factory=list)
    skipped_components: list[dict[str, str]] = field(default_factory=list)
    failed_components: list[dict[str, str]] = field(default_factory=list)
    preserved_components: list[str] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        """Whether every selected component's restore completed without failure."""
        return not self.skipped_components and not self.failed_components

    @property
    def has_blocking_issues(self) -> bool:
        """Whether restore failed for any component ABSO promises to restore."""
        issues = self.skipped_components + self.failed_components
        return any(bool(item.get("blocking", True)) for item in issues)

    def to_dict(self) -> dict[str, Any]:
        """Convert the summary to a JSON-friendly structure."""
        return {
            "backup_id": self.backup_id,
            "complete": self.complete,
            "has_blocking_issues": self.has_blocking_issues,
            "restored_components": list(self.restored_components),
            "skipped_components": list(self.skipped_components),
            "failed_components": list(self.failed_components),
            "preserved_components": list(self.preserved_components),
        }


def _resolve_scan_workers(handler_count: int) -> int:
    """Resolve the backup scan concurrency, honoring the env override."""
    raw = os.environ.get("ABSO_BACKUP_SCAN_WORKERS", "")
    try:
        configured = int(raw) if raw.strip() else DEFAULT_BACKUP_SCAN_WORKERS
    except ValueError:
        configured = DEFAULT_BACKUP_SCAN_WORKERS
    return max(1, min(configured, handler_count)) if handler_count else 1


def _scan_handler_backup(handler: SettingsHandler) -> dict[str, Any]:
    """Run one handler's backup() export, categorizing errors like the old loop.

    Returns a result record instead of raising so the concurrent scan never
    loses the error taxonomy. Truly unexpected exceptions are carried back for
    the caller to re-raise (matching the previous sequential behavior where
    they aborted the whole backup).

    Handlers whose backup() reaches COM/WMI must set
    ``backup_requires_main_thread`` so the scan never runs them on a worker
    thread — a worker-apartment WMI proxy leaks a release-after-
    CoUninitialize warning at interpreter shutdown.
    """
    start = time.perf_counter()
    try:
        data = handler.backup()
        record: dict[str, Any] = {"status": "ok", "data": data}
    except PermissionError as e:
        record = {"status": "error", "error": f"Permission denied: {e}", "exception": e}
    except OSError as e:
        record = {"status": "error", "error": f"OS error: {e}", "exception": e}
    except (ValueError, TypeError) as e:
        record = {"status": "error", "error": f"Data error: {e}", "exception": e}
    except BaseException as e:  # noqa: BLE001 - carried back and re-raised by the caller
        record = {"status": "raise", "exception": e}
    record["duration_ms"] = round((time.perf_counter() - start) * 1000.0, 1)
    return record


def _run_backup_scan(
    handlers: list[SettingsHandler],
    workers: int,
) -> list[dict[str, Any]]:
    """Scan every handler's backup() and return records in handler order.

    Handlers marked ``backup_requires_main_thread`` (COM/WMI users) run on
    the calling thread while the rest overlap on the pool; with ``workers``
    <= 1 everything runs sequentially on the calling thread exactly like the
    original loop.
    """
    if workers <= 1 or len(handlers) <= 1:
        return [_scan_handler_backup(handler) for handler in handlers]

    records: list[dict[str, Any] | None] = [None] * len(handlers)
    pool_indexes = [
        index
        for index, handler in enumerate(handlers)
        if not getattr(handler, "backup_requires_main_thread", False)
    ]
    main_indexes = [index for index in range(len(handlers)) if index not in set(pool_indexes)]

    with ThreadPoolExecutor(max_workers=min(workers, max(1, len(pool_indexes)))) as pool:
        futures = {
            index: pool.submit(_scan_handler_backup, handlers[index]) for index in pool_indexes
        }
        # Main-thread handlers run while the pool drains in the background.
        for index in main_indexes:
            records[index] = _scan_handler_backup(handlers[index])
        for index, future in futures.items():
            records[index] = future.result()

    return [record for record in records if record is not None]


def _get_backup_handlers() -> list[SettingsHandler]:
    """Return the backup handler set from the central registry.

    Profile-specific config handlers are tagged ``backup=True``,
    ``audit=False`` in :mod:`abso.core.handler_registry` so settings
    don't leak between profiles on restore.
    """
    from abso.core.handler_registry import get_backup_handlers

    return get_backup_handlers()


class BackupManager:
    """Manages backup and restore of system settings."""

    def __init__(self, backup_dir: Path) -> None:
        """Initialize backup manager.

        Args:
            backup_dir: Directory to store backups.
        """
        self.backup_dir = backup_dir
        self._handlers: list[SettingsHandler] | None = None

    @property
    def handlers(self) -> list[SettingsHandler]:
        """Lazily load backup handlers only for backup/restore operations."""
        if self._handlers is None:
            self._handlers = _get_backup_handlers()
        return self._handlers

    @staticmethod
    def _resolve_restore_guarantee(
        component_info: dict[str, Any],
        handler: SettingsHandler | None,
    ) -> str:
        """Resolve restore guarantee for both current and legacy backup manifests."""
        manifest_value = component_info.get("restore_guarantee")
        if manifest_value is not None:
            return str(manifest_value)

        if handler is not None:
            return str(getattr(handler, "restore_guarantee", "full"))

        return "full"

    def create_backup(
        self,
        profile_id: str | None = None,
        backup_type: str = "pre_apply",
    ) -> str:
        """Create a new backup of current settings.

        The backup is staged in ``<backup_dir>/<ts>.partial`` and renamed to
        ``<backup_dir>/<ts>`` only after every handler has run and the
        manifest has been written atomically. A crash mid-backup leaves the
        ``.partial`` directory behind, which ``list_backups`` ignores and
        ``cleanup_partial`` reaps.

        Args:
            profile_id: Profile being applied (for metadata tracking).
            backup_type: Type of backup (e.g. "pre_apply", "manual").

        Returns:
            Backup ID (timestamp string).
        """
        # Clear stale orphan staging dirs from previous crashes without racing
        # a concurrent backup in progress.
        cleanup_partial(self.backup_dir, min_age_seconds=60.0)

        timestamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        final_path = self.backup_dir / timestamp
        staging_path = self.backup_dir / f"{timestamp}.partial"

        # Unique timestamp collision safety (sub-second reapplies in tests).
        collision_guard = 0
        while staging_path.exists() or final_path.exists():
            collision_guard += 1
            staging_path = self.backup_dir / f"{timestamp}-{collision_guard}.partial"
            final_path = self.backup_dir / f"{timestamp}-{collision_guard}"
            if collision_guard > 1000:
                raise BackupCorruptedError(
                    "Unable to allocate unique backup timestamp",
                    details=str(self.backup_dir),
                )

        staging_path.mkdir(parents=True, exist_ok=True)

        manifest: dict[str, Any] = {
            "timestamp": final_path.name,
            "created_at": datetime.now().isoformat(),
            "profile_id": profile_id,
            "backup_type": backup_type,
            "components": {},
        }

        try:
            handlers = list(self.handlers)
            workers = _resolve_scan_workers(len(handlers))
            scan_start = time.perf_counter()
            # State exports are independent read-only scans; overlapping them
            # collapses the wall time to the slowest single handler.
            scan_records = _run_backup_scan(handlers, workers)
            manifest["scan_wall_ms"] = round((time.perf_counter() - scan_start) * 1000.0, 1)
            manifest["scan_workers"] = workers

            for handler, record in zip(handlers, scan_records, strict=True):
                handler_name = handler.__class__.__name__
                restore_guarantee = str(getattr(handler, "restore_guarantee", "full"))
                duration_ms = record.get("duration_ms")

                if record["status"] == "raise":
                    # Unexpected exception type: abort the whole backup, same
                    # as when the sequential loop let it propagate.
                    raise record["exception"]

                if record["status"] == "error":
                    logger.error(
                        "Error backing up %s: %s", handler_name, record["error"]
                    )
                    manifest["components"][handler_name] = {
                        "file": None,
                        "success": False,
                        "restore_guarantee": restore_guarantee,
                        "error": record["error"],
                        "duration_ms": duration_ms,
                    }
                    continue

                data = record["data"]
                try:
                    component_path = staging_path / f"{handler_name}.json"
                    atomic_write_json(component_path, data, indent=2)
                except (OSError, ValueError, TypeError) as e:
                    logger.error(f"Failed writing backup component {handler_name}: {e}")
                    manifest["components"][handler_name] = {
                        "file": None,
                        "success": False,
                        "restore_guarantee": restore_guarantee,
                        "error": f"Data error: {e}",
                        "duration_ms": duration_ms,
                    }
                    continue

                component_success = True
                component_note = None
                if isinstance(data, dict):
                    component_success = bool(data.get("success", True))
                    component_note = data.get("note") or data.get("error")

                manifest["components"][handler_name] = {
                    "file": f"{handler_name}.json",
                    "success": component_success,
                    "restore_guarantee": restore_guarantee,
                    "duration_ms": duration_ms,
                }

                if component_note:
                    manifest["components"][handler_name]["note"] = str(component_note)

                if component_success:
                    logger.info(f"Backed up {handler_name}")
                else:
                    logger.warning(
                        "Backed up %s with restore unavailable: %s",
                        handler_name,
                        component_note or "No restore path was reported",
                    )

            manifest_path = staging_path / "manifest.json"
            atomic_write_json(manifest_path, manifest, indent=2)
        except BaseException:
            # Any failure between mkdir(staging) and the rename leaves a
            # .partial dir; clean it up rather than rely on the next run.
            shutil.rmtree(staging_path, ignore_errors=True)
            raise

        # Commit: rename the staging dir to its final name.  os.replace
        # requires the target not to exist, which is guaranteed above. Windows
        # can briefly deny directory renames right after nested file writes, so
        # tolerate that transient without leaving a valid backup as .partial.
        _commit_staged_backup(staging_path, final_path)

        logger.info(f"Backup created: {final_path.name}")
        return final_path.name

    def record_applied_state(self, backup_id: str) -> None:
        """Save the live values beside *backup_id*, right after its profile was applied."""
        handlers = list(self.handlers)
        records = _run_backup_scan(handlers, _resolve_scan_workers(len(handlers)))
        state = {
            type(handler).__name__: record["data"]
            for handler, record in zip(handlers, records, strict=True)
            if record["status"] == "ok"
        }
        atomic_write_json(self._validate_backup_id(backup_id) / APPLIED_STATE_FILE, state, indent=2)

    def _validate_backup_id(self, backup_id: str) -> Path:
        """Validate *backup_id* as a single path segment contained in backup_dir."""
        if (
            not isinstance(backup_id, str)
            or not backup_id
            or backup_id != backup_id.strip()
            or backup_id in (".", "..")
            or backup_id.endswith(".")
            or ".." in backup_id
            or any(ch in backup_id for ch in ("/", "\\", ":", "\x00"))
            or Path(backup_id).name != backup_id
        ):
            raise ValueError(f"Invalid backup ID: {backup_id!r}")

        root = self.backup_dir.resolve()
        candidate = (self.backup_dir / backup_id).resolve()
        if candidate == root or not candidate.is_relative_to(root):
            raise ValueError(f"Backup ID escapes backup directory: {backup_id!r}")
        return self.backup_dir / backup_id

    def restore_backup(
        self,
        backup_id: str,
        *,
        native_config_handlers: set[str] | None = None,
        current_backup_id: str | None = None,
    ) -> BackupRestoreSummary:
        """Restore settings from a backup.

        Args:
            backup_id: Backup ID (timestamp) or 'latest'.
            native_config_handlers: When provided for a profile switch, restore
                only these native game handlers and preserve other games' files
                and NVIDIA driver settings.
                Shared system handlers are still restored. None retains full
                restore behavior for explicit restore, uninstall, and rollback.
            current_backup_id: A snapshot of the live values, for a profile
                switch. Only values the last profile set and nobody changed
                since are restored; everything else keeps its live value.

        Raises:
            BackupNotFoundError: If backup not found.
            BackupCorruptedError: If manifest or component path is invalid.
            ValueError: If backup_id is malformed or escapes the backup dir.
        """
        if backup_id == "latest":
            backup_path = self._get_latest_backup()
        else:
            backup_path = self._validate_backup_id(backup_id)

        if not backup_path or not backup_path.exists():
            raise BackupNotFoundError(
                f"Backup not found: {backup_id}",
                details=f"Expected path: {self.backup_dir / backup_id}",
            )

        manifest_path = backup_path / "manifest.json"
        if not manifest_path.exists():
            raise BackupCorruptedError(
                f"Backup manifest not found: {backup_id}",
                details="The backup directory exists but manifest.json is missing",
            )

        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise BackupCorruptedError(
                f"Backup manifest is corrupted: {backup_id}", details=str(e)
            ) from e

        # Create handler lookup
        handler_map = {handler.__class__.__name__: handler for handler in self.handlers}
        restore_summary = BackupRestoreSummary(backup_id=backup_path.name)
        preserve_native: frozenset[str] | set[str] = set()
        if native_config_handlers is not None:
            from abso.core.handler_registry import get_native_game_config_handler_names

            # NVIDIA settings are stored per game, like native config files. A
            # switch must not reset every other game's driver settings to an old
            # baseline; explicit restore, uninstall and rollback still undo them.
            preserve_native = (
                get_native_game_config_handler_names() - native_config_handlers
            ) | {"NvidiaSettingsHandler"}

        applied_state: dict[str, Any] = {}
        current_path: Path | None = None
        if current_backup_id is not None:
            applied_state = json.loads((backup_path / APPLIED_STATE_FILE).read_text(encoding="utf-8"))
            current_path = self._validate_backup_id(current_backup_id)

        # Restore each component
        for handler_name, component_info in manifest["components"].items():
            if handler_name in preserve_native:
                logger.info("Preserving unrelated native game config: %s", handler_name)
                restore_summary.preserved_components.append(handler_name)
                continue
            handler = handler_map.get(handler_name)
            restore_guarantee = self._resolve_restore_guarantee(component_info, handler)
            is_blocking = restore_guarantee not in _NON_BLOCKING_GUARANTEES
            if not component_info.get("success", False):
                detail = str(
                    component_info.get("error")
                    or component_info.get("note")
                    or "Component was not backed up with a safe restore path"
                )
                logger.warning(f"Skipping {handler_name}: {detail}")
                restore_summary.skipped_components.append(
                    {
                        "handler": handler_name,
                        "reason": "backup_unavailable",
                        "detail": detail,
                        "blocking": is_blocking,
                    }
                )
                continue

            if not handler:
                logger.warning(f"No handler for {handler_name}")
                restore_summary.skipped_components.append(
                    {
                        "handler": handler_name,
                        "reason": "handler_missing",
                        "detail": "No restore handler is registered for this component",
                        "blocking": is_blocking,
                    }
                )
                continue

            try:
                component_file = component_info.get("file")
                if not isinstance(component_file, str) or not component_file:
                    raise BackupCorruptedError(
                        f"Invalid component file entry for {handler_name}",
                        details=f"Expected non-empty relative path, got {component_file!r}",
                    )
                backup_root = backup_path.resolve()
                component_path = (backup_path / component_file).resolve()
                if component_path == backup_root or not component_path.is_relative_to(backup_root):
                    raise BackupCorruptedError(
                        f"Backup component path escapes backup directory: {handler_name}",
                        details=f"File entry: {component_file!r}",
                    )
                if not component_path.exists():
                    logger.error(f"Backup file missing for {handler_name}: {component_path}")
                    restore_summary.failed_components.append(
                        {
                            "handler": handler_name,
                            "reason": "backup_file_missing",
                            "detail": str(component_path),
                            "blocking": is_blocking,
                        }
                    )
                    continue
                data = json.loads(component_path.read_text(encoding="utf-8"))

                if current_path is not None:
                    current_file = current_path / component_file
                    if handler_name not in applied_state or not current_file.exists():
                        # Nothing shows what the profile changed here, so leave it.
                        restore_summary.preserved_components.append(handler_name)
                        continue
                    current = json.loads(current_file.read_text(encoding="utf-8"))
                    data = _undo_profile_values(data, applied_state[handler_name], current)
                    if data == current:
                        restore_summary.preserved_components.append(handler_name)
                        continue

                restore_ok = handler.restore(data)
                if restore_ok:
                    restore_summary.restored_components.append(handler_name)
                    logger.info(f"Restored {handler_name}")
                else:
                    logger.error(f"Restore handler reported failure for {handler_name}")
                    restore_summary.failed_components.append(
                        {
                            "handler": handler_name,
                            "reason": "restore_failed",
                            "detail": "Handler returned False",
                            "blocking": is_blocking,
                        }
                    )

            except BackupCorruptedError:
                raise
            except json.JSONDecodeError as e:
                logger.error(f"Corrupted backup data for {handler_name}: {e}")
                restore_summary.failed_components.append(
                    {
                        "handler": handler_name,
                        "reason": "backup_data_corrupted",
                        "detail": str(e),
                        "blocking": is_blocking,
                    }
                )
            except PermissionError as e:
                logger.error(f"Permission denied restoring {handler_name}: {e}")
                restore_summary.failed_components.append(
                    {
                        "handler": handler_name,
                        "reason": "permission_denied",
                        "detail": str(e),
                        "blocking": is_blocking,
                    }
                )
            except OSError as e:
                logger.error(f"OS error restoring {handler_name}: {e}")
                restore_summary.failed_components.append(
                    {
                        "handler": handler_name,
                        "reason": "os_error",
                        "detail": str(e),
                        "blocking": is_blocking,
                    }
                )
            except (ValueError, TypeError, KeyError) as e:
                logger.error(f"Data error restoring {handler_name}: {e}")
                restore_summary.failed_components.append(
                    {
                        "handler": handler_name,
                        "reason": "data_error",
                        "detail": str(e),
                        "blocking": is_blocking,
                    }
                )
            except Exception as e:  # noqa: BLE001 - isolate handler errors so remaining components restore
                logger.error(f"Unexpected error restoring {handler_name}: {e}")
                restore_summary.failed_components.append(
                    {
                        "handler": handler_name,
                        "reason": "unexpected_error",
                        "detail": str(e),
                        "blocking": is_blocking,
                    }
                )

        logger.info(f"Backup restored: {backup_id}")
        return restore_summary

    def list_backups(self) -> list[dict[str, Any]]:
        """List all available backups.

        Returns:
            List of backup info dicts, newest first.
        """
        backups: list[dict[str, Any]] = []

        if not self.backup_dir.exists():
            return backups

        for backup_path in self.backup_dir.iterdir():
            if not backup_path.is_dir() or backup_path.name.endswith(".partial"):
                continue

            manifest_path = backup_path / "manifest.json"
            if not manifest_path.exists():
                continue

            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                backups.append(
                    {
                        "id": backup_path.name,
                        "created_at": manifest.get("created_at", "Unknown"),
                        "components": list(manifest.get("components", {}).keys()),
                        "profile_id": manifest.get("profile_id"),
                        "backup_type": manifest.get("backup_type"),
                    }
                )
            except json.JSONDecodeError as e:
                logger.warning(f"Corrupted manifest in backup {backup_path.name}: {e}")
            except OSError as e:
                logger.warning(f"Failed to read backup {backup_path.name}: {e}")

        # Sort chronologically descending with numeric collision-suffix order.
        backups.sort(key=lambda x: _backup_id_sort_key(x["id"]), reverse=True)

        return backups

    def get_baseline_backup(self) -> Path | None:
        """Get the newest backup a profile switch may undo the last profile from.

        Only a pre-apply backup with a record of what its profile left behind
        qualifies. Without that record (a failed apply, or a backup from an
        older version) the user's own later changes cannot be told apart from
        the profile's, and restoring it would undo them.

        Returns:
            Path to baseline backup or None if no usable backup exists.
        """
        for backup in self.list_backups():
            path = self.backup_dir / backup["id"]
            if backup.get("backup_type") == "pre_apply" and (path / APPLIED_STATE_FILE).exists():
                return path
        return None

    def _get_latest_backup(self) -> Path | None:
        """Get the path to the latest backup.

        Returns:
            Path to latest backup or None if no backups exist.
        """
        backups = self.list_backups()
        if not backups:
            return None

        return self.backup_dir / backups[0]["id"]

    def prune(
        self,
        max_backups: int = DEFAULT_MAX_BACKUPS,
        *,
        protected_ids: set[str] | None = None,
    ) -> list[str]:
        """Delete oldest backups exceeding the retention limit.

        Setup baselines are never pruned and do not count toward the limit:
        they are the only record of the pre-computa system that `uninstall`
        restores, and routine profile switching would otherwise age them out.

        Args:
            max_backups: Maximum number of non-baseline backups to keep (>= 1).
            protected_ids: Optional backup IDs that must not be pruned.

        Returns:
            List of backup IDs that were deleted.
        """
        if isinstance(max_backups, bool) or max_backups < 1:
            raise ValueError(f"max_backups must be at least 1, got {max_backups!r}")

        protected = set(protected_ids or ())
        baseline = self.get_baseline_backup()
        if baseline is not None:
            protected.add(baseline.name)  # the next switch needs it
        backups = [b for b in self.list_backups() if b.get("backup_type") != "baseline"]
        if len(backups) <= max_backups:
            return []

        to_delete = [
            backup for backup in backups[max_backups:] if backup["id"] not in protected
        ]
        deleted: list[str] = []

        for backup in to_delete:
            backup_id = backup["id"]
            try:
                self.delete_backup(backup_id)
                deleted.append(backup_id)
            except Exception as e:
                logger.warning(f"Failed to prune backup {backup_id}: {e}")

        if deleted:
            logger.info(f"Pruned {len(deleted)} backup(s), kept {max_backups}")

        return deleted

    def delete_backup(self, backup_id: str, *, allow_baseline: bool = False) -> None:
        """Delete a backup.

        Args:
            backup_id: Backup ID to delete.
            allow_baseline: Must be True to delete a setup baseline backup.

        Raises:
            BackupNotFoundError: If backup not found.
            ValueError: If backup_id is invalid or targets a protected baseline.
        """
        backup_path = self._validate_backup_id(backup_id)

        if not backup_path.exists():
            raise BackupNotFoundError(
                f"Backup not found: {backup_id}", details=f"Expected path: {backup_path}"
            )

        if not allow_baseline:
            manifest_path = backup_path / "manifest.json"
            if manifest_path.exists():
                try:
                    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                except (json.JSONDecodeError, OSError):
                    manifest = None
                if isinstance(manifest, dict) and manifest.get("backup_type") == "baseline":
                    raise ValueError(
                        f"Refusing to delete setup baseline backup {backup_id!r} "
                        "without allow_baseline=True"
                    )

        shutil.rmtree(backup_path)
        logger.info(f"Deleted backup: {backup_id}")
