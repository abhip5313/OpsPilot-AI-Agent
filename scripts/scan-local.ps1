# Scans OpsPilot with Trivy and writes JSON reports for the Security page (Step 53).
#   .\scripts\scan-local.ps1               source files + the images opspilot-backend:local and opspilot-frontend:local
#   .\scripts\scan-local.ps1 -SkipImages   source files only
#
# Needs Docker Desktop (running). Trivy itself runs in a container, nothing is installed on your computer.
# Reports go to backend\data\trivy\ (git-ignored). OpsPilot only READS that folder.
#
# Safety:
# - Only the files that Git knows (tracked, or new and not ignored) are copied to a temporary folder and scanned there,
#   so .env, deploy.env and secrets\ are never mounted into the container. The folder is mounted read-only.
# - Images are scanned from a file made with "docker save": the Docker socket is NOT given to the container.
# - The Trivy version is pinned (the same as the CI uses). Do not use 0.69.4: that release was malicious (March 2026).
#   Check the version on https://github.com/aquasecurity/trivy/releases before you change it.
param(
    [string]$Image = "aquasec/trivy:0.70.0",
    [string]$Severity = "CRITICAL,HIGH,MEDIUM",
    [switch]$SkipImages
)
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$out = Join-Path $root "backend\data\trivy"
$work = Join-Path ([System.IO.Path]::GetTempPath()) ("opspilot-scan-" + [guid]::NewGuid().ToString("N"))

docker version --format "{{.Server.Version}}" *> $null
if ($LASTEXITCODE -ne 0) { throw "Docker does not answer. Start Docker Desktop and try again." }
New-Item -ItemType Directory -Force -Path $out | Out-Null

function Invoke-Trivy {
    param([string[]]$MountArgs, [string[]]$TrivyArgs)
    # The volume trivy-cache keeps the vulnerability database between runs (the first run downloads it).
    docker run --rm -v trivy-cache:/root/.cache -v "${out}:/out" @MountArgs $Image @TrivyArgs
    if ($LASTEXITCODE -ne 0) { throw "Trivy stopped with code $LASTEXITCODE (see the message above)." }
}

try {
    Write-Host "1/3 Copying the files that Git knows to a temporary folder ..."
    New-Item -ItemType Directory -Force -Path $work | Out-Null
    $source = Join-Path $work "source"
    $files = git -C $root ls-files --cached --others --exclude-standard
    if ($LASTEXITCODE -ne 0) { throw "git ls-files failed. Run this from the project folder." }
    foreach ($relative in $files) {
        $from = Join-Path $root $relative
        if (-not (Test-Path -LiteralPath $from -PathType Leaf)) { continue }   # deleted but not yet committed
        $to = Join-Path $source $relative
        New-Item -ItemType Directory -Force -Path (Split-Path $to) | Out-Null
        Copy-Item -LiteralPath $from -Destination $to
    }

    Write-Host "2/3 Scanning the source (vulnerabilities, secrets, configuration) ..."
    Invoke-Trivy -MountArgs @("-v", "${source}:/project:ro") -TrivyArgs @(
        "fs", "--quiet", "--scanners", "vuln,secret,misconfig", "--severity", $Severity,
        "--format", "json", "--output", "/out/repo-fs.json", "/project")

    if ($SkipImages) {
        Write-Host "3/3 Images skipped (-SkipImages)."
    } else {
        Write-Host "3/3 Scanning the images ..."
        foreach ($name in @("backend", "frontend")) {
            $tag = "opspilot-${name}:local"
            docker image inspect $tag *> $null
            if ($LASTEXITCODE -ne 0) {
                Write-Warning "Image $tag does not exist: skipped. Build it with: docker compose --profile app build"
                continue
            }
            $tar = Join-Path $work "$name.tar"
            docker save --output $tar $tag
            if ($LASTEXITCODE -ne 0) { throw "docker save failed for $tag" }
            Invoke-Trivy -MountArgs @("-v", "${work}:/in:ro") -TrivyArgs @(
                "image", "--quiet", "--scanners", "vuln", "--severity", $Severity,
                "--input", "/in/$name.tar", "--format", "json", "--output", "/out/image-$name.json")
            Remove-Item -LiteralPath $tar -Force
        }
    }
}
finally {
    if (Test-Path -LiteralPath $work) { Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue }
}

Write-Host ""
Write-Host "Reports in ${out}:"
Get-ChildItem -LiteralPath $out -Filter *.json | ForEach-Object { Write-Host ("  {0}  ({1:N0} bytes)" -f $_.Name, $_.Length) }
Write-Host "Open the Security page of the dashboard, or: Invoke-RestMethod http://127.0.0.1:8000/api/v1/security/summary"
