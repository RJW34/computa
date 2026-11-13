# Agent Start Here

> **Freshly cloned onto a new PC? Read `docs/NEW_MACHINE_SETUP.md` FIRST.**
> The live-state docs below (this file's "Current Live-PC Constraint" section and
> `docs/CURRENT_AGENT_BRIEFING.md`) describe one specific machine that was
> mid-debug on Overwatch 2 monitor flicker. On a fresh clone, nothing is deployed
> or applied yet — re-establish this machine's state before trusting any
> live-state claim, and do not assume the live-PC mutation exception transfers.

This repository is usually edited by agents that arrive with no prior session
context. Read these files before making behavior changes:

1. `docs/NEW_MACHINE_SETUP.md` - fresh-clone / new-PC onboarding. What ABSO is,
   how to set up the dev environment, how to establish this machine's real state,
   and why the live-state docs may describe a different box.
2. `docs/CURRENT_AGENT_BRIEFING.md` - live truth for the machine it was last
   updated on, including active profile, installed build, monitor-flicker state,
   deploy evidence, and the immediate safe next action. Re-verify before trusting.
3. `docs/AGENT_PROTOCOL.md` - durable workflow, architecture patterns, live-PC
   testing policy, and open backlog.
4. `README.md` and `docs/INDEX.md` - current product surface and documentation
   map.
5. `docs/TROUBLESHOOTING.md` - user-facing runtime guidance, especially for
   secondary-monitor black flashes.

`docs/archive/` is historical. Do not use archived handoffs or deprecated
snapshots as current state unless the active briefing explicitly tells you to.

## Current Live-PC Constraint

The active profile, installed build hashes, tray PID, and reboot-pending state
change often and live **only** in `docs/CURRENT_AGENT_BRIEFING.md` (machine-
local, gitignored). Do not trust any profile name written here; read the
briefing, then confirm with the read-only commands below.

Durable rules that do not change per session:

- The installed backend is `computa.exe` (there is no `abso.exe` any more);
  the GUI is `abso-gui.exe`; both live in
  `%LOCALAPPDATA%\AdaptiveBattleStationOptimizer`.
- The primary display is a 2560x1440 300 Hz VRR-capable panel plus a
  2560x1440 ~60 Hz secondary. Mixed-refresh topology warnings in `health` are
  expected and are not an error.
- Overwatch 2 G-SYNC lanes persist a static `refresh - 3` cap (`297` at
  300 Hz) in `Settings_v0.ini`, with the NVIDIA driver limiter Off. NVIDIA Reflex may
  pace runtime FPS lower (an observed `276` is Reflex pacing, not drift); do
  not replace the persisted `297` with an observed value.
- The OW2 G-SYNC HDR pair intentionally shares the borderless/windowed VRR
  display path: `overwatch2-gsync-hdr` stops capture/overlay processes,
  `overwatch2-gsync-hdr-capture` keeps them alive. Borderless/windowed OW2 is
  not drift for these lanes.
- Do not run full profile apply, live display reset, HDR off/on cycling, DWM
  restart, or the graphics-driver hotkey just because the secondary monitor
  flickers unless the user explicitly asks. Any remaining
  `GraphicsSettingsHandler.mpo_disabled` warning is a reboot-gated local
  mitigation, not an FPS-cap problem.

Safe evidence commands:

```powershell
& "$env:LOCALAPPDATA\AdaptiveBattleStationOptimizer\computa.exe" display-diagnostics --json
& "$env:LOCALAPPDATA\AdaptiveBattleStationOptimizer\computa.exe" state --json --verify
& "$env:LOCALAPPDATA\AdaptiveBattleStationOptimizer\computa.exe" health --json
& "$env:LOCALAPPDATA\AdaptiveBattleStationOptimizer\computa.exe" verify <active-profile> --json
```

## Deploy And Verify

Use the deploy helper instead of hand-copying installed runtime files:

```powershell
.\.venv\Scripts\python.exe build.py deploy
.\.venv\Scripts\python.exe build.py deploy-existing
```

After code changes, run focused tests for the touched area, then `ruff check .`.
Run the full pytest suite before a deploy when behavior changed. Avoid live
display/profile transaction tests for the flicker/FPS investigation unless the
user explicitly authorizes them; prefer read-only verify/health diagnostics.

## Worktree Rule

This worktree may contain many uncommitted changes from prior agent sessions.
Do not revert files wholesale. If a local change is unrelated, leave it alone.
If it affects your task, understand it and build on it.
