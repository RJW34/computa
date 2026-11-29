"""Hermetic tests for FrameTimeBenchmark analysis + PresentMon column casing.

These do not invoke PresentMon: synthetic CaptureResult rows are analyzed
directly, covering the PresentMon 1.x (msBetweenPresents) and 2.x
(MsBetweenPresents) header-casing difference.
"""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import abso.core.benchmark as benchmark
from abso.core.benchmark import CaptureResult, FrameTimeBenchmark


def _capture(rows: list[dict[str, str]]) -> CaptureResult:
    return CaptureResult(
        raw_data=rows,
        process_name="game.exe",
        duration_seconds=1,
        csv_path=__import__("pathlib").Path("unused.csv"),
        timestamp=datetime(2026, 6, 19, 0, 0, 0),
    )


def test_analyze_parses_presentmon_v2_column_casing():
    """PresentMon 2.x emits MsBetweenPresents (capital M)."""
    rows = [{"MsBetweenPresents": "4.0"} for _ in range(100)]
    analysis = FrameTimeBenchmark().analyze(_capture(rows))
    assert analysis.total_frames == 100
    assert round(analysis.avg_fps) == 250  # 1000 / 4ms


def test_analyze_parses_presentmon_v1_column_casing():
    """PresentMon 1.x emitted msBetweenPresents (lowercase m)."""
    rows = [{"msBetweenPresents": "8.0"} for _ in range(100)]
    analysis = FrameTimeBenchmark().analyze(_capture(rows))
    assert analysis.total_frames == 100
    assert round(analysis.avg_fps) == 125  # 1000 / 8ms


def test_analyze_counts_dropped_frames_any_casing():
    rows = [{"MsBetweenPresents": "4.0", "Dropped": "1"} for _ in range(5)]
    rows += [{"MsBetweenPresents": "4.0", "dropped": "0"} for _ in range(5)]
    analysis = FrameTimeBenchmark().analyze(_capture(rows))
    assert analysis.dropped_frame_count == 5
    assert analysis.total_frames == 10


def test_analyze_empty_capture_is_zeroed_not_crash():
    analysis = FrameTimeBenchmark().analyze(_capture([]))
    assert analysis.total_frames == 0
    assert analysis.avg_fps == 0.0


def test_analyze_counts_presentmon_2x_undisplayed_frames_as_dropped():
    """2.x has no Dropped column; a frame that never reached the screen has DisplayedTime NA."""
    rows = [{"MsBetweenPresents": "4.0", "DisplayedTime": "NA"} for _ in range(3)]
    rows += [{"MsBetweenPresents": "4.0", "DisplayedTime": "3.3"} for _ in range(7)]
    analysis = FrameTimeBenchmark().analyze(_capture(rows))
    assert analysis.dropped_frame_count == 3
    assert analysis.total_frames == 10


def test_capture_uses_option_names_presentmon_accepts(tmp_path, monkeypatch):
    """PresentMon exits with usage on any unknown option, so the names must be its own.

    Checked against the option parser in PresentMon v2.3.0 and v2.6.0
    (PresentMon/CommandLine.cpp): the timer option is ``--timed``.
    """
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    bench = FrameTimeBenchmark()
    monkeypatch.setattr(bench, "_find_presentmon", lambda: tmp_path / "PresentMon.exe")
    monkeypatch.setattr(bench, "_parse_csv", lambda csv_path, name: [{"MsBetweenPresents": "4.0"}])
    monkeypatch.setattr(benchmark.subprocess, "run", fake_run)

    bench.capture("game.exe", duration_seconds=45)

    (cmd,) = calls
    options = [arg for arg in cmd if arg.startswith("--")]
    assert options == ["--process_name", "--terminate_after_timed", "--timed", "--output_file"]
    assert cmd[cmd.index("--timed") + 1] == "45"
    assert cmd[cmd.index("--process_name") + 1] == "game.exe"


def test_find_presentmon_prefers_the_copy_kept_next_to_computa(tmp_path, monkeypatch):
    """Release binaries are versioned (PresentMon-2.6.0-x64.exe); the newest name wins."""
    module_file = tmp_path / "abso" / "core" / "benchmark.py"
    tools = tmp_path / "tools" / "presentmon"
    tools.mkdir(parents=True)
    (tools / "PresentMon-2.3.0-x64.exe").write_bytes(b"")
    newest = tools / "PresentMon-2.6.0-x64.exe"
    newest.write_bytes(b"")
    monkeypatch.setattr(benchmark, "__file__", str(module_file))
    monkeypatch.setattr(benchmark, "_PRESENTMON_SEARCH_PATHS", [])
    monkeypatch.setattr(benchmark.shutil, "which", lambda name: None)

    assert FrameTimeBenchmark()._find_presentmon() == newest
