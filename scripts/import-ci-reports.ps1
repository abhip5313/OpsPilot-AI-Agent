# Copies the Trivy reports of a CI run into the folder that OpsPilot reads (Step 54).
#
# 1. On GitHub open the run (Actions tab -> CI -> the run) and download the artifacts at the bottom of the page:
#    trivy-repo-fs, trivy-image-backend, trivy-image-frontend (each one is a .zip).
# 2. .\scripts\import-ci-reports.ps1 $HOME\Downloads\trivy-repo-fs.zip, $HOME\Downloads\trivy-image-backend.zip
#
# The files get the prefix "ci-" (ci-repo-fs.json), so they do not replace the reports of a local scan.
# Only plain *.json files with a safe name and a size below 20 MB are taken from a zip; everything else is ignored.
param(
    [Parameter(Mandatory = $true, Position = 0)][string[]]$Zip,
    [ValidatePattern('^[A-Za-z0-9._-]{0,20}$')][string]$Prefix = "ci-"
)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.IO.Compression.FileSystem

$root = Split-Path -Parent $PSScriptRoot
$out = Join-Path $root "backend\data\trivy"
New-Item -ItemType Directory -Force -Path $out | Out-Null

$namePattern = '^[A-Za-z0-9][A-Za-z0-9._-]{0,80}\.json$'   # the same rule as the reader of OpsPilot
$maxBytes = 20MB
$copied = 0

foreach ($path in $Zip) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { Write-Warning "Not found: $path"; continue }
    $archive = [System.IO.Compression.ZipFile]::OpenRead((Resolve-Path -LiteralPath $path).Path)
    try {
        foreach ($entry in $archive.Entries) {
            if ($entry.FullName -ne $entry.Name -or [string]::IsNullOrEmpty($entry.Name)) { continue }   # folders and paths
            if ($entry.Name -notmatch $namePattern) { Write-Warning "Skipped (name): $($entry.Name)"; continue }
            if ($entry.Length -gt $maxBytes) { Write-Warning "Skipped (bigger than 20 MB): $($entry.Name)"; continue }
            $target = "$Prefix$($entry.Name)"
            if ($target -notmatch $namePattern) { Write-Warning "Skipped (name too long with the prefix): $target"; continue }
            $destination = Join-Path $out $target
            $input = $entry.Open()
            try {
                $file = [System.IO.File]::Create($destination)
                try { $input.CopyTo($file) } finally { $file.Dispose() }
            } finally { $input.Dispose() }
            Write-Host "Copied $target"
            $copied++
        }
    } finally { $archive.Dispose() }
}
if ($copied -eq 0) { throw "No report was copied. Check that the zip files are the Trivy artifacts of a CI run." }
Write-Host "Done: $copied file(s) in $out. Reload the Security page."
