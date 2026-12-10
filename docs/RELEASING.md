# Cutting a Release

How to publish an ABSO build friends can install without cloning the repo.

## 1. Version bump

Update `abso/__version__.py` (`__version__` and `__version_tuple__`) and
`$script:AppVersion` in `abso/tray/ABSO-Tray.ps1` to the same number (a test
holds them equal; the tray shows it in its header). The `update-check` command
compares release tags against this string, so tag the release
`v<same version>`.

## 2. Build the standalone CLI

From a clean tree on the release commit:

```powershell
.\.venv\Scripts\python.exe build.py cli
```

This produces `dist\computa\` — the backend as a folder (`computa.exe` plus
`_internal\`, with bundled Python, tray scripts, theme packs, and manifests) —
and `dist\computa-portable.exe`, the same backend as one self-contained file.
Verify it on the build machine:

```powershell
.\dist\computa\computa.exe --version
.\dist\computa\computa.exe profiles
```

Note: `dist\computa\` is a one-dir build — `computa.exe` needs the
`_internal\` folder beside it. `dist\computa-portable.exe` is the
single-file portable build for users who want one exe.

Note: `abso.spec` bundles only `themes/default` by default so personal/local
theme packs never leak into release builds (set `ABSO_BUNDLE_LOCAL_THEMES=1`
only for local developer deploys). `build.py installer` also verifies and
refuses to package a backend that bundles any theme other than `default`.

## 3. Publish on GitHub

```powershell
git tag v1.3.0
git push origin master --tags
.\.venv\Scripts\python.exe build.py installer   # dist\computa-setup.exe + dist\SHA256SUMS.txt
gh release create v1.3.0 dist\computa-setup.exe dist\computa-portable.exe `
    dist\SHA256SUMS.txt scripts\install.ps1 `
    --title "computa v1.3.0" --notes "Highlights..."
```

Release assets:

- `computa-setup.exe` — **the** installer: elevated Windows wizard
  (`%ProgramFiles%\computa`, Apps & Features entry, Start Menu shortcuts using
  `computa-tray.exe`, optional system PATH), finish page launches the first-run
  setup window
- `computa-portable.exe` — the same backend as one self-contained file
  (portable path)
- `SHA256SUMS.txt` — SHA-256 digests verified by the boot-time auto-updater
  before executing any silent upgrade
- `install.ps1` — portable console installer for power users

## 4. What users do

1. Download `computa-setup.exe` and double-click it.
2. Accept the single UAC prompt for the elevated install into
   `%ProgramFiles%\computa`, then run the first-run setup window.
3. The first-run window shows what was found on their PC and what setup may do
   (safety snapshot, tray autostart, optional bad-KB removal), asks a
   games/display survey that tunes the tray's profile list to what they actually
   play (via tray-config `hiddenProfiles`), then streams progress. Nothing
   applies a profile — that happens later, from the tray.
4. Uninstalling from Apps & Features runs `computa uninstall --yes` before file
   removal to restore the setup-time baseline cleanly.

On subsequent PC boots, the tray checks GitHub Releases once in the background
(`computa update --auto --stage --json`), verifies `computa-setup.exe` against
`SHA256SUMS.txt`, and silently upgrades installed copies when no game is active
(then relaunches the tray automatically). Users can also run `computa update`
or `computa update-check` manually, or disable `autoUpdate` in
`tray-config.json`. Portable users re-run `install.ps1`.

## Never do this

- **Never zip your working folder as a "release".** Gitignored personal data
  lives there: `backups/` (real system snapshots), `abso.yaml`,
  `workflow.yaml`, personal theme packs, machine-state docs. Release only the
  built `computa-setup.exe`, `computa-portable.exe` and `scripts/install.ps1`.
- Never build a release from a tree with uncommitted changes — `build.py`
  bundles whatever is on disk.
