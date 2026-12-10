"""Watchdog actuator + engine — the runtime that applies declarative rules.

The *policy* (which rules are valid, what actions are allowed online) lives in
:mod:`abso.core.watchdog`. This module is the *mechanism* + sustain-timing
runtime that the cpu-balance daemon hosts. Everything is dependency-injected so
the decision logic is fully unit-testable without touching real processes.

Reversibility (restored at session end via :meth:`WatchdogEngine.restore_all`):
  * demote   -> snapshot original priority, set BELOW_NORMAL; restore on stop.
  * throttle -> CpuLimiter (snapshots/restores the affinity mask).
  * trim     -> one-shot EmptyWorkingSet; nothing to revert.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable, Collection, Sequence

from abso.core import proc_actions
from abso.core.config import WatchdogRule
from abso.core.cpu_limiter import CpuLimiter
from abso.core.watchdog import allowed_actions_for, rule_is_valid

logger = logging.getLogger(__name__)

# Ordered priority ranks so a "priority" rule can compare meaningfully (the raw
# class constants are NOT numerically ordered by actual scheduling priority).
_PRIORITY_RANK: dict[int, int] = {
    proc_actions.IDLE_PRIORITY_CLASS: 0,
    proc_actions.BELOW_NORMAL_PRIORITY_CLASS: 1,
    proc_actions.NORMAL_PRIORITY_CLASS: 2,
    proc_actions.ABOVE_NORMAL_PRIORITY_CLASS: 3,
    proc_actions.HIGH_PRIORITY_CLASS: 4,
    0x00000100: 5,  # REALTIME_PRIORITY_CLASS
}


def priority_rank(priority_class: int) -> int:
    """Map a priority class to an ordered rank (0=idle .. 5=realtime)."""
    return _PRIORITY_RANK.get(priority_class, 2)  # unknown -> treat as Normal


class WatchdogActuator:
    """Applies and reverts the reversible watchdog actions."""

    def __init__(
        self,
        *,
        keep_cores: int = 4,
        limiter: CpuLimiter | None = None,
        get_priority: Callable[[int], int | None] | None = None,
        set_priority: Callable[[int, int], bool] | None = None,
        trim: Callable[[int], bool] | None = None,
        get_creation_time: Callable[[int], int | None] | None = None,
    ) -> None:
        using_real_win32 = get_priority is None and set_priority is None
        self._get_priority = get_priority or proc_actions.get_priority_class
        self._set_priority = set_priority or proc_actions.set_priority_class
        self._trim = trim or proc_actions.trim_working_set
        self._limiter = limiter or CpuLimiter(keep_cores)
        if get_creation_time is not None:
            self._get_creation_time: Callable[[int], int | None] | None = get_creation_time
        elif using_real_win32:
            self._get_creation_time = proc_actions.get_process_creation_time
        else:
            self._get_creation_time = None
        self._demoted: dict[int, tuple[int, int | None]] = {}  # pid -> (original priority, ctime)

    def apply(self, action: str, pid: int) -> bool:
        if action == "demote":
            return self._demote(pid)
        if action == "throttle":
            return self._limiter.limit(pid)
        if action == "trim":
            return self._trim(pid)
        return False

    def _demote(self, pid: int) -> bool:
        if pid in self._demoted:
            return True  # already demoted by this actuator
        original = self._get_priority(pid)
        if original is None:
            return False
        ctime = self._get_creation_time(pid) if self._get_creation_time is not None else None
        if self._set_priority(pid, proc_actions.BELOW_NORMAL_PRIORITY_CLASS):
            self._demoted[pid] = (original, ctime)
            return True
        return False

    def restore_all(self) -> None:
        for pid, (original, saved_ctime) in list(self._demoted.items()):
            if (
                saved_ctime is not None
                and self._get_creation_time is not None
                and self._get_creation_time(pid) != saved_ctime
            ):
                continue
            self._set_priority(pid, original)
        self._demoted.clear()
        self._limiter.restore_all()

    @property
    def demoted_pids(self) -> frozenset[int]:
        return frozenset(self._demoted)


class WatchdogEngine:
    """Evaluates rules each poll; dispatches an action after a sustained breach.

    Metric samplers are callables ``pid -> value`` (cpu %, ram MB, or the raw
    priority class which is rank-converted internally). A rule fires once per
    ``(rule, pid)``; the action is reverted at :meth:`restore_all` (session end).
    """

    # OS core, display/audio pipeline, anti-cheat, and computa itself must
    # never be demoted/throttled/trimmed by watchdog rules. User apps such as
    # Discord.exe (in NEVER_KILL_IMAGES so ProcessJanitor won't terminate them)
    # ARE intentionally eligible for reversible watchdog demotion unless the
    # user explicitly adds them to abso.yaml process_overrides.protect.
    _NEVER_WATCHDOG_IMAGES: frozenset[str] = frozenset(
        {
            "system",
            "registry",
            "smss.exe",
            "csrss.exe",
            "wininit.exe",
            "services.exe",
            "lsass.exe",
            "winlogon.exe",
            "dwm.exe",
            "svchost.exe",
            "audiodg.exe",
            "explorer.exe",
            "nvcontainer.exe",
            "computa.exe",
            "abso.exe",
            "abso-gui.exe",
            "vgc.exe",
            "vgtray.exe",
            "easyanticheat.exe",
            "easyanticheat_eos.exe",
            "beservice.exe",
            "neacsafe64.exe",
            "faceitservice.exe",
            "eaanticheat.gameservice.exe",
            "sguard64.exe",
            "sguardsvc64.exe",
        }
    )

    @classmethod
    def _default_protected_images(cls) -> frozenset[str]:
        """Return baseline never-touch image names (OS, anti-cheat, user protect)."""
        protected = set(cls._NEVER_WATCHDOG_IMAGES)
        try:
            from abso.core.config import get_config

            cfg = get_config()
            protected.update(name.lower() for name in cfg.process_overrides.protect)
        except Exception:  # noqa: BLE001
            pass
        return frozenset(protected)

    def __init__(
        self,
        rules: Sequence[WatchdogRule],
        *,
        is_online: bool = False,
        actuator: WatchdogActuator | None = None,
        keep_cores: int = 4,
        cpu_sampler: Callable[[int], float | None] | None = None,
        ram_sampler: Callable[[int], float | None] | None = None,
        priority_sampler: Callable[[int], int | None] | None = None,
        clock: Callable[[], float] | None = None,
        protected_images: Collection[str] | None = None,
        game_pid: int | None = None,
    ) -> None:
        allowed = allowed_actions_for(is_online=is_online)
        self._rules = [r for r in rules if rule_is_valid(r) and r.action in allowed]
        self._actuator = actuator or WatchdogActuator(keep_cores=keep_cores)
        self._cpu = cpu_sampler
        self._ram = ram_sampler
        self._priority = priority_sampler
        self._clock = clock or time.monotonic
        self._game_pid = game_pid
        self._self_pid = os.getpid()
        base_protected = self._default_protected_images()
        extra_protected = {name.lower() for name in (protected_images or ())}
        self._protected_images: frozenset[str] = base_protected | extra_protected
        self._sustain_start: dict[tuple[int, int], float] = {}
        self._applied: set[tuple[int, int]] = set()

    @property
    def active_rule_count(self) -> int:
        return len(self._rules)

    def _sample(self, metric: str, pid: int) -> float | None:
        if metric == "cpu" and self._cpu is not None:
            return self._cpu(pid)
        if metric == "ram" and self._ram is not None:
            return self._ram(pid)
        if metric == "priority" and self._priority is not None:
            cls = self._priority(pid)
            return None if cls is None else float(priority_rank(cls))
        return None

    @staticmethod
    def _normalize_processes(
        processes: Sequence[tuple[int, str] | tuple[int, str, int]],
    ) -> list[tuple[int, str, int | None]]:
        """Accept either ``(pid, name)`` or ``(pid, name, ppid)`` tuples."""
        normalized: list[tuple[int, str, int | None]] = []
        for item in processes:
            if len(item) >= 3:
                normalized.append((int(item[0]), str(item[1]), int(item[2])))
            elif len(item) == 2:
                normalized.append((int(item[0]), str(item[1]), None))
        return normalized

    @staticmethod
    def _collect_descendants(
        root_pids: set[int],
        entries: Sequence[tuple[int, str, int | None]],
    ) -> set[int]:
        """Expand *root_pids* to include every child/descendant PID present in *entries*."""
        if not root_pids:
            return set()
        children_by_parent: dict[int, list[int]] = {}
        for pid, _name, ppid in entries:
            if ppid is not None:
                children_by_parent.setdefault(ppid, []).append(pid)
        visited = set(root_pids)
        stack = list(root_pids)
        while stack:
            current = stack.pop()
            for child in children_by_parent.get(current, ()):
                if child not in visited:
                    visited.add(child)
                    stack.append(child)
        return visited

    def tick(
        self,
        processes: Sequence[tuple[int, str] | tuple[int, str, int]],
        *,
        game_pid: int | None = None,
        foreground_pid: int | None = None,
        excluded_pids: Collection[int] = (),
        excluded_images: Collection[str] = (),
    ) -> None:
        if not self._rules:
            return
        now = self._clock()
        entries = self._normalize_processes(processes)
        live_pids = {pid for pid, _name, _ppid in entries}

        # Drop tracking state for exited PIDs so a reused PID starts clean.
        for key in list(self._sustain_start):
            if key[1] not in live_pids:
                self._sustain_start.pop(key, None)
        for key in list(self._applied):
            if key[1] not in live_pids:
                self._applied.discard(key)

        protected_roots: set[int] = {self._self_pid}
        active_game_pid = game_pid if game_pid is not None else self._game_pid
        if active_game_pid is not None:
            protected_roots.add(active_game_pid)
        skip_pids = self._collect_descendants(protected_roots, entries) | set(excluded_pids)
        if foreground_pid is not None:
            skip_pids.add(foreground_pid)
        skip_images = self._protected_images | {img.lower() for img in excluded_images}

        for idx, rule in enumerate(self._rules):
            match = rule.match.lower()
            if match in skip_images:
                continue
            for pid, name, _ppid in entries:
                if pid in skip_pids or name.lower() != match:
                    continue
                key = (idx, pid)
                if key in self._applied:
                    continue
                value = self._sample(rule.metric, pid)
                if value is None or value < rule.threshold:
                    self._sustain_start.pop(key, None)
                    continue
                start = self._sustain_start.setdefault(key, now)
                if (now - start) >= rule.sustain_s and self._actuator.apply(rule.action, pid):
                    self._applied.add(key)
                    logger.info(
                        "Watchdog: %s %s (pid %d) [rule %s %s>=%s sustained %ss]",
                        rule.action, name, pid, rule.match, rule.metric,
                        rule.threshold, rule.sustain_s,
                    )

    def restore_all(self) -> None:
        self._actuator.restore_all()
        self._sustain_start.clear()
        self._applied.clear()
