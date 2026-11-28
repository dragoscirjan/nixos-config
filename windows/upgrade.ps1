param(
    [string]$OutputDirectory = "$HOME\Documents\WingetBackup",
    [switch]$IncludeUnknown,
    [switch]$IncludePinned,
    [switch]$Silent,
    [switch]$Preview,
    [switch]$Backup
)

$ErrorActionPreference = "Stop"

if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
    throw "WinGet is not installed or available in PATH."
}

New-Item -ItemType Directory `
    -Path $OutputDirectory -Force | Out-Null

$Timestamp = Get-Date -Format "yyyy-MM-dd_HH-mm-ss"
$LogFile = Join-Path $OutputDirectory "update_$Timestamp.log"

$WingetArgs = @(
    "upgrade"
    "--accept-source-agreements"
    "--disable-interactivity"
)

if ($IncludeUnknown) {
    $WingetArgs += "--include-unknown"
}

if ($IncludePinned) {
    $WingetArgs += "--include-pinned"
}

# Preview available upgrades
if ($Preview) {
    Write-Host "`nAvailable upgrades:" -ForegroundColor Cyan

    & winget @WingetArgs

    exit $LASTEXITCODE
}

# Backup installed applications before upgrading
if ($Backup) {
    $BackupScript = Join-Path $PSScriptRoot "backup.ps1"

    if (-not (Test-Path -LiteralPath $BackupScript -PathType Leaf)) {
        throw "Backup script not found: $BackupScript"
    }

    Write-Host "`nBacking up installed applications..." -ForegroundColor Cyan

    & $BackupScript `
        -OutputDirectory $OutputDirectory `
        -IncludeVersions

    Write-Host "`nBackup completed." -ForegroundColor Green
}

# Upgrade all applications
$WingetArgs += @(
    "--all"
    "--accept-package-agreements"
)

if ($Silent) {
    $WingetArgs += "--silent"
}

Write-Host "`nStarting application upgrades..." -ForegroundColor Cyan

& winget @WingetArgs 2>&1 |
    Tee-Object -FilePath $LogFile

$ExitCode = $LASTEXITCODE

if ($ExitCode -eq 0) {
    Write-Host "`nUpgrade completed." -ForegroundColor Green
} else {
    Write-Warning "WinGet finished with exit code $ExitCode."
    Write-Warning "Check the log for details."
}

Write-Host "Log: $LogFile"

exit $ExitCode
