<#
.SYNOPSIS  Optional: put Azure API Management (Consumption tier) in front of the gateway with JWT validation,
           rate limiting, request-size limit and correlation-id header (Phase 4, step 4).
.NOTES     APIM Consumption creation takes ~5-10 minutes. The gateway still validates tokens (defence in depth).
#>
param([string]$ResourceGroup = "Clahan", [string]$Location = "swedencentral", [string]$PublisherEmail = "admin@example.com")
$ErrorActionPreference = "Stop"
$Root = Resolve-Path (Join-Path $PSScriptRoot "../..")
$state = Get-Content (Join-Path $Root "infra/.deploy-$ResourceGroup.json") | ConvertFrom-Json
$p = $state.prefix; $apim = "$p-apim"; $backend = $state.gatewayUrl
if (-not (az apim show -g $ResourceGroup -n $apim -o none 2>$null)) {
  az apim create -g $ResourceGroup -n $apim -l $Location --sku-name Consumption --publisher-email $PublisherEmail --publisher-name "CityCare (training)" -o none
}
az apim api create -g $ResourceGroup --service-name $apim --api-id smart-hospital --path api --display-name "Smart Hospital API" `
  --service-url "$backend/api" --protocols https --subscription-required false -o none
foreach ($m in "GET", "POST", "PUT", "DELETE") {
  az apim api operation create -g $ResourceGroup --service-name $apim --api-id smart-hospital --operation-id "all-$($m.ToLower())" `
    --display-name "$m all" --method $m --url-template "/*" -o none
}
$policy = Get-Content (Join-Path $PSScriptRoot "apim-policy.xml") -Raw
$policy = $policy.Replace("{{OPENID_CONFIG_URL}}", "$backend/api/v1/auth/openid-configuration")
$file = Join-Path ([IO.Path]::GetTempPath()) "apim-policy.xml"; $policy | Set-Content $file
az rest --method put --uri "https://management.azure.com$(az apim show -g $ResourceGroup -n $apim --query id -o tsv)/apis/smart-hospital/policies/policy?api-version=2022-08-01" `
  --body (@{ properties = @{ format = "rawxml"; value = $policy } } | ConvertTo-Json -Depth 4) -o none
Write-Host "APIM ready: https://$apim.azure-api.net/api  (UI stays on $backend)" -ForegroundColor Green
