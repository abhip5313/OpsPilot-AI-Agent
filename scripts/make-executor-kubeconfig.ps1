# Creates the write identity of the executor in the cluster and a kubeconfig file for it.
# Run it ONCE from any folder:   .\scripts\make-executor-kubeconfig.ps1   (kubectl must reach the cluster)
param(
    [string]$Context = "kind-local",
    [string]$Output = "C:\projects\opspilot-ai\secrets\kubeconfig-opspilot-executor.yaml"
)
$ErrorActionPreference = "Stop"

$rbac = Join-Path (Split-Path $PSScriptRoot -Parent) "k8s\30-opspilot-executor-rbac.yaml"
if (-not (Test-Path $rbac)) { throw "manifest not found: $rbac" }

Write-Host "Creating the executor account in context $Context ..."
kubectl --context $Context apply -f $rbac
if ($LASTEXITCODE -ne 0) { throw "kubectl apply failed" }

$b64 = ""
for ($i = 0; $i -lt 30 -and -not $b64; $i++) {
    $b64 = kubectl --context $Context -n opspilot-system get secret opspilot-executor-token -o "jsonpath={.data.token}"
    if (-not $b64) { Start-Sleep -Seconds 1 }
}
if (-not $b64) { throw "the token of opspilot-executor was not created" }
$token = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String($b64))
$server = kubectl --context $Context config view --raw --minify -o "jsonpath={.clusters[0].cluster.server}"
$ca = kubectl --context $Context config view --raw --minify -o "jsonpath={.clusters[0].cluster.certificate-authority-data}"
if (-not $server -or -not $ca) { throw "could not read the server address or the certificate of context $Context" }

$config = @"
apiVersion: v1
kind: Config
clusters:
  - name: executor-cluster
    cluster:
      server: $server
      certificate-authority-data: $ca
users:
  - name: opspilot-executor
    user:
      token: $token
contexts:
  - name: opspilot-executor
    context:
      cluster: executor-cluster
      user: opspilot-executor
      namespace: demo
current-context: opspilot-executor
"@
$dir = Split-Path $Output -Parent
if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
[System.IO.File]::WriteAllText($Output, $config, (New-Object System.Text.UTF8Encoding($false)))
Write-Host "Written: $Output (keep it secret: the folder secrets/ is git-ignored)"

Write-Host ""
Write-Host "What the account may do (the first answer must be yes, the others no):"
foreach ($check in @(
        @("patch", "deployments.apps", "demo"),
        @("get", "deployments.apps", "demo"),
        @("delete", "deployments.apps", "demo"),
        @("create", "deployments.apps", "demo"),
        @("get", "secrets", "demo"),
        @("list", "pods", "demo"),
        @("patch", "deployments.apps", "kube-system"))) {
    $answer = kubectl --kubeconfig $Output auth can-i $check[0] $check[1] -n $check[2]
    Write-Host ("  {0,-7} {1,-18} in {2,-12} -> {3}" -f $check[0], $check[1], $check[2], $answer)
}