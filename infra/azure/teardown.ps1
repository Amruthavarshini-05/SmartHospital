<# Deletes ONLY the resources this project created (by prefix) - the shared resource group is kept. #>
param([string]$ResourceGroup = "Clahan")
$Root = Resolve-Path (Join-Path $PSScriptRoot "../..")
$state = Get-Content (Join-Path $Root "infra/.deploy-$ResourceGroup.json") | ConvertFrom-Json
$p = $state.prefix
$ids = az resource list -g $ResourceGroup --query "[?starts_with(name, '$p')].id" -o tsv
Write-Host "Will delete:`n$ids"
if ((Read-Host "Type DELETE to confirm") -ne "DELETE") { exit 1 }
foreach ($app in (az containerapp list -g $ResourceGroup --query "[?starts_with(name, '$p')].name" -o tsv)) { az containerapp delete -g $ResourceGroup -n $app -y -o none }
foreach ($id in $ids) { az resource delete --ids $id -o none 2>$null }
az keyvault purge -n "$p-kv" 2>$null
Write-Host "Removed resources with prefix $p" -ForegroundColor Green
