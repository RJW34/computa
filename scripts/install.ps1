# install.ps1 - computa portable/power-user installer (console).
#
# Most users should use computa-setup.exe (the standard elevated Windows
# installer targeting %ProgramFiles%\computa with Admin-only write ACLs).
#
# This script is the no-installer portable path: it copies computa-portable.exe
# (or a complete one-dir computa.exe + _internal\ bundle) into
# %LOCALAPPDATA%\AdaptiveBattleStationOptimizer, optionally adds it to the user
# PATH, and launches the elevated first-run setup wizard.
#
# Note on elevation: because this portable path writes into a per-user folder,
# do NOT register an elevated startup task pointing at a user-writable folder
# on shared machines - use computa-setup.exe for machine-hardened installs.
#
# Usage (from the folder containing computa-portable.exe or computa.exe + _internal\):
#   powershell -ExecutionPolicy Bypass -File .\install.ps1
#   powershell -ExecutionPolicy Bypass -File .\install.ps1 -ExePath C:\Downloads\computa-portable.exe
#   powershell -ExecutionPolicy Bypass -File .\install.ps1 -NoSetup -NoPath

param(
    [string]$ExePath = "",
    [switch]$NoSetup,
    [switch]$NoPath
)

$ErrorActionPreference = "Stop"

$installRoot = Join-Path $env:LOCALAPPDATA "AdaptiveBattleStationOptimizer"
$installedExe = Join-Path $installRoot "computa.exe"

if ([string]::IsNullOrWhiteSpace($ExePath)) {
    $portableCandidate = Join-Path $PSScriptRoot "computa-portable.exe"
    $onedirCandidate = Join-Path $PSScriptRoot "computa.exe"
    if (Test-Path $portableCandidate) {
        $ExePath = $portableCandidate
    }
    else {
        $ExePath = $onedirCandidate
    }
}

if (-not (Test-Path $ExePath)) {
    Write-Host "computa executable not found at: $ExePath" -ForegroundColor Red
    Write-Host "Download computa-portable.exe (or computa-setup.exe) from the latest release"
    Write-Host "and place it next to this script, or pass -ExePath <path-to-exe>."
    exit 1
}

$sourceFile = Get-Item -LiteralPath $ExePath
$sourceDir = $sourceFile.DirectoryName
$sourceInternal = Join-Path $sourceDir "_internal"
$isPortableName = $sourceFile.Name -ieq "computa-portable.exe"
$needsInternal = (-not $isPortableName) -and ($sourceFile.Name -ieq "computa.exe")

if ($needsInternal -and (-not (Test-Path -LiteralPath $sourceInternal -PathType Container))) {
    Write-Host "Refusing partial one-dir install: '$ExePath' requires its sibling '_internal' directory." -ForegroundColor Red
    Write-Host "Use computa-portable.exe for single-file portable installs, keep '_internal\' next to computa.exe,"
    Write-Host "or run computa-setup.exe for the standard elevated installer."
    exit 1
}

Write-Host ""
Write-Host "computa installer (portable)" -ForegroundColor Cyan
Write-Host "  Source:  $ExePath"
Write-Host "  Target:  $installedExe"
Write-Host ""

New-Item -ItemType Directory -Force -Path $installRoot | Out-Null

if ($needsInternal) {
    $targetInternal = Join-Path $installRoot "_internal"
    if (Test-Path -LiteralPath $targetInternal) {
        Remove-Item -LiteralPath $targetInternal -Recurse -Force
    }
    Copy-Item -LiteralPath $sourceInternal -Destination $targetInternal -Recurse -Force
}

Copy-Item -LiteralPath $ExePath -Destination $installedExe -Force
Write-Host "Installed computa.exe." -ForegroundColor Green

if (-not $NoPath) {
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    if ($null -eq $userPath) { $userPath = "" }
    $onPath = ($userPath -split ";" | Where-Object { $_.TrimEnd("\") -ieq $installRoot.TrimEnd("\") }).Count -gt 0
    if (-not $onPath) {
        $newPath = if ([string]::IsNullOrWhiteSpace($userPath)) { $installRoot } else { "$userPath;$installRoot" }
        [Environment]::SetEnvironmentVariable("Path", $newPath, "User")
        Write-Host "Added to user PATH (new terminals can run 'computa' directly)." -ForegroundColor Green
    }
    else {
        Write-Host "Install folder already on user PATH." -ForegroundColor DarkGray
    }
}

if ($NoSetup) {
    Write-Host ""
    Write-Host "Skipped setup. Run this later from an elevated terminal:" -ForegroundColor Yellow
    Write-Host "  computa setup"
    exit 0
}

Write-Host ""
Write-Host "Launching the first-run setup wizard (requires administrator approval)..." -ForegroundColor Cyan
try {
    Start-Process -FilePath $installedExe -ArgumentList "setup" -Verb RunAs -Wait
}
catch {
    Write-Host "Setup was not started ($($_.Exception.Message))." -ForegroundColor Yellow
    Write-Host "Run it yourself from an elevated terminal:  computa setup"
}

Write-Host ""
Write-Host "Done. Useful commands:" -ForegroundColor Cyan
Write-Host "  computa profiles      list profiles available on this machine"
Write-Host "  computa apply <id>    apply a profile (automatic backup first)"
Write-Host "  computa restore latest  roll back the last apply"
Write-Host "  computa uninstall     restore the setup baseline and remove computa"
exit 0
