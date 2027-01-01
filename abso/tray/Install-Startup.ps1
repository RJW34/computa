# Install-Startup.ps1 - Add/Remove computa tray from Windows startup
# Usage:
#   .\Install-Startup.ps1 -Install         # Add to startup (Task Scheduler first, shortcut fallback)
#   .\Install-Startup.ps1 -Uninstall       # Remove startup registration
#   .\Install-Startup.ps1 -Status          # Check if installed
#   .\Install-Startup.ps1 -Status -Json    # Machine-readable status

param(
    [switch]$Install,
    [switch]$Uninstall,
    [switch]$Status,
    [switch]$Json,
    [string]$OutputFile = "",
    [switch]$AllowUserWritablePath
)

$StartupFolder = [Environment]::GetFolderPath("Startup")
$ShortcutPath = Join-Path $StartupFolder "ABSO-Tray.lnk"
$VBSPath = Join-Path $PSScriptRoot "ABSO-Tray.vbs"
$StartupLauncherPath = Join-Path $PSScriptRoot "ABSO-StartupLaunch.ps1"
# Console-free entry point: wscript.exe starts the launcher already hidden, so
# no console exists at logon for Windows to tear down before PowerShell runs.
$StartupVbsPath = Join-Path $PSScriptRoot "ABSO-StartupLaunch.vbs"
$TaskName = "ABSO-Tray-Startup"
$TaskDescription = "Start computa tray at user logon with highest privileges"
$CurrentUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name

function Test-IsAdministrator {
    try {
        $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
        $principal = [Security.Principal.WindowsPrincipal]::new($identity)
        return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    }
    catch {
        return $false
    }
}

function Write-JsonResult {
    param($Obj)
    $payload = $Obj | ConvertTo-Json -Depth 5 -Compress
    if (-not [string]::IsNullOrWhiteSpace($OutputFile)) {
        try {
            [System.IO.File]::WriteAllText(
                $OutputFile,
                $payload,
                (New-Object System.Text.UTF8Encoding($false))
            )
        } catch {}
    }
    Write-Output $payload
}

function Invoke-ElevatedSelf {
    param([string[]]$ForwardArgs)

    $quotedScript = "`"$PSCommandPath`""
    $elevatedArgs = @(
        "-NoProfile",
        "-ExecutionPolicy", "Bypass",
        "-File", $quotedScript
    ) + $ForwardArgs

    $stdoutPath = $null
    try {
        if ($Json) {
            # Start-Process -Verb RunAs uses ShellExecute and cannot combine with
            # -RedirectStandardOutput / -RedirectStandardError. Pass -OutputFile so
            # the elevated child writes its JSON payload atomically to disk.
            $stdoutPath = [System.IO.Path]::GetTempFileName()
            $elevatedArgs += @("-OutputFile", "`"$stdoutPath`"")
            $proc = Start-Process -FilePath "powershell.exe" -ArgumentList $elevatedArgs -Verb RunAs -Wait -PassThru -WindowStyle Hidden
            if (Test-Path -LiteralPath $stdoutPath) {
                $content = Get-Content -LiteralPath $stdoutPath -Raw -ErrorAction SilentlyContinue
                if (-not [string]::IsNullOrWhiteSpace($content)) {
                    Write-Output $content.Trim()
                }
            }
            exit $proc.ExitCode
        }

        $proc = Start-Process -FilePath "powershell.exe" -ArgumentList $elevatedArgs -Verb RunAs -Wait -PassThru
        exit $proc.ExitCode
    }
    catch {
        $message = "Administrator privileges are required to update computa startup registration. $($_.Exception.Message)"
        if ($Json) {
            Write-JsonResult ([ordered]@{
                success = $false
                mode = "none"
                message = ""
                warning = $null
                error = $message
                status = $null
            })
        }
        else {
            Write-Host $message -ForegroundColor Red
        }
        exit 1
    }
    finally {
        if ($stdoutPath -and (Test-Path -LiteralPath $stdoutPath)) {
            Remove-Item -LiteralPath $stdoutPath -Force -ErrorAction SilentlyContinue
        }
    }
}

function Test-StartupTaskInstalled {
    try {
        $null = Get-ScheduledTask -TaskName $TaskName -ErrorAction Stop
        return $true
    }
    catch {
        return $false
    }
}

function Test-StringContainsLiteral {
    param(
        [string]$Text,
        [string]$Needle
    )

    if ([string]::IsNullOrWhiteSpace($Text) -or [string]::IsNullOrWhiteSpace($Needle)) {
        return $false
    }

    return ($Text.IndexOf($Needle, [System.StringComparison]::OrdinalIgnoreCase) -ge 0)
}

function Get-StartupTaskInfoSafe {
    try {
        $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction Stop
        $taskInfo = Get-ScheduledTaskInfo -TaskName $TaskName -ErrorAction SilentlyContinue
        $runLevelRaw = $task.Principal.RunLevel
        $runLevelValue = if ($null -eq $runLevelRaw) { "" } else { "$runLevelRaw" }
        $taskHighest = $false
        if ($runLevelRaw -is [int]) {
            $taskHighest = ($runLevelRaw -eq 1)
        }
        elseif ($runLevelValue) {
            $taskHighest = ($runLevelValue -match "Highest" -or $runLevelValue -eq "1")
        }
        $action = @($task.Actions) | Select-Object -First 1
        $actionExecute = if ($action) { "$($action.Execute)" } else { "" }
        $actionArguments = if ($action) { "$($action.Arguments)" } else { "" }
        $usesExpectedLauncher = Test-StringContainsLiteral -Text $actionArguments -Needle $StartupLauncherPath
        $usesExpectedVbs = Test-StringContainsLiteral -Text $actionArguments -Needle $VBSPath
        return [ordered]@{
            exists = $true
            enabled = [bool]$task.Settings.Enabled
            last_run_time = if ($taskInfo) { $taskInfo.LastRunTime } else { $null }
            last_task_result = if ($taskInfo) { $taskInfo.LastTaskResult } else { $null }
            run_level = $runLevelValue
            highest = $taskHighest
            user_id = "$($task.Principal.UserId)"
            action_execute = $actionExecute
            action_arguments = $actionArguments
            action_expected_launcher_path = $StartupLauncherPath
            action_expected_vbs_path = $VBSPath
            action_uses_expected_launcher = [bool]$usesExpectedLauncher
            action_uses_expected_vbs = [bool]$usesExpectedVbs
            action_path_current = [bool]($usesExpectedLauncher -or $usesExpectedVbs)
        }
    }
    catch {
        return [ordered]@{
            exists = $false
            enabled = $false
            last_run_time = $null
            last_task_result = $null
            run_level = $null
            highest = $false
            user_id = $null
            action_execute = $null
            action_arguments = $null
            action_expected_launcher_path = $StartupLauncherPath
            action_expected_vbs_path = $VBSPath
            action_uses_expected_launcher = $false
            action_uses_expected_vbs = $false
            action_path_current = $false
        }
    }
}

function Test-ShortcutInstalled {
    return (Test-Path $ShortcutPath)
}

function Get-InstallStatus {
    $taskInfo = Get-StartupTaskInfoSafe
    $taskInstalled = [bool]$taskInfo.exists
    $taskEnabled = [bool]$taskInfo.enabled
    $shortcutInstalled = Test-ShortcutInstalled
    $taskUsable = ($taskInstalled -and $taskEnabled)

    $mode = "none"
    if ($taskUsable) {
        $mode = "scheduled_task"
    }
    elseif ($shortcutInstalled) {
        $mode = "startup_shortcut"
    }

    return [ordered]@{
        installed          = ($taskUsable -or $shortcutInstalled)
        mode               = $mode
        task_installed     = $taskInstalled
        task_enabled       = $taskEnabled
        task_last_run_time = $taskInfo.last_run_time
        task_last_result   = $taskInfo.last_task_result
        task_run_level     = $taskInfo.run_level
        task_highest       = [bool]$taskInfo.highest
        task_user_id       = $taskInfo.user_id
        task_action_execute = $taskInfo.action_execute
        task_action_arguments = $taskInfo.action_arguments
        task_action_path_current = [bool]$taskInfo.action_path_current
        task_action_uses_expected_launcher = [bool]$taskInfo.action_uses_expected_launcher
        task_action_uses_expected_vbs = [bool]$taskInfo.action_uses_expected_vbs
        task_action_expected_launcher_path = $taskInfo.action_expected_launcher_path
        task_action_expected_vbs_path = $taskInfo.action_expected_vbs_path
        shortcut_installed = $shortcutInstalled
        task_name          = $TaskName
        shortcut_path      = $ShortcutPath
        vbs_path           = $VBSPath
        launcher_path      = $StartupLauncherPath
        user               = $CurrentUser
    }
}

if (($Install -or $Uninstall) -and -not (Test-IsAdministrator)) {
    $forwardArgs = @()
    if ($Install) { $forwardArgs += "-Install" }
    if ($Uninstall) { $forwardArgs += "-Uninstall" }
    if ($Json) { $forwardArgs += "-Json" }
    Invoke-ElevatedSelf -ForwardArgs $forwardArgs
}

function Remove-Shortcut {
    if (Test-Path $ShortcutPath) {
        Remove-Item $ShortcutPath -Force -ErrorAction Stop
    }
}

function Get-StartupEntryPoint {
    # Keep the launcher .ps1 path in the arguments so every startup-status
    # check (installer, tray self-repair, Python health) still recognizes it.
    if (Test-Path $StartupVbsPath) {
        return [ordered]@{
            Execute = "wscript.exe"
            Arguments = "//B //NoLogo `"$StartupVbsPath`" `"$StartupLauncherPath`""
        }
    }
    return [ordered]@{
        Execute = "powershell.exe"
        Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$StartupLauncherPath`""
    }
}

function Create-Shortcut {
    $WshShell = New-Object -ComObject WScript.Shell
    $Shortcut = $null
    try {
        $Shortcut = $WshShell.CreateShortcut($ShortcutPath)
        $entryPoint = Get-StartupEntryPoint
        $Shortcut.TargetPath = $entryPoint.Execute
        $Shortcut.Arguments = $entryPoint.Arguments
        $Shortcut.WorkingDirectory = $PSScriptRoot
        $Shortcut.Description = "computa System Tray"
        $Shortcut.Save()
    }
    finally {
        if ($Shortcut) {
            [System.Runtime.InteropServices.Marshal]::ReleaseComObject($Shortcut) | Out-Null
        }
        [System.Runtime.InteropServices.Marshal]::ReleaseComObject($WshShell) | Out-Null
    }
}

function Test-DirectorySafeForElevatedTask {
    param([string]$DirectoryPath)
    if ([string]::IsNullOrWhiteSpace($DirectoryPath) -or -not (Test-Path -LiteralPath $DirectoryPath)) {
        return $false
    }
    try {
        $resolved = [System.IO.Path]::GetFullPath($DirectoryPath)
        $localAppData = if (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
            [System.IO.Path]::GetFullPath($env:LOCALAPPDATA).TrimEnd('\') + '\'
        } else { "" }
        if ($localAppData -and $resolved.StartsWith($localAppData, [System.StringComparison]::OrdinalIgnoreCase)) {
            return $false
        }
        # Only the bits that can change content. Write/Modify/FullControl also
        # contain read bits, which would flag the normal Users read access.
        $writeMask = [int]([System.Security.AccessControl.FileSystemRights]"WriteData, AppendData, WriteAttributes, WriteExtendedAttributes, DeleteSubdirectoriesAndFiles, Delete, ChangePermissions, TakeOwnership") `
            -bor 0x40000000 -bor 0x10000000  # GENERIC_WRITE, GENERIC_ALL
        # Drive roots (e.g. C:\) normally grant Authenticated Users AppendData
        # (CreateDirectories) without allowing rename/delete of existing folders
        # like Program Files. Still block WriteData/Delete/ACL changes on root.
        $rootWriteMask = [int]([System.Security.AccessControl.FileSystemRights]"WriteData, DeleteSubdirectoriesAndFiles, Delete, ChangePermissions, TakeOwnership") `
            -bor 0x40000000 -bor 0x10000000
        # Trusted privileged SIDs only (NOT S-1-3-0 CREATOR OWNER; SIDs are
        # locale-invariant on non-English Windows).
        $trustedSids = @(
            "S-1-5-18",      # SYSTEM
            "S-1-5-32-544",  # Administrators
            "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"  # TrustedInstaller
        )
        # Walk target directory and every ancestor up to the drive root:
        # reject reparse points/junctions, non-privileged NTFS owners (implicit
        # Owner WRITE_DAC bypass), and non-privileged effective write ACEs.
        $cur = New-Object System.IO.DirectoryInfo($resolved)
        while ($null -ne $cur) {
            if (($cur.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
                return $false
            }
            # Raw .NET: Get-Acl does not load in the tray's hidden host.
            $acl = if ($PSVersionTable.PSEdition -eq "Core") {
                [System.IO.FileSystemAclExtensions]::GetAccessControl($cur)
            } else { $cur.GetAccessControl() }
            $ownerSid = $acl.GetOwner([System.Security.Principal.SecurityIdentifier]).Value
            if ($trustedSids -notcontains $ownerSid) {
                return $false
            }
            $effectiveMask = if ($null -eq $cur.Parent) { $rootWriteMask } else { $writeMask }
            foreach ($rule in $acl.GetAccessRules($true, $true, [System.Security.Principal.SecurityIdentifier])) {
                if ($rule.AccessControlType -ne [System.Security.AccessControl.AccessControlType]::Allow) {
                    continue
                }
                if (($rule.PropagationFlags -band [System.Security.AccessControl.PropagationFlags]::InheritOnly) -ne 0) {
                    continue
                }
                if (([int]$rule.FileSystemRights -band $effectiveMask) -eq 0) {
                    continue
                }
                if ($trustedSids -notcontains $rule.IdentityReference.Value) {
                    return $false
                }
            }
            $cur = $cur.Parent
        }
        return $true
    }
    catch {
        return $false
    }
}

function Register-StartupTask {
    if (-not $AllowUserWritablePath -and -not (Test-DirectorySafeForElevatedTask -DirectoryPath $PSScriptRoot)) {
        throw "Refusing to register RunLevel Highest startup task targeting user-writable directory '$PSScriptRoot'. Install computa to %ProgramFiles%\computa (via computa-setup.exe) or pass -AllowUserWritablePath explicitly."
    }
    $entryPoint = Get-StartupEntryPoint
    $taskAction = New-ScheduledTaskAction `
        -Execute $entryPoint.Execute `
        -Argument $entryPoint.Arguments

    try {
        $taskTrigger = New-ScheduledTaskTrigger -AtLogOn -User $CurrentUser -RandomDelay (New-TimeSpan -Seconds 20)
    }
    catch {
        $taskTrigger = New-ScheduledTaskTrigger -AtLogOn -User $CurrentUser
    }

    $taskPrincipal = New-ScheduledTaskPrincipal -UserId $CurrentUser -LogonType Interactive -RunLevel Highest
    # Priority 4 is normal. The default (7) starts the tray at below-normal CPU
    # priority with low disk and memory priority.
    $taskSettings = New-ScheduledTaskSettingsSet `
        -Priority 4 `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -StartWhenAvailable `
        -MultipleInstances IgnoreNew `
        -RestartCount 3 `
        -RestartInterval (New-TimeSpan -Minutes 1) `
        -ExecutionTimeLimit (New-TimeSpan -Minutes 10)

    Register-ScheduledTask `
        -TaskName $TaskName `
        -Action $taskAction `
        -Trigger $taskTrigger `
        -Principal $taskPrincipal `
        -Settings $taskSettings `
        -Description $TaskDescription `
        -Force `
        -ErrorAction Stop | Out-Null

    try {
        Enable-ScheduledTask -TaskName $TaskName -ErrorAction Stop | Out-Null
    }
    catch {}
}

function Remove-StartupTask {
    if (Test-StartupTaskInstalled) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction Stop
    }
}

if ($Status) {
    $statusObj = Get-InstallStatus
    if ($Json) {
        Write-JsonResult $statusObj
    }
    elseif ($statusObj.installed) {
        $modeLabel = if ($statusObj.mode -eq "scheduled_task") { "Task Scheduler" } else { "Startup shortcut" }
        Write-Host "computa Tray is installed in Windows startup" -ForegroundColor Green
        Write-Host "Mode: $modeLabel"
        if ($statusObj.task_installed) {
            Write-Host "Task: $($statusObj.task_name)"
            if (-not $statusObj.task_action_path_current) {
                Write-Host "Warning: startup task action points at a different tray path" -ForegroundColor Yellow
                Write-Host "Action: $($statusObj.task_action_execute) $($statusObj.task_action_arguments)"
            }
        }
        if ($statusObj.shortcut_installed) {
            Write-Host "Shortcut: $($statusObj.shortcut_path)"
        }
    }
    else {
        Write-Host "computa Tray is NOT in Windows startup" -ForegroundColor Yellow
    }
    exit 0
}

if ($Install) {
    $result = [ordered]@{
        success = $false
        mode = "none"
        message = ""
        warning = $null
        error = $null
        status = $null
    }

    if (-not (Test-Path $VBSPath)) {
        $result.error = "ABSO-Tray.vbs not found at: $VBSPath"
        if ($Json) {
            Write-JsonResult $result
        }
        else {
            Write-Host "Error: $($result.error)" -ForegroundColor Red
        }
        exit 1
    }

    if (-not (Test-Path $StartupLauncherPath)) {
        $result.error = "ABSO-StartupLaunch.ps1 not found at: $StartupLauncherPath"
        if ($Json) {
            Write-JsonResult $result
        }
        else {
            Write-Host "Error: $($result.error)" -ForegroundColor Red
        }
        exit 1
    }

    try {
        Register-StartupTask
        try {
            Remove-Shortcut
        }
        catch {
            # Best-effort cleanup; task registration is the primary mechanism.
        }
        $result.success = $true
        $result.mode = "scheduled_task"
        $result.message = "computa Tray registered via Task Scheduler."
    }
    catch {
        $taskError = "$($_.Exception.Message)"
        $taskAlreadyInstalled = Test-StartupTaskInstalled

        if ($taskAlreadyInstalled) {
            $result.success = $true
            $result.mode = "scheduled_task"
            $result.warning = "Task Scheduler update failed, but an existing startup task is already installed: $taskError"
            $result.message = "computa Tray will continue using the existing startup task."
            try {
                Remove-Shortcut
            }
            catch {
                # Non-fatal cleanup issue.
            }
        }
        else {
            $result.warning = "Task Scheduler install failed: $taskError"
            try {
                Create-Shortcut
                $result.success = $true
                $result.mode = "startup_shortcut"
                $result.message = "computa Tray registered via Startup shortcut fallback."
            }
            catch {
                $result.error = "Startup shortcut install failed: $($_.Exception.Message)"
            }
        }
    }

    $result.status = Get-InstallStatus

    if ($Json) {
        Write-JsonResult $result
    }
    elseif ($result.success) {
        Write-Host "computa Tray added to Windows startup" -ForegroundColor Green
        Write-Host "Mode: $($result.mode)"
        if ($result.warning) {
            Write-Host "Warning: $($result.warning)" -ForegroundColor Yellow
        }
        Write-Host ""
        Write-Host "The tray will start automatically on next login."
        Write-Host "To start now, run: powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$StartupLauncherPath`""
    }
    else {
        Write-Host "Failed to add computa Tray to startup" -ForegroundColor Red
        if ($result.warning) {
            Write-Host "Warning: $($result.warning)" -ForegroundColor Yellow
        }
        if ($result.error) {
            Write-Host "Error: $($result.error)" -ForegroundColor Red
        }
        exit 1
    }

    exit 0
}

if ($Uninstall) {
    $result = [ordered]@{
        success = $true
        removed_task = $false
        removed_shortcut = $false
        error = $null
        status = $null
    }

    try {
        if (Test-StartupTaskInstalled) {
            Remove-StartupTask
            $result.removed_task = $true
        }
    }
    catch {
        $result.success = $false
        $result.error = "Failed removing scheduled task: $($_.Exception.Message)"
    }

    try {
        if (Test-ShortcutInstalled) {
            Remove-Shortcut
            $result.removed_shortcut = $true
        }
    }
    catch {
        $result.success = $false
        if ($result.error) {
            $result.error += "; Failed removing shortcut: $($_.Exception.Message)"
        }
        else {
            $result.error = "Failed removing shortcut: $($_.Exception.Message)"
        }
    }

    $result.status = Get-InstallStatus

    if ($Json) {
        Write-JsonResult $result
    }
    elseif ($result.success) {
        if ($result.removed_task -or $result.removed_shortcut) {
            Write-Host "computa Tray removed from Windows startup" -ForegroundColor Green
        }
        else {
            Write-Host "computa Tray was not registered in startup" -ForegroundColor Yellow
        }
    }
    else {
        Write-Host "Failed to fully remove startup registration" -ForegroundColor Red
        Write-Host "Error: $($result.error)" -ForegroundColor Red
        exit 1
    }

    exit 0
}

# Default: show usage
Write-Host ""
Write-Host "computa Tray Startup Installer" -ForegroundColor Cyan
Write-Host ""
Write-Host "Usage:"
Write-Host "  -Install         Add computa tray to Windows startup"
Write-Host "  -Uninstall       Remove from startup"
Write-Host "  -Status          Check if installed in startup"
Write-Host "  -Status -Json    Emit machine-readable status"
Write-Host ""
