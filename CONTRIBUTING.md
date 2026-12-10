# Contributing

computa is a Windows 11 per-game optimization CLI, PowerShell system tray, and optional trayless desktop companion UI. Focused, well-tested pull requests are welcome.

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\activate
pip install -e ".[dev]"
pre-commit install
```

Use the `.venv` name — the build/deploy tooling (`build.py`, `AGENTS.md`) refers to `.\.venv\Scripts\python.exe`.

## Conventions

- Python 3.11+ with type hints.
- Ruff (`ruff check .`) enforced in CI and pre-commit.
- `pytest tests/` on pre-push (all unit tests must be strictly hermetic and never mutate host PC state).
- Never modify Windows state outside documented handlers and registry allowlists.
- Every settings handler must implement `detect/audit/apply/backup/restore`.
- Profiles must declare `is_online_profile` and `optimization_target`, preserve user monitor color calibration and Windows pointer speed by default, and default `cpu_partition_policy` to `"background_only"` for gaming lanes.
- When changing built-in profiles, regenerate `abso/tray/profile-catalog-cache.json` (`python scripts/regen_tray_catalog_cache.py`) and `tests/snapshot_golden.json` (`python tests/test_snapshot.py --update`).

## Testing

```powershell
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m pytest tests/ -q
```

When touching `gui/`:

```powershell
cd gui
npm run lint
npx tsc --noEmit
npm run build
npm run test:profile-state
cd src-tauri
cargo test
cargo clippy -- -D warnings
```

The integration test suite touches real Windows state. Only run integration tests on a non-production machine, with admin and explicit `-m integration`.
