# Security Policy

computa (formerly ABSO) modifies Windows registry keys, services, power plans, and display driver settings. Issues that could result in registry/service corruption, broken backups, arbitrary file/path traversal, or privilege escalation are treated as security findings.

## Trust Boundary

- **Program binaries and tray scripts** are installed under `%ProgramFiles%\computa` (admin-writable only) so unprivileged processes cannot replace executables, theme scripts, or helper tools invoked by elevated runs.
- **Mutable user state** (backups, `.abso_state.json`, `abso.yaml`, logs, reports) lives under `%LOCALAPPDATA%\AdaptiveBattleStationOptimizer`. Elevated processes treat user-writable files as untrusted data and enforce path containment and allowlists (e.g., backup IDs, theme asset paths, tray command actions, and Tauri IPC subcommands).

## Reporting

Open a private GitHub security advisory or contact the maintainer directly. Do not file public issues for vulnerabilities until a fix is available.

## Scope

In-scope:
- Privilege escalation paths (e.g., command injection or untrusted binary/script loading in an elevated process).
- Registry writes outside the documented allowlist (`Multimedia\Tasks\Games`, `Tcpip\Parameters`, `PriorityControl`, `AppCompatFlags`, `GameConfigStore`, `GraphicsDrivers`, etc.).
- Backup/restore round-trip integrity failures or symlink/path-traversal escapes.
- Trust-boundary issues with user-supplied YAML profiles or theme packs.

Out-of-scope:
- Issues requiring physical access or pre-existing administrator privileges (the tool itself requires elevation to tune system settings).
- Hardware-specific behavior on systems without supported display/GPU drivers.
