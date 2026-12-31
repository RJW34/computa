// Prevents additional console window on Windows in release
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

#[cfg(windows)]
use std::ffi::c_void;
use std::ffi::OsStr;
#[cfg(windows)]
use std::os::windows::ffi::OsStrExt;
#[cfg(windows)]
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::Mutex;
use tauri::Manager;

/// State to track the currently active profile in the GUI session.
/// The PowerShell system tray is the primary tray; this desktop GUI is a
/// trayless optional companion window that exits cleanly on window close.
struct AppState {
    active_profile: Mutex<Option<String>>,
}

const ALLOWED_CLI_COMMANDS: &[&str] = &[
    "apply",
    "audit",
    "backup-create",
    "backup-delete",
    "backups",
    "config",
    "detect",
    "games",
    "gui-init",
    "health",
    "profiles",
    "report",
    "restore",
    "state",
    "timer",
    "verify",
];

fn is_allowed_subcommand(command: &str) -> bool {
    ALLOWED_CLI_COMMANDS.contains(&command)
}

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x08000000;

fn hidden_command(program: impl AsRef<OsStr>) -> Command {
    let mut command = Command::new(program);
    #[cfg(windows)]
    {
        command.creation_flags(CREATE_NO_WINDOW);
    }
    command
}

#[cfg(windows)]
#[link(name = "shell32")]
unsafe extern "system" {
    fn ShellExecuteW(
        hwnd: *mut c_void,
        lp_operation: *const u16,
        lp_file: *const u16,
        lp_parameters: *const u16,
        lp_directory: *const u16,
        n_show_cmd: i32,
    ) -> isize;
}

#[cfg(windows)]
#[link(name = "user32")]
unsafe extern "system" {
    fn MessageBoxW(
        hwnd: *mut c_void,
        lp_text: *const u16,
        lp_caption: *const u16,
        u_type: u32,
    ) -> i32;
}

#[cfg(windows)]
#[link(name = "kernel32")]
unsafe extern "system" {
    fn GetCurrentProcess() -> *mut c_void;
    fn CloseHandle(h_object: *mut c_void) -> i32;
}

#[cfg(windows)]
#[link(name = "advapi32")]
unsafe extern "system" {
    fn OpenProcessToken(
        process_handle: *mut c_void,
        desired_access: u32,
        token_handle: *mut *mut c_void,
    ) -> i32;
    fn GetTokenInformation(
        token_handle: *mut c_void,
        token_information_class: u32,
        token_information: *mut c_void,
        token_information_length: u32,
        return_length: *mut u32,
    ) -> i32;
}

#[cfg(windows)]
const TOKEN_QUERY: u32 = 0x0008;
#[cfg(windows)]
const TOKEN_ELEVATION_CLASS: u32 = 20;

#[cfg(windows)]
#[repr(C)]
struct TokenElevation {
    token_is_elevated: u32,
}

#[cfg(windows)]
fn to_wide(value: &OsStr) -> Vec<u16> {
    value.encode_wide().chain(std::iter::once(0)).collect()
}

#[cfg(windows)]
fn quote_windows_arg(arg: &OsStr) -> String {
    let arg = arg.to_string_lossy();
    if arg.is_empty() || arg.chars().any(|c| c.is_whitespace() || c == '"') {
        let mut result = String::from("\"");
        let mut backslashes = 0usize;

        for ch in arg.chars() {
            match ch {
                '\\' => backslashes += 1,
                '"' => {
                    result.push_str(&"\\".repeat(backslashes * 2 + 1));
                    result.push('"');
                    backslashes = 0;
                }
                _ => {
                    if backslashes > 0 {
                        result.push_str(&"\\".repeat(backslashes));
                        backslashes = 0;
                    }
                    result.push(ch);
                }
            }
        }

        if backslashes > 0 {
            result.push_str(&"\\".repeat(backslashes * 2));
        }
        result.push('"');
        result
    } else {
        arg.into_owned()
    }
}

#[cfg(windows)]
fn relaunch_self_elevated() -> Result<(), String> {
    let exe = std::env::current_exe().map_err(|e| format!("current_exe failed: {}", e))?;
    let exe_dir = exe
        .parent()
        .ok_or_else(|| "Could not resolve executable directory".to_string())?;

    let args = std::env::args_os()
        .skip(1)
        .map(|arg| quote_windows_arg(&arg))
        .collect::<Vec<_>>()
        .join(" ");

    let operation = to_wide(OsStr::new("runas"));
    let file = to_wide(exe.as_os_str());
    let directory = to_wide(exe_dir.as_os_str());
    let parameters = if args.is_empty() {
        None
    } else {
        Some(to_wide(OsStr::new(&args)))
    };

    let result = unsafe {
        ShellExecuteW(
            std::ptr::null_mut(),
            operation.as_ptr(),
            file.as_ptr(),
            parameters
                .as_ref()
                .map_or(std::ptr::null(), |value| value.as_ptr()),
            directory.as_ptr(),
            1,
        )
    };

    if result <= 32 {
        return Err(format!("ShellExecuteW returned {}", result));
    }

    Ok(())
}

#[cfg(windows)]
fn show_elevation_error(message: &str) {
    let title = to_wide(OsStr::new("computa"));
    let body = to_wide(OsStr::new(message));
    unsafe {
        let _ = MessageBoxW(
            std::ptr::null_mut(),
            body.as_ptr(),
            title.as_ptr(),
            0x00000010,
        );
    }
}

#[cfg(windows)]
fn ensure_gui_admin() {
    if is_admin() {
        return;
    }

    if let Err(error) = relaunch_self_elevated() {
        show_elevation_error(&format!(
            "computa GUI requires administrator privileges to manage system settings.\n\n{}",
            error
        ));
        std::process::exit(1);
    }

    std::process::exit(0);
}

#[cfg(not(windows))]
fn ensure_gui_admin() {}

#[cfg(test)]
fn resolve_sidecar_path(
    exe_dir: Option<&Path>,
    resource_dir: Option<&Path>,
    is_file: impl Fn(&Path) -> bool,
) -> Option<PathBuf> {
    resolve_sidecar_path_with_roots(exe_dir, resource_dir, &[], is_file)
}

fn resolve_sidecar_path_with_roots(
    exe_dir: Option<&Path>,
    resource_dir: Option<&Path>,
    extra_install_dirs: &[PathBuf],
    is_file: impl Fn(&Path) -> bool,
) -> Option<PathBuf> {
    let mut installed_dirs = Vec::new();
    if let Some(dir) = exe_dir {
        installed_dirs.push(dir.to_path_buf());
    }
    if let Some(dir) = resource_dir {
        installed_dirs.push(dir.to_path_buf());
        installed_dirs.push(dir.join("binaries"));
    }
    for dir in extra_install_dirs {
        installed_dirs.push(dir.clone());
    }

    // A freshly deployed computa.exe must win over an older bundled abso.exe.
    for filename in ["computa.exe", "abso.exe"] {
        for dir in &installed_dirs {
            let path = dir.join(filename);
            if is_file(&path) {
                return Some(path);
            }
        }
    }

    // Development-mode lookup relative to src-tauri, gui, or repo root.
    if cfg!(debug_assertions) {
        for filename in ["computa.exe", "abso.exe"] {
            for dir in [
                "../../dist/computa",
                "../dist/computa",
                "dist/computa",
                "../../dist",
                "../dist",
                "dist",
            ] {
                let path = Path::new(dir).join(filename);
                if is_file(&path) {
                    return Some(path);
                }
            }
        }
    }
    None
}

fn find_sidecar_path(app_handle: Option<&tauri::AppHandle>) -> Option<PathBuf> {
    let exe = std::env::current_exe().ok();
    let resource_dir = app_handle.and_then(|handle| handle.path().resource_dir().ok());
    let mut extra_dirs = Vec::new();
    if let Ok(pf) = std::env::var("PROGRAMFILES") {
        extra_dirs.push(PathBuf::from(pf).join("computa"));
    }
    // Never resolve an elevated backend binary from user-writable %LOCALAPPDATA%:
    // a medium-integrity process could plant computa.exe there to hijack elevation.
    if !is_admin() {
        if let Ok(local) = std::env::var("LOCALAPPDATA") {
            extra_dirs.push(PathBuf::from(local).join("AdaptiveBattleStationOptimizer"));
        }
    }
    resolve_sidecar_path_with_roots(
        exe.as_deref().and_then(Path::parent),
        resource_dir.as_deref(),
        &extra_dirs,
        Path::is_file,
    )
}

/// Debug builds may fall back to the local Python interpreter; release builds
/// NEVER invoke an untrusted `python` binary from PATH.
fn should_use_python(_app_handle: Option<&tauri::AppHandle>) -> bool {
    cfg!(debug_assertions)
}

/// Get the path to the project root (debug mode only).
fn get_project_root() -> PathBuf {
    std::env::current_dir()
        .map(|p| {
            p.parent()
                .and_then(|p| p.parent())
                .map(|p| p.to_path_buf())
                .unwrap_or_else(|| p.clone())
        })
        .unwrap_or_else(|_| PathBuf::from("."))
}

/// Run an allowlisted computa CLI command without blocking the Tokio runtime.
#[tauri::command]
async fn run_abso_command(
    app_handle: tauri::AppHandle,
    command: String,
    args: Vec<String>,
) -> Result<String, String> {
    if !is_allowed_subcommand(&command) {
        return Err(format!("Disallowed CLI subcommand: {}", command));
    }
    if args.len() > 64 || args.iter().any(|arg| arg.contains('\0')) {
        return Err("Invalid CLI arguments".to_string());
    }

    let use_python = should_use_python(Some(&app_handle));
    let sidecar_path = if use_python {
        None
    } else {
        Some(find_sidecar_path(Some(&app_handle)).ok_or_else(|| {
            "computa.exe backend not found in install directory or application resources"
                .to_string()
        })?)
    };

    let output = tauri::async_runtime::spawn_blocking(move || {
        if use_python {
            hidden_command("python")
                .args(["-m", "abso", &command])
                .args(&args)
                .current_dir(get_project_root())
                .output()
                .map_err(|e| format!("Failed to execute Python command: {}", e))
        } else {
            let path = sidecar_path.expect("checked above");
            hidden_command(&path)
                .arg(&command)
                .args(&args)
                .output()
                .map_err(|e| format!("Failed to execute backend: {} (path: {:?})", e, path))
        }
    })
    .await
    .map_err(|e| format!("Backend worker task failed: {}", e))??;

    if output.status.success() {
        Ok(String::from_utf8_lossy(&output.stdout).to_string())
    } else {
        let stderr = String::from_utf8_lossy(&output.stderr).to_string();
        let stdout = String::from_utf8_lossy(&output.stdout).to_string();
        Err(format!(
            "Command failed (exit code {:?}):\nstderr: {}\nstdout: {}",
            output.status.code(),
            stderr,
            stdout
        ))
    }
}

/// Run an allowlisted computa CLI command with JSON output.
#[tauri::command]
async fn run_abso_json(
    app_handle: tauri::AppHandle,
    command: String,
    args: Vec<String>,
) -> Result<String, String> {
    let mut full_args = args;
    full_args.push("--json".to_string());

    run_abso_command(app_handle, command, full_args).await
}

/// Check if running as administrator via Win32 token elevation (no `net session`
/// subprocess, works even when LanmanServer is stopped).
#[tauri::command]
fn is_admin() -> bool {
    #[cfg(windows)]
    {
        unsafe {
            let mut token: *mut c_void = std::ptr::null_mut();
            if OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &mut token) == 0 {
                return false;
            }
            let mut elevation = TokenElevation {
                token_is_elevated: 0,
            };
            let mut returned_len: u32 = 0;
            let ok = GetTokenInformation(
                token,
                TOKEN_ELEVATION_CLASS,
                (&mut elevation as *mut TokenElevation).cast::<c_void>(),
                std::mem::size_of::<TokenElevation>() as u32,
                &mut returned_len,
            );
            let _ = CloseHandle(token);
            ok != 0 && elevation.token_is_elevated != 0
        }
    }

    #[cfg(not(windows))]
    {
        false
    }
}

/// Get info about the CLI backend being used.
#[tauri::command]
fn get_backend_info(app_handle: tauri::AppHandle) -> serde_json::Value {
    let using_python = should_use_python(Some(&app_handle));
    let sidecar_path = find_sidecar_path(Some(&app_handle));

    serde_json::json!({
        "mode": if using_python { "python" } else { "bundled" },
        "sidecar_path": sidecar_path.as_ref().map(|p| p.to_string_lossy().to_string()).unwrap_or_default(),
        "sidecar_exists": sidecar_path.as_ref().is_some_and(|p| p.exists()),
    })
}

/// Get the currently active profile cached by the GUI window.
#[tauri::command]
fn get_active_profile(state: tauri::State<AppState>) -> Option<String> {
    state
        .active_profile
        .lock()
        .ok()
        .and_then(|guard| guard.clone())
}

/// Set the active profile cached by the GUI window.
#[tauri::command]
fn set_active_profile(state: tauri::State<AppState>, profile_id: Option<String>) {
    if let Ok(mut guard) = state.active_profile.lock() {
        *guard = profile_id;
    } else {
        eprintln!("Failed to set active profile: mutex poisoned");
    }
}

fn main() {
    ensure_gui_admin();

    tauri::Builder::default()
        .manage(AppState {
            active_profile: Mutex::new(None),
        })
        .invoke_handler(tauri::generate_handler![
            run_abso_command,
            run_abso_json,
            is_admin,
            get_backend_info,
            get_active_profile,
            set_active_profile,
        ])
        .run(tauri::generate_context!())
        .expect("error while running computa GUI");
}

#[cfg(test)]
mod sidecar_tests {
    use super::*;

    fn resolve_available(files: &[&str]) -> Option<PathBuf> {
        resolve_sidecar_path(
            Some(Path::new("installed")),
            Some(Path::new("resources")),
            |candidate| files.iter().any(|file| candidate == Path::new(file)),
        )
    }

    #[test]
    fn installed_public_cli_wins_over_old_bundled_backend() {
        assert_eq!(
            resolve_available(&[
                "installed/computa.exe",
                "installed/abso.exe",
                "resources/binaries/abso.exe",
                "dist/computa.exe",
            ]),
            Some(PathBuf::from("installed/computa.exe")),
        );
    }

    #[test]
    fn local_deploy_needs_only_the_renamed_backend() {
        assert_eq!(
            resolve_available(&["installed/computa.exe"]),
            Some(PathBuf::from("installed/computa.exe")),
        );
    }

    #[test]
    fn tauri_legacy_backend_remains_usable_beside_gui_or_in_resources() {
        for location in [
            "installed/abso.exe",
            "resources/abso.exe",
            "resources/binaries/abso.exe",
        ] {
            assert_eq!(resolve_available(&[location]), Some(PathBuf::from(location)));
        }
    }

    #[test]
    fn modern_resource_backend_precedes_legacy_sidecars() {
        assert_eq!(
            resolve_available(&["installed/abso.exe", "resources/binaries/computa.exe"]),
            Some(PathBuf::from("resources/binaries/computa.exe")),
        );
    }

    #[test]
    fn program_files_install_root_is_resolved() {
        let extra = vec![PathBuf::from("C:/Program Files/computa")];
        let found = resolve_sidecar_path_with_roots(None, None, &extra, |p| {
            p == Path::new("C:/Program Files/computa/computa.exe")
        });
        assert_eq!(found, Some(PathBuf::from("C:/Program Files/computa/computa.exe")));
    }

    #[test]
    fn development_one_dir_build_wins_over_an_older_single_file_build() {
        assert_eq!(
            resolve_available(&["../dist/computa.exe", "../dist/computa/computa.exe"]),
            Some(PathBuf::from("../dist/computa/computa.exe")),
        );
    }

    #[test]
    fn missing_backend_is_not_reported_as_a_sidecar() {
        assert_eq!(resolve_available(&[]), None);
        assert_eq!(resolve_sidecar_path(None, None, |_| false), None);
    }

    #[test]
    fn subcommand_allowlist_blocks_arbitrary_or_destructive_commands() {
        assert!(is_allowed_subcommand("gui-init"));
        assert!(is_allowed_subcommand("apply"));
        assert!(is_allowed_subcommand("state"));
        assert!(!is_allowed_subcommand("uninstall"));
        assert!(!is_allowed_subcommand("setup"));
        assert!(!is_allowed_subcommand("--help"));
        assert!(!is_allowed_subcommand(""));
    }
}
