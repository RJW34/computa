# ABSO-Apply.ps1 - Profile apply/restore orchestration, messages, and verification
# Dot-sourced by ABSO-Tray.ps1.

function Test-IsVrrPrerequisiteError {
    param([string]$Message)

    if (-not $Message) { return $false }

    return (
        $Message -match "VRR/G-SYNC support" -or
        $Message -match "Adaptive Sync/FreeSync" -or
        $Message -match "Enable G-SYNC in NVIDIA Control Panel" -or
        $Message -match "strict G-SYNC path is blocked" -or
        $Message -match "fullscreen-exclusive profile requires overlays" -or
        $Message -match "primary display .* does not report confirmed VRR/G-SYNC support"
    )
}

function Add-UniqueTrayMessage {
    param(
        [System.Collections.Generic.List[string]]$Target,
        [AllowNull()][string]$Message
    )

    if ([string]::IsNullOrWhiteSpace($Message)) { return }

    $normalized = Format-TrayUserFacingText -Text $Message
    if ([string]::IsNullOrWhiteSpace($normalized)) { return }
    if (-not $Target.Contains($normalized)) {
        [void]$Target.Add($normalized)
    }
}

function Get-ExitCodeDescriptor {
    param([AllowNull()][object]$ExitCode)

    if ($null -eq $ExitCode) {
        return "not reported"
    }

    return "$ExitCode"
}

function Format-TrayUserFacingText {
    <#
    .SYNOPSIS
    Converts backend handler/setting identifiers into short tray-safe labels.

    .DESCRIPTION
    CLI JSON intentionally carries stable internal identifiers such as
    GraphicsSettingsHandler.mpo_disabled. The tray is the user's frequent
    status surface, so it should present those as concise setting names instead
    of raw class paths.
    #>
    param([AllowNull()][string]$Text)

    if ([string]::IsNullOrWhiteSpace($Text)) { return $null }

    $friendly = $Text.Trim()
    $replacements = [ordered]@{
        "GraphicsSettingsHandler.mpo_disabled" = "Graphics settings (MPO)"
        "GraphicsSettingsHandler.disable_mpo" = "Graphics settings (MPO)"
        "WindowsSettingsHandler.game_mode" = "Windows Game Mode"
        "WindowsSettingsHandler.windowed_optimizations" = "Windows windowed optimizations"
        "WindowsSettingsHandler.vrr_optimize" = "Windows VRR optimization"
        "WindowsSettingsHandler.hdr" = "Windows HDR"
        "WindowsSettingsHandler.refresh_rate" = "Windows refresh rate"
        "WindowsSettingsHandler.max_refresh_rate" = "Windows refresh rate"
        "NvidiaSettingsHandler.monitor_adaptive_sync" = "Monitor Adaptive Sync"
        "NvidiaSettingsHandler.app_binding" = "NVIDIA app binding"
        "NvidiaSettingsHandler.frame_rate_cap" = "NVIDIA frame-rate cap"
        "OW2ConfigHandler.frame_rate_cap" = "Overwatch 2 frame-rate cap"
        "OW2ConfigHandler.window_mode" = "Overwatch 2 display mode"
        "GraphicsSettingsHandler" = "Graphics settings"
        "WindowsSettingsHandler" = "Windows display settings"
        "NvidiaSettingsHandler" = "NVIDIA settings"
        "OW2ConfigHandler" = "Overwatch 2 config"
        "ColorProfileSettingsHandler" = "Color profile"
        "DisplayColorRangeHandler" = "Display color range"
        "RegistrySettingsHandler" = "Windows registry settings"
        "PowerSettingsHandler" = "Power plan"
        "NetworkSettingsHandler" = "Network settings"
        "MouseSettingsHandler" = "Mouse settings"
        "MemorySettingsHandler" = "Memory settings"
        "ProcessPriorityHandler" = "Process priority"
    }

    foreach ($key in $replacements.Keys) {
        $friendly = $friendly -replace [regex]::Escape($key), $replacements[$key]
    }

    return (Format-TrayDisplayCopy -Text $friendly)
}

function Format-TrayDisplayCopy {
    param([AllowNull()][string]$Text)

    if ([string]::IsNullOrWhiteSpace($Text)) { return $null }

    $display = "$Text".Trim()
    $display = [regex]::Replace(
        $display,
        '(?i)\bG[\s_-]?SYNC\b',
        'G-SYNC'
    )
    return $display
}

function Get-ApplyWarningMessages {
    param($Json)

    $messages = [System.Collections.Generic.List[string]]::new()

    if ($Json.data -and $Json.data.warnings) {
        foreach ($warning in @($Json.data.warnings)) {
            Add-UniqueTrayMessage -Target $messages -Message (Convert-ApplyWarningTextToPlainEnglish -Message "$warning")
        }
    }

    if ($Json.data -and $Json.data.transaction -and $Json.data.transaction.checkpoints) {
        foreach ($checkpoint in @($Json.data.transaction.checkpoints)) {
            if ("$($checkpoint.status)".ToLowerInvariant() -eq "warn") {
                Add-UniqueTrayMessage -Target $messages -Message (Convert-ApplyWarningTextToPlainEnglish -Message "$($checkpoint.message)")
            }
        }
    }

    if ($Json.data -and $Json.data.compliance -and $Json.data.compliance.issues) {
        foreach ($issue in @($Json.data.compliance.issues)) {
            if ("$($issue.severity)".ToLowerInvariant() -ne "warning") { continue }

            $detail = if ($issue.details) {
                "$($issue.message): $($issue.details)"
            }
            else {
                "$($issue.message)"
            }
            Add-UniqueTrayMessage -Target $messages -Message (Convert-ApplyWarningTextToPlainEnglish -Message $detail)
        }
    }

    return @($messages)
}

function Convert-ApplyWarningTextToPlainEnglish {
    param([AllowNull()][string]$Message)

    $friendly = Format-TrayUserFacingText -Text $Message
    if ([string]::IsNullOrWhiteSpace($friendly)) { return $null }

    if ($friendly -match "NVIDIA profile binding needs one manual step:\s*(?<action>Add .+)") {
        return "Manual NVIDIA step: $($Matches.action)"
    }

    if ($friendly -match "NVIDIA app binding requires manual action:\s*ABSO could not prove that (?<exe>.+?) already belong to NVIDIA profile '(?<profile>[^']+)'") {
        $exe = $Matches.exe.Trim()
        $profile = $Matches.profile.Trim()
        return "Manual NVIDIA step: Add $exe to NVIDIA profile '$profile' in NVIDIA Control Panel, then apply again."
    }

    if ($friendly -match "ABSO could not prove that (?<exe>.+?) already belong to NVIDIA profile '(?<profile>[^']+)'") {
        $exe = $Matches.exe.Trim()
        $profile = $Matches.profile.Trim()
        return "Manual NVIDIA step: Add $exe to NVIDIA profile '$profile' in NVIDIA Control Panel, then apply again."
    }

    if ($friendly -match "^(Compliance warnings detected|Verification reported mismatches)$") {
        return $null
    }

    return $friendly
}

function Get-ApplyNoticeMessages {
    param($Json)

    $messages = [System.Collections.Generic.List[string]]::new()

    if ($Json.data -and $Json.data.notices) {
        foreach ($notice in @($Json.data.notices)) {
            Add-UniqueTrayMessage -Target $messages -Message (Convert-ApplyNoticeTextToPlainEnglish -Message "$notice")
        }
    }

    return @($messages)
}

function Convert-ApplyNoticeTextToPlainEnglish {
    param([AllowNull()][string]$Message)

    $friendly = Format-TrayUserFacingText -Text $Message
    if ([string]::IsNullOrWhiteSpace($friendly)) { return $null }

    if ($friendly -match "NVIDIA predefined profile '(?<profile>[^']+)' already exists") {
        return "NVIDIA profile '$($Matches.profile)' was updated; exact app ownership could not be read."
    }

    if ($friendly -match "Proceeding with stable NVIDIA profile reuse:.*Profile '(?<profile>[^']+)'") {
        return "NVIDIA profile '$($Matches.profile)' was reused; exact app ownership could not be read."
    }

    if ($friendly -match "Profile '(?<profile>[^']+)' already exists and has bound applications") {
        return "NVIDIA profile '$($Matches.profile)' was updated; exact app ownership could not be read."
    }

    return $friendly
}

function Convert-ApplyFailureTextToPlainEnglish {
    param(
        [AllowNull()][string]$Message,
        [AllowNull()]$Json
    )

    $raw = if ([string]::IsNullOrWhiteSpace($Message)) { "" } else { "$Message".Trim() }
    $friendly = Format-TrayUserFacingText -Text $raw
    if ([string]::IsNullOrWhiteSpace($friendly)) { $friendly = $raw }

    $searchText = $friendly
    if ($Json.data -and $Json.data.compliance -and $Json.data.compliance.issues) {
        foreach ($issue in @($Json.data.compliance.issues)) {
            if ($issue.details) { $searchText += " $($issue.details)" }
            if ($issue.message) { $searchText += " $($issue.message)" }
        }
    }

    $restoredPrefix = ""
    if ($Json.data -and $Json.data.transaction -and $Json.data.transaction.rollback_performed) {
        $restoredPrefix = " Previous settings were restored."
    }

    if ($searchText -match "ABSO could not prove that (?<exe>.+?) already belong to NVIDIA profile '(?<profile>[^']+)'") {
        $exe = $Matches.exe.Trim()
        $profile = $Matches.profile.Trim()
        return "Not applied.$restoredPrefix Add $exe to NVIDIA profile '$profile' in NVIDIA Control Panel, then apply again."
    }

    if ($searchText -match "Executable binding could not be proven for:\s*(?<exe>[^.;]+)") {
        $exe = $Matches.exe.Trim()
        return "Not applied.$restoredPrefix NVIDIA could not confirm the game is attached to the right driver profile. Add $exe in NVIDIA Control Panel, then apply again."
    }

    if ($friendly -match "Mixed-refresh display path blocks strict VRR") {
        return "Not applied. This strict G-SYNC path is blocked by the current display setup. Use the safe fallback profile or fix the display path, then apply again."
    }

    if ($friendly -match "NVIDIA backup unavailable: Nvidia Profile Inspector was not found") {
        return "Not applied. NVIDIA Profile Inspector is missing, so ABSO could not safely back up driver settings. Restore NPI, then apply again."
    }

    if ($friendly -match "Critical compliance failure; restored backup automatically") {
        return "Not applied. Previous settings were restored because verification found a blocking mismatch. Open the tray log for the exact handler."
    }

    if ($friendly -match "Backend reported failure without a detailed error message") {
        return "Not applied. The backend did not return a detailed reason. Open the tray log for the raw command output."
    }

    if ($friendly -match "^(Not applied\.|Profile missing|Apply timed out)") {
        return $friendly
    }

    return "Not applied. $friendly"
}

function Get-ApplyPostApplyNoteMessages {
    param($Json)

    $messages = [System.Collections.Generic.List[string]]::new()

    if ($Json.data -and $Json.data.post_apply_notes) {
        foreach ($note in @($Json.data.post_apply_notes)) {
            Add-UniqueTrayMessage -Target $messages -Message "$note"
        }
    }

    return @($messages)
}

function Add-NvidiaManualBindingToastActionsFromText {
    param(
        [System.Collections.Generic.List[object]]$Target,
        [AllowNull()][string]$Text
    )

    if (-not $Target) { return }
    if ($Target.Count -ge 2) { return }
    if ([string]::IsNullOrWhiteSpace($Text)) { return }

    $message = "$Text"
    if ($message -match "Add (?<exe>.+?) to NVIDIA profile '(?<profile>[^']+)") {
        $exe = $Matches.exe.Trim()
        $profile = $Matches.profile.Trim()
        Add-TrayToastActionButton -Target $Target -Button (New-TrayToastActionButton `
            -Kind "open_nvidia_profile_inspector" `
            -Label "Open NPI" `
            -ProfileName $profile `
            -Executable $exe)
        if ($Target.Count -lt 2 -and -not [string]::IsNullOrWhiteSpace($exe)) {
            Add-TrayToastActionButton -Target $Target -Button (New-TrayToastActionButton `
                -Kind "copy_text" `
                -Label "Copy EXE" `
                -Text $exe `
                -ProfileName $profile `
                -Executable $exe)
        }
        return
    }

    if ($message -match "Add (?<exe>[^.;]+?) in NVIDIA Control Panel") {
        $exe = $Matches.exe.Trim()
        Add-TrayToastActionButton -Target $Target -Button (New-TrayToastActionButton `
            -Kind "open_nvidia_control_panel" `
            -Label "Open NVIDIA" `
            -Executable $exe)
        if ($Target.Count -lt 2 -and -not [string]::IsNullOrWhiteSpace($exe)) {
            Add-TrayToastActionButton -Target $Target -Button (New-TrayToastActionButton `
                -Kind "copy_text" `
                -Label "Copy EXE" `
                -Text $exe `
                -Executable $exe)
        }
    }
}

function Get-ApplyManualActionButtons {
    param($Json)

    $buttons = [System.Collections.Generic.List[object]]::new()

    if ($Json.data -and $Json.data.manual_actions) {
        foreach ($action in @($Json.data.manual_actions)) {
            $kind = Get-TrayToastActionValue -Action $action -Names @("type", "Type", "kind", "Kind")
            $label = Get-TrayToastActionValue -Action $action -Names @("label", "Label")
            $profileName = Get-TrayToastActionValue -Action $action -Names @("profile_name", "ProfileName")
            $executable = Get-TrayToastActionValue -Action $action -Names @("executable", "Executable")
            $text = Get-TrayToastActionValue -Action $action -Names @("text", "Text")
            $uri = Get-TrayToastActionValue -Action $action -Names @("uri", "Uri")
            Add-TrayToastActionButton -Target $buttons -Button (New-TrayToastActionButton `
                -Kind "$kind" `
                -Label "$label" `
                -ProfileName "$profileName" `
                -Executable "$executable" `
                -Text "$text" `
                -Uri "$uri")
            if ($buttons.Count -ge 2) { break }
        }
    }

    if ($buttons.Count -lt 2) {
        foreach ($warning in @(Get-ApplyWarningMessages -Json $Json)) {
            Add-NvidiaManualBindingToastActionsFromText -Target $buttons -Text "$warning"
            if ($buttons.Count -ge 2) { break }
        }
    }

    return @($buttons)
}

function Get-ApplyFailureActionButtons {
    param(
        [AllowNull()][string]$Message,
        [AllowNull()]$Json
    )

    $buttons = [System.Collections.Generic.List[object]]::new()
    Add-NvidiaManualBindingToastActionsFromText -Target $buttons -Text $Message

    if ($buttons.Count -lt 2 -and $Json) {
        foreach ($warning in @(Get-ApplyWarningMessages -Json $Json)) {
            Add-NvidiaManualBindingToastActionsFromText -Target $buttons -Text "$warning"
            if ($buttons.Count -ge 2) { break }
        }
    }

    return @($buttons)
}

function Get-WarningSummaryText {
    param(
        [string[]]$Warnings,
        [string]$Label = "Warning"
    )

    if (-not $Warnings -or $Warnings.Count -eq 0) { return $null }
    if ($Warnings.Count -eq 1) { return "${Label}: $($Warnings[0])" }

    $pluralLabel = if ($Label.EndsWith("s")) { $Label } else { "${Label}s" }
    return "${pluralLabel}: $($Warnings[0]) (+$($Warnings.Count - 1) more)"
}

function Get-NoticeSummaryText {
    param([string[]]$Notices)

    if (-not $Notices -or $Notices.Count -eq 0) { return $null }
    if ($Notices.Count -eq 1) { return "Note: $($Notices[0])" }
    return "Notes: $($Notices[0]) (+$($Notices.Count - 1) more)"
}

function Get-ApplySummaryLevel {
    param($Json)

    $summaryLevel = if ($Json.data -and $Json.data.summary_level) {
        "$($Json.data.summary_level)".ToLowerInvariant()
    }
    else {
        ""
    }

    switch ($summaryLevel) {
        "success" { return "success" }
        "notice" { return "notice" }
        "caution" { return "caution" }
        "warning" { return "warning" }
        default { return "success" }
    }
}

function Get-ApplyFailureMessage {
    param(
        $Json,
        [string[]]$FailedHandlers,
        [AllowNull()][object]$ExitCode
    )

    if ($FailedHandlers.Count -gt 0) {
        $friendlyHandlers = @($FailedHandlers | ForEach-Object { Format-TrayUserFacingText -Text "$_" })
        return (Convert-ApplyFailureTextToPlainEnglish `
            -Message "Failed settings: $($friendlyHandlers -join ', ')" `
            -Json $Json)
    }
    elseif ($Json.error) {
        return (Convert-ApplyFailureTextToPlainEnglish -Message "$($Json.error)" -Json $Json)
    }
    elseif ($Json.data -and $Json.data.error) {
        return (Convert-ApplyFailureTextToPlainEnglish -Message "$($Json.data.error)" -Json $Json)
    }
    elseif ($Json.data -and $Json.data.failed_settings -and $Json.data.failed_settings.Count -gt 0) {
        return (Convert-ApplyFailureTextToPlainEnglish `
            -Message ($Json.data.failed_settings -join "; ") `
            -Json $Json)
    }

    return (Convert-ApplyFailureTextToPlainEnglish `
        -Message "Backend reported failure without a detailed error message (exit code: $(Get-ExitCodeDescriptor -ExitCode $ExitCode))" `
        -Json $Json)
}

function Get-TrayProfileGameGroup {
    param(
        [string]$ProfileId,
        [object]$Profile
    )

    if ($Profile -and -not [string]::IsNullOrWhiteSpace("$($Profile.GameGroup)")) {
        return "$($Profile.GameGroup)"
    }

    $variantSuffixes = @(
        "-online-gsync-hdr-capture", "-online-gsync-hdr",
        "-gsync-hdr-capture", "-gsync-capture",
        "-online-gsync", "-offline-gsync-hdr",
        "-offline-hdr", "-online-hdr", "-console-parity-hdr", "-hdr-capture",
        "-universal-hdr", "-gsync-hdr", "-tournament-sim-144hz",
        "-console-parity", "-300hz-max", "-streaming-hdr", "-streaming",
        "-offline", "-online", "-vrr-lab", "-gsync", "-hdr", "-sdr",
        "-universal", "-capture"
    )
    foreach ($suffix in $variantSuffixes) {
        if ($ProfileId.EndsWith($suffix)) {
            return $ProfileId.Substring(0, $ProfileId.Length - $suffix.Length)
        }
    }
    return $ProfileId
}

function Get-TrayProfileToastVisualArgs {
    param(
        [string]$ProfileId,
        [object]$Profile,
        [switch]$ActiveBadge
    )

    if ([string]::IsNullOrWhiteSpace($ProfileId)) { return @{} }
    if (-not $Profile -and $script:Profiles -and $script:Profiles.Contains($ProfileId)) {
        $Profile = $script:Profiles[$ProfileId]
    }

    # Catalog-drift or user-profile misses still get deterministic stylized
    # profile-id art instead of collapsing to a generic brand-only toast.
    $category = if ($Profile -and $Profile.Cat) { "$($Profile.Cat)" } else { "Other" }
    $gameGroup = Get-TrayProfileGameGroup -ProfileId $ProfileId -Profile $Profile
    $color = Get-TrayProfileAccentColor -ProfileId $ProfileId -Profile $Profile -Fallback $script:Colors.Text
    $variant = if ($Profile -and $Profile.Variant) { "$($Profile.Variant)" } else { "" }
    $modeBadge = if ("$ProfileId" -match '(?i)capture' -or $variant -match '(?i)capture') {
        "capture"
    }
    elseif ($variant -match '(?i)\bHDR\b' -or "$ProfileId" -match '(?i)-hdr($|-)' ) {
        "hdr"
    }
    else {
        ""
    }
    $favoriteBadge = if (Get-Command Test-Favorite -ErrorAction SilentlyContinue) {
        Test-Favorite -ProfileId $ProfileId -Config $script:TrayConfig
    }
    else {
        $false
    }

    return @{
        ProfileGameGroup = $gameGroup
        ProfileCategory = $category
        ProfileColor = $color
        ProfileActiveBadge = [bool]$ActiveBadge
        ProfileModeBadge = $modeBadge
        ProfileFavoriteBadge = [bool]$favoriteBadge
    }
}

function Get-SyncTransitionDirection {
    # Returns one of: "to_no_sync", "to_sync", "" — describing how the user is moving
    # between profile sync modes. Used to decide whether to nudge the user about
    # firmware Adaptive Sync state, and which direction.
    param(
        [string]$FromProfileId,
        [string]$ToProfileId
    )

    if ([string]::IsNullOrWhiteSpace($FromProfileId) -or [string]::IsNullOrWhiteSpace($ToProfileId)) {
        return ""
    }

    $fromProfile = $script:Profiles[$FromProfileId]
    $toProfile = $script:Profiles[$ToProfileId]
    if (-not $fromProfile -or -not $toProfile) { return "" }

    $fromSyncMode = if ($fromProfile.SyncMode) { "$($fromProfile.SyncMode)".ToLowerInvariant() } else { "" }
    $toSyncMode = if ($toProfile.SyncMode) { "$($toProfile.SyncMode)".ToLowerInvariant() } else { "" }
    if (($fromSyncMode -eq "on") -and ($toSyncMode -eq "off")) {
        return "to_no_sync"
    }
    if (($fromSyncMode -eq "off") -and ($toSyncMode -eq "on")) {
        return "to_sync"
    }

    $fromText = (($fromProfile.Name, $fromProfile.Sub, $fromProfile.Desc) -join " ").ToLowerInvariant()
    $toText = (($toProfile.Name, $toProfile.Sub, $toProfile.Desc) -join " ").ToLowerInvariant()

    # Fall back to profile metadata text when SyncMode is unset/agnostic.
    $fromSyncOn = (
        $fromText -match "\bg-?sync\s*on\b" -or
        $fromText -match "\bvrr\s*on\b"
    )
    $toSyncOff = (
        $toText -match "\bg-?sync\s*off\b" -or
        $toText -match "\bvrr\s*off\b" -or
        $toText -match "\bno[-\s]?sync\b" -or
        $toText -match "\bno\s+vrr\b"
    )
    if ($fromSyncOn -and $toSyncOff) { return "to_no_sync" }

    $fromSyncOff = (
        $fromText -match "\bg-?sync\s*off\b" -or
        $fromText -match "\bvrr\s*off\b" -or
        $fromText -match "\bno[-\s]?sync\b" -or
        $fromText -match "\bno\s+vrr\b"
    )
    $toSyncOn = (
        $toText -match "\bg-?sync\s*on\b" -or
        $toText -match "\bvrr\s*on\b"
    )
    if ($fromSyncOff -and $toSyncOn) { return "to_sync" }

    return ""
}

function Test-NeedsNoSyncOsdReminder {
    # Backwards-compatible wrapper — kept so any external/tray callers still resolve.
    param(
        [string]$FromProfileId,
        [string]$ToProfileId
    )
    return ((Get-SyncTransitionDirection -FromProfileId $FromProfileId -ToProfileId $ToProfileId) -eq "to_no_sync")
}


function Reset-ActiveProfileVerificationState {
    $script:ActiveProfileVerificationStatus = $null
    $script:ActiveProfilePendingApplySettings = @()
    $script:ActiveProfilePendingRebootSettings = @()
    $script:ActiveProfileMismatchedHandlers = @()
    $script:ActiveProfileManualSteps = @()
    $script:ActiveProfileVerificationCheckedAt = $null
    $script:ActiveProfileStateRebootPending = $false
    $script:ActiveProfileStateRebootReasons = @()
}

# Startup verification is deferred (see the deferral note near the end of
# Initialize), so nothing seeds these until the first apply or verify runs.
# Uninitialized ($null) lists wrapped in @() have Count 1, which made
# Get-ActiveProfileRebootPendingText fall through to its "profile changes"
# fallback and render a phantom "Windows restart required" banner on every
# cold start. Initialize the state explicitly so renderers see empty, not
# $null.
Reset-ActiveProfileVerificationState

function Set-ActiveProfileVerificationSeedFromApplyData {
    <#
    .SYNOPSIS
    Seeds tray status from the apply/apply-pending result before the slower
    verifier refresh completes.
    #>
    param([AllowNull()][object]$Data)

    Reset-ActiveProfileVerificationState
    if ($null -eq $Data) { return }
    $script:ActiveProfileManualSteps = @($Data.manual_steps | Where-Object { $null -ne $_ })

    $pendingApplyAfter = @()
    if ($Data.PSObject.Properties["pending_apply_settings_after"]) {
        $pendingApplyAfter = @($Data.pending_apply_settings_after)
    }
    $pendingApplyAfter = @($pendingApplyAfter | Where-Object { -not [string]::IsNullOrWhiteSpace("$($_)") })

    $pendingRebootAfter = @()
    if ($Data.PSObject.Properties["pending_reboot_gated_settings_after"]) {
        $pendingRebootAfter = @($Data.pending_reboot_gated_settings_after)
    }
    $pendingRebootAfter = @($pendingRebootAfter | Where-Object { -not [string]::IsNullOrWhiteSpace("$($_)") })

    $requiresReboot = $false
    if ($Data.PSObject.Properties["requires_reboot"]) {
        $requiresReboot = [bool]$Data.requires_reboot
    }
    elseif ($Data.PSObject.Properties["reboot_pending"]) {
        $requiresReboot = [bool]$Data.reboot_pending
    }

    $rebootReasons = @()
    if ($Data.PSObject.Properties["reboot_reasons"]) {
        $rebootReasons = @($Data.reboot_reasons)
    }
    $rebootReasons = @($rebootReasons | Where-Object { -not [string]::IsNullOrWhiteSpace("$($_)") })

    if ($pendingApplyAfter.Count -gt 0) {
        $script:ActiveProfileVerificationStatus = "pending_apply"
        $script:ActiveProfilePendingApplySettings = $pendingApplyAfter
        $script:ActiveProfilePendingRebootSettings = $pendingRebootAfter
        $script:ActiveProfileStateRebootPending = $requiresReboot
        $script:ActiveProfileStateRebootReasons = $rebootReasons
    }
    elseif ($requiresReboot -or $pendingRebootAfter.Count -gt 0) {
        $script:ActiveProfileVerificationStatus = "pending_reboot"
        $script:ActiveProfilePendingRebootSettings = $pendingRebootAfter
        $script:ActiveProfileStateRebootPending = $true
        if ($rebootReasons.Count -gt 0) {
            $script:ActiveProfileStateRebootReasons = $rebootReasons
        }
        elseif ($pendingRebootAfter.Count -gt 0) {
            $script:ActiveProfileStateRebootReasons = $pendingRebootAfter
        }
        else {
            $script:ActiveProfileStateRebootReasons = @("profile changes")
        }
    }
    else {
        $script:ActiveProfileVerificationStatus = "active"
    }

    $script:ActiveProfileVerificationCheckedAt = (Get-Date).ToString("o")
}

function Test-ActiveProfileVerificationInFlight {
    if (-not $script:ActiveProfileVerifyProc) { return $false }
    try {
        return (-not $script:ActiveProfileVerifyProc.HasExited)
    }
    catch {
        return $false
    }
}

function Get-ActiveProfileManualStepText {
    if ([string]::IsNullOrWhiteSpace([string]$script:activeProfile)) { return $null }
    $messages = [System.Collections.Generic.List[string]]::new()
    $onlyGameSettings = $true
    foreach ($step in @($script:ActiveProfileManualSteps)) {
        if ($null -eq $step -or ($step.satisfied -is [bool] -and $step.satisfied)) { continue }
        $label = if ([string]::IsNullOrWhiteSpace("$($step.label)")) { "$($step.key)" } else { "$($step.label)" }
        if ([string]::IsNullOrWhiteSpace($label)) { continue }
        if ("$($step.key)" -ne "reflex_mode") { $onlyGameSettings = $false }
        $currentValue = if ([string]::IsNullOrWhiteSpace("$($step.current_label)")) { "$($step.current)" } else { "$($step.current_label)" }
        $current = if ([string]::IsNullOrWhiteSpace($currentValue) -or $currentValue -eq "unknown") {
            "not confirmed"
        } else { $currentValue }
        $expected = if ([string]::IsNullOrWhiteSpace("$($step.expected_label)")) { "$($step.expected)" } else { "$($step.expected_label)" }
        if ([string]::IsNullOrWhiteSpace($expected)) { $expected = "the recommended setting" }
        $message = "${label}: $current; expected $expected"
        if (-not [string]::IsNullOrWhiteSpace("$($step.instruction)")) { $message += ". $($step.instruction)" }
        if (-not $messages.Contains($message)) { [void]$messages.Add($message) }
    }
    if (-not $messages.Count) { return $null }
    $heading = if ($onlyGameSettings) { "Check in-game settings" } else { "Check manual settings" }
    return "${heading}: $(@($messages) -join '. ')"
}

function Test-ActiveProfileVerificationStale {
    param([int]$MaxAgeSeconds = 30)
    $checkedAt = [DateTimeOffset]::MinValue
    if (-not [DateTimeOffset]::TryParse("$script:ActiveProfileVerificationCheckedAt", [ref]$checkedAt)) { return $true }
    $age = ([DateTimeOffset]::UtcNow - $checkedAt.ToUniversalTime()).TotalSeconds
    return ($age -ge $MaxAgeSeconds -or $age -lt -$MaxAgeSeconds)
}

function Request-ActiveProfileVerificationIfStale {
    # On-demand only: opening a menu must not create an idle polling loop.
    if ($script:MutatingOperationInProgress -or [string]::IsNullOrWhiteSpace([string]$script:activeProfile)) { return $false }
    if ($script:ActiveProfileVerifyTimer -or (Test-ActiveProfileVerificationInFlight)) { return $false }
    if (-not (Test-ActiveProfileVerificationStale)) { return $false }
    if ($script:ActiveProfileVerifyLastRequestProfile -eq $script:activeProfile -and $script:ActiveProfileVerifyLastRequestedAt) {
        if (([DateTimeOffset]::UtcNow - $script:ActiveProfileVerifyLastRequestedAt).TotalSeconds -lt 30) { return $false }
    }
    $script:ActiveProfileVerifyLastRequestProfile = $script:activeProfile
    $script:ActiveProfileVerifyLastRequestedAt = [DateTimeOffset]::UtcNow
    Start-ActiveProfileVerificationTimer -DelayMilliseconds 250
    return $true
}

function Update-TrayQuickPanelVerificationState {
    if (-not $script:QuickPanelVisible) { return }
    $pending = Get-ActiveProfilePendingApplyText
    $reboot = Get-ActiveProfileRebootPendingText
    $checking = Get-ActiveProfileVerificationInProgressText
    $manual = Get-ActiveProfileManualStepText
    $key = @("$script:activeProfile", "$pending", "$reboot", "$checking", "$manual") | ConvertTo-Json -Compress
    if ($key -eq $script:QuickPanelVerificationRenderKey) { return }
    # Set before rebuilding: Show-QuickPanel pumps messages during disposal.
    $script:QuickPanelVerificationRenderKey = $key
    $empty = Get-QuickPanelEmptyStatus
    Update-QuickPanel -Favorites $script:TrayConfig.favorites -Profiles $script:Profiles `
        -ActiveProfile $script:activeProfile -ActivePendingApplyText $pending -ActiveWindowsRestartText $reboot `
        -ActiveVerificationText $checking -ActiveManualStepText $manual `
        -EmptyMessage $empty.Message -EmptyProfileId $empty.ProfileId -OnApply { param($id) Apply-Profile $id }
}

function Get-ActiveProfilePendingApplyText {
    if ($script:ActiveProfileVerificationStatus -notin @("pending_apply", "mismatch")) { return $null }
    $pending = @($script:ActiveProfilePendingApplySettings)
    if ($pending.Count -gt 0 -and -not [string]::IsNullOrWhiteSpace("$($pending[0])")) {
        return (Format-TrayUserFacingText -Text "$($pending[0])")
    }
    if ($script:ActiveProfileVerificationStatus -eq "mismatch") {
        $mismatches = @($script:ActiveProfileMismatchedHandlers) |
            Where-Object { -not [string]::IsNullOrWhiteSpace("$($_)") } |
            Select-Object -First 2
        if ($mismatches.Count -gt 0) {
            return (Format-TrayUserFacingText -Text ($mismatches -join ", "))
        }
        return "profile mismatch"
    }
    return "profile verification"
}

function Get-ActiveProfileRebootPendingText {
    # Filter blanks so an unseeded $null list reads as empty; @($null) has
    # Count 1 and previously defeated both early-return guards below.
    $pending = @(
        @($script:ActiveProfilePendingRebootSettings) |
            Where-Object { -not [string]::IsNullOrWhiteSpace("$($_)") }
    )
    if (
        $script:ActiveProfileVerificationStatus -eq "active" -and
        $pending.Count -eq 0
    ) {
        return $null
    }

    if (
        -not $script:ActiveProfileStateRebootPending -and
        $script:ActiveProfileVerificationStatus -ne "pending_reboot" -and
        $pending.Count -eq 0
    ) {
        return $null
    }
    $reasons = @(
        @($script:ActiveProfileStateRebootReasons) |
            Where-Object { -not [string]::IsNullOrWhiteSpace("$($_)") }
    )
    if ($reasons.Count -gt 0 -and -not [string]::IsNullOrWhiteSpace("$($reasons[0])")) {
        return (Format-TrayUserFacingText -Text "$($reasons[0])")
    }
    if ($pending.Count -gt 0 -and -not [string]::IsNullOrWhiteSpace("$($pending[0])")) {
        return (Format-TrayUserFacingText -Text "$($pending[0])")
    }
    return "profile changes"
}

function Get-ActiveProfileVerificationInProgressText {
    if ([string]::IsNullOrWhiteSpace([string]$script:activeProfile)) { return $null }
    if (-not (Test-ActiveProfileVerificationInFlight)) { return $null }
    if (Get-ActiveProfilePendingApplyText) { return $null }
    if (Get-ActiveProfileRebootPendingText) { return $null }
    return "checking profile state"
}

function Complete-SameActiveProfileSelectionIfHandled {
    <#
    .SYNOPSIS
    Handles tray clicks on the already-active profile without redundant apply.

    .DESCRIPTION
    The active profile may already be fully verified or waiting only for a
    reboot-gated compositor change. Re-running a full apply for that state can
    rewrite display-sensitive settings and blank a secondary monitor. This
    function turns those clicks into a no-op status notice, and routes the one
    supported repair state through the narrow apply-pending path.
    #>
    param(
        [string]$ProfileId,
        [object]$Profile
    )

    $sameActiveNoticeVisual = Get-TrayProfileToastVisualArgs -ProfileId $ProfileId -Profile $Profile
    $profileTitle = Get-TrayProfileObjectDisplayName -Profile $Profile -Fallback $ProfileId
    # A game can change its own settings without changing our state-file
    # timestamp. Never use an old mismatch (or old success) to choose writes.
    if (Test-ActiveProfileVerificationStale) {
        Show-Notification @sameActiveNoticeVisual -Title $profileTitle -Message "Verifying current profile before reapply." -Type "Info" -MetaText $ProfileId
        $script:LastAction = "Verifying: $profileTitle"
        $script:LastActionTime = Get-Date
        Refresh-ActiveProfileVerificationState -Silent
        Update-MenuState
        return $true
    }
    $pendingApplyText = Get-ActiveProfilePendingApplyText
    if (
        -not [string]::IsNullOrWhiteSpace($pendingApplyText) -and
        $script:ActiveProfileVerificationStatus -ne "mismatch"
    ) {
        Write-TrayLog "Profile '$ProfileId' is already active but needs pending fixes; using apply-pending instead of full apply"
        Apply-PendingProfileFixes
        return $true
    }

    $status = if ($script:ActiveProfileVerificationStatus) { "$($script:ActiveProfileVerificationStatus)" } else { "" }
    $rebootText = Get-ActiveProfileRebootPendingText
    $alreadyVerified = $status -in @("active", "pending_reboot")
    $manualStepText = Get-ActiveProfileManualStepText

    if ($alreadyVerified -or -not [string]::IsNullOrWhiteSpace($rebootText)) {
        Set-IconState -State "Active"
        if (-not [string]::IsNullOrWhiteSpace($rebootText)) {
            Write-TrayLog "Profile '$ProfileId' already verifies active; skipping apply. Windows restart required: $rebootText"
            Show-Notification @sameActiveNoticeVisual -Title $profileTitle -Message "Already active. Windows restart required: $rebootText" -Type "Warning" -MetaText $ProfileId
            $script:LastAction = "Windows restart required: $rebootText"
        }
        elseif ($manualStepText) {
            Show-Notification @sameActiveNoticeVisual -Title $profileTitle -Message "Profile settings active. $manualStepText" -Type "Warning" -MetaText $ProfileId
            $script:LastAction = $manualStepText
        }
        else {
            Write-TrayLog "Profile '$ProfileId' already verifies active; skipping redundant apply"
            Show-Notification @sameActiveNoticeVisual -Title $profileTitle -Message "Already active." -Type "Info" -MetaText $ProfileId
            $script:LastAction = "Already active: $profileTitle"
        }
        $script:LastActionTime = Get-Date
        Update-MenuState
        Start-ActiveProfileVerificationTimer -DelayMilliseconds 500
        return $true
    }

    if ([string]::IsNullOrWhiteSpace($status)) {
        Write-TrayLog "Profile '$ProfileId' is already active but verification has not completed; refreshing before any apply"
        Show-Notification @sameActiveNoticeVisual -Title $profileTitle -Message "Verifying current profile before reapply." -Type "Info" -MetaText $ProfileId
        $script:LastAction = "Verifying: $profileTitle"
        $script:LastActionTime = Get-Date
        Refresh-ActiveProfileVerificationState -Silent
        return $true
    }

    return $false
}

function Refresh-ActiveProfileVerificationState {
    <#
    .SYNOPSIS
    Refreshes the tray's read-only view of whether the remembered profile is actually active.

    .DESCRIPTION
    Calls `abso state --json --verify`, which performs verifier readback only.
    This must not apply profiles, reset the display, or touch registry state.
    #>
    param([switch]$Silent)

    if (-not (Sync-TrayBackendProfileState)) { return }
    if ([string]::IsNullOrWhiteSpace([string]$script:activeProfile)) {
        Reset-ActiveProfileVerificationState
        Update-MenuState
        return
    }

    if (Test-ActiveProfileVerificationInFlight) {
        if (-not $Silent) { $script:ActiveProfileVerifySilent = $false }
        Write-TrayLog "State verification already running; coalescing refresh request"
        return
    }

    Reset-ActiveProfileVerificationState
    Start-ActiveProfileVerificationProcess -Silent:$Silent
}

function Set-ActiveProfileVerificationFailureAction {
    param([string]$Reason)

    $lastActionText = Normalize-TrayLastActionMessage -Message $script:LastAction
    if ([string]::IsNullOrWhiteSpace($lastActionText) -or -not $lastActionText.StartsWith("Verifying:")) { return }

    $failureReason = if ([string]::IsNullOrWhiteSpace($Reason)) { "reason not reported" } else { $Reason.Trim() }
    Set-TrayLastAction -Message "Verify failed: $failureReason"
}

function Set-ActiveProfileVerificationUnavailableAction {
    param([string]$Reason)

    $lastActionText = Normalize-TrayLastActionMessage -Message $script:LastAction
    $lastActionWasVerifierDerived = (
        -not [string]::IsNullOrWhiteSpace($lastActionText) -and (
        $lastActionText.StartsWith("Verifying:") -or
        $lastActionText.StartsWith("Pending profile fix:") -or
        $lastActionText.StartsWith("Profile mismatch:") -or
        $lastActionText.StartsWith("Check in-game settings:") -or
        $lastActionText.StartsWith("Check manual settings:") -or
        $lastActionText.StartsWith("Windows restart required:")
        )
    )
    if (-not $lastActionWasVerifierDerived) { return }

    $cleanReason = if ([string]::IsNullOrWhiteSpace($Reason)) { "not current" } else { $Reason.Trim() }
    $statusPrefix = if ($cleanReason -in @("profile changed", "not current")) {
        "Verification not current"
    }
    else {
        "Verification status not reported"
    }
    Set-TrayLastAction -Message "${statusPrefix}: $cleanReason"
}

function Stop-ActiveProfileVerificationRuntime {
    param([switch]$KillProcess)

    if ($script:ActiveProfileVerifyTimer) {
        try { $script:ActiveProfileVerifyTimer.Stop(); $script:ActiveProfileVerifyTimer.Dispose() } catch {}
        $script:ActiveProfileVerifyTimer = $null
    }
    if ($script:ActiveProfileVerifyPollTimer) {
        try { $script:ActiveProfileVerifyPollTimer.Stop(); $script:ActiveProfileVerifyPollTimer.Dispose() } catch {}
        $script:ActiveProfileVerifyPollTimer = $null
    }
    if ($script:ActiveProfileVerifyProc) {
        try {
            if ($KillProcess -and -not $script:ActiveProfileVerifyProc.HasExited) {
                $script:ActiveProfileVerifyProc.Kill()
            }
        } catch {}
        try { $script:ActiveProfileVerifyProc.Dispose() } catch {}
        $script:ActiveProfileVerifyProc = $null
    }
    foreach ($path in @($script:ActiveProfileVerifyOutputFile, $script:ActiveProfileVerifyErrorFile)) {
        if ($path) { Remove-Item $path -Force -ErrorAction SilentlyContinue }
    }
    $script:ActiveProfileVerifyOutputFile = $null
    $script:ActiveProfileVerifyErrorFile = $null
    $script:ActiveProfileVerifyStartedAt = $null
    $script:ActiveProfileVerifySilent = $true
    $script:ActiveProfileVerifyPreserveLastAction = $false
}

function Apply-ActiveProfileVerificationJson {
    param(
        [object]$Json,
        [switch]$Silent,
        [switch]$PreserveLastAction
    )

    if ($null -eq $Json -or -not $Json.success -or -not $Json.data) {
        throw "state --verify returned malformed or unsuccessful JSON"
    }

    # Another frontend may have changed state while this verifier was running.
    # Adopt the current backend file before deciding whether this result belongs
    # to the selected profile; old asynchronous results remain discardable.
    if (-not (Sync-TrayBackendProfileState)) { return }

    $verification = $Json.data.verification
    if (-not $verification) {
        Write-TrayLog "State verification returned no verification block" -Level "WARN"
        Reset-ActiveProfileVerificationState
        Set-ActiveProfileVerificationUnavailableAction -Reason "missing verifier data"
        return
    }

    $verifiedProfile = if ($verification.profile) { "$($verification.profile)" } else { "" }
    if ($verifiedProfile -and $verifiedProfile -ne "$script:activeProfile") {
        Write-TrayLog "State verification profile '$verifiedProfile' does not match tray active profile '$script:activeProfile'" -Level "WARN"
        Reset-ActiveProfileVerificationState
        Set-ActiveProfileVerificationUnavailableAction -Reason "profile changed"
        return
    }

    $reportedStatus = if ($verification.status) { "$($verification.status)" } else { "" }
    if ([string]::IsNullOrWhiteSpace($reportedStatus)) {
        Write-TrayLog "State verification returned no verification status" -Level "WARN"
        Reset-ActiveProfileVerificationState
        Set-ActiveProfileVerificationUnavailableAction -Reason "missing verifier status"
        return
    }

    $script:ActiveProfileVerificationStatus = $reportedStatus
    $script:ActiveProfilePendingApplySettings = @($verification.pending_apply_settings)
    $script:ActiveProfilePendingRebootSettings = @($verification.pending_reboot_gated_settings)
    $script:ActiveProfileMismatchedHandlers = @($verification.mismatched_handlers)
    $script:ActiveProfileManualSteps = @($verification.manual_steps | Where-Object { $null -ne $_ })
    $script:ActiveProfileVerificationCheckedAt = if ($verification.checked_at) { "$($verification.checked_at)" } else { (Get-Date).ToString("o") }
    $script:ActiveProfileStateRebootPending = if ($Json.data.PSObject.Properties["reboot_pending"]) { [bool]$Json.data.reboot_pending } else { $false }
    $script:ActiveProfileStateRebootReasons = if ($Json.data.PSObject.Properties["reboot_reasons"]) { @($Json.data.reboot_reasons) } else { @() }

    if ($PreserveLastAction) {
        # A failed switch still owns the action feedback. Update the current
        # profile's verification fields without replacing that failure with a
        # background status (including a clean result after rollback).
        Write-TrayLog "Active profile verification after failed apply: $script:ActiveProfileVerificationStatus"
        return
    }

    if ($script:ActiveProfileVerificationStatus -eq "pending_apply") {
        $pendingText = Get-ActiveProfilePendingApplyText
        Write-TrayLog "Active profile has pending profile fixes: $pendingText" -Level "WARN"
        $script:LastAction = "Pending profile fix: $pendingText"
        $script:LastActionTime = Get-Date
    }
    elseif ($script:ActiveProfileVerificationStatus -eq "mismatch") {
        $pendingText = Get-ActiveProfilePendingApplyText
        Write-TrayLog "Active profile verification mismatch: $pendingText" -Level "WARN"
        $script:LastAction = "Profile mismatch: $pendingText"
        $script:LastActionTime = Get-Date
    }
    elseif ($script:ActiveProfileStateRebootPending) {
        $rebootText = Get-ActiveProfileRebootPendingText
        Write-TrayLog "Active profile has Windows restart-gated changes: $rebootText" -Level "WARN"
        $script:LastAction = "Windows restart required: $rebootText"
        $script:LastActionTime = Get-Date
    }
    elseif (Get-ActiveProfileManualStepText) {
        $script:LastAction = Get-ActiveProfileManualStepText
        $script:LastActionTime = Get-Date
    }
    elseif ($script:ActiveProfileVerificationStatus -eq "active") {
        $lastActionText = Normalize-TrayLastActionMessage -Message $script:LastAction
        $lastActionWasVerifierPending = (
            -not [string]::IsNullOrWhiteSpace($lastActionText) -and (
            $lastActionText.StartsWith("Pending profile fix:") -or
            $lastActionText.StartsWith("Profile mismatch:") -or
            $lastActionText.StartsWith("Check in-game settings:") -or
            $lastActionText.StartsWith("Check manual settings:") -or
            $lastActionText.StartsWith("Windows restart required:")
            )
        )
        if ($lastActionWasVerifierPending) {
            $activeName = Get-TrayProfileDisplayName -ProfileId "$script:activeProfile"
            Write-TrayLog "Active profile now verifies clean; replacing stale verifier action '$lastActionText'"
            $script:LastAction = "Verified active: $activeName"
            $script:LastActionTime = Get-Date
        }
        elseif ([string]::IsNullOrWhiteSpace($lastActionText)) {
            # Fresh session with no action yet (e.g. the first verification
            # after an OS reboot): show a positive confirmation instead of an
            # empty status, so a user who just restarted Windows sees that the
            # restart-gated change committed instead of wondering whether the
            # pre-reboot "Windows restart required" notice still applies.
            $activeName = Get-TrayProfileDisplayName -ProfileId "$script:activeProfile"
            Write-TrayLog "Active profile verifies clean on fresh session; surfacing verified status"
            $script:LastAction = "Verified active: $activeName"
            $script:LastActionTime = Get-Date
        }
        elseif (-not $Silent) {
            Write-TrayLog "Active profile verification status: $script:ActiveProfileVerificationStatus"
        }
    }
    elseif (-not $Silent) {
        Write-TrayLog "Active profile verification status: $script:ActiveProfileVerificationStatus"
    }
}

function Start-ActiveProfileVerificationProcess {
    <#
    .SYNOPSIS
    Starts read-only active-profile verification without blocking the WinForms UI thread.
    #>
    param([switch]$Silent, [switch]$PreserveLastAction)

    if (Test-ActiveProfileVerificationInFlight) {
        if (-not $Silent) { $script:ActiveProfileVerifySilent = $false }
        Write-TrayLog "State verification already running; skipping duplicate process start"
        return
    }

    if ($script:ActiveProfileVerifyProc) {
        Complete-ActiveProfileVerificationIfReady
        if (Test-ActiveProfileVerificationInFlight) { return }
        Stop-ActiveProfileVerificationRuntime
    }

    if ([string]::IsNullOrWhiteSpace([string]$script:activeProfile)) {
        Update-MenuState
        return
    }

    try {
        $script:ActiveProfileVerifyOutputFile = [System.IO.Path]::GetTempFileName()
        $script:ActiveProfileVerifyErrorFile = "$($script:ActiveProfileVerifyOutputFile).err"
        $script:ActiveProfileVerifyStartedAt = [DateTime]::UtcNow
        $script:ActiveProfileVerifySilent = [bool]$Silent
        $script:ActiveProfileVerifyPreserveLastAction = [bool]$PreserveLastAction
        $stateArgs = Get-AbsoBackendArgs -CommandArgs @("state", "--json", "--verify")

        Write-TrayLog "Starting read-only state verification: $($script:PythonExe) $($stateArgs -join ' ')"
        $script:ActiveProfileVerifyProc = Start-Process -FilePath $script:PythonExe -ArgumentList $stateArgs `
            -NoNewWindow -PassThru -WorkingDirectory $script:ProjectRoot `
            -RedirectStandardOutput $script:ActiveProfileVerifyOutputFile `
            -RedirectStandardError $script:ActiveProfileVerifyErrorFile
        # PS 5.1: cache the handle now or .ExitCode reads $null after exit.
        if ($script:ActiveProfileVerifyProc) { $null = $script:ActiveProfileVerifyProc.Handle }

        $pollTimer = New-Object System.Windows.Forms.Timer
        $pollTimer.Interval = 250
        $pollTimer.Add_Tick({ Complete-ActiveProfileVerificationIfReady })
        $script:ActiveProfileVerifyPollTimer = $pollTimer
        $pollTimer.Start()
    }
    catch {
        Write-TrayLog "State verification start failed: $($_.Exception.Message)" -Level "WARN"
        Set-ActiveProfileVerificationFailureAction -Reason "$($_.Exception.Message)"
        Stop-ActiveProfileVerificationRuntime -KillProcess
        Update-MenuState
    }
}

function Complete-ActiveProfileVerificationIfReady {
    $proc = $script:ActiveProfileVerifyProc
    if (-not $proc) {
        Stop-ActiveProfileVerificationRuntime
        return
    }

    $elapsedSeconds = if ($script:ActiveProfileVerifyStartedAt) {
        ([DateTime]::UtcNow - $script:ActiveProfileVerifyStartedAt).TotalSeconds
    }
    else {
        0
    }
    if (-not $proc.HasExited -and $elapsedSeconds -lt 20) {
        return
    }

    try {
        if ($script:ActiveProfileVerifyPollTimer) {
            $script:ActiveProfileVerifyPollTimer.Stop()
        }

        if (-not $proc.HasExited) {
            try { $proc.Kill() } catch {}
            throw "state --verify timed out after 20s"
        }

        $exitCode = $proc.ExitCode
        $rawOutput = Get-Content $script:ActiveProfileVerifyOutputFile -Raw -ErrorAction SilentlyContinue
        $errOutput = Get-Content $script:ActiveProfileVerifyErrorFile -Raw -ErrorAction SilentlyContinue
        if ($errOutput) { Write-TrayLog "State verification stderr: $errOutput" -Level "WARN" }
        if ($null -ne $exitCode -and $exitCode -ne 0) {
            throw "state --verify failed with exit code $exitCode"
        }
        if (-not $rawOutput) { throw "state --verify returned no output" }

        $json = Invoke-JsonSafe -Text $rawOutput -Source 'StateVerify'
        Apply-ActiveProfileVerificationJson -Json $json -Silent:([bool]$script:ActiveProfileVerifySilent) `
            -PreserveLastAction:([bool]$script:ActiveProfileVerifyPreserveLastAction)
    }
    catch {
        Write-TrayLog "State verification refresh failed: $($_.Exception.Message)" -Level "WARN"
        Set-ActiveProfileVerificationFailureAction -Reason "$($_.Exception.Message)"
    }
    finally {
        Stop-ActiveProfileVerificationRuntime
        Update-MenuState
        Update-TrayQuickPanelVerificationState
    }
}

function Start-ActiveProfileVerificationTimer {
    param([int]$DelayMilliseconds = 1500)

    if ($script:ActiveProfileVerifyTimer) {
        try { $script:ActiveProfileVerifyTimer.Stop(); $script:ActiveProfileVerifyTimer.Dispose() } catch {}
        $script:ActiveProfileVerifyTimer = $null
    }
    if ([string]::IsNullOrWhiteSpace([string]$script:activeProfile)) { return }

    $timer = New-Object System.Windows.Forms.Timer
    $timer.Interval = [Math]::Max(250, $DelayMilliseconds)
    $timer.Add_Tick({
        try {
            $script:ActiveProfileVerifyTimer.Stop()
            $script:ActiveProfileVerifyTimer.Dispose()
        } catch {}
        $script:ActiveProfileVerifyTimer = $null
        Refresh-ActiveProfileVerificationState -Silent
    })
    $script:ActiveProfileVerifyTimer = $timer
    $timer.Start()
}


# ============================================================================
# APPLY / RESTORE
# ============================================================================

function Test-TrayMutationInProgress {
    param([string]$RequestedAction)

    if (-not $script:MutatingOperationInProgress) { return $false }

    $requestedLabel = if ([string]::IsNullOrWhiteSpace($RequestedAction)) {
        "starting another settings change"
    }
    else {
        $RequestedAction
    }
    Write-TrayLog "Blocked $requestedLabel because another mutating operation is still running safely" -Level "WARN"
    Show-Notification `
        -Title "computa" `
        -Message "Another settings change is still running safely. Wait for it to finish before $requestedLabel." `
        -Type "Info" `
        -ActionName "Busy" `
        -ActionColor $script:Colors.AccentAmber
    Set-TrayLastAction -Message "Blocked ${requestedLabel}: another settings change is still running"
    Update-MenuState
    return $true
}

function Complete-TrayMutatingChildProcess {
    param(
        [System.Diagnostics.Process]$Process,
        [string]$OperationName
    )

    if (-not $Process) { return $true }

    try {
        while (-not $Process.HasExited) {
            # A failure to repaint the tray must never escape this safety wait.
            try { [System.Windows.Forms.Application]::DoEvents() } catch {}
            Start-Sleep -Milliseconds 100
        }
        # Parameterless WaitForExit drains redirected stdout/stderr after the
        # process handle signals. Do not dispose or delete its files first.
        $Process.WaitForExit()
        return $true
    }
    catch {
        try { Write-TrayLog "$OperationName child completion check failed; falling back to a natural blocking wait: $($_.Exception.Message)" -Level "WARN" } catch {}
        try {
            $Process.WaitForExit()
            return $true
        }
        catch {
            try { Write-TrayLog "$OperationName child could not be confirmed stopped; mutation guard remains active: $($_.Exception.Message)" -Level "ERROR" } catch {}
            return $false
        }
    }
}

function Refresh-TrayStateAfterFailedApply {
    # Baseline restore can have changed settings even when the requested
    # profile never committed. Its old verification is no longer evidence.
    # Run only after the backend exits and the mutation guard is released.
    if ($script:MutatingOperationInProgress) { return }
    $failureAction = $script:LastAction
    $failureTime = $script:LastActionTime
    try {
        Stop-ActiveProfileVerificationRuntime -KillProcess
        Reset-ActiveProfileVerificationState
        if (Sync-TrayBackendProfileState) {
            if (-not [string]::IsNullOrWhiteSpace([string]$script:activeProfile)) {
                Start-ActiveProfileVerificationProcess -Silent -PreserveLastAction
            }
        }
    }
    catch {
        Write-TrayLog "Failed-apply state refresh could not start: $($_.Exception.Message)" -Level "WARN"
    }
    finally {
        # State-file adoption may update LastAction; retain the failed target
        # and recovery details while the status fields describe current state.
        $script:LastAction = $failureAction
        $script:LastActionTime = $failureTime
        Update-MenuState
    }
}

function Apply-Profile {
    param([string]$ProfileId)

    if (Test-TrayMutationInProgress -RequestedAction "applying another profile") { return }

    Write-TrayLog "Apply-Profile called with: $ProfileId"
    if (-not (Sync-TrayBackendProfileState)) { return }
    $resolvedId = Resolve-ProfileAlias $ProfileId
    if ($resolvedId -and $resolvedId -ne $ProfileId) {
        Write-TrayLog "Resolved retired profile id '$ProfileId' -> '$resolvedId' via alias map"
        $ProfileId = $resolvedId
    }
    $profile = $script:Profiles[$ProfileId]
    $previousProfileId = $script:activeProfile
    $sameActiveProfile = (
        -not [string]::IsNullOrWhiteSpace($previousProfileId) -and
        $previousProfileId -eq $ProfileId
    )
    $needsNoSyncOsdReminder = Test-NeedsNoSyncOsdReminder -FromProfileId $previousProfileId -ToProfileId $ProfileId

    if (-not $profile) {
        Write-TrayLog "Profile missing from current profile list: $ProfileId" -Level "WARN"
        Play-FailSound
        Set-IconState -State "Warning"
        $missingProfileVisual = Get-TrayProfileToastVisualArgs -ProfileId $ProfileId -Profile $null
        $missingProfileTitle = Get-TrayProfileDisplayName -ProfileId $ProfileId
        Show-Notification @missingProfileVisual -Title $missingProfileTitle -Message "Profile missing from current list." -Type "Warning" -MetaText $ProfileId
        Set-TrayLastAction -Message "Profile missing from current list: $missingProfileTitle"
        Update-MenuState
        return
    }

    if ($sameActiveProfile -and (Complete-SameActiveProfileSelectionIfHandled -ProfileId $ProfileId -Profile $profile)) {
        return
    }
    $profileTitle = Get-TrayProfileObjectDisplayName -Profile $profile -Fallback $ProfileId

    $tempFile = $null
    $errFile = $null
    $proc = $null
    $refreshAfterFailedApply = $false
    $preApplyVerificationStatus = $script:ActiveProfileVerificationStatus
    $script:MutatingOperationInProgress = $true
    try {
        # Do not let a pre-switch verifier repopulate cached status while
        # this transaction restores or changes settings.
        Stop-ActiveProfileVerificationRuntime -KillProcess
        Reset-ActiveProfileVerificationState

        # Show applying state
        Set-IconState -State "Applying"
        Set-TrayOperationTooltipText -Text "computa - Applying..."

        # Show progress overlay
        $progressVisual = Get-TrayProfileToastVisualArgs -ProfileId $ProfileId -Profile $profile
        Show-ProgressOverlay @progressVisual -Title "Applying $profileTitle" -StepText "Initializing..."

        $tempFile = [System.IO.Path]::GetTempFileName()
        $errFile = "$tempFile.err"

        Update-ProgressOverlay -StepText "Running profile application..."

        if ($sameActiveProfile) {
            $applyArgs = Get-AbsoBackendArgs -CommandArgs @("reapply", "--json")
            Write-TrayLog "Profile '$ProfileId' is already active but verification status is '$preApplyVerificationStatus'; using reapply instead of full apply"
        }
        else {
            $applyArgs = Get-AbsoBackendArgs -CommandArgs @("apply", $ProfileId, "--json", "--no-fallback")
        }

        Write-TrayLog "Running: $($script:PythonExe) $($applyArgs -join ' ')"
        $proc = Start-Process -FilePath $script:PythonExe -ArgumentList $applyArgs `
            -NoNewWindow -PassThru -WorkingDirectory $script:ProjectRoot `
            -RedirectStandardOutput $tempFile -RedirectStandardError $errFile
        # PS 5.1: cache the handle now or .ExitCode reads $null after exit.
        if ($proc) { $null = $proc.Handle }

        # Poll instead of -Wait so the UI thread message pump stays alive. A
        # slow apply must be allowed to reach its own commit/rollback boundary;
        # interrupting the backend on a tray-side wall-clock deadline can leave
        # the transaction unfinished. After 120 seconds, tell the user it is
        # still progressing and continue waiting for the natural exit.
        $slowApplyNoticeAt = (Get-Date).AddSeconds(120)
        $slowApplyNoticeShown = $false
        while (-not $proc.HasExited) {
            try { [System.Windows.Forms.Application]::DoEvents() } catch {}
            if (-not $slowApplyNoticeShown -and (Get-Date) -ge $slowApplyNoticeAt) {
                $slowApplyNoticeShown = $true
                Write-TrayLog "Apply-Profile is still running after 120s; waiting for the backend transaction to finish safely" -Level "WARN"
                try {
                    Update-ProgressOverlay -StepText "Still applying safely..."
                    Set-TrayOperationTooltipText -Text "computa - Applying (still running safely)..."
                }
                catch {
                    try { Write-TrayLog "Apply-Profile slow-operation UI update failed: $($_.Exception.Message)" -Level "WARN" } catch {}
                }
            }
            Start-Sleep -Milliseconds 100
        }
        $proc.WaitForExit()
        $exitCode = $proc.ExitCode

        $rawOutput = Get-Content $tempFile -Raw -ErrorAction SilentlyContinue
        $errOutput = Get-Content $errFile -Raw -ErrorAction SilentlyContinue

        Write-TrayLog "CLI output: $rawOutput"
        if ($errOutput) { Write-TrayLog "CLI stderr: $errOutput" -Level "WARN" }

        if (-not $rawOutput) { throw "No output from CLI" }

        $json = Invoke-JsonSafe -Text $rawOutput -Source 'ApplyProfile'
        if ($null -eq $json) { throw "Apply CLI returned malformed JSON (see tray log for payload preview)" }

        $failedHandlers = @()
        if ($json.data -and $json.data.results) {
            foreach ($r in $json.data.results) {
                if ($r.status -and $r.status -ne "success" -and $r.status -ne "skipped") {
                    $failedHandlers += $r.handler
                }
            }
        }

        $exitCodeOk = ($null -ne $exitCode -and $exitCode -eq 0)
        if ($null -eq $exitCode) {
            Write-TrayLog "Apply CLI exit code was unavailable; treating the transaction result as failed" -Level "ERROR"
        }

        $applySucceeded = (
            $exitCodeOk -and
            $json.success -and
            $json.data -and
            $json.data.success -and
            $failedHandlers.Count -eq 0
        )

        if ($applySucceeded) {
            $appliedProfileId = $ProfileId
            if ($json.data -and $json.data.profile) {
                $appliedProfileId = "$($json.data.profile)"
            }
            $requestedProfileId = $ProfileId
            if ($json.data -and $json.data.requested_profile) {
                $requestedProfileId = "$($json.data.requested_profile)"
            }
            $fallbackApplied = $false
            if ($json.data -and $null -ne $json.data.fallback_applied) {
                $fallbackApplied = [bool]$json.data.fallback_applied
            }
            $appliedProfile = $null
            if ($script:Profiles.Contains($appliedProfileId)) {
                $appliedProfile = $script:Profiles[$appliedProfileId]
            }
            elseif ($appliedProfileId -eq $ProfileId -and $profile) {
                $appliedProfile = $profile
            }
            $appliedDisplayName = if ($appliedProfile -and -not [string]::IsNullOrWhiteSpace("$($appliedProfile.Name)")) {
                Format-TrayDisplayCopy -Text "$($appliedProfile.Name)"
            }
            else {
                Get-TrayProfileDisplayName -ProfileId $appliedProfileId
            }
            $appliedSub = if ($appliedProfile -and -not [string]::IsNullOrWhiteSpace("$($appliedProfile.Sub)")) {
                Format-TrayDisplayCopy -Text "$($appliedProfile.Sub)"
            }
            else {
                ""
            }
            $toastMetaText = $appliedProfileId
            if ($fallbackApplied -and $requestedProfileId -ne $appliedProfileId) {
                $toastMetaText = "$requestedProfileId -> $appliedProfileId"
                Write-TrayLog "Profile fallback applied: requested=$requestedProfileId actual=$appliedProfileId"
            }
            $syncTransition = Get-SyncTransitionDirection -FromProfileId $previousProfileId -ToProfileId $appliedProfileId
            $needsNoSyncOsdReminder = ($syncTransition -eq "to_no_sync")

            $applyWarnings = Get-ApplyWarningMessages -Json $json
            $applyNotices = Get-ApplyNoticeMessages -Json $json
            $applyPostApplyNotes = Get-ApplyPostApplyNoteMessages -Json $json
            $applyActionButtons = Get-ApplyManualActionButtons -Json $json
            $applySummaryLevel = Get-ApplySummaryLevel -Json $json
            # Build the toast body separately from the title. The TITLE is the bare
            # profile display name (clean, no parens, no pipes); the BODY is the
            # applied-profile Sub plus a short caveat list. Caveats are now joined
            # into a single grammatical sentence with a clear separator so the
            # downstream sentence-trimmer in _Derive-ToastBody can't accidentally
            # truncate a multi-caveat message at the first period.
            $toastTitle = $appliedDisplayName
            $msg = if ([string]::IsNullOrWhiteSpace($appliedSub)) { "Applied." } else { "Applied. $appliedSub." }
            $extras = @()
            if ($json.data.requires_reboot) { $extras += "Windows restart required to take full effect" }
            if ($fallbackApplied -and $requestedProfileId -ne $appliedProfileId) {
                $requestedDisplayName = Get-TrayProfileDisplayName -ProfileId $requestedProfileId
                $extras += "Requested '$requestedDisplayName' was unsafe for this display; used safe fallback '$appliedDisplayName'"
            }
            if ($applyWarnings.Count -gt 0) {
                $label = if ($applySummaryLevel -eq "caution") { "Caution" } else { "Warning" }
                $extras += ("${label}: " + $applyWarnings[0])
                if ($applyWarnings.Count -gt 1) {
                    $extras += ("(+$($applyWarnings.Count - 1) more - see tray log)")
                }
            }
            if ($applyNotices.Count -gt 0 -and $applyWarnings.Count -eq 0) {
                $extras += ("Note: " + $applyNotices[0])
                if ($applyNotices.Count -gt 1) {
                    $extras += ("(+$($applyNotices.Count - 1) more - see tray log)")
                }
            }
            if ($applyPostApplyNotes.Count -gt 0) {
                $extras += ("Manual: " + $applyPostApplyNotes[0])
                if ($applyPostApplyNotes.Count -gt 1) {
                    $extras += ("(+$($applyPostApplyNotes.Count - 1) more manual notes - see tray log)")
                }
            }
            # Compose caveats into a sentence rather than just appending the first.
            # Each caveat reads as its own clause and ends with a period so any
            # later concatenation (e.g. DDC/CI confirmation) starts cleanly.
            if ($extras.Count -gt 0) {
                $caveatSentence = ""
                foreach ($extra in $extras) {
                    $clean = "$extra".Trim().TrimEnd('.')
                    if ($caveatSentence) { $caveatSentence += " " }
                    $caveatSentence += ($clean + ".")
                }
                $msg += " " + $caveatSentence
            }
            # Trim trailing whitespace/punctuation drift
            $msg = $msg.Trim()
            $toastProfileVisual = Get-TrayProfileToastVisualArgs `
                -ProfileId $appliedProfileId `
                -Profile $appliedProfile `
                -ActiveBadge

            if ($applySummaryLevel -eq "warning") {
                Write-TrayLog "Profile committed with warnings: $appliedProfileId" -Level "WARN"
                foreach ($warning in $applyWarnings) {
                    Write-TrayLog "Apply warning [$appliedProfileId]: $warning" -Level "WARN"
                }
                Update-ProgressOverlay -StepText "Profile committed with warnings"
            }
            elseif ($applySummaryLevel -eq "caution") {
                Write-TrayLog "Profile applied with cautions: $appliedProfileId"
                foreach ($warning in $applyWarnings) {
                    Write-TrayLog "Apply caution [$appliedProfileId]: $warning"
                }
                Update-ProgressOverlay -StepText "Profile applied with cautions"
            }
            elseif ($applyNotices.Count -gt 0) {
                Write-TrayLog "Profile applied with notices: $appliedProfileId"
                foreach ($notice in $applyNotices) {
                    Write-TrayLog "Apply notice [$appliedProfileId]: $notice"
                }
                Update-ProgressOverlay -StepText "Profile applied with notices"
            }
            else {
                Write-TrayLog "Profile apply completed: $appliedProfileId"
                Update-ProgressOverlay -StepText "Profile apply completed"
            }
            foreach ($note in $applyPostApplyNotes) {
                Write-TrayLog "Apply manual note [$appliedProfileId]: $note"
            }
            if ($applyActionButtons.Count -gt 0) {
                Write-TrayLog "Apply manual actions [$appliedProfileId]: $($applyActionButtons.Count)"
            }

            Start-Sleep -Milliseconds 500
            Close-ProgressOverlay

            # Decide whether ABSO already handled monitor firmware Adaptive Sync via DDC/CI.
            # Preferred signal: the structured `monitor_adaptive_sync_state` field surfaced
            # by ApplyResult.  Fallback (for older backends or non-apply paths): scan the
            # NVIDIA handler's granular `handler_applied_details` list for the marker line.
            # The legacy fallback of scanning top-level `applied_settings` is intentionally
            # dropped — that list only contains handler class names, not setting lines, so
            # the suppression never fired and users got stale "go to your OSD" popups even
            # when ABSO had already disabled Adaptive Sync.
            $ddciDisabled = $false
            $ddciEnabled = $false
            $structuredSyncState = $null
            if ($json.data -and $null -ne $json.data.monitor_adaptive_sync_state) {
                $structuredSyncState = "$($json.data.monitor_adaptive_sync_state)".ToLowerInvariant()
            }
            if ($structuredSyncState -eq "disabled") { $ddciDisabled = $true }
            elseif ($structuredSyncState -eq "enabled") { $ddciEnabled = $true }
            else {
                # Fallback: scan the NVIDIA handler's granular applied lines if the
                # structured field is missing (e.g., reapply path, older backend build).
                $nvidiaApplied = $null
                if ($json.data -and $json.data.handler_applied_details) {
                    $nvidiaApplied = $json.data.handler_applied_details.NvidiaSettingsHandler
                }
                if ($nvidiaApplied) {
                    foreach ($line in $nvidiaApplied) {
                        if ($line -match "Monitor Adaptive Sync:\s*disabled") { $ddciDisabled = $true; break }
                        if ($line -match "Monitor Adaptive Sync:\s*enabled")  { $ddciEnabled  = $true; break }
                    }
                }
            }

            # All branches keep the carefully composed $msg (profile Sub + caveat sentences)
            # so reboot warnings, fallback notes, and apply warnings never get dropped just
            # because a sync-mode transition or DDC/CI signal also triggered a popup.  We
            # APPEND a Sync-Mode clause to $msg rather than overwriting it, and we ensure
            # the append always starts after a clean sentence boundary.
            $msg = $msg.TrimEnd()
            if ($msg -and $msg[-1] -notin @('.', '!', '?')) { $msg += "." }

            if ($needsNoSyncOsdReminder -and -not $ddciDisabled) {
                # DDC/CI did not (or could not) disable the monitor's firmware Adaptive Sync,
                # so the user still has to touch the OSD. Keep the rest of the context but
                # prepend the OSD action so it leads visually.
                $msg = "Turn OFF Adaptive Sync/FreeSync in your monitor OSD for strict No-Sync mode. " + $msg
                Play-VrrWarningSound
                Write-TrayLog "No-Sync OSD reminder shown for transition: $previousProfileId -> $appliedProfileId"
                Play-ApplySuccessIconAnimation
                Show-TrayToast @toastProfileVisual -Title $toastTitle -Message $msg -Type "Warning" -Duration 6000 -MetaText $toastMetaText -ActionButtons @($applyActionButtons) -BypassDedup
            }
            elseif ($needsNoSyncOsdReminder -and $ddciDisabled) {
                # ABSO already disabled monitor Adaptive Sync via DDC/CI — give the user
                # a low-key confirmation instead of the stale "go into your OSD" warning.
                $msg += " ABSO turned OFF monitor Adaptive Sync via DDC/CI."
                Write-TrayLog "Monitor Adaptive Sync auto-disabled via DDC/CI for: $previousProfileId -> $appliedProfileId"
                Play-SuccessSound
                Play-ApplySuccessIconAnimation
                Show-TrayToast @toastProfileVisual -Title $toastTitle -Message $msg -Type "Success" -Duration 5000 -MetaText $toastMetaText -ActionButtons @($applyActionButtons) -BypassDedup
            }
            elseif ($syncTransition -eq "to_sync" -and $ddciEnabled) {
                # Symmetric feedback: tell the user ABSO re-enabled their firmware Adaptive
                # Sync so they aren't left wondering whether they need to touch the OSD.
                $msg += " ABSO turned ON monitor Adaptive Sync via DDC/CI."
                Write-TrayLog "Monitor Adaptive Sync auto-enabled via DDC/CI for: $previousProfileId -> $appliedProfileId"
                Play-SuccessSound
                Play-ApplySuccessIconAnimation
                Show-TrayToast @toastProfileVisual -Title $toastTitle -Message $msg -Type "Success" -Duration 5000 -MetaText $toastMetaText -ActionButtons @($applyActionButtons) -BypassDedup
            }
            elseif ($applySummaryLevel -eq "warning") {
                # Apply succeeded but a real (non-soft) warning was raised. Use the warning
                # sound + amber toast so the user actually realizes something needs attention.
                Play-VrrWarningSound
                Play-ApplySuccessIconAnimation
                Show-TrayToast @toastProfileVisual -Title $toastTitle -Message $msg -Type "Warning" -Duration 6000 -MetaText $toastMetaText -ActionButtons @($applyActionButtons) -BypassDedup
            }
            elseif ($applySummaryLevel -eq "caution") {
                # Soft environmental warnings (mixed refresh, MPO glitch risk, etc.).
                # Render as a Warning-toned toast (amber), not green Success — the user
                # should still notice the caveat without it shouting "error".
                Play-SuccessSound
                Play-ApplySuccessIconAnimation
                Show-TrayToast @toastProfileVisual -Title $toastTitle -Message $msg -Type "Warning" -Duration 6000 -MetaText $toastMetaText -ActionButtons @($applyActionButtons) -BypassDedup
            }
            elseif ($applyNotices.Count -gt 0) {
                Play-SuccessSound
                Play-ApplySuccessIconAnimation
                Show-TrayToast @toastProfileVisual -Title $toastTitle -Message $msg -Type "Success" -Duration 6000 -MetaText $toastMetaText -ActionButtons @($applyActionButtons) -BypassDedup
            }
            else {
                Play-SuccessSound
                Play-ApplySuccessIconAnimation
                Show-TrayToast @toastProfileVisual -Title $toastTitle -Message $msg -Type "Success" -MetaText $toastMetaText -ActionButtons @($applyActionButtons) -BypassDedup
            }

            $script:activeProfile = $appliedProfileId
            Set-ActiveProfileVerificationSeedFromApplyData -Data $json.data
            $script:LastAction = if ($applySummaryLevel -eq "warning") {
                "Applied w/ warnings: $appliedDisplayName"
            }
            elseif ($applySummaryLevel -eq "caution") {
                "Applied w/ cautions: $appliedDisplayName"
            }
            elseif ($applyNotices.Count -gt 0) {
                "Applied w/ notes: $appliedDisplayName"
            }
            else {
                "Applied: $appliedDisplayName"
            }
            $script:LastActionTime = Get-Date

            # Record in history and persist the last known active state for startup arbitration.
            $script:TrayConfig = Add-ProfileHistory -ProfileId $appliedProfileId -ProfileName $appliedDisplayName -Config $script:TrayConfig

            Update-MenuState
            $quickPanelEmpty = Get-QuickPanelEmptyStatus
            $quickPanelPendingApplyText = Get-ActiveProfilePendingApplyText
            $quickPanelWindowsRestartText = Get-ActiveProfileRebootPendingText
            $quickPanelVerificationText = Get-ActiveProfileVerificationInProgressText
            Update-QuickPanel -Favorites $script:TrayConfig.favorites -Profiles $script:Profiles -ActiveProfile $script:activeProfile -ActivePendingApplyText $quickPanelPendingApplyText -ActiveWindowsRestartText $quickPanelWindowsRestartText -ActiveVerificationText $quickPanelVerificationText -ActiveManualStepText (Get-ActiveProfileManualStepText) -EmptyMessage $quickPanelEmpty.Message -EmptyProfileId $quickPanelEmpty.ProfileId -OnApply { param($id) Apply-Profile $id }
            Start-ActiveProfileVerificationTimer -DelayMilliseconds 500
        }
        else {
            $err = Get-ApplyFailureMessage -Json $json -FailedHandlers $failedHandlers -ExitCode $exitCode
            $refreshAfterFailedApply = $true
            Write-TrayLog "Profile apply failed: $err" -Level "ERROR"
            Close-ProgressOverlay
            $isVrrPrereqError = Test-IsVrrPrerequisiteError -Message $err
            if ($isVrrPrereqError) {
                Play-VrrWarningSound
            }
            else {
                Play-FailSound
            }
            Set-IconState -State "Error"
            $notifyType = if ($isVrrPrereqError) { "Warning" } else { "Error" }
            # Use the profile name as the toast title; Get-ApplyFailureMessage
            # already returns a concise "Not applied..." sentence with next steps.
            $failureTitle = $profileTitle
            $failureVisual = Get-TrayProfileToastVisualArgs -ProfileId $ProfileId -Profile $profile
            $failureActionButtons = Get-ApplyFailureActionButtons -Message $err -Json $json
            Show-Notification @failureVisual -Title $failureTitle -Message $err -Type $notifyType -MetaText $ProfileId -ActionButtons @($failureActionButtons)
            $script:LastAction = $err
            $script:LastActionTime = Get-Date
            Update-MenuState
        }
    }
    catch {
        $refreshAfterFailedApply = $true
        Write-TrayLog "Apply-Profile exception: $($_.Exception.Message)" -Level "ERROR"
        Close-ProgressOverlay
        Play-FailSound
        Set-IconState -State "Error"
        $exceptionTitle = $profileTitle
        $exceptionVisual = Get-TrayProfileToastVisualArgs -ProfileId $ProfileId -Profile $profile
        Show-Notification @exceptionVisual -Title $exceptionTitle -Message "Error: $($_.Exception.Message)" -Type "Error" -MetaText $ProfileId
        $script:LastAction = "Error: $($_.Exception.Message)"
        $script:LastActionTime = Get-Date
        Update-MenuState
    }
    finally {
        $childCompleted = Complete-TrayMutatingChildProcess -Process $proc -OperationName "Apply-Profile"
        if ($childCompleted) {
            if ($proc) { try { $proc.Dispose() } catch {} }
            if ($tempFile) { Remove-Item $tempFile -Force -ErrorAction SilentlyContinue }
            if ($errFile) { Remove-Item $errFile -Force -ErrorAction SilentlyContinue }
            $script:MutatingOperationInProgress = $false
            if ($refreshAfterFailedApply) { Refresh-TrayStateAfterFailedApply }
        }
    }
}

function Apply-PendingProfileFixes {
    param([switch]$Force)

    if (Test-TrayMutationInProgress -RequestedAction "applying pending profile fixes") { return }

    if ([string]::IsNullOrWhiteSpace([string]$script:activeProfile)) {
        Show-Notification -Title "computa" -Message "No active profile to repair" -Type "Info" -ActionName "Apply" -ActionColor $script:Colors.AccentAmber
        Set-TrayLastAction -Message "No active profile to repair"
        Update-MenuState
        return
    }

    $activeRecord = Get-ActiveTrayProfileRecord
    $pendingText = Get-ActiveProfilePendingApplyText
    if ($script:ActiveProfileVerificationStatus -eq "mismatch") {
        if ([string]::IsNullOrWhiteSpace($pendingText)) {
            $pendingText = "profile mismatch"
        }
        Write-TrayLog "Apply-PendingProfileFixes routing mismatch for '$script:activeProfile' through reapply ($pendingText)"
        Apply-Profile -ProfileId $script:activeProfile
        return
    }
    if ([string]::IsNullOrWhiteSpace($pendingText) -and -not $Force) {
        $pendingNoopVisual = Get-TrayProfileToastVisualArgs `
            -ProfileId $script:activeProfile `
            -Profile $activeRecord.Profile `
            -ActiveBadge
        $pendingNoopTitle = if ($activeRecord.Id) { $activeRecord.DisplayName } else { "computa" }
        Show-Notification @pendingNoopVisual -Title $pendingNoopTitle -Message "No pending profile fixes found" -Type "Info" -MetaText $script:activeProfile
        Set-TrayLastAction -Message "No pending profile fixes found"
        Update-MenuState
        return
    }
    if ([string]::IsNullOrWhiteSpace($pendingText)) {
        $pendingText = "profile verification"
    }

    $tempFile = $null
    $errFile = $null
    $proc = $null
    $script:MutatingOperationInProgress = $true
    try {
        Write-TrayLog "Apply-PendingProfileFixes called for '$script:activeProfile' ($pendingText)"
        Set-IconState -State "Applying"
        Set-TrayOperationTooltipText -Text "computa - Applying pending profile fixes..."
        $pendingProgressVisual = Get-TrayProfileToastVisualArgs `
            -ProfileId $script:activeProfile `
            -Profile $activeRecord.Profile `
            -ActiveBadge
        Show-ProgressOverlay @pendingProgressVisual -Title "Applying pending profile fixes" -StepText $pendingText

        $tempFile = [System.IO.Path]::GetTempFileName()
        $errFile = "$tempFile.err"
        $args = Get-AbsoBackendArgs -CommandArgs @("apply-pending", $script:activeProfile, "--json")
        Write-TrayLog "Running: $($script:PythonExe) $($args -join ' ')"
        $proc = Start-Process -FilePath $script:PythonExe -ArgumentList $args `
            -NoNewWindow -PassThru -WorkingDirectory $script:ProjectRoot `
            -RedirectStandardOutput $tempFile -RedirectStandardError $errFile
        # PS 5.1: cache the handle now or .ExitCode reads $null after exit.
        if ($proc) { $null = $proc.Handle }

        $slowPendingNoticeAt = (Get-Date).AddSeconds(45)
        $slowPendingNoticeShown = $false
        while (-not $proc.HasExited) {
            try { [System.Windows.Forms.Application]::DoEvents() } catch {}
            if (-not $slowPendingNoticeShown -and (Get-Date) -ge $slowPendingNoticeAt) {
                $slowPendingNoticeShown = $true
                Write-TrayLog "Apply-PendingProfileFixes is still running after 45s; waiting for the backend transaction to finish safely" -Level "WARN"
                try {
                    Update-ProgressOverlay -StepText "Still applying pending fixes safely..."
                    Set-TrayOperationTooltipText -Text "computa - Pending profile fixes still running safely..."
                }
                catch {
                    try { Write-TrayLog "Apply-PendingProfileFixes slow-operation UI update failed: $($_.Exception.Message)" -Level "WARN" } catch {}
                }
            }
            Start-Sleep -Milliseconds 100
        }

        $proc.WaitForExit()
        $exitCode = $proc.ExitCode
        $rawOutput = Get-Content $tempFile -Raw -ErrorAction SilentlyContinue
        $errOutput = Get-Content $errFile -Raw -ErrorAction SilentlyContinue
        if ($errOutput) { Write-TrayLog "apply-pending stderr: $errOutput" -Level "WARN" }
        if (-not $rawOutput) { throw "apply-pending returned no output" }

        $json = Invoke-JsonSafe -Text $rawOutput -Source 'ApplyPending'
        if ($null -eq $json) { throw "apply-pending returned malformed JSON" }
        $exitCodeOk = ($null -ne $exitCode -and $exitCode -eq 0)
        if ($null -eq $exitCode) {
            Write-TrayLog "apply-pending exit code was unavailable; treating the transaction result as failed" -Level "ERROR"
        }
        if (-not $exitCodeOk -or -not $json.success -or -not $json.data -or -not $json.data.success) {
            $err = if ($json.data -and $json.data.error) { $json.data.error } elseif ($json.error) { $json.error } else { "reason not reported" }
            throw $err
        }

        Close-ProgressOverlay
        $changedSettings = @($json.data.changed_settings)
        $requiresReboot = if ($json.data.PSObject.Properties["requires_reboot"]) { [bool]$json.data.requires_reboot } else { $false }
        Set-ActiveProfileVerificationSeedFromApplyData -Data $json.data
        $pendingToastVisual = Get-TrayProfileToastVisualArgs `
            -ProfileId $script:activeProfile `
            -Profile $activeRecord.Profile `
            -ActiveBadge
        $pendingTitle = if ($activeRecord.Id) { $activeRecord.DisplayName } else { "computa" }
        if ($changedSettings.Count -gt 0) {
            Write-TrayLog "Pending profile fixes applied: $($changedSettings -join ', ')"
            Play-SuccessSound
            Play-ApplySuccessIconAnimation
            $message = if ($requiresReboot) {
                "Pending profile fixes applied: $pendingText. Windows restart required."
            }
            else {
                "Pending profile fixes applied: $pendingText."
            }
            Show-TrayToast @pendingToastVisual -Title $pendingTitle -Message $message -Type "Success" -MetaText $script:activeProfile
            $script:LastAction = if ($requiresReboot) { "Windows restart required: $pendingText" } else { "Fixed: $pendingText" }
        }
        else {
            Write-TrayLog "apply-pending succeeded with no write needed"
            Show-Notification @pendingToastVisual -Title $pendingTitle -Message "No pending profile fix was needed" -Type "Info" -MetaText $script:activeProfile
            $script:LastAction = "No pending profile fix needed"
        }
        $script:LastActionTime = Get-Date
        Start-ActiveProfileVerificationTimer -DelayMilliseconds 500
        Update-MenuState
    }
    catch {
        Close-ProgressOverlay
        Write-TrayLog "Apply-PendingProfileFixes failed: $($_.Exception.Message)" -Level "ERROR"
        Play-FailSound
        Set-IconState -State "Error"
        $activeRecord = Get-ActiveTrayProfileRecord
        $pendingFailureVisual = Get-TrayProfileToastVisualArgs `
            -ProfileId $script:activeProfile `
            -Profile $activeRecord.Profile `
            -ActiveBadge
        $pendingFailureTitle = if ($activeRecord.Id) { $activeRecord.DisplayName } else { "computa" }
        Show-Notification @pendingFailureVisual -Title $pendingFailureTitle -Message "Pending profile fixes failed: $($_.Exception.Message)" -Type "Error" -MetaText $script:activeProfile
        $script:LastAction = "Pending profile fixes failed: $($_.Exception.Message)"
        $script:LastActionTime = Get-Date
        Update-MenuState
    }
    finally {
        $childCompleted = Complete-TrayMutatingChildProcess -Process $proc -OperationName "Apply-PendingProfileFixes"
        if ($childCompleted) {
            if ($proc) { try { $proc.Dispose() } catch {} }
            if ($tempFile) { Remove-Item $tempFile -Force -ErrorAction SilentlyContinue }
            if ($errFile) { Remove-Item $errFile -Force -ErrorAction SilentlyContinue }
            $script:MutatingOperationInProgress = $false
        }
    }
}

function Get-TrayCommandFilePath {
    return (Join-Path (Get-InstalledAppRoot) "tray-command.json")
}

function Invoke-TrayCommandFile {
    $commandPath = Get-TrayCommandFilePath
    if (-not (Test-Path -LiteralPath $commandPath)) { return }

    try {
        $raw = Get-Content -LiteralPath $commandPath -Raw -ErrorAction Stop
        Remove-Item -LiteralPath $commandPath -Force -ErrorAction SilentlyContinue
        $payload = Invoke-JsonSafe -Text $raw -Source 'TrayCommand'
        if ($null -eq $payload) {
            Write-TrayLog "Tray command file ignored: malformed JSON" -Level "WARN"
            return
        }

        # Restrict file-based tray commands to benign UI-only actions so an
        # unelevated process writing to a user-writable folder cannot trigger
        # elevated mutations (profile applies or scheduled-task writes).
        $command = if ($payload.command) { "$($payload.command)" } else { "" }
        if ($command -notin @("refresh_menu", "open_settings")) {
            Write-TrayLog "Tray command file ignored: unsupported or privileged command '$command'" -Level "WARN"
            return
        }

        if ($command -eq "refresh_menu") {
            Write-TrayLog "Tray command file accepted: refresh_menu"
            Update-MenuState
            return
        }

        if ($command -eq "open_settings") {
            Write-TrayLog "Tray command file accepted: open_settings"
            if (Get-Command Show-SettingsPanel -ErrorAction SilentlyContinue) {
                Show-SettingsPanel -Config $script:TrayConfig -OnSave {
                    param($cfg)
                    $script:TrayConfig = $cfg
                    $script:EnableBalloonNotifications = [bool]$script:TrayConfig.notificationsEnabled
                    Update-MenuState
                }
            }
            return
        }
    }
    catch {
        Write-TrayLog "Tray command file failed: $($_.Exception.Message)" -Level "ERROR"
    }
}

function Restore-Settings {
    if (Test-TrayMutationInProgress -RequestedAction "restoring settings") { return }

    $tempFile = $null
    $errFile = $null
    $proc = $null
    $script:MutatingOperationInProgress = $true
    try {
        Set-IconState -State "Applying"
        Set-TrayOperationTooltipText -Text "computa - Restoring..."
        Show-ProgressOverlay `
            -Title "Restoring Settings" `
            -StepText "Restoring previous configuration..." `
            -ActionName "Restore" `
            -ActionColor $script:Colors.AccentPurple

        $tempFile = [System.IO.Path]::GetTempFileName()
        $errFile = "$tempFile.err"

        $proc = Start-Process -FilePath $script:PythonExe -ArgumentList (Get-AbsoBackendArgs -CommandArgs @("restore", "latest", "--json")) `
            -NoNewWindow -PassThru -WorkingDirectory $script:ProjectRoot `
            -RedirectStandardOutput $tempFile -RedirectStandardError $errFile
        # PS 5.1: cache the handle now or .ExitCode reads $null after exit.
        if ($proc) { $null = $proc.Handle }

        $slowRestoreNoticeAt = (Get-Date).AddSeconds(120)
        $slowRestoreNoticeShown = $false
        while (-not $proc.HasExited) {
            try { [System.Windows.Forms.Application]::DoEvents() } catch {}
            if (-not $slowRestoreNoticeShown -and (Get-Date) -ge $slowRestoreNoticeAt) {
                $slowRestoreNoticeShown = $true
                Write-TrayLog "Restore-Settings is still running after 120s; waiting for the backend transaction to finish safely" -Level "WARN"
                try {
                    Update-ProgressOverlay -StepText "Still restoring safely..."
                    Set-TrayOperationTooltipText -Text "computa - Restoring (still running safely)..."
                }
                catch {
                    try { Write-TrayLog "Restore-Settings slow-operation UI update failed: $($_.Exception.Message)" -Level "WARN" } catch {}
                }
            }
            Start-Sleep -Milliseconds 100
        }
        $proc.WaitForExit()
        $exitCode = $proc.ExitCode
        $rawOutput = Get-Content $tempFile -Raw -ErrorAction SilentlyContinue
        $errOutput = Get-Content $errFile -Raw -ErrorAction SilentlyContinue
        if ($errOutput) { Write-TrayLog "Restore CLI stderr: $errOutput" -Level "WARN" }

        if (-not $rawOutput) { throw "runtime returned no restore status" }

        $json = Invoke-JsonSafe -Text $rawOutput -Source 'Restore'
        if ($null -eq $json) { throw "Restore CLI returned malformed JSON (see tray log for payload preview)" }

        $exitCodeOk = ($null -ne $exitCode -and $exitCode -eq 0)
        if ($null -eq $exitCode) {
            Write-TrayLog "Restore CLI exit code was unavailable; treating the transaction result as failed" -Level "ERROR"
        }

        if ($exitCodeOk -and $json.success -and $json.data -and $json.data.success) {
            Close-ProgressOverlay
            Show-Notification -Title "computa" -Message "Settings restored" -Type "Success" -ActionName "Restore" -ActionColor $script:Colors.AccentGreen
            $script:activeProfile = $null
            Reset-ActiveProfileVerificationState
            Set-TrayLastAction -Message "Restored settings"
            $script:TrayConfig = Set-LastProfileState -Config $script:TrayConfig -Status "restored" -Source "tray_restore"
            Set-IconState -State "Idle"
            Update-MenuState
        }
        else {
            $restoreError = if ($json.error) {
                $json.error
            }
            elseif ($json.data -and $json.data.message) {
                $json.data.message
            }
            else {
                "Backend reported restore failure without a detailed error message (exit code: $(Get-ExitCodeDescriptor -ExitCode $exitCode))"
            }
            Close-ProgressOverlay
            Show-Notification -Title "computa" -Message "Restore failed: $restoreError" -Type "Error" -ActionName "Restore" -ActionColor $script:Colors.AccentAmber
            Set-IconState -State "Error"
            Set-TrayLastAction -Message "Restore failed: $restoreError"
            Update-MenuState
        }
    }
    catch {
        Close-ProgressOverlay
        Show-Notification -Title "computa" -Message "Restore failed: $($_.Exception.Message)" -Type "Error" -ActionName "Restore" -ActionColor $script:Colors.AccentAmber
        Set-IconState -State "Error"
        Set-TrayLastAction -Message "Restore failed: $($_.Exception.Message)"
        Update-MenuState
    }
    finally {
        $childCompleted = Complete-TrayMutatingChildProcess -Process $proc -OperationName "Restore-Settings"
        if ($childCompleted) {
            if ($proc) { try { $proc.Dispose() } catch {} }
            if ($tempFile) { Remove-Item $tempFile -Force -ErrorAction SilentlyContinue }
            if ($errFile) { Remove-Item $errFile -Force -ErrorAction SilentlyContinue }
            $script:MutatingOperationInProgress = $false
            Restore-TrayTooltipFromState
        }
    }
}

