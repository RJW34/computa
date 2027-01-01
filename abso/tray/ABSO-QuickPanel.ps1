# ABSO-QuickPanel.ps1 - Clean Windows 11 quick-launch popup for computa tray

$script:QuickPanelForm    = $null
$script:QuickPanelFadeTimer = $null
$script:QuickPanelAutoHideTimer = $null
$script:QuickPanelAutoHideDeadline = $null
$script:QuickPanelVisible = $false
$script:QuickPanelPulseTimer = $null
$script:QuickPanelPulseFrame = 0
$script:QuickPanelPulseTargets = $null
$script:QuickPanelToolTip = $null

# ============================================================================
# PALETTE & TYPOGRAPHY
# ============================================================================
$script:QPPalette = if (Get-Command Get-TrayThemePalette -ErrorAction SilentlyContinue) {
    Get-TrayThemePalette
}
else {
    @{
        Ink100   = [System.Drawing.Color]::FromArgb(255, 7, 24, 29)
        Ink150   = [System.Drawing.Color]::FromArgb(255, 17, 21, 31)
        Ink200   = [System.Drawing.Color]::FromArgb(255, 11, 35, 42)
        Ink300   = [System.Drawing.Color]::FromArgb(255, 16, 52, 60)
        Paper    = [System.Drawing.Color]::FromArgb(255, 225, 244, 240)
        Mist     = [System.Drawing.Color]::FromArgb(255, 148, 183, 182)
        Fog      = [System.Drawing.Color]::FromArgb(255, 95, 127, 127)
        Lagoon   = [System.Drawing.Color]::FromArgb(255, 0, 245, 212)
        Rule     = [System.Drawing.Color]::FromArgb(70, 0, 245, 212)
    }
}

$script:QPFont_Eyebrow = $null
$script:QPFont_Title   = $null
$script:QPFont_Sub     = $null
$script:QPFont_Pill    = $null

function _QP-Resolve-Font {
    param([string[]]$Families, [float]$Size, [System.Drawing.FontStyle]$Style = [System.Drawing.FontStyle]::Regular)
    foreach ($family in $Families) {
        try {
            $f = New-Object System.Drawing.Font($family, $Size, $Style)
            if ($f.FontFamily.Name -ieq $family) { return $f }
            $root = ($family -split ' ')[0]
            if ($f.FontFamily.Name -ilike "$root*") { return $f }
            $f.Dispose()
        } catch {}
    }
    return New-Object System.Drawing.Font("Segoe UI", $Size, $Style)
}

function _QP-Ensure-Fonts {
    if ($null -ne $script:QPFont_Title) { return }
    # Clean, native Windows 11 typography (Segoe UI Variable / Segoe UI).
    $script:QPFont_Eyebrow = _QP-Resolve-Font `
        -Families @("Segoe UI Variable Text", "Segoe UI Semibold", "Segoe UI") `
        -Size 8.5 -Style ([System.Drawing.FontStyle]::Bold)
    $script:QPFont_Title = _QP-Resolve-Font `
        -Families @("Segoe UI Variable Display", "Segoe UI Semibold", "Segoe UI") `
        -Size 10.25 -Style ([System.Drawing.FontStyle]::Bold)
    $script:QPFont_Sub = _QP-Resolve-Font `
        -Families @("Segoe UI Variable Text", "Segoe UI") `
        -Size 8.25 -Style ([System.Drawing.FontStyle]::Regular)
    $script:QPFont_Pill = _QP-Resolve-Font `
        -Families @("Segoe UI Variable Text", "Segoe UI Semibold", "Segoe UI") `
        -Size 7.75 -Style ([System.Drawing.FontStyle]::Bold)
}

function New-QuickPanelRoundedPath {
    param(
        [float]$X,
        [float]$Y,
        [float]$Width,
        [float]$Height,
        [float]$Radius
    )
    $path = New-Object System.Drawing.Drawing2D.GraphicsPath
    $d = [Math]::Min($Radius * 2.0, [Math]::Min($Width, $Height))
    if ($d -le 0.5) {
        $path.AddRectangle((New-Object System.Drawing.RectangleF($X, $Y, $Width, $Height)))
        return $path
    }
    $path.AddArc($X, $Y, $d, $d, 180, 90)
    $path.AddArc(($X + $Width - $d), $Y, $d, $d, 270, 90)
    $path.AddArc(($X + $Width - $d), ($Y + $Height - $d), $d, $d, 0, 90)
    $path.AddArc($X, ($Y + $Height - $d), $d, $d, 90, 90)
    $path.CloseFigure()
    return $path
}

function New-QuickPanelCardArtwork {
    <#
    .SYNOPSIS
    Returns a clean, crisp 38x38 bitmap for a Quick Panel card, preferring the
    real cached game logo and falling back gracefully to a clean vector mark.
    #>
    param(
        [string]$GameGroup,
        [System.Drawing.Color]$Color,
        [string]$Category = "Other",
        [switch]$EmptyBadge
    )

    $size = 38
    $bmp = New-Object System.Drawing.Bitmap($size, $size, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
    $g.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
    $g.Clear([System.Drawing.Color]::Transparent)

    $tileBg = New-Object System.Drawing.SolidBrush -ArgumentList ([System.Drawing.Color]::FromArgb(255, 13, 29, 36))
    $tileBorder = New-Object System.Drawing.Pen -ArgumentList ([System.Drawing.Color]::FromArgb(40, 255, 255, 255), 1.0)
    $tilePath = New-QuickPanelRoundedPath -X 0.5 -Y 0.5 -Width ($size - 1.0) -Height ($size - 1.0) -Radius 8.0
    $art = $null
    $ownsArt = $false
    try {
        $g.FillPath($tileBg, $tilePath)
        $g.DrawPath($tileBorder, $tilePath)

        # Prefer the real cached game logo used by the main tray menu.
        if (-not $EmptyBadge -and (Get-Command Get-TrayGameLogo -ErrorAction SilentlyContinue)) {
            try { $art = Get-TrayGameLogo -GameGroup $GameGroup } catch { $art = $null }
        }
        if (-not $art) {
            if ($EmptyBadge -and (Get-Command New-ActionBitmap -ErrorAction SilentlyContinue)) {
                $art = New-ActionBitmap -Action "QuickPanel" -Color $Color
                $ownsArt = $true
            }
            elseif (Get-Command New-GameBitmap -ErrorAction SilentlyContinue) {
                $art = New-GameBitmap -GameGroup $GameGroup -Color $Color -Category $Category
                $ownsArt = $true
            }
            elseif (Get-Command New-CategoryBitmap -ErrorAction SilentlyContinue) {
                $art = New-CategoryBitmap -Category $Category -Color $Color
                $ownsArt = $true
            }
        }

        if ($art) {
            $pad = 6
            $g.DrawImage($art, (New-Object System.Drawing.Rectangle($pad, $pad, ($size - $pad * 2), ($size - $pad * 2))))
        }
    }
    finally {
        if ($ownsArt -and $art) { try { $art.Dispose() } catch {} }
        $tilePath.Dispose()
        $tileBorder.Dispose()
        $tileBg.Dispose()
        $g.Dispose()
    }
    return $bmp
}

# ============================================================================
# IMAGE CLEANUP
# ============================================================================

function Clear-QuickPanelGeneratedImages {
    param([System.Windows.Forms.Control]$Root)
    if (-not $Root) { return }
    foreach ($child in @($Root.Controls)) {
        Clear-QuickPanelGeneratedImages -Root $child
    }
    if ($Root -is [System.Windows.Forms.PictureBox]) {
        $image = $Root.Image
        if ($image) {
            $Root.Image = $null
            try { $image.Dispose() } catch {}
        }
    }
}

function Set-QuickPanelPictureImageSafe {
    param(
        [System.Windows.Forms.PictureBox]$PictureBox,
        [AllowNull()][System.Drawing.Image]$Image
    )

    if (-not $PictureBox) {
        if ($Image) {
            try { $Image.Dispose() } catch {}
        }
        return
    }

    $oldImage = $PictureBox.Image
    $PictureBox.Image = $Image
    if ($oldImage -and -not [object]::ReferenceEquals($oldImage, $Image)) {
        try { $oldImage.Dispose() } catch {}
    }
}

function Format-QuickPanelDisplayCopy {
    param([AllowNull()][string]$Text)

    if ([string]::IsNullOrWhiteSpace($Text)) { return "" }
    if (Get-Command Format-TrayDisplayCopy -ErrorAction SilentlyContinue) {
        return (Format-TrayDisplayCopy -Text $Text)
    }
    return "$Text"
}

function Format-QuickPanelUserFacingText {
    param([AllowNull()][string]$Text)

    if ([string]::IsNullOrWhiteSpace($Text)) { return "" }
    if (Get-Command Format-TrayUserFacingText -ErrorAction SilentlyContinue) {
        return (Format-TrayUserFacingText -Text $Text)
    }
    return "$Text"
}

function Enable-QuickPanelDoubleBuffer {
    <#
    .SYNOPSIS
    Makes a control draw each frame off-screen and show it whole.

    The pulse timer repaints the panel, the header chip and the active card
    about 12 times a second from script blocks. Unbuffered, Windows first
    blanks the control and the pieces then appear one by one, so whatever is
    drawn last (the card's chip, the dot) visibly drops out on a busy PC.
    #>
    param([Parameter(Mandatory = $true)][System.Windows.Forms.Control]$Control)

    [System.Windows.Forms.Control].GetProperty(
        "DoubleBuffered", [System.Reflection.BindingFlags]"Instance, NonPublic"
    ).SetValue($Control, $true, $null)
}

function Stop-QuickPanelPulseTimer {
    if ($script:QuickPanelPulseTimer) {
        try { $script:QuickPanelPulseTimer.Stop() } catch {}
        try { $script:QuickPanelPulseTimer.Dispose() } catch {}
        $script:QuickPanelPulseTimer = $null
    }
    $script:QuickPanelPulseFrame = 0
    $script:QuickPanelPulseTargets = $null
}

function Stop-QuickPanelFadeTimer {
    if ($script:QuickPanelFadeTimer) {
        try { $script:QuickPanelFadeTimer.Stop() } catch {}
        try { $script:QuickPanelFadeTimer.Dispose() } catch {}
        $script:QuickPanelFadeTimer = $null
    }
}

function Stop-QuickPanelAutoHideTimer {
    param([switch]$KeepDeadline)
    if ($script:QuickPanelAutoHideTimer) {
        try { $script:QuickPanelAutoHideTimer.Stop() } catch {}
        try { $script:QuickPanelAutoHideTimer.Dispose() } catch {}
        $script:QuickPanelAutoHideTimer = $null
    }
    if (-not $KeepDeadline) {
        $script:QuickPanelAutoHideDeadline = $null
    }
}

function Get-QuickPanelGameGroup {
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

function Get-QuickPanelCardChipText {
    param(
        [object]$Profile,
        [string]$Kind,
        [bool]$PendingApply = $false,
        [bool]$WindowsRestart = $false,
        [bool]$VerificationInProgress = $false,
        [bool]$ManualSteps = $false
    )

    if ("$Kind" -eq "active") {
        if ($WindowsRestart) {
            return "RESTART"
        }
        if ($PendingApply) {
            return "FIX"
        }
        if ($VerificationInProgress) {
            return "CHECK"
        }
        if ($ManualSteps) { return "MANUAL" }
        # The header chip already says ACTIVE, and the card shows it with its
        # bar, rail and dot; a second ACTIVE box beside the title only repeats it.
        return ""
    }
    if ("$Kind" -eq "empty") {
        return "EMPTY"
    }
    if ($Profile -and -not [string]::IsNullOrWhiteSpace("$($Profile.Variant)")) {
        return (Get-QuickPanelCompactChipText -Text "$($Profile.Variant)")
    }
    if ($Profile -and -not [string]::IsNullOrWhiteSpace("$($Profile.SyncMode)")) {
        return (Get-QuickPanelCompactChipText -Text "$($Profile.SyncMode)")
    }
    if ("$Kind" -eq "favorite") {
        return "FAV"
    }
    return ""
}

function Get-QuickPanelCompactChipText {
    param([AllowNull()][string]$Text)

    if ([string]::IsNullOrWhiteSpace($Text)) { return "" }

    $value = (Format-QuickPanelDisplayCopy -Text $Text).Trim()
    if ([string]::IsNullOrWhiteSpace($value)) { return "" }

    switch -Regex ($value) {
        '(?i)capture' { return "CAPTURE" }
        '(?i)console[-\s]?parity' { return "CONSOLE" }
        '(?i)tournament|144\s*hz' { return "144HZ" }
        '(?i)g[-\s]?sync' { return "G-SYNC" }
        '(?i)no\s*sync' { return "NO SYNC" }
        '(?i)low[-\s]?latency' { return "LOW LAT" }
        '(?i)webgl' { return "WEBGL" }
        '(?i)tauri|webview|native' { return "NATIVE" }
        '(?i)universal' { return "UNIV" }
        '(?i)offline' { return "OFFLINE" }
        '(?i)online' { return "ONLINE" }
        '(?i)\bHDR\b' { return "HDR" }
        '(?i)\bSDR\b' { return "SDR" }
        '(?i)agnostic' { return "ANY" }
    }

    $upper = $value.ToUpperInvariant()
    if ($upper.Length -gt 8) { return $upper.Substring(0, 8) }
    return $upper
}

function Get-QuickPanelCardTooltipText {
    param(
        [object]$Profile,
        [string]$Kind,
        [string]$ProfileId,
        [bool]$Disabled = $false,
        [string]$ActivePendingApplyText = "",
        [string]$ActiveWindowsRestartText = "",
        [string]$ActiveVerificationText = "",
        [string]$ActiveManualStepText = ""
    )

    $name = if ($Profile -and -not [string]::IsNullOrWhiteSpace("$($Profile.Name)")) {
        Format-QuickPanelDisplayCopy -Text "$($Profile.Name)"
    }
    elseif (-not [string]::IsNullOrWhiteSpace($ProfileId)) {
        Format-QuickPanelUserFacingText -Text $ProfileId
    }
    else {
        "Quick profile"
    }

    $descriptor = if ($Profile -and -not [string]::IsNullOrWhiteSpace("$($Profile.Sub)")) {
        Format-QuickPanelDisplayCopy -Text "$($Profile.Sub)"
    }
    elseif ($Profile -and -not [string]::IsNullOrWhiteSpace("$($Profile.Cat)")) {
        Format-QuickPanelDisplayCopy -Text "$($Profile.Cat)"
    }
    else {
        ""
    }

    $parts = New-Object System.Collections.Generic.List[string]
    [void]$parts.Add($name)
    if (-not [string]::IsNullOrWhiteSpace($descriptor) -and $descriptor -ne $name) {
        [void]$parts.Add($descriptor)
    }

    if ("$Kind" -eq "empty") {
        if ("$ProfileId" -eq "__quick_panel_empty__") {
            [void]$parts.Add("Status: no quick profiles")
            [void]$parts.Add("No active profile or favorite shortcuts are available.")
        }
        else {
            if (-not [string]::IsNullOrWhiteSpace($ActiveWindowsRestartText)) {
                [void]$parts.Add("Status: Windows restart required")
                [void]$parts.Add("$($ActiveWindowsRestartText.Trim()) needs a Windows restart to finish.")
            }
            elseif (-not [string]::IsNullOrWhiteSpace($ActivePendingApplyText)) {
                [void]$parts.Add("Status: pending profile fixes available")
                [void]$parts.Add("Click applies pending profile fixes for $($ActivePendingApplyText.Trim()).")
            }
            elseif (-not [string]::IsNullOrWhiteSpace($ActiveVerificationText)) {
                [void]$parts.Add("Status: checking profile state")
                [void]$parts.Add("Verifier is reading current settings before showing fixes or reapply.")
            }
            else {
                [void]$parts.Add("Status: profile reference missing")
            }
            [void]$parts.Add("This saved profile id is not in the current profile list.")
        }
    }
    elseif ($Disabled) {
        [void]$parts.Add("Status: disabled shortcut")
        [void]$parts.Add("This card will not apply a profile.")
    }
    elseif ("$Kind" -eq "active") {
        if (-not [string]::IsNullOrWhiteSpace($ActiveWindowsRestartText)) {
            [void]$parts.Add("Status: Windows restart required")
            [void]$parts.Add("$($ActiveWindowsRestartText.Trim()) needs a Windows restart to finish.")
        }
        elseif (-not [string]::IsNullOrWhiteSpace($ActivePendingApplyText)) {
            [void]$parts.Add("Status: pending profile fixes available")
            [void]$parts.Add("Click applies pending profile fixes for $($ActivePendingApplyText.Trim()).")
        }
        elseif (-not [string]::IsNullOrWhiteSpace($ActiveVerificationText)) {
            [void]$parts.Add("Status: checking profile state")
            [void]$parts.Add("Verifier is reading current settings before showing fixes or reapply.")
        }
        else {
            [void]$parts.Add("Status: active profile")
            [void]$parts.Add("Click checks current state first; fixes or reapplies only if needed.")
        }
    }
    elseif ("$Kind" -eq "favorite") {
        [void]$parts.Add("Status: favorite shortcut")
        [void]$parts.Add("Click to apply this profile.")
    }
    else {
        [void]$parts.Add("Status: profile shortcut")
        [void]$parts.Add("Click to apply this profile.")
    }

    if ("$Kind" -eq "active" -and -not [string]::IsNullOrWhiteSpace($ActiveManualStepText)) {
        [void]$parts.Add($ActiveManualStepText)
        [void]$parts.Add("Follow the setting guidance; clicking checks status without changing manual settings.")
    }
    return ($parts -join "`n")
}

function Get-QuickPanelHeaderChipText {
    param(
        [object[]]$PanelProfiles = @(),
        [bool]$EmptyPanel = $false,
        [bool]$HasPinnedActiveProfile = $false
    )

    $visibleCount = @($PanelProfiles).Count
    if ($EmptyPanel) {
        $firstEntry = if ($visibleCount -gt 0) { $PanelProfiles[0] } else { $null }
        $firstId = ""
        if ($firstEntry) {
            if ($firstEntry -is [System.Collections.IDictionary] -and $firstEntry.Contains("Id")) {
                $firstId = "$($firstEntry["Id"])"
            }
            elseif ($firstEntry.PSObject.Properties["Id"]) {
                $firstId = "$($firstEntry.Id)"
            }
        }
        if (-not [string]::IsNullOrWhiteSpace($firstId) -and $firstId -ne "__quick_panel_empty__") {
            return "MISSING"
        }
        return "EMPTY"
    }

    if ($HasPinnedActiveProfile) {
        $extraCount = [Math]::Max(0, ($visibleCount - 1))
        if ($extraCount -gt 0) { return "ACTIVE +$extraCount" }
        return "ACTIVE"
    }

    if ($visibleCount -eq 1) { return "1 FAVORITE" }
    return "$visibleCount FAVORITES"
}

function New-QuickPanelGameMedallionBitmap {
    <#
    .SYNOPSIS
    Builds a compact game-mark medallion for quick-panel cards. The raw game
    silhouette stays visible, but the surrounding ring/glow makes the quick
    launcher feel like the tray hero and toast surfaces.
    #>
    param(
        [string]$GameGroup,
        [string]$Category = "Other",
        [System.Drawing.Color]$Color = [System.Drawing.Color]::White,
        [switch]$ActiveBadge,
        [string]$ModeBadge = "",
        [switch]$FavoriteBadge,
        [switch]$PendingApplyBadge,
        [switch]$WindowsRestartBadge,
        [switch]$VerificationBadge,
        [switch]$EmptyBadge
    )

    $mark = $null
    if ($EmptyBadge -and (Get-Command New-ActionBitmap -ErrorAction SilentlyContinue)) {
        # True empty quick-panel state is not a game/profile shortcut; keep it
        # visually distinct from the productivity profile while stale profile
        # empty states still use the profile-id game mark below.
        $mark = New-ActionBitmap -Action "QuickPanel" -Color $Color
    }
    elseif ($ActiveBadge -and (Get-Command New-ActiveGameBitmap -ErrorAction SilentlyContinue)) {
        $mark = New-ActiveGameBitmap `
            -GameGroup $GameGroup `
            -Color $Color `
            -Category $Category `
            -ModeBadge $ModeBadge `
            -FavoriteBadge ([bool]$FavoriteBadge) `
            -PendingApplyBadge ([bool]$PendingApplyBadge) `
            -WindowsRestartBadge ([bool]$WindowsRestartBadge) `
            -VerificationBadge ([bool]$VerificationBadge)
    }
    elseif ($FavoriteBadge -and (Get-Command New-FavoriteGameBitmap -ErrorAction SilentlyContinue)) {
        $mark = New-FavoriteGameBitmap `
            -GameGroup $GameGroup `
            -Color $Color `
            -Category $Category `
            -ModeBadge $ModeBadge
    }
    elseif (-not [string]::IsNullOrWhiteSpace($ModeBadge) -and (Get-Command New-GameSyncBadgeBitmap -ErrorAction SilentlyContinue)) {
        $mark = New-GameSyncBadgeBitmap `
            -GameGroup $GameGroup `
            -Color $Color `
            -Category $Category `
            -SyncMode "agnostic" `
            -ModeBadge $ModeBadge
    }
    elseif (Get-Command New-GameBitmap -ErrorAction SilentlyContinue) {
        $mark = New-GameBitmap -GameGroup $GameGroup -Color $Color -Category $Category
    }
    elseif (Get-Command New-CategoryBitmap -ErrorAction SilentlyContinue) {
        $mark = New-CategoryBitmap -Category $Category -Color $Color
    }
    if (-not $mark) { return $null }

    $bmp = New-Object System.Drawing.Bitmap(30, 30)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $g.Clear([System.Drawing.Color]::Transparent)

    $glowBrush = New-Object System.Drawing.SolidBrush -ArgumentList (
        [System.Drawing.Color]::FromArgb(50, $Color.R, $Color.G, $Color.B)
    )
    $backBrush = New-Object System.Drawing.SolidBrush -ArgumentList $script:QPPalette.Ink100
    $ringPen = New-Object System.Drawing.Pen -ArgumentList (
        [System.Drawing.Color]::FromArgb(170, $Color.R, $Color.G, $Color.B), 1.25
    )
    $arcPen = New-Object System.Drawing.Pen -ArgumentList (
        [System.Drawing.Color]::FromArgb(120, $Color.R, $Color.G, $Color.B), 1.1
    )
    $arcPen.StartCap = [System.Drawing.Drawing2D.LineCap]::Round
    $arcPen.EndCap = [System.Drawing.Drawing2D.LineCap]::Round
    $shineBrush = New-Object System.Drawing.SolidBrush -ArgumentList (
        [System.Drawing.Color]::FromArgb(70, 255, 255, 255)
    )

    try {
        $g.FillEllipse($glowBrush, 1, 1, 28, 28)
        $g.FillEllipse($backBrush, 4, 4, 22, 22)
        $g.DrawEllipse($ringPen, 4, 4, 22, 22)
        if ($ActiveBadge) {
            $g.DrawArc($arcPen, 2, 2, 26, 26, 210, 56)
            $g.DrawArc($arcPen, 2, 2, 26, 26, 330, 42)
        }
        $g.DrawImage($mark, (New-Object System.Drawing.Rectangle(7, 7, 16, 16)))
        if ($EmptyBadge) {
            $emptyBadgeBrush = New-Object System.Drawing.SolidBrush -ArgumentList (
                [System.Drawing.Color]::FromArgb(255, 110, 118, 138)
            )
            $emptyBadgePen = New-Object System.Drawing.Pen -ArgumentList (
                [System.Drawing.Color]::FromArgb(235, 228, 246, 242), 1.1
            )
            $emptyBadgePen.StartCap = [System.Drawing.Drawing2D.LineCap]::Round
            $emptyBadgePen.EndCap = [System.Drawing.Drawing2D.LineCap]::Round
            $g.FillEllipse($emptyBadgeBrush, 21, 21, 7, 7)
            $g.DrawLine($emptyBadgePen, [float]23.0, [float]24.5, [float]26.0, [float]24.5)
            $emptyBadgePen.Dispose()
            $emptyBadgeBrush.Dispose()
        }
        $g.FillEllipse($shineBrush, 8, 6, 7, 3)
    }
    finally {
        $shineBrush.Dispose()
        $arcPen.Dispose()
        $ringPen.Dispose()
        $backBrush.Dispose()
        $glowBrush.Dispose()
        $g.Dispose()
        $mark.Dispose()
    }

    return $bmp
}

function Clear-QuickPanelToolTip {
    if ($script:QuickPanelToolTip) {
        try { $script:QuickPanelToolTip.Dispose() } catch {}
        $script:QuickPanelToolTip = $null
    }
}

# ============================================================================
# PUBLIC: Show-QuickPanel
# ============================================================================

function Show-QuickPanel {
    <#
    .SYNOPSIS
    Phosphor HUD card-stack of favorite profiles, always-on-top, draggable.

    .PARAMETER Favorites    Array of profile IDs that are favorited.
    .PARAMETER Profiles     The full profiles hashtable.
    .PARAMETER ActiveProfile Currently active profile ID (or $null).
    .PARAMETER OnApply      Scriptblock to call when a card is clicked. Receives profile ID.
    #>
    param(
        [string[]]$Favorites,
        [System.Collections.Specialized.OrderedDictionary]$Profiles,
        [string]$ActiveProfile,
        [string]$ActivePendingApplyText = "",
        [string]$ActiveWindowsRestartText = "",
        [string]$ActiveVerificationText = "",
        [string]$ActiveManualStepText = "",
        [string]$EmptyMessage = "No active profile or favorites to show.",
        [string]$EmptyProfileId = "",
        [int]$AutoHideMs = 0,
        [scriptblock]$OnApply
    )

    _QP-Ensure-Fonts
    Stop-QuickPanelPulseTimer
    Stop-QuickPanelAutoHideTimer

    if ($script:QuickPanelForm -and -not $script:QuickPanelForm.IsDisposed) {
        try {
            Clear-QuickPanelGeneratedImages -Root $script:QuickPanelForm
            Clear-QuickPanelToolTip
            $script:QuickPanelForm.Hide()
            [System.Windows.Forms.Application]::DoEvents()
            $script:QuickPanelForm.Close()
            $script:QuickPanelForm.Dispose()
        } catch {
            Write-TrayLog "QuickPanel disposal error: $($_.Exception.Message)" -Level "WARN"
        }
        $script:QuickPanelForm = $null
        $script:QuickPanelVisible = $false
        $script:QuickPanelEmptyState = $false
    }

    $maxQuickPanelCards = 3
    $panelProfiles = @()
    $hasPinnedActiveProfile = (
        -not [string]::IsNullOrWhiteSpace($ActiveProfile) -and
        $Profiles -and
        $Profiles.Contains($ActiveProfile)
    )
    if ($hasPinnedActiveProfile) {
        $panelProfiles += @{ Id = $ActiveProfile; Profile = $Profiles[$ActiveProfile]; Kind = "active" }
    }
    foreach ($fav in $Favorites) {
        if ($panelProfiles.Count -ge $maxQuickPanelCards) { break }
        if ($fav -eq $ActiveProfile) { continue }
        if ($Profiles -and $Profiles.Contains($fav)) {
            $panelProfiles += @{ Id = $fav; Profile = $Profiles[$fav]; Kind = "favorite" }
        }
    }
    $emptyPanel = $false
    if ($panelProfiles.Count -eq 0) {
        $emptyPanel = $true
        $emptyText = if ([string]::IsNullOrWhiteSpace($EmptyMessage)) {
            "No active profile or favorites to show."
        }
        else {
            $EmptyMessage.Trim()
        }
        $emptyProfileId = if (-not [string]::IsNullOrWhiteSpace($EmptyProfileId)) {
            $EmptyProfileId.Trim()
        }
        else {
            "__quick_panel_empty__"
        }
        $emptyName = if ($emptyProfileId -ne "__quick_panel_empty__") {
            if (Get-Command Format-TrayUserFacingText -ErrorAction SilentlyContinue) {
                Format-TrayUserFacingText -Text $emptyProfileId
            }
            else {
                $emptyProfileId
            }
        }
        else {
            "No quick profiles"
        }
        $emptyGameGroup = if ($emptyProfileId -ne "__quick_panel_empty__") {
            Get-QuickPanelGameGroup -ProfileId $emptyProfileId -Profile $null
        }
        else {
            "productivity"
        }
        $panelProfiles += @{
            Id = $emptyProfileId
            Profile = [pscustomobject]@{
                Name = $emptyName
                Sub = $emptyText
                Cat = "Other"
                GameGroup = $emptyGameGroup
                Variant = ""
                SyncMode = ""
            }
            Kind = "empty"
            Disabled = $true
        }
    }

    # Clean, compact Windows 11 popup proportions
    $panelWidth   = 368
    $cardHeight   = if ($emptyPanel) { 68 } else { 62 }
    $cardGap      = 8
    $padX         = 14
    $padTop       = 12
    $headerHeight = 30
    $padBottom    = 14
    $panelHeight  = $padTop + $headerHeight + ($panelProfiles.Count * ($cardHeight + $cardGap)) - $cardGap + $padBottom

    $surfaceBg   = [System.Drawing.Color]::FromArgb(255, 11, 22, 27)
    $cardBgNorm  = [System.Drawing.Color]::FromArgb(255, 16, 32, 39)
    $cardBgAct   = [System.Drawing.Color]::FromArgb(255, 19, 39, 48)
    $cardBgHover = [System.Drawing.Color]::FromArgb(255, 25, 50, 61)
    $textPrimary = [System.Drawing.Color]::FromArgb(255, 236, 245, 243)
    $textMuted   = [System.Drawing.Color]::FromArgb(255, 146, 173, 174)
    $textSubtle  = [System.Drawing.Color]::FromArgb(255, 118, 148, 150)

    $form = New-Object System.Windows.Forms.Form
    $form.Text             = ""
    $form.FormBorderStyle  = [System.Windows.Forms.FormBorderStyle]::None
    $form.BackColor        = $surfaceBg
    $form.Size             = New-Object System.Drawing.Size($panelWidth, $panelHeight)
    $form.StartPosition    = [System.Windows.Forms.FormStartPosition]::Manual
    $form.TopMost          = $true
    $form.ShowInTaskbar    = $false
    $form.Opacity          = 0
    Enable-QuickPanelDoubleBuffer -Control $form

    Clear-QuickPanelToolTip
    $toolTip = New-Object System.Windows.Forms.ToolTip
    $toolTip.AutoPopDelay = 12000
    $toolTip.InitialDelay = 350
    $toolTip.ReshowDelay = 120
    $toolTip.ShowAlways = $true
    $script:QuickPanelToolTip = $toolTip
    $form.Add_Disposed({ Clear-QuickPanelToolTip })

    $screen = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
    $form.Location = New-Object System.Drawing.Point(
        ($screen.Right - $panelWidth - 16),
        ($screen.Bottom - $panelHeight - 16)
    )

    # Drag support
    $script:QP_Dragging  = $false
    $script:QP_DragStart = [System.Drawing.Point]::Empty
    $form.Add_MouseDown({
        param($s, $e)
        if ($e.Button -eq [System.Windows.Forms.MouseButtons]::Left) {
            $script:QP_Dragging  = $true
            $script:QP_DragStart = $e.Location
        }
    })
    $form.Add_MouseMove({
        param($s, $e)
        if ($script:QP_Dragging) {
            $newX = $s.Location.X + $e.X - $script:QP_DragStart.X
            $newY = $s.Location.Y + $e.Y - $script:QP_DragStart.Y
            $screen = [System.Windows.Forms.Screen]::FromControl($s).WorkingArea
            $newX = [Math]::Max($screen.Left, [Math]::Min($newX, $screen.Right - $s.Width))
            $newY = [Math]::Max($screen.Top, [Math]::Min($newY, $screen.Bottom - $s.Height))
            $s.Location = New-Object System.Drawing.Point($newX, $newY)
        }
    })
    $form.Add_MouseUp({ $script:QP_Dragging = $false })

    # Clean, calm dark card surface with a subtle 1px border (no neon rails/brackets/sweeps).
    $capW = $panelWidth
    $capH = $panelHeight
    $capSurfaceBg = $surfaceBg
    $form.Add_Paint({
        param($s, $e)
        $g = $e.Graphics
        $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
        $baseBrush = New-Object System.Drawing.SolidBrush -ArgumentList $capSurfaceBg
        $g.FillRectangle($baseBrush, 0, 0, $capW, $capH)
        $baseBrush.Dispose()

        $borderPen = New-Object System.Drawing.Pen -ArgumentList ([System.Drawing.Color]::FromArgb(34, 255, 255, 255), 1)
        $g.DrawRectangle($borderPen, 0, 0, ($capW - 1), ($capH - 1))
        $borderPen.Dispose()
    }.GetNewClosure())

    # Calm human-readable header title
    $headerTitleText = if ($emptyPanel) {
        $firstEmptyId = if ($panelProfiles.Count -gt 0) { "$($panelProfiles[0].Id)" } else { "__quick_panel_empty__" }
        if ($firstEmptyId -eq "__quick_panel_empty__") { "Quick Profiles" } else { "Saved Profile Missing" }
    }
    elseif ($hasPinnedActiveProfile -and $panelProfiles.Count -eq 1) {
        "Active Profile"
    }
    elseif ($hasPinnedActiveProfile) {
        "Quick Profiles"
    }
    else {
        "Favorite Profiles"
    }

    $headerLabel = New-Object System.Windows.Forms.Label
    $headerLabel.Text      = $headerTitleText
    $headerLabel.Font      = $script:QPFont_Eyebrow
    $headerLabel.ForeColor = $textMuted
    $headerLabel.BackColor = $surfaceBg
    $headerLabel.Location  = New-Object System.Drawing.Point($padX, $padTop)
    $headerLabel.Size      = New-Object System.Drawing.Size(($panelWidth - $padX * 2 - 32), 18)
    $headerLabel.TextAlign = [System.Drawing.ContentAlignment]::MiddleLeft
    $form.Controls.Add($headerLabel)

    # Minimal vector close button (subtle gray X, quiet hover fill - no neon circle)
    $closeBtn = New-Object System.Windows.Forms.Panel
    $closeBtn.Location  = New-Object System.Drawing.Point(($panelWidth - $padX - 22), ($padTop - 2))
    $closeBtn.Size      = New-Object System.Drawing.Size(22, 22)
    $closeBtn.BackColor = $surfaceBg
    $closeBtn.Cursor    = [System.Windows.Forms.Cursors]::Hand
    $closeBtn.Tag       = @{ Hovered = $false }
    Enable-QuickPanelDoubleBuffer -Control $closeBtn
    $capCloseTextMuted = $textSubtle
    $capCloseTextHover = $textPrimary
    $capCloseHoverBg   = [System.Drawing.Color]::FromArgb(255, 26, 46, 54)
    $closeBtn.Add_Paint({
        param($s, $e)
        $g = $e.Graphics
        $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
        $isHover = ($s.Tag -and $s.Tag.Hovered)
        if ($isHover) {
            $bgPath = New-QuickPanelRoundedPath -X 1 -Y 1 -Width ($s.Width - 2) -Height ($s.Height - 2) -Radius 5
            $bgBrush = New-Object System.Drawing.SolidBrush -ArgumentList $capCloseHoverBg
            $g.FillPath($bgBrush, $bgPath)
            $bgBrush.Dispose()
            $bgPath.Dispose()
        }
        $xColor = if ($isHover) { $capCloseTextHover } else { $capCloseTextMuted }
        $pen = New-Object System.Drawing.Pen -ArgumentList ($xColor, 1.5)
        $pen.StartCap = [System.Drawing.Drawing2D.LineCap]::Round
        $pen.EndCap   = [System.Drawing.Drawing2D.LineCap]::Round
        $g.DrawLine($pen, 7, 7, ($s.Width - 8), ($s.Height - 8))
        $g.DrawLine($pen, ($s.Width - 8), 7, 7, ($s.Height - 8))
        $pen.Dispose()
    }.GetNewClosure())
    $closeBtn.Add_MouseEnter({
        if ($this.Tag) { $this.Tag.Hovered = $true }
        $this.Invalidate()
    })
    $closeBtn.Add_MouseLeave({
        if ($this.Tag) { $this.Tag.Hovered = $false }
        $this.Invalidate()
    })
    $closeBtn.Add_Click({ Close-QuickPanel })
    $toolTip.SetToolTip($closeBtn, "Close")
    $form.Controls.Add($closeBtn)

    # Profile cards
    $y = $padTop + $headerHeight
    $script:QuickPanelPulseTargets = New-Object System.Collections.ArrayList
    foreach ($entry in $panelProfiles) {
        $catName = $entry.Profile.Cat
        $catColor = if (Get-Command Get-CategoryColor -ErrorAction SilentlyContinue) {
            Get-CategoryColor -Category $catName -Fallback $script:QPPalette.Lagoon
        } else { $script:QPPalette.Lagoon }
        $isActive = ($entry.Id -eq $ActiveProfile)
        $isDisabled = if ($entry.ContainsKey("Disabled")) { [bool]$entry.Disabled } else { $false }
        $gameGroup = Get-QuickPanelGameGroup -ProfileId $entry.Id -Profile $entry.Profile
        $gameColor = if (Get-Command Get-GameAccentColor -ErrorAction SilentlyContinue) {
            Get-GameAccentColor -GameGroup $gameGroup -FallbackColor $catColor
        } else { $catColor }
        $variant = if ($entry.Profile -and $entry.Profile.Variant) {
            Format-QuickPanelDisplayCopy -Text "$($entry.Profile.Variant)"
        } else { "" }
        $groupName = if ($entry.Profile -and $entry.Profile.GroupName) {
            Format-QuickPanelDisplayCopy -Text "$($entry.Profile.GroupName)"
        } else { "" }

        $pendingApplyBadge = ($isActive -and -not [string]::IsNullOrWhiteSpace($ActivePendingApplyText))
        $windowsRestartBadge = ($isActive -and -not [string]::IsNullOrWhiteSpace($ActiveWindowsRestartText))
        $verificationBadge = (
            $isActive -and
            -not $pendingApplyBadge -and
            -not $windowsRestartBadge -and
            -not [string]::IsNullOrWhiteSpace($ActiveVerificationText)
        )
        $manualBadge = (
            $isActive -and
            -not $pendingApplyBadge -and
            -not $windowsRestartBadge -and
            -not $verificationBadge -and
            -not [string]::IsNullOrWhiteSpace($ActiveManualStepText)
        )
        $emptyBadge = ("$($entry.Kind)" -eq "empty" -and "$($entry.Id)" -eq "__quick_panel_empty__")

        # Single crisp human-readable status pill (zero duplicate badges)
        $pillText = ""
        $pillFill = [System.Drawing.Color]::FromArgb(255, 22, 46, 54)
        $pillFg   = $textMuted
        $pillDot  = $null
        if ($isActive) {
            if ($windowsRestartBadge) {
                $pillText = "Restart PC"
                $pillFill = [System.Drawing.Color]::FromArgb(255, 62, 34, 22)
                $pillFg   = [System.Drawing.Color]::FromArgb(255, 253, 186, 116)
            }
            elseif ($pendingApplyBadge) {
                $pillText = "Fix needed"
                $pillFill = [System.Drawing.Color]::FromArgb(255, 58, 44, 18)
                $pillFg   = [System.Drawing.Color]::FromArgb(255, 252, 211, 77)
            }
            elseif ($verificationBadge) {
                $pillText = "Checking"
                $pillFill = [System.Drawing.Color]::FromArgb(255, 20, 44, 66)
                $pillFg   = [System.Drawing.Color]::FromArgb(255, 147, 197, 253)
            }
            elseif ($manualBadge) {
                $pillText = "Action"
                $pillFill = [System.Drawing.Color]::FromArgb(255, 58, 44, 18)
                $pillFg   = [System.Drawing.Color]::FromArgb(255, 252, 211, 77)
            }
            else {
                $pillText = "Active"
                $pillFill = [System.Drawing.Color]::FromArgb(255, 18, 56, 48)
                $pillFg   = [System.Drawing.Color]::FromArgb(255, 167, 243, 208)
                $pillDot  = [System.Drawing.Color]::FromArgb(255, 52, 211, 153)
            }
        }
        elseif ("$($entry.Kind)" -eq "empty") {
            $pillText = if ($emptyBadge) { "Empty" } else { "Missing" }
            $pillFill = [System.Drawing.Color]::FromArgb(255, 28, 42, 48)
            $pillFg   = $textSubtle
        }
        else {
            $pillText = "Apply"
            $pillFill = [System.Drawing.Color]::FromArgb(255, 22, 46, 54)
            $pillFg   = $textMuted
        }

        $tooltipText = Get-QuickPanelCardTooltipText `
            -Profile $entry.Profile `
            -Kind $entry.Kind `
            -ProfileId $entry.Id `
            -Disabled $isDisabled `
            -ActivePendingApplyText $ActivePendingApplyText `
            -ActiveWindowsRestartText $ActiveWindowsRestartText `
            -ActiveVerificationText $ActiveVerificationText `
            -ActiveManualStepText $ActiveManualStepText

        $card = New-Object System.Windows.Forms.Panel
        $card.Tag      = $entry.Id
        $card.Location = New-Object System.Drawing.Point($padX, $y)
        $card.Size     = New-Object System.Drawing.Size(($panelWidth - $padX * 2), $cardHeight)
        $card.Cursor   = if ($isDisabled) { [System.Windows.Forms.Cursors]::Default } else { [System.Windows.Forms.Cursors]::Hand }
        $cardBaseColor = if ($isActive) { $cardBgAct } else { $cardBgNorm }
        $card.BackColor = $surfaceBg
        Enable-QuickPanelDoubleBuffer -Control $card

        $pillWidth = if ($pillText.Length -ge 8) { 78 } elseif ($pillDot) { 64 } else { 58 }
        $cardState = @{ Hovered = $false }
        $capCardState   = $cardState
        $capCardBase    = $cardBaseColor
        $capCardHover   = $cardBgHover
        $capCardActive  = $isActive
        $capCardAccent  = $gameColor
        $capPillText    = $pillText
        $capPillFill    = $pillFill
        $capPillFg      = $pillFg
        $capPillDot     = $pillDot
        $capPillW       = $pillWidth
        $capPillFont    = $script:QPFont_Pill

        $card.Add_Paint({
            param($s, $e)
            $g = $e.Graphics
            $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
            $g.TextRenderingHint = [System.Drawing.Text.TextRenderingHint]::ClearTypeGridFit

            $fillColor = if ($capCardState.Hovered) { $capCardHover } else { $capCardBase }
            $cardPath = New-QuickPanelRoundedPath -X 0.5 -Y 0.5 -Width ($s.Width - 1.0) -Height ($s.Height - 1.0) -Radius 8.0
            $fillBrush = New-Object System.Drawing.SolidBrush -ArgumentList $fillColor
            $g.FillPath($fillBrush, $cardPath)
            $fillBrush.Dispose()

            $borderColor = if ($capCardActive) {
                [System.Drawing.Color]::FromArgb(115, $capCardAccent.R, $capCardAccent.G, $capCardAccent.B)
            }
            elseif ($capCardState.Hovered) {
                [System.Drawing.Color]::FromArgb(60, 255, 255, 255)
            }
            else {
                [System.Drawing.Color]::FromArgb(24, 255, 255, 255)
            }
            $borderPen = New-Object System.Drawing.Pen -ArgumentList ($borderColor, 1.0)
            $g.DrawPath($borderPen, $cardPath)
            $borderPen.Dispose()
            $cardPath.Dispose()

            # Single clean rounded status pill on the right, vertically centered
            if (-not [string]::IsNullOrWhiteSpace($capPillText)) {
                $pillH = 22
                $pillX = $s.Width - $capPillW - 12
                $pillY = [int](($s.Height - $pillH) / 2)
                $pillPath = New-QuickPanelRoundedPath -X $pillX -Y $pillY -Width $capPillW -Height $pillH -Radius 11.0
                $pillBrush = New-Object System.Drawing.SolidBrush -ArgumentList $capPillFill
                $g.FillPath($pillBrush, $pillPath)
                $pillBrush.Dispose()
                $pillPath.Dispose()

                $textLeft = [float]$pillX
                $textW = [float]$capPillW
                if ($capPillDot) {
                    $dotBrush = New-Object System.Drawing.SolidBrush -ArgumentList $capPillDot
                    $g.FillEllipse($dotBrush, ($pillX + 9), ($pillY + 8), 6, 6)
                    $dotBrush.Dispose()
                    $textLeft = [float]($pillX + 14)
                    $textW = [float]($capPillW - 16)
                }

                $fgBrush = New-Object System.Drawing.SolidBrush -ArgumentList $capPillFg
                $fmt = New-Object System.Drawing.StringFormat
                $fmt.Alignment = [System.Drawing.StringAlignment]::Center
                $fmt.LineAlignment = [System.Drawing.StringAlignment]::Center
                $fmt.FormatFlags = [System.Drawing.StringFormatFlags]::NoWrap
                $g.DrawString($capPillText, $capPillFont, $fgBrush, (New-Object System.Drawing.RectangleF($textLeft, [float]$pillY, $textW, [float]$pillH)), $fmt)
                $fmt.Dispose()
                $fgBrush.Dispose()
            }
        }.GetNewClosure())

        # Crisp 38x38 game artwork (real logo first, clean fallback mark second)
        $iconBox = New-Object System.Windows.Forms.PictureBox
        $iconBox.Location = New-Object System.Drawing.Point(12, [int](($cardHeight - 38) / 2))
        $iconBox.Size = New-Object System.Drawing.Size(38, 38)
        $iconBox.SizeMode = [System.Windows.Forms.PictureBoxSizeMode]::Zoom
        $iconBox.BackColor = $cardBaseColor
        $iconBox.Cursor = if ($isDisabled) { [System.Windows.Forms.Cursors]::Default } else { [System.Windows.Forms.Cursors]::Hand }
        $iconBox.Image = New-QuickPanelCardArtwork `
            -GameGroup $gameGroup `
            -Color $gameColor `
            -Category $catName `
            -EmptyBadge:$emptyBadge
        $card.Controls.Add($iconBox)

        # Human-friendly two-line hierarchy:
        # Line 1: Game name (or profile display name when no group/variant split exists)
        # Line 2: Variant / mode (e.g. "Streaming G-SYNC (HDR)") or manual action note
        $displayTitle = if (-not [string]::IsNullOrWhiteSpace($groupName) -and -not [string]::IsNullOrWhiteSpace($variant)) {
            $groupName
        }
        elseif ($entry.Profile -and -not [string]::IsNullOrWhiteSpace("$($entry.Profile.Name)")) {
            Format-QuickPanelDisplayCopy -Text "$($entry.Profile.Name)"
        }
        elseif ($entry.Id) {
            Format-QuickPanelUserFacingText -Text "$($entry.Id)"
        }
        else {
            "Quick profile"
        }

        $displaySub = if ($isActive -and -not [string]::IsNullOrWhiteSpace($ActiveManualStepText)) {
            $ActiveManualStepText
        }
        elseif (-not [string]::IsNullOrWhiteSpace($groupName) -and -not [string]::IsNullOrWhiteSpace($variant)) {
            $variant
        }
        elseif ($entry.Profile -and -not [string]::IsNullOrWhiteSpace("$($entry.Profile.Sub)")) {
            Format-QuickPanelDisplayCopy -Text "$($entry.Profile.Sub)"
        }
        elseif ($entry.Profile -and -not [string]::IsNullOrWhiteSpace("$($entry.Profile.Cat)")) {
            Format-QuickPanelDisplayCopy -Text "$($entry.Profile.Cat)"
        }
        else {
            ""
        }

        $textAreaWidth = $card.Width - 60 - $pillWidth - 20

        $nameLabel = New-Object System.Windows.Forms.Label
        $nameLabel.Text      = $displayTitle
        $nameLabel.Location  = New-Object System.Drawing.Point(60, 12)
        $nameLabel.Size      = New-Object System.Drawing.Size($textAreaWidth, 20)
        $nameLabel.ForeColor = $textPrimary
        $nameLabel.Font      = $script:QPFont_Title
        $nameLabel.BackColor = $cardBaseColor
        $nameLabel.Cursor    = if ($isDisabled) { [System.Windows.Forms.Cursors]::Default } else { [System.Windows.Forms.Cursors]::Hand }
        $nameLabel.AutoEllipsis = $true
        $card.Controls.Add($nameLabel)

        $subLabel = New-Object System.Windows.Forms.Label
        $subLabel.Text      = $displaySub
        $subLabel.Location  = New-Object System.Drawing.Point(60, 34)
        $subLabel.Size      = if ($isDisabled) {
            New-Object System.Drawing.Size($textAreaWidth, 28)
        }
        else {
            New-Object System.Drawing.Size($textAreaWidth, 18)
        }
        $subLabel.ForeColor = $textMuted
        $subLabel.Font      = $script:QPFont_Sub
        $subLabel.BackColor = $cardBaseColor
        $subLabel.Cursor    = if ($isDisabled) { [System.Windows.Forms.Cursors]::Default } else { [System.Windows.Forms.Cursors]::Hand }
        $subLabel.AutoEllipsis = $true
        $card.Controls.Add($subLabel)

        $toolTip.SetToolTip($card, $tooltipText)
        $toolTip.SetToolTip($iconBox, $tooltipText)
        $toolTip.SetToolTip($nameLabel, $tooltipText)
        $toolTip.SetToolTip($subLabel, $tooltipText)

        # Clean hover lift (no layout shift, matching label/icon backgrounds)
        $capCard = $card
        $capIcon = $iconBox
        $capName = $nameLabel
        $capSub  = $subLabel
        $hoverIn = {
            $capCardState.Hovered = $true
            $capIcon.BackColor = $capCardHover
            $capName.BackColor = $capCardHover
            $capSub.BackColor  = $capCardHover
            $capCard.Invalidate()
        }.GetNewClosure()
        $hoverOut = {
            $capCardState.Hovered = $false
            $capIcon.BackColor = $capCardBase
            $capName.BackColor = $capCardBase
            $capSub.BackColor  = $capCardBase
            $capCard.Invalidate()
        }.GetNewClosure()
        if (-not $isDisabled) {
            $card.Add_MouseEnter($hoverIn); $card.Add_MouseLeave($hoverOut)
            $nameLabel.Add_MouseEnter($hoverIn); $nameLabel.Add_MouseLeave($hoverOut)
            $subLabel.Add_MouseEnter($hoverIn);  $subLabel.Add_MouseLeave($hoverOut)
            $iconBox.Add_MouseEnter($hoverIn);   $iconBox.Add_MouseLeave($hoverOut)
        }

        # Click handlers (apply profile)
        if (-not $isDisabled) {
            $capId = $entry.Id
            $click = { if ($OnApply) { & $OnApply $capId } }.GetNewClosure()
            $card.Add_Click($click)
            $nameLabel.Add_Click($click)
            $subLabel.Add_Click($click)
            $iconBox.Add_Click($click)
        }

        $form.Controls.Add($card)
        $y += $cardHeight + $cardGap
    }

    $script:QuickPanelForm    = $form
    $script:QuickPanelVisible = $true
    # Every rebuild records the status actually displayed, including explicit
    # reopen while verification is running. Completion can then clear CHECK.
    $script:QuickPanelVerificationRenderKey = @("$ActiveProfile", "$ActivePendingApplyText", "$ActiveWindowsRestartText", "$ActiveVerificationText", "$ActiveManualStepText") | ConvertTo-Json -Compress
    $script:QuickPanelEmptyState = $emptyPanel
    $form.Show()

    # DWM Windows 11 rounded corners + dark mode + subtle muted border (no neon glow)
    try {
        if ("DwmHelper" -as [type]) {
            Apply-DwmWindowEffects -Form $form -CornerStyle 2 -BorderColorRGB @(38, 60, 68)
        }
    } catch {}

    # Fade-in (cubic-out feels lighter than linear)
    # The Tick scriptblock runs in the message-loop scope, not this function's
    # scope, so function locals ($qpFade/$captured) resolved to $null inside it:
    # the timer could never stop itself, the panel sat at Opacity 0 forever, and
    # the tick failed ~70x/s for the life of the tray. Use $this (the timer) and
    # Tag (the form) exactly like the toast timers in ABSO-Notifications.ps1.
    Stop-QuickPanelFadeTimer
    $qpFade = New-Object System.Windows.Forms.Timer
    $qpFade.Interval = 14
    $qpFade.Tag = $form
    $qpFade.Add_Tick({
        try {
            $f = $this.Tag
            if ($f -and -not $f.IsDisposed) {
                $op = $f.Opacity + 0.12
                if ($op -ge 0.97) {
                    $f.Opacity = 0.97
                    $this.Stop(); $this.Dispose()
                    if ([object]::ReferenceEquals($script:QuickPanelFadeTimer, $this)) { $script:QuickPanelFadeTimer = $null }
                } else {
                    $f.Opacity = $op
                }
            } else { $this.Stop(); $this.Dispose() }
        } catch { try { $this.Stop(); $this.Dispose() } catch {} }
    })
    $script:QuickPanelFadeTimer = $qpFade
    $qpFade.Start()

    if ($script:QuickPanelPulseTargets -and $script:QuickPanelPulseTargets.Count -gt 0) {
        $pulseTimer = New-Object System.Windows.Forms.Timer
        $pulseTimer.Interval = 80
        $pulseTimer.Add_Tick({
            try {
                # No point driving GDI+ repaints while the panel cannot be seen or a game is active.
                $pf = $script:QuickPanelForm
                if (-not $pf -or $pf.IsDisposed -or -not $pf.Visible -or $pf.Opacity -le 0 -or $script:IconState -eq "Gaming") { return }
                $script:QuickPanelPulseFrame = ($script:QuickPanelPulseFrame + 1) % 60
                foreach ($target in @($script:QuickPanelPulseTargets)) {
                    if ($target -and -not $target.IsDisposed) {
                        $target.Invalidate()
                    }
                }
            }
            catch {
                Stop-QuickPanelPulseTimer
            }
        })
        $script:QuickPanelPulseTimer = $pulseTimer
        $pulseTimer.Start()
    }

    if ($AutoHideMs -gt 0) {
        $script:QuickPanelAutoHideDeadline = [DateTime]::UtcNow.AddMilliseconds($AutoHideMs)
        $autoHideTimer = New-Object System.Windows.Forms.Timer
        $autoHideTimer.Interval = [Math]::Max(50, $AutoHideMs)
        $autoHideTimer.Tag = $form
        $autoHideTimer.Add_Tick({
            param($sender, $e)
            try {
                $f = $sender.Tag
                if (-not $f -or $f.IsDisposed -or -not [object]::ReferenceEquals($script:QuickPanelForm, $f)) {
                    $sender.Stop()
                    $sender.Dispose()
                    if ([object]::ReferenceEquals($script:QuickPanelAutoHideTimer, $sender)) {
                        $script:QuickPanelAutoHideTimer = $null
                    }
                    return
                }
                if ($script:QP_Dragging -or $f.Bounds.Contains([System.Windows.Forms.Cursor]::Position)) {
                    $sender.Interval = 1500
                    $script:QuickPanelAutoHideDeadline = [DateTime]::UtcNow.AddMilliseconds(1500)
                    return
                }
                $sender.Stop()
                $sender.Dispose()
                if ([object]::ReferenceEquals($script:QuickPanelAutoHideTimer, $sender)) {
                    $script:QuickPanelAutoHideTimer = $null
                }
                $script:QuickPanelAutoHideDeadline = $null
                Close-QuickPanel
                if (Get-Command Update-MenuState -ErrorAction SilentlyContinue) {
                    try { Update-MenuState } catch {}
                }
                if (Get-Command Write-TrayLog -ErrorAction SilentlyContinue) {
                    try { Write-TrayLog "QuickPanel auto-hidden after timeout" } catch {}
                }
            }
            catch {
                try { $sender.Stop(); $sender.Dispose() } catch {}
                if ([object]::ReferenceEquals($script:QuickPanelAutoHideTimer, $sender)) {
                    $script:QuickPanelAutoHideTimer = $null
                }
            }
        })
        $script:QuickPanelAutoHideTimer = $autoHideTimer
        $autoHideTimer.Start()
    }
}

function Close-QuickPanel {
    <#
    .SYNOPSIS
    Closes the quick panel if it's open.
    #>
    Stop-QuickPanelAutoHideTimer
    Stop-QuickPanelPulseTimer
    Stop-QuickPanelFadeTimer
    if ($script:QuickPanelForm -and -not $script:QuickPanelForm.IsDisposed) {
        try {
            Clear-QuickPanelGeneratedImages -Root $script:QuickPanelForm
            Clear-QuickPanelToolTip
            $script:QuickPanelForm.Hide()
            [System.Windows.Forms.Application]::DoEvents()
            $script:QuickPanelForm.Close()
            $script:QuickPanelForm.Dispose()
        } catch {
            Write-TrayLog "QuickPanel Close disposal error: $($_.Exception.Message)" -Level "WARN"
        }
        $script:QuickPanelForm = $null
    }
    $script:QuickPanelVisible = $false
    $script:QuickPanelEmptyState = $false
}

function Update-QuickPanel {
    <#
    .SYNOPSIS
    Refreshes the quick panel with current state. Call after profile changes.
    #>
    param(
        [string[]]$Favorites,
        [System.Collections.Specialized.OrderedDictionary]$Profiles,
        [string]$ActiveProfile,
        [string]$ActivePendingApplyText = "",
        [string]$ActiveWindowsRestartText = "",
        [string]$ActiveVerificationText = "",
        [string]$ActiveManualStepText = "",
        [string]$EmptyMessage = "No active profile or favorites to show.",
        [string]$EmptyProfileId = "",
        [scriptblock]$OnApply
    )
    if ($script:QuickPanelVisible) {
        $remainingAutoHideMs = 0
        if ($script:QuickPanelAutoHideDeadline) {
            $leftMs = [int](($script:QuickPanelAutoHideDeadline - [DateTime]::UtcNow).TotalMilliseconds)
            $remainingAutoHideMs = [Math]::Max(250, $leftMs)
        }
        Show-QuickPanel -Favorites $Favorites -Profiles $Profiles -ActiveProfile $ActiveProfile -ActivePendingApplyText $ActivePendingApplyText -ActiveWindowsRestartText $ActiveWindowsRestartText -ActiveVerificationText $ActiveVerificationText -ActiveManualStepText $ActiveManualStepText -EmptyMessage $EmptyMessage -EmptyProfileId $EmptyProfileId -AutoHideMs $remainingAutoHideMs -OnApply $OnApply
    }
}

# ============================================================================
# RECENT PROFILES ON HOVER
# ============================================================================
# Resting the pointer on the tray icon opens a small window with the last five
# profiles used. It is a ToolStripDropDown because that never takes focus, so
# the taskbar's hidden-icons flyout stays open under it.

$script:RecentHoverDropDown = $null
$script:RecentHoverRows = @()
$script:RecentHoverIndex = -1
$script:RecentHoverIconPoint = [System.Drawing.Point]::Empty
$script:RecentHoverOutsideTicks = 0
$script:RecentHoverTimer = $null
$script:RecentHoverTooltip = $null
$script:RecentHoverRowHeight = 50
$script:RecentHoverHeaderHeight = 32

function Get-RecentHoverProfileIds {
    <#
    .SYNOPSIS
    The last five different profiles used, newest first, that still exist.
    #>
    $ids = @()
    foreach ($entry in @($script:TrayConfig.recentProfiles)) {
        $id = "$($entry.id)"
        if (-not $id -or $ids -contains $id -or -not $script:Profiles.Contains($id)) { continue }
        $ids += $id
        if ($ids.Count -ge 5) { break }
    }
    return $ids
}

function Get-RecentHoverRowIndex {
    param([int]$Y)
    $index = [int][Math]::Floor(($Y - $script:RecentHoverHeaderHeight) / $script:RecentHoverRowHeight)
    if ($index -lt 0 -or $index -ge @($script:RecentHoverRows).Count) { return -1 }
    return $index
}

function Close-RecentHover {
    if ($script:RecentHoverTimer) {
        $script:RecentHoverTimer.Stop()
    }
    if ($script:RecentHoverDropDown) {
        $dropDown = $script:RecentHoverDropDown
        $script:RecentHoverDropDown = $null
        $dropDown.Close()
        $dropDown.Dispose()
        foreach ($row in @($script:RecentHoverRows)) { $row.Image.Dispose() }
        $script:RecentHoverRows = @()
        # Put the icon's own tooltip back unless a newer status replaced it.
        if ($script:notifyIcon -and -not $script:notifyIcon.Text) {
            $script:notifyIcon.Text = "$($script:RecentHoverTooltip)"
        }
    }
}

function Show-RecentHover {
    param([System.Drawing.Point]$Anchor)

    Close-RecentHover
    $ids = @(Get-RecentHoverProfileIds)
    if ($ids.Count -eq 0) { return }
    _QP-Ensure-Fonts

    $script:RecentHoverRows = @(foreach ($id in $ids) {
        $entry = $script:Profiles[$id]
        $group = Get-QuickPanelGameGroup -ProfileId $id -Profile $entry
        $color = Get-GameAccentColor -GameGroup $group -FallbackColor (Get-CategoryColor -Category $entry.Cat -Fallback $script:QPPalette.Lagoon)
        $split = $entry.GroupName -and $entry.Variant
        @{
            Id     = $id
            Title  = Format-QuickPanelDisplayCopy -Text $(if ($split) { "$($entry.GroupName)" } else { "$($entry.Name)" })
            Sub    = Format-QuickPanelDisplayCopy -Text $(if ($split) { "$($entry.Variant)" } else { "$($entry.Sub)" })
            Active = ($id -eq $script:activeProfile)
            Image  = New-QuickPanelCardArtwork -GameGroup $group -Color $color -Category $entry.Cat
        }
    })
    $script:RecentHoverIndex = -1

    $panel = New-Object System.Windows.Forms.Panel
    $panel.Size = New-Object System.Drawing.Size(300, ($script:RecentHoverHeaderHeight + $ids.Count * $script:RecentHoverRowHeight + 6))
    $panel.BackColor = [System.Drawing.Color]::FromArgb(255, 11, 22, 27)
    Enable-QuickPanelDoubleBuffer -Control $panel

    $panel.Add_Paint({
        param($s, $e)
        $g = $e.Graphics
        $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
        $primary = [System.Drawing.Color]::FromArgb(255, 236, 245, 243)
        $muted = [System.Drawing.Color]::FromArgb(255, 146, 173, 174)
        $flags = [System.Windows.Forms.TextFormatFlags]"Left, VerticalCenter, EndEllipsis, NoPrefix, SingleLine"
        [System.Windows.Forms.TextRenderer]::DrawText($g, "Recent Profiles", $script:QPFont_Eyebrow, (New-Object System.Drawing.Rectangle(12, 6, 276, 22)), $muted, $flags)
        for ($i = 0; $i -lt @($script:RecentHoverRows).Count; $i++) {
            $row = $script:RecentHoverRows[$i]
            $top = $script:RecentHoverHeaderHeight + $i * $script:RecentHoverRowHeight
            if ($i -eq $script:RecentHoverIndex -and -not $row.Active) {
                $path = New-QuickPanelRoundedPath -X 6 -Y ($top + 1) -Width ($s.Width - 12) -Height ($script:RecentHoverRowHeight - 2) -Radius 8
                $brush = New-Object System.Drawing.SolidBrush -ArgumentList ([System.Drawing.Color]::FromArgb(255, 25, 50, 61))
                $g.FillPath($brush, $path)
                $brush.Dispose()
                $path.Dispose()
            }
            $g.DrawImage($row.Image, 12, ($top + 6), 38, 38)
            $textWidth = if ($row.Active) { 172 } else { 228 }
            [System.Windows.Forms.TextRenderer]::DrawText($g, $row.Title, $script:QPFont_Title, (New-Object System.Drawing.Rectangle(58, ($top + 5), $textWidth, 21)), $primary, $flags)
            [System.Windows.Forms.TextRenderer]::DrawText($g, $row.Sub, $script:QPFont_Sub, (New-Object System.Drawing.Rectangle(58, ($top + 26), $textWidth, 17)), $muted, $flags)
            if ($row.Active) {
                [System.Windows.Forms.TextRenderer]::DrawText($g, "Active", $script:QPFont_Pill, (New-Object System.Drawing.Rectangle(234, $top, 54, $script:RecentHoverRowHeight)), [System.Drawing.Color]::FromArgb(255, 167, 243, 208), [System.Windows.Forms.TextFormatFlags]"Right, VerticalCenter, SingleLine")
            }
        }
    })
    $panel.Add_MouseMove({
        param($s, $e)
        $index = Get-RecentHoverRowIndex -Y $e.Y
        if ($index -ne $script:RecentHoverIndex) {
            $script:RecentHoverIndex = $index
            # The active profile is a label: clicking it would start a full check.
            $s.Cursor = if ($index -ge 0 -and -not $script:RecentHoverRows[$index].Active) { [System.Windows.Forms.Cursors]::Hand } else { [System.Windows.Forms.Cursors]::Default }
            $s.Invalidate()
        }
    })
    $panel.Add_MouseLeave({
        $script:RecentHoverIndex = -1
        $this.Invalidate()
    })
    $panel.Add_MouseClick({
        param($s, $e)
        $index = Get-RecentHoverRowIndex -Y $e.Y
        if ($e.Button -ne [System.Windows.Forms.MouseButtons]::Left -or $index -lt 0 -or $script:RecentHoverRows[$index].Active) { return }
        $script:RecentHoverPendingId = $script:RecentHoverRows[$index].Id
        # Apply after this click has returned: closing disposes this control.
        [void]$script:notifyIcon.ContextMenuStrip.BeginInvoke([System.Windows.Forms.MethodInvoker]{
            Close-RecentHover
            Apply-Profile $script:RecentHoverPendingId
        })
    })

    $hostItem = New-Object System.Windows.Forms.ToolStripControlHost($panel)
    $hostItem.Margin = [System.Windows.Forms.Padding]::Empty
    $hostItem.Padding = [System.Windows.Forms.Padding]::Empty
    $hostItem.AutoSize = $false
    $hostItem.Size = $panel.Size
    $dropDown = New-Object System.Windows.Forms.ToolStripDropDown
    $dropDown.AutoClose = $false
    $dropDown.Padding = New-Object System.Windows.Forms.Padding(1)
    $dropDown.BackColor = [System.Drawing.Color]::FromArgb(255, 38, 60, 68)
    [void]$dropDown.Items.Add($hostItem)

    $area = [System.Windows.Forms.Screen]::FromPoint($Anchor).WorkingArea
    $size = $dropDown.PreferredSize
    $x = [Math]::Max($area.Left + 8, [Math]::Min($Anchor.X - [int]($size.Width / 2), $area.Right - $size.Width - 8))
    $y = [Math]::Max($area.Top + 8, [Math]::Min($Anchor.Y - 22, $area.Bottom) - $size.Height - 6)

    $script:RecentHoverDropDown = $dropDown
    $script:RecentHoverIconPoint = $Anchor
    $script:RecentHoverOutsideTicks = 0
    # Windows would draw the icon's text tooltip over this window.
    if ($script:notifyIcon.Text) { $script:RecentHoverTooltip = $script:notifyIcon.Text }
    $script:notifyIcon.Text = ""
    $dropDown.Show($x, $y)
}

function Test-RecentHoverOnIcon {
    $cursor = [System.Windows.Forms.Cursor]::Position
    return ([Math]::Abs($cursor.X - $script:RecentHoverIconPoint.X) -le 20 -and [Math]::Abs($cursor.Y - $script:RecentHoverIconPoint.Y) -le 20)
}

function Update-RecentHover {
    <#
    .SYNOPSIS
    Timer step: opens the window after a short rest on the icon, and closes it
    once the pointer has been off both the icon and the window for about 0.6 s.
    #>
    if (-not $script:RecentHoverDropDown) {
        $script:RecentHoverTimer.Stop()
        if (-not (Test-RecentHoverOnIcon) -or $script:QuickPanelVisible -or $script:MutatingOperationInProgress -or
            $script:notifyIcon.ContextMenuStrip.Visible) { return }
        Show-RecentHover -Anchor $script:RecentHoverIconPoint
        if ($script:RecentHoverDropDown) { $script:RecentHoverTimer.Start() }
        return
    }
    $zone = [System.Drawing.Rectangle]::Inflate($script:RecentHoverDropDown.Bounds, 6, 6)
    if ((Test-RecentHoverOnIcon) -or $zone.Contains([System.Windows.Forms.Cursor]::Position)) {
        $script:RecentHoverOutsideTicks = 0
        return
    }
    $script:RecentHoverOutsideTicks++
    if ($script:RecentHoverOutsideTicks -ge 3) { Close-RecentHover }
}

function Register-RecentHover {
    $script:RecentHoverTimer = New-Object System.Windows.Forms.Timer
    $script:RecentHoverTimer.Interval = 200
    $script:RecentHoverTimer.Add_Tick({ Update-RecentHover })
    $script:notifyIcon.Add_MouseMove({
        if ($script:TrayConfig.recentOnHover -eq $false) { return }
        $script:RecentHoverIconPoint = [System.Windows.Forms.Cursor]::Position
        if (-not $script:RecentHoverTimer.Enabled) { $script:RecentHoverTimer.Start() }
    })
    # A click opens the tray menu in the same place.
    $script:notifyIcon.Add_MouseDown({ Close-RecentHover })
}
