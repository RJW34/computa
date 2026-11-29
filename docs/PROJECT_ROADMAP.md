# Project Roadmap

Audit date: 2026-06-24
Project: RJW34/computa
Family: Windows gaming performance and private ops
Current publication stance: DO_NOT_PUBLISH_YET

## Current Intent

Project-specific product candidate; complete public shape requires docs, tests, provenance, and boundary decisions.

## Documentation Audit

- Remote default-branch docs counted: 39
- Local/remediation docs counted: 40
- Key docs present: AGENT_PROJECT_STATUS, AGENTS, GitHub/CI docs, LICENSE, README, release checklist, SECURITY
- Inspection note: Remote default branch inventory plus local/remediation shallow docs where available.

## Existing Documentation Sample

- .github/workflows/ci.yml
- .github\workflows\ci.yml
- AGENTS.md
- CHANGELOG.md
- CONTRIBUTING.md
- docs/AGENT_PROTOCOL.md
- docs/API.md
- docs/archive/2.0_OVERHAUL_GUIDE.md
- docs/archive/abso_claude_agent_improvement_specification.md
- docs/archive/CLAUDE_AGENT_HANDOFF_2026-02-11.md
- docs/archive/CLAUDE_AGENT_HANDOFF_2026-02-18.md
- docs/archive/CLAUDE_AGENT_HANDOFF.md

## Documentation Scaffold To Add

- private/public boundary
- credential/history remediation plan
- fresh-extract plan
- owner decision record

## Completion Roadmap

- Keep diagnostic public before optimizer mutations.
- Prove rollback/restore for every mutating optimizer path.
- Separate private cockpit/topology from public diagnostics.
- Add live disposable-machine verification before release.

## Feature And Hardening Backlog

- Keep all machine-changing flows behind dry-run, backup, and rollback paths.
- Document hardware/driver assumptions and report formats.
- Add smoke tests for diagnostics that must not mutate host state.

## Deferred: Rename Internals From `abso` To `computa`

Owner decision, 2026-11-27: do this eventually, not now. The product, the CLI
(`computa.exe`) and the repository already carry the new name. Everything
below still carries the old one.

What would move (sized on 2026-11-27):

- The Python package `abso/` (182 tracked files; 252 files import it), the
  `pyproject.toml` project name and `abso` entry point, `abso.spec` and
  `abso.manifest`.
- The 13 tray scripts named `ABSO-*`, the `ABSO-Tray-Startup` scheduled task
  and the `Global\ABSO_Tray_SingleInstance_v2` mutex.
- The install root `%LOCALAPPDATA%\AdaptiveBattleStationOptimizer` (46
  mentions in 23 files), `abso-gui.exe` and `%APPDATA%\ABSO`.
- User-facing files: `abso.yaml`, `.abso_state.json` and `~/.abso/profiles/`.
- Nine `ABSO_*` environment variables.
- Documentation, and the local checkout folder name.

Why it is not a find-and-replace:

- Existing installs keep their config, active-profile state, backups (the
  setup baseline included) and user YAML profiles under the old paths. The
  rename needs a tested migration and a way back, or users lose them.
- The running tray, the installer and `health` find the scheduled task, the
  mutex and the runtime marker by name. An old and a new tray must never run
  side by side.
- The installer has to upgrade an existing install in place, not leave a
  second copy next to it.
- Tray script hashes are recorded in `tray-runtime.json`, so renaming the
  scripts needs a deploy and a tray restart in the same step.
- The test suite (about 3,500 tests) and the PyInstaller spec refer to the
  package by name.

Suggested order when it is picked up:

1. Package and imports, keeping `python -m abso` working through a shim.
2. Installed paths, with the migration proven on a disposable machine.
3. Tray scripts, scheduled task and mutex together in one deploy.
4. Environment variables, honoring the old names for one release.
5. Documentation.

Do not run it alongside the ownership-ledger or NVIDIA-undo work; they touch
the same files.

## Blockers And Constraints

- not public-ready without fresh extraction or owner decision

## Next Allowed Local Action

Write boundary/status docs and decide keep-private versus fresh extract.

## Acceptance Criteria For This Roadmap

- The README describes the actual current workflow and does not overstate completion.
- Setup, test, security, and release notes are present or intentionally marked not applicable.
- Public/private boundaries, credentials, generated artifacts, and provenance are documented before publication or promotion.

