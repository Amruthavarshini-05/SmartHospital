<#
.SYNOPSIS  Rebuild changed images and roll out new revisions (what the CI/CD pipeline does).
.EXAMPLE   ./infra/azure/update.ps1 -ResourceGroup Clahan -Only gateway,agents
#>
param([string]$ResourceGroup = "Clahan", [string[]]$Only = @())
$ErrorActionPreference = "Stop"
$Root = Resolve-Path (Join-Path $PSScriptRoot "../..")
$state = Get-Content (Join-Path $Root "infra/.deploy-$ResourceGroup.json") | ConvertFrom-Json
$p = $state.prefix; $acr = "${p}acr"; $server = az acr show -n $acr --query loginServer -o tsv
$tag = (git -C $Root rev-parse --short HEAD 2>$null); if (-not $tag) { $tag = Get-Date -Format "yyyyMMddHHmm" }
$map = [ordered]@{ identity = @("services/identity/Dockerfile", "identity"); patient = @("services/patient/Dockerfile", "patient")
  doctor = @("services/doctor_staff/Dockerfile", "doctor"); appointment = @("services/appointment/Dockerfile", "appointment")
  emr = @("services/emr/Dockerfile", "emr"); lab = @("services/lab/Dockerfile", "lab"); pharmacy = @("services/pharmacy/Dockerfile", "pharmacy")
  billing = @("services/billing/Dockerfile", "billing"); bed = @("services/bed_ward/Dockerfile", "bed")
  notification = @("services/notification/Dockerfile", "notification"); agents = @("agents/Dockerfile", "agents", "mcp", "orchestrator")
  gateway = @("services/gateway/Dockerfile", "gateway") }
foreach ($img in $map.Keys) {
  if ($Only.Count -and $Only -notcontains $img) { continue }
  Write-Host "build $img`:$tag" -ForegroundColor Cyan
  az acr build -r $acr -t "${img}:$tag" -f $map[$img][0] $Root --only-show-errors -o none
  foreach ($app in $map[$img][1..($map[$img].Count - 1)]) {
    az containerapp update -g $ResourceGroup -n "$p-$app" --image "$server/${img}:$tag" -o none
    Write-Host "  rolled out $p-$app" -ForegroundColor DarkGray
  }
}
