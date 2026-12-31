# ABSO-Catalog.ps1 - Profile catalog, cache, aliases, and background CLI refresh
# Dot-sourced by ABSO-Tray.ps1.

# ============================================================================
# PROFILE DEFINITIONS
# ============================================================================

$script:FallbackProfiles = [ordered]@{
    # --- Productivity ---
    "productivity" = @{
        Name     = "Desktop / Productivity"
        Sub      = "SDR | HDR OFF | Adaptive VSync | VRR"
        Cat      = "Desktop"
        Desc     = "Multi-monitor browsing and coding (SDR). Turns Windows HDR off."
        Exes     = @("Code.exe", "devenv.exe", "chrome.exe", "firefox.exe", "msedge.exe", "WindowsTerminal.exe", "idea64.exe")
        SyncMode = "agnostic"
        GameGroup = "productivity"
        GroupName = "Desktop / Productivity"
        Variant = "SDR"
        Rank = 10
    }

    # --- Fighting Games: Rivals 2 (online and training lanes) ---
    "rivals2-nosync"    = @{
        Name     = "Rivals 2 - No Sync"
        Sub      = "No Sync | LLM ON"
        Cat      = "Fighting"
        Desc     = "No-sync lane with a bounded native FPS cap; tearing accepted"
        Exes     = @("Rivals2-Win64-Shipping.exe", "RivalsofAether2.exe", "Rivals2.exe")
        SyncMode = "off"
    }
    "rivals2-nosync-hdr" = @{
        Name     = "Rivals 2 - No Sync HDR"
        Sub      = "No Sync HDR | LLM ON"
        Cat      = "Fighting"
        Desc     = "No-sync lane with Windows HDR composition; native HDR stays off"
        Exes     = @("Rivals2-Win64-Shipping.exe", "RivalsofAether2.exe", "Rivals2.exe")
        SyncMode = "off"
    }
    "rivals2-gsync" = @{
        Name     = "Rivals 2 - G-SYNC"
        Sub      = "G-SYNC ON | LLM ON | VSync Safety Net"
        Cat      = "Fighting"
        Desc     = "G-SYNC lane with one native refresh-minus-three cap and driver VSync On"
        Exes     = @("Rivals2-Win64-Shipping.exe", "RivalsofAether2.exe", "Rivals2.exe")
        SyncMode = "on"
    }
    "rivals2-gsync-capture" = @{
        Name     = "Rivals 2 - G-SYNC Streaming"
        Sub      = "SDR Streaming | Borderless VRR | Keeps OBS/Overlays"
        Cat      = "Fighting"
        Desc     = "Borderless VRR with native VSync On and one native cap; keeps OBS/Medal/overlays alive"
        Exes     = @("Rivals2-Win64-Shipping.exe", "RivalsofAether2.exe", "Rivals2.exe")
        SyncMode = "on"
    }
    "rivals2-gsync-hdr" = @{
        Name     = "Rivals 2 - G-SYNC HDR"
        Sub      = "G-SYNC HDR | LLM ON | VSync Safety Net"
        Cat      = "Fighting"
        Desc     = "G-SYNC lane with Windows HDR composition and one native refresh-minus-three cap"
        Exes     = @("Rivals2-Win64-Shipping.exe", "RivalsofAether2.exe", "Rivals2.exe")
        SyncMode = "on"
    }
    "rivals2-gsync-hdr-capture" = @{
        Name     = "Rivals 2 - G-SYNC HDR Streaming"
        Sub      = "HDR Streaming | Borderless VRR | Keeps OBS/Overlays"
        Cat      = "Fighting"
        Desc     = "Borderless VRR with native VSync On and one native cap; keeps OBS/Medal/overlays alive"
        Exes     = @("Rivals2-Win64-Shipping.exe", "RivalsofAether2.exe", "Rivals2.exe")
        SyncMode = "on"
    }

    # --- Fighting Games: Melee ---
    "slippi-melee"      = @{
        Name     = "Super Smash Bros. Melee (Slippi)"
        Sub      = "Competitive | No Sync | Backend-Aware"
        Cat      = "Fighting"
        Desc     = "Latency-focused no-sync profile for competitive Melee"
        Exes     = @("Slippi Dolphin.exe", "Dolphin.exe")
        SyncMode = "off"
    }
    "slippi-melee-gsync" = @{
        Name     = "Super Smash Bros. Melee (Slippi G-SYNC)"
        Sub      = "Strict SDR G-SYNC | Tear-Free | No Cap Needed"
        Cat      = "Fighting"
        Desc     = "Fullscreen-only G-SYNC Slippi lane; fixed 59.94 fps stays inside the VRR range, so latency matches no-sync without tearing"
        Exes     = @("Slippi Dolphin.exe", "Dolphin.exe")
        SyncMode = "on"
    }
    "slippi-melee-gsync-capture" = @{
        Name     = "Super Smash Bros. Melee (Slippi G-SYNC SDR Streaming)"
        Sub      = "SDR Streaming | Borderless VRR | Keeps OBS/Overlays"
        Cat      = "Fighting"
        Desc     = "Borderless G-SYNC Slippi lane with Dolphin VSync On; keeps OBS, Medal, RTSS, and overlays alive"
        Exes     = @("Slippi Dolphin.exe", "Dolphin.exe")
        SyncMode = "on"
    }
    "slippi-melee-capture" = @{
        Name     = "Super Smash Bros. Melee (Slippi SDR Streaming)"
        Sub      = "SDR Streaming | Borderless | Keeps OBS/Overlays"
        Cat      = "Fighting"
        Desc     = "Competitive no-sync Slippi lane that keeps OBS, Medal, RTSS, and overlays alive"
        Exes     = @("Slippi Dolphin.exe", "Dolphin.exe")
        SyncMode = "off"
    }
    "slippi-melee-hdr-capture" = @{
        Name     = "Super Smash Bros. Melee (Slippi HDR Streaming)"
        Sub      = "HDR Streaming | Borderless | Keeps OBS/Overlays"
        Cat      = "Fighting"
        Desc     = "Competitive SDR-in-HDR Slippi lane that keeps OBS, Medal, RTSS, and overlays alive"
        Exes     = @("Slippi Dolphin.exe", "Dolphin.exe")
        SyncMode = "off"
    }
    "slippi-melee-console-parity" = @{
        Name     = "Super Smash Bros. Melee (Slippi Console-Parity)"
        Sub      = "Console-Parity | 60Hz + VSync | LLM ON"
        Cat      = "Fighting"
        Desc     = "Console-like frame pacing and presentation for offline practice"
        Exes     = @("Slippi Dolphin.exe", "Dolphin.exe")
        SyncMode = "on"
    }
    "slippi-melee-universal" = @{
        Name     = "Super Smash Bros. Melee (Slippi Universal)"
        Sub      = "No Sync | HAGS ON | Reapply-Friendly"
        Cat      = "Fighting"
        Desc     = "No-sync Slippi profile with HAGS kept on so re-applying does not require a reboot. VSync OFF, G-SYNC/VRR OFF."
        Exes     = @("Slippi Dolphin.exe", "Dolphin.exe")
        SyncMode = "off"
    }

    # --- Fighting Games: SSBU ---
    "ryujinx-ssbu"      = @{
        Name     = "SSBU / HewDraw Remix (Ryujinx)"
        Sub      = "Vulkan | Fixed 60fps | HAGS ON | LLM OFF"
        Cat      = "Fighting"
        Desc     = "Latency-focused no-sync profile for competitive SSBU/HDR"
        Exes     = @("Ryujinx.exe", "Ryujinx.Ava.exe", "Ryujinx.Headless.SDL2.exe", "Ryubing.exe")
        SyncMode = "off"
    }

    # --- ARPG ---
    "diablo4"           = @{
        Name     = "Diablo 4 - HDR"
        Sub      = "HDR ON | Reflex ON | G-SYNC ON | LLM OFF"
        Cat      = "RPGs"
        Desc     = "Balanced Diablo 4 HDR profile with native LocalPrefs enforcement for Reflex, HDR, and VRR"
        Exes     = @("Diablo IV.exe")
        SyncMode = "on"
    }
    "diablo4-sdr"       = @{
        Name     = "Diablo 4 - SDR"
        Sub      = "SDR | Reflex ON | VRR"
        Cat      = "RPGs"
        Desc     = "Balanced Diablo 4 SDR profile with native LocalPrefs enforcement for Reflex and VRR"
        Exes     = @("Diablo IV.exe")
        SyncMode = "on"
    }

    # --- Shooter ---
    "fortnite"          = @{
        Name     = "Fortnite - SDR"
        Sub      = "SDR | Reflex (set in-game) | No Sync"
        Cat      = "Shooters"
        Desc     = "Competitive SDR Fortnite profile with a no-sync latency path. Keeps driver LLM off for Reflex; enable Reflex in-game; Boost is optional."
        Exes     = @(
            "FortniteClient-Win64-Shipping.exe",
            "FortniteClient-Win64-Shipping_EAC.exe",
            "FortniteClient-Win64-Shipping_BE.exe",
            "FortniteClient-Win64-Shipping_EAC_EOS.exe"
        )
        SyncMode = "off"
    }
    "fortnite-hdr"      = @{
        Name     = "Fortnite - HDR"
        Sub      = "HDR ON | Reflex (set in-game) | No Sync"
        Cat      = "Shooters"
        Desc     = "Windows HDR Fortnite profile with a no-sync path; native game HDR is unverified. Keeps driver LLM off for Reflex; enable Reflex in-game; Boost is optional."
        Exes     = @(
            "FortniteClient-Win64-Shipping.exe",
            "FortniteClient-Win64-Shipping_EAC.exe",
            "FortniteClient-Win64-Shipping_BE.exe",
            "FortniteClient-Win64-Shipping_EAC_EOS.exe"
        )
        SyncMode = "off"
    }
    "fortnite-gsync-capture" = @{
        Name     = "Fortnite - GSYNC SDR Streaming"
        Sub      = "SDR Streaming | Borderless VRR | Keeps OBS/Overlays"
        Cat      = "Shooters"
        Desc     = "Capped SDR G-SYNC lane that keeps OBS, Medal, RTSS, and overlays alive"
        Exes     = @(
            "FortniteClient-Win64-Shipping.exe",
            "FortniteClient-Win64-Shipping_EAC.exe",
            "FortniteClient-Win64-Shipping_BE.exe",
            "FortniteClient-Win64-Shipping_EAC_EOS.exe"
        )
        SyncMode = "on"
    }
    "fortnite-gsync-hdr-capture" = @{
        Name     = "Fortnite - GSYNC HDR Streaming"
        Sub      = "HDR Streaming | Borderless VRR | Keeps OBS/Overlays"
        Cat      = "Shooters"
        Desc     = "Windows HDR capped G-SYNC lane that keeps OBS, Medal, RTSS, and overlays alive; native game HDR is unverified and its saved values are preserved"
        Exes     = @(
            "FortniteClient-Win64-Shipping.exe",
            "FortniteClient-Win64-Shipping_EAC.exe",
            "FortniteClient-Win64-Shipping_BE.exe",
            "FortniteClient-Win64-Shipping_EAC_EOS.exe"
        )
        SyncMode = "on"
    }
    "marvel-rivals-sdr" = @{
        Name     = "Marvel Rivals - SDR"
        Sub      = "SDR | Reflex ON+Boost | G-SYNC ON"
        Cat      = "Shooters"
        Desc     = "Performance-first SDR Marvel Rivals profile. Uses Reflex + VRR and expects you to A/B the in-game Performance Optimization (Beta) toggle on your hardware."
        Exes     = @("Marvel.exe", "Marvel-Win64-Shipping.exe")
        SyncMode = "on"
    }
    "marvel-rivals-hdr" = @{
        Name     = "Marvel Rivals - HDR"
        Sub      = "HDR ON | Reflex ON+Boost | G-SYNC ON"
        Cat      = "Shooters"
        Desc     = "Performance-first HDR Marvel Rivals profile. Uses Reflex + VRR and expects you to A/B the in-game Performance Optimization (Beta) toggle on your hardware."
        Exes     = @("Marvel.exe", "Marvel-Win64-Shipping.exe")
        SyncMode = "on"
    }
    "overwatch2"        = @{
        Name     = "Overwatch 2 - No Sync SDR"
        Sub      = "No Sync SDR | Reflex On (Boost optional) | VSync OFF | G-SYNC OFF"
        Cat      = "Shooters"
        Desc     = "Latency-focused no-sync SDR profile (Reflex On (Boost optional), VSync OFF, VRR OFF)"
        Exes     = @("Overwatch.exe")
        SyncMode = "off"
    }
    "overwatch2-hdr"    = @{
        Name     = "Overwatch 2 - No Sync HDR"
        Sub      = "No Sync HDR | Reflex On (Boost optional) | VSync OFF | G-SYNC OFF"
        Cat      = "Shooters"
        Desc     = "Latency-focused no-sync HDR profile. Native HDR for OLED / Mini-LED displays; same sync/VRR contract as the SDR variant."
        Exes     = @("Overwatch.exe")
        SyncMode = "off"
    }
    "overwatch2-gsync"  = @{
        Name     = "Overwatch 2 - GSYNC SDR"
        Sub      = "Overlay-Free SDR Borderless | In-game VSync ON | G-SYNC ON"
        Cat      = "Shooters"
        Desc     = "Overwatch 2 G-SYNC using borderless VRR with in-game VSync ON and Reflex On (Boost optional), while stopping capture and overlay processes."
        Exes     = @("Overwatch.exe")
        SyncMode = "on"
    }
    "overwatch2-gsync-hdr" = @{
        Name     = "Overwatch 2 - GSYNC HDR"
        Sub      = "Overlay-Free HDR Borderless | In-game VSync ON | G-SYNC ON"
        Cat      = "Shooters"
        Desc     = "Overwatch 2 G-SYNC with HDR using borderless VRR with in-game VSync ON and Reflex On (Boost optional), while stopping capture and overlay processes."
        Exes     = @("Overwatch.exe")
        SyncMode = "on"
    }
    "overwatch2-gsync-capture" = @{
        Name     = "Overwatch 2 - GSYNC SDR Streaming"
        Sub      = "SDR Streaming | In-game VSync ON | Keeps OBS/Overlays"
        Cat      = "Shooters"
        Desc     = "Borderless SDR G-SYNC with in-game VSync ON and Reflex On (Boost optional); keeps OBS, Medal, RTSS, and overlays alive"
        Exes     = @("Overwatch.exe")
        SyncMode = "on"
    }
    "overwatch2-gsync-hdr-capture" = @{
        Name     = "Overwatch 2 - GSYNC HDR Streaming"
        Sub      = "HDR Streaming | In-game VSync ON | Keeps OBS/Overlays"
        Cat      = "Shooters"
        Desc     = "Borderless native-HDR G-SYNC with in-game VSync ON and Reflex On (Boost optional); keeps OBS, Medal, RTSS, and overlays alive"
        Exes     = @("Overwatch.exe")
        SyncMode = "on"
    }
    "counter-strike-2-gsync-capture" = @{
        Name     = "Counter-Strike 2 - GSYNC SDR Streaming"
        Sub      = "SDR Streaming | Borderless VRR | Keeps OBS/Overlays"
        Cat      = "Shooters"
        Desc     = "Borderless SDR G-SYNC; enable native VSync and Reflex manually. Keeps OBS, Medal, RTSS, and overlays alive"
        Exes     = @("cs2.exe")
        SyncMode = "on"
    }
    "counter-strike-2-gsync-hdr-capture" = @{
        Name     = "Counter-Strike 2 - GSYNC HDR Streaming"
        Sub      = "HDR Streaming | Borderless VRR | Keeps OBS/Overlays"
        Cat      = "Shooters"
        Desc     = "Borderless Windows HDR G-SYNC; enable native VSync and Reflex manually. Keeps OBS, Medal, RTSS, and overlays alive"
        Exes     = @("cs2.exe")
        SyncMode = "on"
    }

    # --- Rocket League ---
    "rocket-league" = @{
        Name     = "Rocket League - No Sync SDR"
        Sub      = "SDR | No Sync | LLM On | Manual Game Settings"
        Cat      = "Other"
        Desc     = "SDR no-sync system and driver settings; configure Rocket League video settings manually"
        Exes     = @("RocketLeague.exe")
        SyncMode = "off"
        GameGroup = "rocket-league"; GroupName = "Rocket League"; Variant = "No Sync (SDR)"; Rank = 200
    }
    "rocket-league-hdr" = @{
        Name     = "Rocket League - No Sync HDR"
        Sub      = "Windows HDR | SDR Game Content | No Sync | LLM On"
        Cat      = "Other"
        Desc     = "Windows HDR composition of SDR game content with no sync; configure game video settings manually"
        Exes     = @("RocketLeague.exe")
        SyncMode = "off"
        GameGroup = "rocket-league"; GroupName = "Rocket League"; Variant = "No Sync (HDR)"; Rank = 210
    }
    "rocket-league-gsync" = @{
        Name     = "Rocket League - GSYNC SDR"
        Sub      = "SDR | G-SYNC | Driver Refresh - 3 Cap | LLM On"
        Cat      = "Other"
        Desc     = "SDR G-SYNC with driver VSync and refresh-minus-three FPS cap; set in-game VSync Off and FPS Unlimited manually"
        Exes     = @("RocketLeague.exe")
        SyncMode = "on"
        GameGroup = "rocket-league"; GroupName = "Rocket League"; Variant = "G-SYNC (SDR)"; Rank = 220
    }
    "rocket-league-gsync-capture" = @{
        Name     = "Rocket League - GSYNC SDR Streaming"
        Sub      = "SDR Streaming | G-SYNC | Normal Priority | Keeps OBS/Overlays"
        Cat      = "Other"
        Desc     = "Borderless SDR G-SYNC with a driver refresh-minus-three cap and LLM On; keeps OBS and overlays alive at Normal game priority. Set in-game VSync On and FPS Unlimited manually"
        Exes     = @("RocketLeague.exe")
        SyncMode = "on"
        GameGroup = "rocket-league"; GroupName = "Rocket League"; Variant = "Streaming G-SYNC (SDR)"; Rank = 230
    }
    "rocket-league-gsync-hdr" = @{
        Name     = "Rocket League - GSYNC HDR"
        Sub      = "Windows HDR | SDR Game Content | G-SYNC | LLM On"
        Cat      = "Other"
        Desc     = "Windows HDR composition of SDR game content with a driver refresh-minus-three cap; set in-game VSync Off and FPS Unlimited manually"
        Exes     = @("RocketLeague.exe")
        SyncMode = "on"
        GameGroup = "rocket-league"; GroupName = "Rocket League"; Variant = "G-SYNC (HDR)"; Rank = 240
    }
    "rocket-league-gsync-hdr-capture" = @{
        Name     = "Rocket League - GSYNC HDR Streaming"
        Sub      = "Windows HDR Streaming | SDR Game Content | Keeps OBS/Overlays"
        Cat      = "Other"
        Desc     = "Borderless Windows HDR composition of SDR game content with a driver refresh-minus-three cap and LLM On; keeps OBS and overlays alive at Normal game priority. Set in-game VSync On and FPS Unlimited manually"
        Exes     = @("RocketLeague.exe")
        SyncMode = "on"
        GameGroup = "rocket-league"; GroupName = "Rocket League"; Variant = "Streaming G-SYNC (HDR)"; Rank = 250
    }

    # --- Browser Games ---
    "pokemon-auto-chess" = @{
        Name     = "Pokemon Auto Chess"
        Sub      = "LLM ON | Browser WebGL"
        Cat      = "Other"
        Desc     = "WebGL browser game optimization for stable performance"
        Exes     = @("chrome.exe", "msedge.exe", "firefox.exe", "brave.exe")
        SyncMode = "agnostic"
    }
    "pacdeluxe"         = @{
        Name     = "PACDeluxe (Pokemon Auto Chess)"
        Sub      = "LLM ON | Tauri + WebView2 | Adaptive VSync"
        Cat      = "Other"
        Desc     = "Native Tauri client optimization for smooth WebGL auto-battler gameplay"
        Exes     = @("pac-deluxe.exe", "msedgewebview2.exe")
        SyncMode = "agnostic"
    }
}

foreach ($fallbackProfile in @($script:FallbackProfiles.Values)) {
    if (-not $fallbackProfile) { continue }
    foreach ($copyField in @("Name", "Sub", "Desc", "GroupName", "Variant")) {
        if ($fallbackProfile.ContainsKey($copyField)) {
            $fallbackProfile[$copyField] = Format-TrayDisplayCopy -Text "$($fallbackProfile[$copyField])"
        }
    }
}

$script:Profiles = [ordered]@{}
foreach ($id in $script:FallbackProfiles.Keys) {
    $script:Profiles[$id] = $script:FallbackProfiles[$id]
}
$script:ProfileCatalogSeedCacheFile = Join-Path $script:ScriptDir "profile-catalog-cache.json"
$script:ProfileCatalogCacheFile = $script:ProfileCatalogSeedCacheFile
if (-not [string]::IsNullOrWhiteSpace($env:ProgramFiles) -and -not [string]::IsNullOrWhiteSpace($script:ScriptDir)) {
    try {
        $pfPrefix = [System.IO.Path]::GetFullPath($env:ProgramFiles).TrimEnd('\') + '\'
        $scriptFull = [System.IO.Path]::GetFullPath($script:ScriptDir)
        if ($scriptFull.StartsWith($pfPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
            $localDataRoot = if (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
                Join-Path $env:LOCALAPPDATA "AdaptiveBattleStationOptimizer"
            } else {
                Join-Path $env:USERPROFILE "AppData\Local\AdaptiveBattleStationOptimizer"
            }
            $script:ProfileCatalogCacheFile = Join-Path $localDataRoot "profile-catalog-cache.json"
        }
    } catch {}
}
$script:ProfileCatalogLastSource = $null
$script:ProfileCatalogLastCount = 0
$script:ProfileCatalogUsedFallback = $false

function Get-CategoryFromOptimizationTarget {
    param([string]$OptimizationTarget)

    $target = if ($null -eq $OptimizationTarget) { "" } else { "$OptimizationTarget" }
    switch ($target.ToLowerInvariant()) {
        "productivity" { return "Desktop" }
        "low_latency_high_fps" { return "Shooters" }
        "stable_online" { return "Fighting" }
        "stable_online_vrr" { return "Fighting" }
        "minimum_latency" { return "Fighting" }
        "minimum_latency_offline" { return "Fighting" }
        "low_latency_vrr" { return "Fighting" }
        "tournament_simulation" { return "Fighting" }
        "balanced" { return "Other" }
        "smooth_framerate" { return "Other" }
        default { return "Other" }
    }
}

function Normalize-TrayCategory {
    param([string]$Category)

    switch ("$Category") {
        "Productivity" { return "Desktop" }
        "Shooter" { return "Shooters" }
        "ARPG" { return "RPGs" }
        "Streaming" { return "Other" }
        default {
            if ([string]::IsNullOrWhiteSpace("$Category")) { return "Other" }
            return "$Category"
        }
    }
}

function Copy-ProfileMap {
    param([hashtable]$Source)

    $copy = [ordered]@{}
    if ($Source) {
        foreach ($id in $Source.Keys) {
            $copy[$id] = $Source[$id]
        }
    }
    return $copy
}

function Convert-CatalogEntriesToProfileMap {
    param(
        [object[]]$Entries,
        [hashtable]$FallbackProfiles
    )

    $profiles = [ordered]@{}
    foreach ($entry in @($Entries)) {
        $id = "$($entry.id)"
        if ([string]::IsNullOrWhiteSpace($id)) { continue }

        $fallback = if ($FallbackProfiles -and $FallbackProfiles.Contains($id)) {
            $FallbackProfiles[$id]
        }
        else {
            $null
        }

        $rawName = if ($entry.display_name) { "$($entry.display_name)" } elseif ($fallback) { "$($fallback.Name)" } else { $id }
        $rawSub = if ($entry.tray_subtitle) { "$($entry.tray_subtitle)" } elseif ($fallback) { "$($fallback.Sub)" } else { "Profile" }
        $name = Format-TrayDisplayCopy -Text $rawName
        $sub = Format-TrayDisplayCopy -Text $rawSub
        $cat = if ($entry.tray_category) {
            "$($entry.tray_category)"
        }
        elseif ($fallback) {
            "$($fallback.Cat)"
        }
        else {
            Get-CategoryFromOptimizationTarget -OptimizationTarget "$($entry.optimization_target)"
        }
        $cat = Normalize-TrayCategory -Category $cat
        $rawDesc = if ($entry.tray_description) {
            "$($entry.tray_description)"
        }
        elseif ($entry.description) {
            "$($entry.description)"
        }
        elseif ($fallback) {
            "$($fallback.Desc)"
        }
        else {
            ""
        }
        $desc = Format-TrayDisplayCopy -Text $rawDesc

        $exeHints = @()
        foreach ($exe in @($entry.executables)) {
            if (-not [string]::IsNullOrWhiteSpace("$exe")) {
                $exeHints += "$exe"
            }
        }
        if ($exeHints.Count -eq 0 -and $fallback) {
            $exeHints = @($fallback.Exes)
        }

        $syncMode = if ($entry.sync_mode) {
            "$($entry.sync_mode)".ToLowerInvariant()
        }
        elseif ($fallback -and $fallback.SyncMode) {
            "$($fallback.SyncMode)".ToLowerInvariant()
        }
        else {
            "agnostic"
        }

        $optTarget = if ($entry.optimization_target) {
            "$($entry.optimization_target)"
        } elseif ($fallback -and $fallback.OptTarget) {
            "$($fallback.OptTarget)"
        } else {
            ""
        }

        $gameGroup = if ($entry.tray_group) {
            "$($entry.tray_group)"
        } elseif ($fallback -and $fallback.GameGroup) {
            "$($fallback.GameGroup)"
        } else {
            $id
        }
        $rawGroupName = if ($entry.tray_group_name) {
            "$($entry.tray_group_name)"
        } elseif ($fallback -and $fallback.GroupName) {
            "$($fallback.GroupName)"
        } else {
            $name
        }
        $groupName = Format-TrayDisplayCopy -Text $rawGroupName
        $rawVariant = if ($entry.tray_variant) {
            "$($entry.tray_variant)"
        } elseif ($fallback -and $fallback.Variant) {
            "$($fallback.Variant)"
        } else {
            $name
        }
        $variant = Format-TrayDisplayCopy -Text $rawVariant
        $rank = if ($null -ne $entry.tray_rank) {
            try { [int]$entry.tray_rank } catch { 100 }
        } elseif ($fallback -and $fallback.Rank) {
            try { [int]$fallback.Rank } catch { 100 }
        } else {
            100
        }
        $trayVisible = $true
        if ($null -ne $entry.tray_visible) {
            try { $trayVisible = [bool]$entry.tray_visible } catch { $trayVisible = $true }
        } elseif ($fallback -and $null -ne $fallback.TrayVisible) {
            try { $trayVisible = [bool]$fallback.TrayVisible } catch { $trayVisible = $true }
        }
        # Per-machine curation: tray-config hiddenProfiles wins over catalog
        # visibility, so users can slim the menu without patching the catalog.
        if ($trayVisible -and $script:TrayConfig -and $script:TrayConfig.hiddenProfiles) {
            if (@($script:TrayConfig.hiddenProfiles) -contains $id) {
                $trayVisible = $false
            }
        }

        # Launch-time process janitor killset comes from the Python catalog
        # so the tray never has to hardcode game-specific overlay/sync lists.
        # Both tiers default to empty arrays when the catalog entry is older
        # than the launch-sanitizer feature.
        $alwaysSafe = @()
        $optIn = @()
        if ($entry.launch_process_killset) {
            if ($entry.launch_process_killset.always_safe) {
                foreach ($img in @($entry.launch_process_killset.always_safe)) {
                    if (-not [string]::IsNullOrWhiteSpace("$img")) {
                        $alwaysSafe += "$img"
                    }
                }
            }
            if ($entry.launch_process_killset.opt_in) {
                foreach ($img in @($entry.launch_process_killset.opt_in)) {
                    if (-not [string]::IsNullOrWhiteSpace("$img")) {
                        $optIn += "$img"
                    }
                }
            }
        }

        $requiresOverlayFree = $false
        if ($null -ne $entry.requires_overlay_free_path) {
            try { $requiresOverlayFree = [bool]$entry.requires_overlay_free_path } catch {}
        }

        $keepAwakeWhileGaming = $false
        if ($null -ne $entry.keep_awake_while_gaming) {
            try { $keepAwakeWhileGaming = [bool]$entry.keep_awake_while_gaming } catch {}
        }

        $isOnlineProfile = $false
        if ($null -ne $entry.is_online_profile) {
            try { $isOnlineProfile = [bool]$entry.is_online_profile } catch {}
        }

        # Session core-partition policy (off / game_only / full). Older cache
        # entries lack the field; default to 'off' so the governor is not
        # started for a profile whose declaration is unknown.
        $cpuPartitionPolicy = 'off'
        if ($null -ne $entry.cpu_partition_policy) {
            try {
                $policyValue = "$($entry.cpu_partition_policy)".ToLowerInvariant()
                if ($policyValue -in @('off', 'game_only', 'full')) {
                    $cpuPartitionPolicy = $policyValue
                }
            } catch {}
        }

        $profiles[$id] = @{
            Name                  = $name
            Sub                   = $sub
            Cat                   = $cat
            Desc                  = $desc
            Exes                  = $exeHints
            SyncMode              = $syncMode
            OptTarget             = $optTarget
            GameGroup             = $gameGroup
            GroupName             = $groupName
            Variant               = $variant
            Rank                  = $rank
            TrayVisible           = $trayVisible
            KillsetAlwaysSafe     = $alwaysSafe
            KillsetOptIn          = $optIn
            RequiresOverlayFree   = $requiresOverlayFree
            KeepAwakeWhileGaming  = $keepAwakeWhileGaming
            IsOnline              = $isOnlineProfile
            CpuPartitionPolicy    = $cpuPartitionPolicy
        }
    }

    return $profiles
}

function Read-ProfileCatalogCacheEntries {
    $cachePath = $script:ProfileCatalogCacheFile
    if (-not $cachePath -or -not (Test-Path $cachePath)) {
        if ($script:ProfileCatalogSeedCacheFile -and (Test-Path $script:ProfileCatalogSeedCacheFile)) {
            $cachePath = $script:ProfileCatalogSeedCacheFile
        }
        else {
            return @()
        }
    }

    try {
        $cacheRaw = Get-Content $cachePath -Raw -ErrorAction Stop
        if (-not $cacheRaw) { return @() }
        $cachePayload = $cacheRaw | ConvertFrom-Json
        if ($cachePayload -and $cachePayload.profiles) {
            return @($cachePayload.profiles)
        }
    }
    catch {
        Write-TrayLog "Profile catalog cache read failed: $($_.Exception.Message)" -Level "WARN"
    }

    return @()
}

function Read-ProfileAliasMapFromCache {
    $aliases = @{}
    $cachePath = $script:ProfileCatalogCacheFile
    if (-not $cachePath -or -not (Test-Path $cachePath)) {
        if ($script:ProfileCatalogSeedCacheFile -and (Test-Path $script:ProfileCatalogSeedCacheFile)) {
            $cachePath = $script:ProfileCatalogSeedCacheFile
        }
        else {
            return $aliases
        }
    }

    try {
        $cacheRaw = Get-Content $cachePath -Raw -ErrorAction Stop
        if (-not $cacheRaw) { return $aliases }
        $cachePayload = $cacheRaw | ConvertFrom-Json
        if ($cachePayload -and $cachePayload.aliases) {
            $cachePayload.aliases.PSObject.Properties | ForEach-Object {
                $aliases[$_.Name] = "$($_.Value)"
            }
        }
    }
    catch {
        Write-TrayLog "Profile alias cache read failed: $($_.Exception.Message)" -Level "WARN"
    }

    return $aliases
}

function Write-ProfileCatalogCache {
    param(
        [object[]]$Entries,
        [hashtable]$Aliases = $null,
        [switch]$ThrowOnFailure
    )

    if (-not $script:ProfileCatalogCacheFile -or -not $Entries -or $Entries.Count -eq 0) {
        if ($ThrowOnFailure) { throw "Profile catalog cache path or entries unavailable" }
        return $false
    }

    # Preserve existing aliases when caller didn't supply a fresh map.
    if ($null -eq $Aliases) {
        $Aliases = Read-ProfileAliasMapFromCache
    }

    $aliasOrdered = [ordered]@{}
    if ($Aliases) {
        foreach ($key in ($Aliases.Keys | Sort-Object)) {
            $aliasOrdered[$key] = "$($Aliases[$key])"
        }
    }

    $pendingCachePath = $null
    try {
        if (Test-Path $script:ProfileCatalogCacheFile) {
            $existingEntries = Read-ProfileCatalogCacheEntries
            $existingAliases = Read-ProfileAliasMapFromCache
            $existingAliasOrdered = [ordered]@{}
            if ($existingAliases) {
                foreach ($key in ($existingAliases.Keys | Sort-Object)) {
                    $existingAliasOrdered[$key] = "$($existingAliases[$key])"
                }
            }

            $existingProfilesJson = ConvertTo-Json -InputObject @($existingEntries) -Depth 8 -Compress
            $newProfilesJson = ConvertTo-Json -InputObject @($Entries) -Depth 8 -Compress
            $existingAliasesJson = ConvertTo-Json -InputObject $existingAliasOrdered -Depth 8 -Compress
            $newAliasesJson = ConvertTo-Json -InputObject $aliasOrdered -Depth 8 -Compress

            if ($existingProfilesJson -eq $newProfilesJson -and $existingAliasesJson -eq $newAliasesJson) {
                Write-TrayLog "Profile catalog cache unchanged; skipping write"
                return $false
            }
        }

        $payload = [ordered]@{
            version = 2
            saved_at = (Get-Date).ToString("o")
            profiles = @($Entries)
            aliases = $aliasOrdered
        }
        $dir = Split-Path -Parent $script:ProfileCatalogCacheFile
        if ($dir -and -not (Test-Path $dir)) {
            New-Item -Path $dir -ItemType Directory -Force | Out-Null
        }
        # Use .NET WriteAllText to avoid UTF-8 BOM (PowerShell 5.1 Set-Content adds BOM)
        $jsonText = $payload | ConvertTo-Json -Depth 8
        # Stage beside the destination, then replace atomically. A failed
        # write must not truncate the last usable startup catalog.
        $pendingCachePath = "$($script:ProfileCatalogCacheFile).$([Guid]::NewGuid().ToString('N')).tmp"
        [System.IO.File]::WriteAllText($pendingCachePath, $jsonText, [System.Text.UTF8Encoding]::new($false))
        if ([System.IO.File]::Exists($script:ProfileCatalogCacheFile)) {
            # No backup file. PowerShell passes $null to a .NET string
            # parameter as an empty string, which Replace rejects as an
            # illegal path; [NullString]::Value passes a real null.
            [System.IO.File]::Replace($pendingCachePath, $script:ProfileCatalogCacheFile, [NullString]::Value)
        }
        else {
            [System.IO.File]::Move($pendingCachePath, $script:ProfileCatalogCacheFile)
        }
        return $true
    }
    catch {
        Write-TrayLog "Profile catalog cache write failed: $($_.Exception.Message)" -Level "WARN"
        if ($ThrowOnFailure) { throw }
    }
    finally {
        if ($pendingCachePath) { Remove-Item -LiteralPath $pendingCachePath -Force -ErrorAction SilentlyContinue }
    }
    return $false
}

function Resolve-ProfileAlias {
    <#
    .SYNOPSIS
    Map a potentially-retired profile id to its canonical replacement.

    Returns $null when passed a null/empty id, otherwise returns the alias
    target if one exists or the input id unchanged.
    #>
    param([string]$ProfileId)

    if ([string]::IsNullOrWhiteSpace($ProfileId)) {
        return $null
    }
    if ($script:ProfileAliases -and $script:ProfileAliases.ContainsKey($ProfileId)) {
        return $script:ProfileAliases[$ProfileId]
    }
    return $ProfileId
}

function Normalize-TrayConfigProfileIds {
    <#
    .SYNOPSIS
    Resolve retired profile ids in the tray config through the alias map.

    Walks favorites, defaultProfile, recentProfiles, profileHistory,
    lastProfileState, and lastStartupResolution. Returns a tuple-like
    object: @{ Config = <normalized>; Changed = <bool> }.
    Caller is responsible for persisting if Changed is true.
    #>
    param([hashtable]$Config)

    if (-not $Config) {
        return @{ Config = $Config; Changed = $false }
    }

    $changed = $false

    if ($Config.favorites) {
        $normalized = @()
        $seen = @{}
        foreach ($id in $Config.favorites) {
            $resolved = Resolve-ProfileAlias $id
            if ([string]::IsNullOrWhiteSpace($resolved)) { continue }
            if ($resolved -ne $id) { $changed = $true }
            if (-not $seen.ContainsKey($resolved)) {
                $normalized += $resolved
                $seen[$resolved] = $true
            }
            else {
                $changed = $true
            }
        }
        $Config.favorites = @($normalized)
    }

    if ($Config.defaultProfile) {
        $resolved = Resolve-ProfileAlias $Config.defaultProfile
        if ($resolved -ne $Config.defaultProfile) {
            $Config.defaultProfile = $resolved
            $changed = $true
        }
    }

    foreach ($listKey in @("recentProfiles", "profileHistory")) {
        if (-not $Config.$listKey) { continue }
        $items = @($Config.$listKey)
        $updated = @()
        foreach ($entry in $items) {
            if ($null -eq $entry) { continue }
            $entryId = $null
            if ($entry -is [hashtable]) {
                $entryId = $entry["id"]
            }
            elseif ($entry.PSObject.Properties["id"]) {
                $entryId = $entry.id
            }
            if ($entryId) {
                $resolved = Resolve-ProfileAlias $entryId
                if ($resolved -ne $entryId) {
                    if ($entry -is [hashtable]) {
                        $entry["id"] = $resolved
                    }
                    else {
                        $entry | Add-Member -NotePropertyName "id" -NotePropertyValue $resolved -Force
                    }
                    $changed = $true
                }
            }
            $updated += $entry
        }
        $Config.$listKey = @($updated)
    }

    foreach ($stateKey in @("lastProfileState", "lastStartupResolution")) {
        $state = $Config.$stateKey
        if ($null -eq $state) { continue }
        $stateId = $null
        if ($state -is [hashtable]) {
            $stateId = $state["id"]
        }
        elseif ($state.PSObject.Properties["id"]) {
            $stateId = $state.id
        }
        if ($stateId) {
            $resolved = Resolve-ProfileAlias $stateId
            if ($resolved -ne $stateId) {
                if ($state -is [hashtable]) {
                    $state["id"] = $resolved
                }
                else {
                    $state | Add-Member -NotePropertyName "id" -NotePropertyValue $resolved -Force
                }
                $changed = $true
            }
        }
    }

    return @{ Config = $Config; Changed = $changed }
}

function Fetch-ProfileAliasMapFromCli {
    if (-not $script:PythonExe) { return $null }

    try {
        $tempFile = [System.IO.Path]::GetTempFileName()
        $errFile = "$tempFile.err"
        $proc = Start-Process -FilePath $script:PythonExe -ArgumentList (Get-AbsoBackendArgs -CommandArgs @("profile-aliases", "--json")) `
            -NoNewWindow -PassThru -WorkingDirectory $script:ProjectRoot `
            -RedirectStandardOutput $tempFile -RedirectStandardError $errFile
        # PS 5.1: cache the handle now or .ExitCode reads $null after exit.
        if ($proc) { $null = $proc.Handle }
        # WaitForExit(timeout) returns Boolean; [void] prevents it from polluting
        # the function's output stream (which would turn the returned hashtable
        # into a 2-element Object[] array).
        [void]$proc.WaitForExit(10000)
        if (-not $proc.HasExited) {
            Write-TrayLog "Profile alias refresh timed out after 10s, killing process" -Level "WARN"
            $proc.Kill()
        }
        $exitCode = $proc.ExitCode
        $proc.Dispose()

        $raw = Get-Content $tempFile -Raw -ErrorAction SilentlyContinue
        Remove-Item $tempFile -Force -ErrorAction SilentlyContinue
        Remove-Item $errFile -Force -ErrorAction SilentlyContinue

        if (($null -eq $exitCode -or $exitCode -eq 0) -and $raw) {
            $payload = $raw | ConvertFrom-Json
            if ($payload -and $payload.success -and $payload.data) {
                $map = @{}
                $payload.data.PSObject.Properties | ForEach-Object {
                    $map[$_.Name] = "$($_.Value)"
                }
                return $map
            }
        }
    }
    catch {
        Write-TrayLog "Profile alias refresh failed from CLI: $($_.Exception.Message)" -Level "WARN"
    }

    return $null
}

function Invoke-CliCatalogRefresh {
    <#
    .SYNOPSIS
    Blocking CLI catalog fetch; returns a hashtable with Entries + AliasMap.

    Extracted from # Load user tray config BEFORE catalog initialization so hiddenProfiles and
# custom theme selection take effect on startup.
if (-not $script:TrayConfig -and (Get-Command Read-TrayConfig -ErrorAction SilentlyContinue)) {
    $script:TrayConfig = Read-TrayConfig
}

Initialize-ProfilesFromCliCatalog so the same logic can run
    either at startup (cold-cache fallback) or in a deferred background
    refresh. Returns a hashtable rather than a tuple/array because PowerShell's
    @(...) array-subexpression flattens nested arrays - returning
    @(,$entries, $aliasMap) silently collapsed entries+alias into a single
    flat list when callers indexed it.
    #>
    $entries = @()
    $aliasMap = $null

    if (-not $script:PythonExe) {
        Write-TrayLog "Python executable unavailable for profile catalog refresh" -Level "WARN"
        return @{ Entries = $entries; AliasMap = $aliasMap }
    }

    try {
        $tempFile = [System.IO.Path]::GetTempFileName()
        $errFile = "$tempFile.err"
        $proc = Start-Process -FilePath $script:PythonExe -ArgumentList (Get-AbsoBackendArgs -CommandArgs @("profiles", "--json")) `
            -NoNewWindow -PassThru -WorkingDirectory $script:ProjectRoot `
            -RedirectStandardOutput $tempFile -RedirectStandardError $errFile
        # PS 5.1: cache the handle now or .ExitCode reads $null after exit.
        if ($proc) { $null = $proc.Handle }

        [void]$proc.WaitForExit(15000)
        if (-not $proc.HasExited) {
            Write-TrayLog "Profile catalog refresh timed out after 15s, killing process" -Level "WARN"
            $proc.Kill()
        }
        $exitCode = $proc.ExitCode
        $proc.Dispose()

        $raw = Get-Content $tempFile -Raw -ErrorAction SilentlyContinue
        $errOutput = Get-Content $errFile -Raw -ErrorAction SilentlyContinue
        Remove-Item $tempFile -Force -ErrorAction SilentlyContinue
        Remove-Item $errFile -Force -ErrorAction SilentlyContinue
        if ($errOutput) {
            Write-TrayLog "Profile catalog stderr: $errOutput" -Level "WARN"
        }

        $exitCodeOk = ($null -eq $exitCode -or $exitCode -eq 0)
        if ($exitCodeOk -and $raw) {
            $payload = $raw | ConvertFrom-Json
            if ($payload -and $payload.success -and $payload.data) {
                $entries = @($payload.data)
                $aliasMap = Fetch-ProfileAliasMapFromCli
            }
            else {
                Write-TrayLog "Profile catalog payload missing/invalid from CLI" -Level "WARN"
            }
        }
        else {
            Write-TrayLog "Profile catalog refresh skipped from CLI (exit=$exitCode)" -Level "WARN"
        }
    }
    catch {
        Write-TrayLog "Profile catalog refresh failed from CLI: $($_.Exception.Message)" -Level "WARN"
    }

    return @{ Entries = $entries; AliasMap = $aliasMap }
}


function Stop-BackgroundCatalogProcess {
    param([switch]$KillProcess)

    if ($script:BackgroundCatalogProc) {
        try {
            if ($KillProcess -and -not $script:BackgroundCatalogProc.HasExited) {
                $script:BackgroundCatalogProc.Kill()
            }
        } catch {}
        try { $script:BackgroundCatalogProc.Dispose() } catch {}
        $script:BackgroundCatalogProc = $null
    }
    foreach ($path in @($script:BackgroundCatalogOutputFile, $script:BackgroundCatalogErrorFile)) {
        if ($path) { Remove-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue }
    }
    $script:BackgroundCatalogOutputFile = $null
    $script:BackgroundCatalogErrorFile = $null
    $script:BackgroundCatalogStartedAt = $null
}

function Stop-BackgroundCatalogRefresh {
    if ($script:BackgroundCatalogTimer) {
        try { $script:BackgroundCatalogTimer.Stop(); $script:BackgroundCatalogTimer.Dispose() } catch {}
        $script:BackgroundCatalogTimer = $null
    }
    Stop-BackgroundCatalogProcess -KillProcess
    $script:BackgroundCatalogStage = $null
    $script:BackgroundCatalogEntries = @()
}

function Start-BackgroundCatalogStage {
    param([ValidateSet("profiles", "profile-aliases")][string]$Command)

    $script:BackgroundCatalogStage = $Command
    $script:BackgroundCatalogOutputFile = [System.IO.Path]::GetTempFileName()
    $script:BackgroundCatalogErrorFile = "$($script:BackgroundCatalogOutputFile).err"
    $script:BackgroundCatalogStartedAt = [DateTime]::UtcNow
    $script:BackgroundCatalogProc = Start-Process -FilePath $script:PythonExe `
        -ArgumentList (Get-AbsoBackendArgs -CommandArgs @($Command, "--json")) `
        -NoNewWindow -PassThru -WorkingDirectory $script:ProjectRoot `
        -RedirectStandardOutput $script:BackgroundCatalogOutputFile `
        -RedirectStandardError $script:BackgroundCatalogErrorFile
    if (-not $script:BackgroundCatalogProc) { throw "Catalog process did not start" }
    # PS 5.1 requires caching the handle to retain the exit code after exit.
    $null = $script:BackgroundCatalogProc.Handle
}

function Get-TrayCatalogSessionPolicy {
    param([AllowNull()][object]$Profile)
    return ([ordered]@{
        Exes = @($Profile.Exes)
        KillsetAlwaysSafe = @($Profile.KillsetAlwaysSafe)
        KillsetOptIn = @($Profile.KillsetOptIn)
        RequiresOverlayFree = [bool]$Profile.RequiresOverlayFree
        KeepAwakeWhileGaming = [bool]$Profile.KeepAwakeWhileGaming
        IsOnline = [bool]$Profile.IsOnline
        CpuPartitionPolicy = "$($Profile.CpuPartitionPolicy)"
    } | ConvertTo-Json -Depth 5 -Compress)
}

function Set-RefreshedTrayCatalog {
    param([object[]]$Entries, [hashtable]$Aliases)

    if ($script:MutatingOperationInProgress) { throw "Catalog adoption deferred during a profile transaction" }
    $resolved = Convert-CatalogEntriesToProfileMap -Entries $Entries -FallbackProfiles $script:FallbackProfiles
    if (-not $resolved -or $resolved.Count -eq 0) { throw "No profiles loaded from backend" }

    $oldProfiles = $script:Profiles
    $oldActive = if ($oldProfiles -and $script:activeProfile) { $oldProfiles[$script:activeProfile] } else { $null }
    $newActive = if ($script:activeProfile) { $resolved[$script:activeProfile] } else { $null }
    if ((Get-TrayCatalogSessionPolicy $oldActive) -ne (Get-TrayCatalogSessionPolicy $newActive)) {
        # Retire the old lane's session policy before publishing its replacement.
        # The existing session timer resumes using the new metadata; no apply.
        Stop-LaunchSweepRuntime -KillProcess
        Stop-CpuBalancerForGame
        Clear-AbsoKeepAwake
        $script:LaunchSanitizerActiveProfileId = $null
        $script:LaunchSanitizerGameWasAlive = $false
        $script:LaunchSanitizerLastSweepStopped = @{}
        $script:LaunchSanitizerLoggedStderr = @{}
    }

    $menuShape = {
        param($Profiles)
        @($Profiles.Keys | ForEach-Object {
            $p = $Profiles[$_]
            @("$_", "$($p.Cat)", "$($p.GameGroup)", "$($p.GroupName)", "$($p.Rank)", "$($p.TrayVisible)") -join '|'
        }) | ConvertTo-Json -Compress
    }
    $menuChanged = (& $menuShape $oldProfiles) -ne (& $menuShape $resolved)
    $metadataChanged = (ConvertTo-Json -InputObject $oldProfiles -Depth 8 -Compress) -ne (ConvertTo-Json -InputObject $resolved -Depth 8 -Compress)
    $script:Profiles = $resolved
    $script:ProfileAliases = $Aliases
    $script:ProfileCatalogLastSource = "backend"
    $script:ProfileCatalogLastCount = $resolved.Count
    $script:ProfileCatalogUsedFallback = $false
    if ($metadataChanged) { Reset-ActiveProfileVerificationState }
    $script:MenuStateInitialized = $false
    # Menu structure is created at startup. Refresh existing rows immediately;
    # a structural change needs a restart, and removed rows must not stay usable.
    foreach ($item in @($script:profileMenuItems)) {
        if ($item -and -not $resolved.Contains("$($item.Tag)")) { $item.Enabled = $false }
    }
    if ($script:notifyIcon -and $script:notifyIcon.ContextMenuStrip) { Update-MenuState }
    if ($metadataChanged -and $script:QuickPanelVisible) {
        $script:QuickPanelVerificationRenderKey = $null
        Update-TrayQuickPanelVerificationState
    }
    Write-TrayLog "Loaded refreshed backend catalog ($($resolved.Count) profiles, $($Aliases.Count) aliases)"
    return $menuChanged
}

function Request-TrayCatalogRefresh {
    if (Test-TrayMutationInProgress -RequestedAction "refreshing profiles") { return }
    try {
        if (-not $script:PythonExe) { throw "Backend unavailable" }
        $script:ProfileCatalogRefreshRequested = $true
        Start-BackgroundCatalogRefresh
        if (-not $script:BackgroundCatalogTimer) { throw "Refresh could not start" }
        Set-TrayLastAction -Message "Profile refresh requested; checking backend"
        Update-MenuState
    }
    catch {
        $script:ProfileCatalogRefreshRequested = $false
        Set-TrayLastAction -Message "Profile refresh failed: $($_.Exception.Message)"
        Show-Notification -Title "computa" -Message $script:LastAction -Type "Error" -ActionName "Refresh" -ActionColor $script:Colors.AccentBlue
        Update-MenuState
    }
}

function Complete-BackgroundCatalogIfReady {
    try {
        # DoEvents during apply/restore can dispatch this timer. Never replace
        # aliases, verification, or session policies inside that transaction.
        if ($script:MutatingOperationInProgress) { return }
        # The initial delayed tick only launches the child. Later ticks read
        # completed output; neither stage waits on the WinForms UI thread.
        if (-not $script:BackgroundCatalogProc) {
            Start-BackgroundCatalogStage -Command "profiles"
            $script:BackgroundCatalogTimer.Interval = 400
            return
        }
        $proc = $script:BackgroundCatalogProc
        $limit = if ($script:BackgroundCatalogStage -eq "profiles") { 15 } else { 10 }
        if (-not $proc.HasExited) {
            if (([DateTime]::UtcNow - $script:BackgroundCatalogStartedAt).TotalSeconds -ge $limit) {
                throw "$($script:BackgroundCatalogStage) timed out after ${limit}s"
            }
            return
        }
        if ($null -eq $proc.ExitCode -or $proc.ExitCode -ne 0) {
            throw "$($script:BackgroundCatalogStage) failed with exit code $($proc.ExitCode)"
        }
        $stderr = Get-Content -LiteralPath $script:BackgroundCatalogErrorFile -Raw -ErrorAction SilentlyContinue
        if ($stderr) { Write-TrayLog "Background catalog stderr: $stderr" -Level "WARN" }
        $raw = Get-Content -LiteralPath $script:BackgroundCatalogOutputFile -Raw -ErrorAction Stop
        $payload = $raw | ConvertFrom-Json -ErrorAction Stop
        if (-not $payload.success -or $null -eq $payload.data) { throw "Invalid catalog response" }
        if ($script:BackgroundCatalogStage -eq "profiles") {
            $script:BackgroundCatalogEntries = @($payload.data)
            if ($script:BackgroundCatalogEntries.Count -eq 0) { throw "Empty profile catalog" }
            foreach ($entry in $script:BackgroundCatalogEntries) {
                if ([string]::IsNullOrWhiteSpace("$($entry.id)")) { throw "Catalog entry has no profile id" }
            }
            Stop-BackgroundCatalogProcess
            Start-BackgroundCatalogStage -Command "profile-aliases"
            return
        }

        $aliases = @{}
        foreach ($property in $payload.data.PSObject.Properties) { $aliases[$property.Name] = "$($property.Value)" }
        $entries = $script:BackgroundCatalogEntries
        $wroteCache = [bool](Write-ProfileCatalogCache -Entries $entries -Aliases $aliases -ThrowOnFailure)
        if ($wroteCache) {
            Write-TrayLog "Background catalog refresh wrote cache ($($entries.Count) profiles)" -Level "INFO"
        }
        else {
            Write-TrayLog "Background catalog refresh verified cache current ($($entries.Count) profiles)" -Level "INFO"
        }
        $menuChanged = Set-RefreshedTrayCatalog -Entries $entries -Aliases $aliases
        Stop-BackgroundCatalogRefresh
        if ($script:ProfileCatalogRefreshRequested) {
            $message = "Profiles refreshed from backend ($($entries.Count) profiles loaded)"
            if ($menuChanged) { $message += ". Restart tray to rebuild changed menu groups." }
            Set-TrayLastAction -Message $message
            Show-Notification -Title "computa" -Message $message -Type "Success" -ActionName "Refresh" -ActionColor $script:Colors.AccentBlue
            $script:ProfileCatalogRefreshRequested = $false
            Update-MenuState
        }
    }
    catch {
        Write-TrayLog "Background catalog refresh failed: $($_.Exception.Message)" -Level "WARN"
        Stop-BackgroundCatalogRefresh
        if ($script:ProfileCatalogRefreshRequested) {
            $script:ProfileCatalogRefreshRequested = $false
            Set-TrayLastAction -Message "Profile refresh failed: $($_.Exception.Message)"
            Show-Notification -Title "computa" -Message $script:LastAction -Type "Error" -ActionName "Refresh" -ActionColor $script:Colors.AccentBlue
            Update-MenuState
        }
    }
}

function Start-BackgroundCatalogRefresh {
    <#
    .SYNOPSIS
    Refresh the disk cache using asynchronous child processes and a short
    completion poll. Successful results replace the loaded metadata and
    aliases without applying a profile. Failed refreshes retain the previous
    catalog. Repeated requests share the pending refresh.
    #>
    if (-not $script:PythonExe -or -not $script:ProfileCatalogCacheFile) {
        return
    }
    if ($script:BackgroundCatalogTimer) {
        return
    }
    try {
        $script:BackgroundCatalogTimer = New-Object System.Windows.Forms.Timer
        $script:BackgroundCatalogTimer.Interval = 3000
        $script:BackgroundCatalogTimer.Add_Tick({ Complete-BackgroundCatalogIfReady })
        $script:BackgroundCatalogTimer.Start()
    }
    catch {
        Write-TrayLog "Failed to schedule background catalog refresh: $($_.Exception.Message)" -Level "WARN"
        Stop-BackgroundCatalogRefresh
    }
}


function Initialize-ProfilesFromCliCatalog {
    <#
    .SYNOPSIS
    Loads profile metadata. Cache-first for snappy startup; CLI refresh
    uses nonblocking completion polls after a cache hit. A cold cache still
    requires the bounded synchronous startup fallback described below.

    Order:
      1. Read on-disk cache (~10-50ms). If hit, use immediately and
         schedule a background CLI refresh that updates the cache and
         loaded metadata when the backend response is complete.
      2. If cache is empty (first install or corrupt), fall through to a
         blocking CLI call so the user has something to work with this
         session. Result is written to cache for subsequent fast starts.
      3. If both fail, keep built-in fallback profile defs.

    Also loads the retired-id alias map so tray-config favorites/defaults
    can be normalized on startup.

    Pre-2026-05-22 the tray ALWAYS blocked on CLI at startup, costing
    1.5-3s of cold-start latency on every tray relaunch (Python interpreter
    + import overhead per shell-out, x2 for the alias map). The cache
    contains identical data; using it directly drops that to ~50ms.
    #>
    $fallbackProfiles = if ($script:FallbackProfiles) {
        $script:FallbackProfiles
    }
    else {
        $script:Profiles
    }

    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $entries = @()
    $source = "fallback"
    $aliasMap = $null
    $script:ProfileCatalogLastSource = $null
    $script:ProfileCatalogLastCount = 0
    $script:ProfileCatalogUsedFallback = $false

    # Primary source: on-disk cache (snappy).
    $cachedEntries = Read-ProfileCatalogCacheEntries
    if ($cachedEntries.Count -gt 0) {
        $entries = @($cachedEntries)
        $aliasMap = Read-ProfileAliasMapFromCache
        $source = "cache"
        # Schedule a non-blocking refresh so the cache stays current.
        Start-BackgroundCatalogRefresh
    }

    # Cold fallback: cache is empty (first install or corrupted). Block on CLI
    # so the user has SOMETHING to work with this session. Subsequent starts
    # will hit the warm cache and skip this entirely.
    if ($entries.Count -eq 0 -and $script:PythonExe) {
        Write-TrayLog "Profile catalog cache miss; performing blocking CLI fetch (cold start)" -Level "INFO"
        $result = Invoke-CliCatalogRefresh
        $entries = if ($result.Entries) { @($result.Entries) } else { @() }
        $aliasMap = $result.AliasMap
        if ($entries.Count -gt 0) {
            $source = "cli (cold)"
            $null = Write-ProfileCatalogCache -Entries $entries -Aliases $aliasMap
        }
    }

    # Alias map: prefer whatever we already have, else read from cache.
    if (-not $aliasMap) {
        $aliasMap = Read-ProfileAliasMapFromCache
    }
    if (-not $aliasMap) { $aliasMap = @{} }
    $script:ProfileAliases = $aliasMap

    if ($entries.Count -gt 0) {
        $resolved = Convert-CatalogEntriesToProfileMap -Entries $entries -FallbackProfiles $fallbackProfiles
        if ($resolved.Count -gt 0) {
            $script:Profiles = $resolved
            $script:ProfileCatalogLastSource = $source
            $script:ProfileCatalogLastCount = $resolved.Count
            $script:ProfileCatalogUsedFallback = $false
            $sw.Stop()
            Write-TrayLog "Profile catalog loaded from $source ($($resolved.Count) profiles, $($script:ProfileAliases.Count) aliases) in $($sw.ElapsedMilliseconds)ms"
            return
        }

        Write-TrayLog "Resolved profile catalog from $source is empty; using built-in fallback definitions" -Level "WARN"
    }

    # Final source: built-in emergency fallback map in this script
    $script:Profiles = Copy-ProfileMap -Source $fallbackProfiles
    $script:ProfileCatalogLastSource = "built-in fallback"
    $script:ProfileCatalogLastCount = $script:Profiles.Count
    $script:ProfileCatalogUsedFallback = $true
    $sw.Stop()
    Write-TrayLog "Profile catalog using built-in fallback definitions ($($script:Profiles.Count) profiles, $($script:ProfileAliases.Count) aliases) in $($sw.ElapsedMilliseconds)ms" -Level "WARN"
}

# Load user tray config BEFORE catalog initialization so hiddenProfiles and
# custom theme selection take effect on startup.
if (-not $script:TrayConfig -and (Get-Command Read-TrayConfig -ErrorAction SilentlyContinue)) {
    $script:TrayConfig = Read-TrayConfig
}

Initialize-ProfilesFromCliCatalog

# Preferred order for known categories; any new ones sort alphabetically after
$preferredCategoryOrder = @("Desktop", "Fighting", "Shooters", "RPGs", "Other")
$allCategories = $script:Profiles.Values | ForEach-Object { $_.Cat } | Select-Object -Unique
$script:CategoryOrder = @()
foreach ($cat in $preferredCategoryOrder) {
    if ($allCategories -contains $cat) { $script:CategoryOrder += $cat }
}
foreach ($cat in ($allCategories | Sort-Object)) {
    if ($script:CategoryOrder -notcontains $cat) { $script:CategoryOrder += $cat }
}
$script:CategoryColors = @{
    "Desktop"      = $script:Colors.CategoryDesktop
    "Productivity" = $script:Colors.CategoryDesktop
    "Fighting"     = $script:Colors.CategoryFighting
    "RPGs"         = $script:Colors.CategoryRpg
    "ARPG"         = $script:Colors.CategoryRpg
    "Shooters"     = $script:Colors.CategoryShooter
    "Shooter"      = $script:Colors.CategoryShooter
    "Streaming"    = $script:Colors.CategoryDesktop
    "Other"        = $script:Colors.CategoryOther
}

