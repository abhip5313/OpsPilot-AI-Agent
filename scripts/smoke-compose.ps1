# Checks a RUNNING container stack (docker compose --profile app up -d --build). It starts and changes nothing.
#   .\scripts\smoke-compose.ps1
#
# It reads the administrator name and password from deploy.env (the password is never printed). If the password
# there is empty (you removed it after the first start), it asks for it. One wrong login is tried with a user
# name that does not exist, so the real administrator is never locked out.
param(
    [string]$ApiUrl = "http://127.0.0.1:8000",
    [string]$WebUrl = "http://127.0.0.1:8080",
    [string]$EnvFile = "deploy.env"
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$envPath = if ([System.IO.Path]::IsPathRooted($EnvFile)) { $EnvFile } else { Join-Path $root $EnvFile }

function Read-Setting([string]$Name) {
    if (-not (Test-Path -LiteralPath $envPath)) { return $null }
    foreach ($line in Get-Content -LiteralPath $envPath) {
        if ($line -match "^\s*$Name\s*=\s*(.*)$") { return $Matches[1].Trim().Trim('"').Trim("'") }
    }
    return $null
}

function Call([string]$Method, [string]$Url, [string]$Json = "", [string]$Token = "") {
    $arguments = @{ Uri = $Url; Method = $Method; UseBasicParsing = $true; TimeoutSec = 15 }
    if ($Token) { $arguments.Headers = @{ Authorization = "Bearer $Token" } }
    if ($Json) { $arguments.Body = $Json; $arguments.ContentType = "application/json" }
    try {
        $response = Invoke-WebRequest @arguments
        return @{ Status = [int]$response.StatusCode; Body = [string]$response.Content }
    } catch {
        if ($_.Exception.Response) { return @{ Status = [int]$_.Exception.Response.StatusCode; Body = "" } }
        return @{ Status = 0; Body = $_.Exception.Message }
    }
}

$failed = 0
function Check([string]$Name, [bool]$Ok, [string]$Hint = "") {
    if ($Ok) { Write-Host ("  PASS  " + $Name) -ForegroundColor Green }
    else { Write-Host ("  FAIL  " + $Name) -ForegroundColor Red; if ($Hint) { Write-Host ("        " + $Hint) }; $script:failed++ }
}

$username = Read-Setting "AUTH_BOOTSTRAP_ADMIN_USERNAME"
if (-not $username) { $username = "admin" }
$password = Read-Setting "AUTH_BOOTSTRAP_ADMIN_PASSWORD"
if (-not $password) {
    $secure = Read-Host "Password of the administrator '$username' (it is not shown)" -AsSecureString
    $password = [System.Net.NetworkCredential]::new("", $secure).Password
}

Write-Host "Checking $ApiUrl and $WebUrl"
$health = Call "GET" "$ApiUrl/health"
Check "API answers /health" ($health.Status -eq 200) "Is the stack running? docker compose --profile app ps  and  docker compose --profile app logs backend"
$web = Call "GET" "$WebUrl/"
Check "Dashboard answers on port 8080" ($web.Status -eq 200) "docker compose --profile app logs frontend"
$status = Call "GET" "$ApiUrl/api/v1/auth/status"
Check "Login is ON in the API" ($status.Status -eq 200 -and $status.Body -match '"enabled"\s*:\s*true') "AUTH_ENABLED=true must be in deploy.env; then: docker compose --profile app up -d"
$open = Call "GET" "$ApiUrl/api/v1/dashboard/overview"
Check "A request without a token is refused (401)" ($open.Status -eq 401) "Got HTTP $($open.Status). With login off anyone can read the API."
$nobody = @{ username = "smoke-test-nobody"; password = "not-a-real-password-1" } | ConvertTo-Json -Compress
$bad = Call "POST" "$ApiUrl/api/v1/auth/login" $nobody
Check "A wrong login is refused (401)" ($bad.Status -eq 401) "Got HTTP $($bad.Status)."

$token = ""
$loginJson = @{ username = $username; password = $password } | ConvertTo-Json -Compress
$login = Call "POST" "$ApiUrl/api/v1/auth/login" $loginJson
if ($login.Status -eq 200) { $token = [string](($login.Body | ConvertFrom-Json).access_token) }
Check "The administrator can log in" ($login.Status -eq 200 -and $token.Length -gt 20) "HTTP $($login.Status). Check AUTH_BOOTSTRAP_ADMIN_* in deploy.env and: docker compose --profile app logs backend (the first administrator is created at the first start only)."

if ($token) {
    $overview = Call "GET" "$ApiUrl/api/v1/dashboard/overview" "" $token
    Check "Overview answers with the token" ($overview.Status -eq 200 -and $overview.Body -match '"health"') "HTTP $($overview.Status)"
    $security = Call "GET" "$ApiUrl/api/v1/security/summary" "" $token
    Check "Security summary answers for an administrator" ($security.Status -eq 200) "HTTP $($security.Status)"
}

Write-Host ""
if ($failed -eq 0) { Write-Host "All checks passed." -ForegroundColor Green; exit 0 }
Write-Host "$failed check(s) failed." -ForegroundColor Red
exit 1
