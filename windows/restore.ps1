param(
    [string]$BackupDirectory = "$HOME\Documents\WingetBackup",
    [string]$BackupFile,
    [switch]$IncludeVersions,
    [switch]$Preview
)

$ErrorActionPreference = "Stop"

if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
    throw "WinGet is not installed or available in PATH."
}

# Automatically select the latest backup
if (-not $BackupFile) {
    $LatestBackup = Get-ChildItem `
        -Path $BackupDirectory `
        -Filter "applications_*.json" `
        -File |
        Sort-Object Name -Descending |
        Select-Object -First 1

    if (-not $LatestBackup) {
        throw "No backup files found in $BackupDirectory."
    }

    $BackupFile = $LatestBackup.FullName
}

if (-not (Test-Path -LiteralPath $BackupFile -PathType Leaf)) {
    throw "Backup file not found: $BackupFile"
}

$BackupFile = (Resolve-Path -LiteralPath $BackupFile).Path
$Backup = Get-Content -LiteralPath $BackupFile -Raw |
    ConvertFrom-Json

$Packages = @(
    $Backup.Sources | ForEach-Object { $_.Packages }
)

Write-Host "`nBackup: $BackupFile" -ForegroundColor Cyan
Write-Host "Applications: $($Packages.Count)"
Write-Host "Respect versions: $IncludeVersions"

# Preview applications without installing
if ($Preview) {
    $Packages |
        Select-Object PackageIdentifier, Version |
        Format-Table -AutoSize

    return
}

# Prepare restoration log
$Timestamp = Get-Date -Format "yyyy-MM-dd_HH-mm-ss"

$LogFile = Join-Path `
    (Split-Path -Parent $BackupFile) `
    "restore_$Timestamp.log"

# Prepare WinGet arguments
$WingetArgs = @(
    "import"
    "--import-file", $BackupFile
    "--accept-package-agreements"
    "--accept-source-agreements"
    "--ignore-unavailable"
    "--disable-interactivity"
)

if (-not $IncludeVersions) {
    $WingetArgs += "--ignore-versions"
}

Write-Host "`nStarting restoration..." -ForegroundColor Cyan

& winget @WingetArgs 2>&1 |
    Tee-Object -FilePath $LogFile

$ExitCode = $LASTEXITCODE

if ($ExitCode -eq 0) {
    Write-Host "`nRestoration completed." -ForegroundColor Green
} else {
    Write-Warning "WinGet finished with exit code $ExitCode."
    Write-Warning "Check the log for failed installations."
}

Write-Host "Log: $LogFile"

exit $ExitCode
