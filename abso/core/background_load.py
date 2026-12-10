"""Read-only background-load snapshot: which programs are using the machine.

Takes two readings of every process a short interval apart and reports, per
program (grouped by image name), how many processes it runs, how many logical
CPUs' worth of time it used, its memory and its I/O rate. Each group carries a
tag that says what computa does about it, taken from the same sources the
session governor uses:

- ``game``: the game process passed in (or, if none is, the game of the
  governor session named in the steer journal) and its descendants.
- ``moved``: placed on the background cores by the governor's core-partition
  steerer, read from the steerer's own journal.
- ``protected``: on the governor's never-touch list (the launch janitor's
  never-kill images, ``process_overrides.protect`` and the governor's own
  excluded OS processes), so computa never closes it or lowers its priority.

Nothing here changes any process. Only the process list, per-process times,
memory and I/O counters, system CPU times and the memory status are read; no
display, driver, NVIDIA, WMI or registry query is made, so it is safe to run
while a game is running. Processes that cannot be opened (an unelevated run
cannot open every process) are counted, not treated as errors.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import json
import time
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from abso.core.cpu_balancer import (
    LOAD_CUE_GROUP_CPU_PERCENT,
    LOAD_CUE_SYSTEM_CPU_PERCENT,
    enumerate_processes,
    load_kernel32,
    read_process_times,
    read_system_times,
)
from abso.core.partition_steer import PartitionSteerer
from abso.core.proc_actions import PROCESS_MEMORY_COUNTERS, PROCESS_QUERY_LIMITED_INFORMATION

SYNCHRONIZE = 0x00100000
WAIT_OBJECT_0 = 0

TAG_GAME = "game"
TAG_MOVED = "moved"
TAG_PROTECTED = "protected"

# Launchers and shells that only host the real starter. "Started by" skips
# them so a worker started through ``bash -> python`` names the tool that ran
# bash, not bash.
GENERIC_HOSTS: frozenset[str] = frozenset({
    "conhost.exe",
    "openconsole.exe",
    "cmd.exe",
    "powershell.exe",
    "pwsh.exe",
    "bash.exe",
    "sh.exe",
    "py.exe",
    "pyw.exe",
    "wsl.exe",
    "wslhost.exe",
})


class IO_COUNTERS(ctypes.Structure):
    """Win32 IO_COUNTERS (GetProcessIoCounters)."""

    _fields_ = [
        ("ReadOperationCount", ctypes.c_ulonglong),
        ("WriteOperationCount", ctypes.c_ulonglong),
        ("OtherOperationCount", ctypes.c_ulonglong),
        ("ReadTransferCount", ctypes.c_ulonglong),
        ("WriteTransferCount", ctypes.c_ulonglong),
        ("OtherTransferCount", ctypes.c_ulonglong),
    ]


class MEMORYSTATUSEX(ctypes.Structure):
    """Win32 MEMORYSTATUSEX (GlobalMemoryStatusEx)."""

    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


@dataclass(frozen=True)
class ProcessReading:
    """One process at one moment. ``creation_time`` is ``None`` when unreadable."""

    pid: int
    parent_pid: int
    image: str
    creation_time: int | None
    cpu_time: int = 0  # kernel + user, 100 ns units
    working_set: int = 0  # bytes
    io_bytes: int = 0  # read + write transfer, bytes


@dataclass(frozen=True)
class LoadReading:
    """Every process plus system CPU times and memory at one moment."""

    taken_at: float  # time.monotonic()
    system_times: tuple[int, int, int] | None  # idle, kernel (incl. idle), user
    ram_total: int
    ram_available: int
    processes: dict[int, ProcessReading]


class LoadSampler:
    """Reads the process table and per-process counters. Changes nothing.

    Args:
        kernel32: Injectable kernel32 for tests; defaults to the governor's
            prototyped handle plus the few extra calls this sampler needs.
    """

    def __init__(self, kernel32: Any | None = None) -> None:
        if kernel32 is None:
            kernel32 = load_kernel32()
            kernel32.K32GetProcessMemoryInfo.restype = wintypes.BOOL
            kernel32.K32GetProcessMemoryInfo.argtypes = [
                wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
            ]
            kernel32.GetProcessIoCounters.restype = wintypes.BOOL
            kernel32.GetProcessIoCounters.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
            kernel32.GlobalMemoryStatusEx.restype = wintypes.BOOL
            kernel32.GlobalMemoryStatusEx.argtypes = [ctypes.c_void_p]
            kernel32.WaitForSingleObject.restype = wintypes.DWORD
            kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self._kernel32 = kernel32

    def read(self) -> LoadReading:
        """Take one reading of every process (one toolhelp snapshot)."""
        k = self._kernel32
        taken_at = time.monotonic()
        system_times = read_system_times(k)
        processes: dict[int, ProcessReading] = {}
        for pid, image, parent_pid in enumerate_processes(k):
            handle = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid) if pid else None
            if not handle:
                processes[pid] = ProcessReading(pid, parent_pid, image, None)
                continue
            try:
                times = read_process_times(k, handle)
                memory = PROCESS_MEMORY_COUNTERS()
                memory.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
                working_set = (
                    memory.WorkingSetSize
                    if k.K32GetProcessMemoryInfo(handle, ctypes.byref(memory), memory.cb)
                    else 0
                )
                io = IO_COUNTERS()
                io_bytes = (
                    io.ReadTransferCount + io.WriteTransferCount
                    if k.GetProcessIoCounters(handle, ctypes.byref(io))
                    else 0
                )
            finally:
                k.CloseHandle(handle)
            if times is None:
                processes[pid] = ProcessReading(pid, parent_pid, image, None)
                continue
            creation, kernel_time, user_time = times
            processes[pid] = ProcessReading(
                pid, parent_pid, image, creation, kernel_time + user_time, working_set, io_bytes
            )

        status = MEMORYSTATUSEX()
        status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if not k.GlobalMemoryStatusEx(ctypes.byref(status)):
            status.ullTotalPhys = status.ullAvailPhys = 0
        return LoadReading(
            taken_at, system_times, int(status.ullTotalPhys), int(status.ullAvailPhys), processes
        )

    def open_owner(self, pid: int) -> int | None:
        """Open a wait handle on ``pid``; the handle outlives PID reuse."""
        return self._kernel32.OpenProcess(SYNCHRONIZE, False, pid) or None

    def owner_exited(self, handle: int) -> bool:
        """Return ``True`` once the process behind ``handle`` has exited."""
        return self._kernel32.WaitForSingleObject(handle, 0) == WAIT_OBJECT_0

    def close_owner(self, handle: int) -> None:
        """Release the wait handle opened by ``open_owner``."""
        self._kernel32.CloseHandle(handle)


def trusted_parents(processes: dict[int, ProcessReading]) -> dict[int, int]:
    """Map pid -> parent pid only where the parent link can be trusted.

    Parent PIDs are reused by Windows, so a parent counts only when it is in
    the same snapshot and was created before the child.
    """
    parents: dict[int, int] = {}
    for proc in processes.values():
        parent = processes.get(proc.parent_pid)
        if (
            parent is not None
            and parent.pid != proc.pid
            and proc.creation_time is not None
            and parent.creation_time is not None
            and parent.creation_time < proc.creation_time
        ):
            parents[proc.pid] = parent.pid
    return parents


def started_by(pid: int, processes: dict[int, ProcessReading], parents: dict[int, int]) -> str | None:
    """Name the nearest ancestor with another image that is not a generic host."""
    own = processes[pid].image.lower()
    current = pid
    for _ in range(64):
        parent_pid = parents.get(current)
        if parent_pid is None:
            return None
        image = processes[parent_pid].image
        if image.lower() != own and image.lower() not in GENERIC_HOSTS:
            return image
        current = parent_pid
    return None


def read_steer_journal(
    journal_path: Path, processes: dict[int, ProcessReading], game_pid: int | None
) -> tuple[int | None, dict[int, str]]:
    """Return ``(game_pid, {pid: image})`` from the core-partition steer journal.

    The journal belongs to the governor of one game session. It is trusted
    only while that game is alive (and is the game asked about, when one is
    given); a background PID counts only if it still runs the image the
    journal recorded. Returns ``(None, {})`` when there is nothing to trust.
    """
    try:
        data = json.loads(journal_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None, {}
    if not isinstance(data, dict):
        return None, {}
    journal_game = data.get("game_pid")
    if not isinstance(journal_game, int) or journal_game not in processes:
        return None, {}
    if game_pid is not None and journal_game != game_pid:
        return None, {}
    game_ct = data.get("game_creation_time")
    game_proc = processes[journal_game]
    if (
        isinstance(game_ct, int)
        and game_proc.creation_time is not None
        and game_proc.creation_time != game_ct
    ):
        return None, {}
    background = data.get("background")
    raw_bg_cts = data.get("background_creation_times")
    bg_cts = raw_bg_cts if isinstance(raw_bg_cts, dict) else {}
    steered: dict[int, str] = {}
    if isinstance(background, dict):
        for key, name in background.items():
            if not str(key).isdigit() or not isinstance(name, str):
                continue
            proc = processes.get(int(key))
            if proc is None or proc.image.lower() != name.lower():
                continue
            saved_ct = bg_cts.get(str(key))
            if (
                isinstance(saved_ct, int)
                and proc.creation_time is not None
                and proc.creation_time != saved_ct
            ):
                continue
            steered[proc.pid] = proc.image
    return journal_game, steered


def summarize(
    before: LoadReading,
    after: LoadReading,
    *,
    logical_cpus: int,
    protected: Iterable[str],
    game_pid: int | None = None,
    steered: dict[int, str] | None = None,
    top: int = 15,
) -> dict[str, Any]:
    """Build the ``load`` payload from two readings.

    Args:
        before: The earlier reading.
        after: The later reading; it decides which processes are listed.
        logical_cpus: Logical CPU count (1.00 core = one of them fully busy).
        protected: Lower-case image names on the governor's never-touch list.
        game_pid: The game process, when one is running.
        steered: ``{pid: image}`` moved to the background cores.
        top: How many groups to list (the cue always considers all of them).

    Returns:
        A JSON-ready dict; see ``docs/API.md`` for the fields.
    """
    protected_lower = {name.lower() for name in protected}
    steered = steered or {}
    elapsed = max(after.taken_at - before.taken_at, 1e-6)
    capacity = elapsed * 10_000_000 * logical_cpus

    cpu_percent = 0.0
    if before.system_times and after.system_times:
        idle = after.system_times[0] - before.system_times[0]
        total = (after.system_times[1] - before.system_times[1]) + (
            after.system_times[2] - before.system_times[2]
        )
        if total > 0:
            cpu_percent = min(100.0, max(0.0, 100.0 * (1.0 - idle / total)))

    parents = trusted_parents(after.processes)
    game_pids: set[int] = set()
    if game_pid is not None and game_pid in after.processes:
        game_pids = {game_pid} | PartitionSteerer.compute_descendants(parents, game_pid)

    groups: dict[tuple[str, str | None], dict[str, Any]] = {}
    unreadable_total = 0
    listed = 0
    for proc in after.processes.values():
        if proc.pid == 0:  # System Idle Process: idle time, not a program
            continue
        listed += 1
        if proc.pid in game_pids:
            tag: str | None = TAG_GAME
        elif proc.pid in steered:
            tag = TAG_MOVED
        elif proc.image.lower() in protected_lower or proc.pid <= 4:
            tag = TAG_PROTECTED
        else:
            tag = None
        group = groups.setdefault((proc.image.lower(), tag), {
            "image": proc.image,
            "processes": 0,
            "cpu_time": 0,
            "ram_bytes": 0,
            "io_bytes": 0,
            "unreadable": 0,
            "tag": tag,
            "starters": Counter(),
        })
        group["processes"] += 1
        if proc.creation_time is None:
            group["unreadable"] += 1
            unreadable_total += 1
            continue
        group["ram_bytes"] += proc.working_set
        prev = before.processes.get(proc.pid)
        if prev is not None and prev.creation_time == proc.creation_time:
            group["cpu_time"] += max(0, proc.cpu_time - prev.cpu_time)
            group["io_bytes"] += max(0, proc.io_bytes - prev.io_bytes)
        starter = started_by(proc.pid, after.processes, parents)
        if starter:
            group["starters"][starter] += 1

    rows: list[dict[str, Any]] = []
    for group in groups.values():
        cores = group["cpu_time"] / (elapsed * 10_000_000)
        starter, starter_count = (group["starters"].most_common(1) or [(None, 0)])[0]
        rows.append({
            "image": group["image"],
            "processes": group["processes"],
            "cores": round(cores, 2),
            "cpu_percent": round(100.0 * group["cpu_time"] / capacity, 1),
            "ram_bytes": group["ram_bytes"],
            "io_bytes_per_s": int(group["io_bytes"] / elapsed),
            "unreadable": group["unreadable"],
            "tag": group["tag"],
            "started_by": starter,
            "started_by_processes": starter_count,
        })
    rows.sort(key=lambda row: (-row["cores"], -row["ram_bytes"], row["image"].lower()))

    background = [row for row in rows if row["tag"] != TAG_GAME]
    heaviest = background[0] if background else None
    cue: dict[str, Any] = {
        "notable": False,
        "text": None,
        "detail": None,
        "image": None,
        "processes": 0,
        "cores": 0.0,
        "tag": None,
        "sustained_s": 0.0,
    }
    if heaviest is not None:
        count = f" x{heaviest['processes']}" if heaviest["processes"] > 1 else ""
        cores = heaviest["cores"]
        cores_text = f"{cores:.0f}" if cores >= 10 else f"{cores:.1f}"
        detail = f"{heaviest['image']}{count} using {cores_text} of {logical_cpus} CPUs"
        cue.update(
            notable=(
                cpu_percent >= LOAD_CUE_SYSTEM_CPU_PERCENT
                and heaviest["cpu_percent"] >= LOAD_CUE_GROUP_CPU_PERCENT
            ),
            text=f"CPU {cpu_percent:.0f}% - {detail}",
            detail=detail,
            image=heaviest["image"],
            processes=heaviest["processes"],
            cores=cores,
            tag=heaviest["tag"],
        )

    game = None
    if game_pids:
        game = {
            "pid": game_pid,
            "image": after.processes[game_pid].image,
            "processes": len(game_pids),
        }

    return {
        "sampled_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "interval_s": round(elapsed, 2),
        "logical_cpus": logical_cpus,
        "cpu_percent": round(cpu_percent, 1),
        "cores_in_use": round(cpu_percent / 100.0 * logical_cpus, 1),
        "ram_total_bytes": after.ram_total,
        "ram_available_bytes": after.ram_available,
        "process_count": listed,
        "unreadable_processes": unreadable_total,
        "game": game,
        "group_count": len(rows),
        "groups": rows[:top],
        "cue": cue,
        "thresholds": {
            "system_cpu_percent": LOAD_CUE_SYSTEM_CPU_PERCENT,
            "group_cpu_percent": LOAD_CUE_GROUP_CPU_PERCENT,
        },
    }


def stream_snapshots(
    sampler: LoadSampler,
    build: Callable[[LoadReading, LoadReading], dict[str, Any]],
    write: Callable[[dict[str, Any]], None],
    *,
    interval_s: float,
    samples: int,
    should_stop: Callable[[], bool],
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Read, wait, read, and hand each snapshot to ``write``.

    Each snapshot covers the interval since the previous reading, so a long
    stream costs one reading per interval. ``cue.sustained_s`` says how long
    the cue has been notable without a break. Stops after ``samples``
    snapshots (``0`` = no limit) or when ``should_stop`` returns ``True``,
    which is checked every 100 ms. Returns the number of snapshots written.
    """
    previous = sampler.read()
    notable_since: float | None = None
    written = 0
    while True:
        deadline = clock() + interval_s
        while clock() < deadline:
            if should_stop():
                return written
            sleep(min(0.1, max(0.0, deadline - clock())))
        current = sampler.read()
        snapshot = build(previous, current)
        if snapshot["cue"]["notable"]:
            if notable_since is None:
                notable_since = current.taken_at
            snapshot["cue"]["sustained_s"] = round(current.taken_at - notable_since, 1)
        else:
            notable_since = None
        write(snapshot)
        written += 1
        previous = current
        if samples and written >= samples:
            return written
