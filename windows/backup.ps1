param(
    [string]$OutputDirectory = "$HOME\Documents\WingetBackup",
    [switch]$IncludeVersions
)

$ErrorActionPreference = "Stop"

if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
    throw "WinGet is not installed or available in PATH."
}

# Create the output directory
New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null

$Timestamp = Get-Date -Format "yyyy-MM-dd_HH-mm-ss"

$JsonFile = Join-Path $OutputDirectory "applications_$Timestamp.json"
$TextFile = Join-Path $OutputDirectory "applications_$Timestamp.txt"

# Export applications as JSON
$WingetArgs = @(
    "export"
    "--output", $JsonFile
    "--accept-source-agreements"
    "--disable-interactivity"
)

if ($IncludeVersions) {
    $WingetArgs += "--include-versions"
}

& winget @WingetArgs

if ($LASTEXITCODE -ne 0) {
    throw "WinGet export failed with exit code $LASTEXITCODE."
}

# Export human-readable inventory
winget list --accept-source-agreements --disable-interactivity |
    Out-File -FilePath $TextFile -Encoding utf8 -Width 4096

if ($LASTEXITCODE -ne 0) {
    throw "WinGet list failed with exit code $LASTEXITCODE."
}

Write-Host "`nExport completed successfully!" -ForegroundColor Green
Write-Host "JSON: $JsonFile"
Write-Host "TXT:  $TextFile"
