<#
.SYNOPSIS
  Deploys the whole Smart Hospital platform into ONE existing resource group (Phase 2 + Phase 10).

.DESCRIPTION
  Re-runnable: every step checks whether the resource exists. Resource names are saved in
  infra/.deploy-<resource-group>.json so later runs (and update.ps1, alerts.ps1) reuse them.

  Works with Contributor rights on a single resource group (typical training subscription):
  role assignments need Owner, so the script tries managed identity roles first and falls back
  to Key Vault access policies, ACR admin credentials and a Service Bus connection string.

.EXAMPLE
  az login
  $env:AOAI_API_KEY = "<key from Amrutha-foundry > Keys and Endpoint>"
  ./infra/azure/deploy.ps1 -ResourceGroup Clahan -Location swedencentral `
      -AoaiEndpoint https://amrutha-foundry.openai.azure.com/ -AlertEmail you@example.com
#>
param(
  [string]$ResourceGroup = "Clahan",
  [string]$Location = "swedencentral",
  [string]$Prefix = "",
  [string]$AoaiEndpoint = "",
  [string]$ChatDeployment = "gpt-4.1-mini",
  [string]$EmbedDeployment = "text-embedding-ada-002",
  [string]$AlertEmail = "",
  [switch]$WithSearch,
  [switch]$SkipBuild,
  [string]$ImageTag = ""
)
$ErrorActionPreference = "Stop"
$Root = Resolve-Path (Join-Path $PSScriptRoot "../..")
$StateFile = Join-Path $Root "infra/.deploy-$ResourceGroup.json"

function Step($m) { Write-Host "`n==> $m" -ForegroundColor Cyan }
function Info($m) { Write-Host "    $m" -ForegroundColor DarkGray }
function Az { $out = az @args 2>&1; if ($LASTEXITCODE -ne 0) { throw "az $($args -join ' ') failed:`n$out" }; return $out }
function AzTry { $out = az @args 2>$null; if ($LASTEXITCODE -ne 0) { return $null }; return $out }
function NewSecret([int]$n = 28) { -join ((48..57) + (65..90) + (97..122) | Get-Random -Count $n | ForEach-Object { [char]$_ }) }

# ------------------------------------------------------------------ state
$state = @{}
if (Test-Path $StateFile) { (Get-Content $StateFile | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $state[$_.Name] = $_.Value } }
if (-not $Prefix) { $Prefix = if ($state.prefix) { $state.prefix } else { "sh" + (Get-Random -Minimum 1000 -Maximum 9999) } }
$state.prefix = $Prefix
foreach ($k in "pgPassword", "servicePassword", "hmacKey") { if (-not $state[$k]) { $state[$k] = NewSecret } }
function Save { $state | ConvertTo-Json | Set-Content $StateFile }
Save

$n = @{
  acr = "${Prefix}acr"; law = "$Prefix-law"; appi = "$Prefix-appi"; cae = "$Prefix-cae"; sb = "$Prefix-sb"; pg = "$Prefix-pg"
  kv = "$Prefix-kv"; st = "${Prefix}store"; id = "$Prefix-id"; search = "$Prefix-search"
}
Step "Subscription and resource group"
$acct = Az account show -o json | ConvertFrom-Json
Info "Subscription: $($acct.name)   Resource group: $ResourceGroup   Location: $Location   Prefix: $Prefix"
Az group show -n $ResourceGroup -o none
AzTry extension add --name containerapp --upgrade -y --only-show-errors | Out-Null
AzTry provider register -n Microsoft.App --wait | Out-Null
AzTry provider register -n Microsoft.OperationalInsights --wait | Out-Null

# ------------------------------------------------------------------ monitoring foundation
Step "Log Analytics + Application Insights (workspace-based)"
if (-not (AzTry monitor log-analytics workspace show -g $ResourceGroup -n $n.law -o none)) {
  Az monitor log-analytics workspace create -g $ResourceGroup -n $n.law -l $Location --retention-time 30 -o none
}
$lawId = Az monitor log-analytics workspace show -g $ResourceGroup -n $n.law --query id -o tsv
$lawCustomer = Az monitor log-analytics workspace show -g $ResourceGroup -n $n.law --query customerId -o tsv
$lawKey = Az monitor log-analytics workspace get-shared-keys -g $ResourceGroup -n $n.law --query primarySharedKey -o tsv
if (-not (AzTry monitor app-insights component show -g $ResourceGroup -a $n.appi -o none)) {
  Az monitor app-insights component create -g $ResourceGroup -a $n.appi -l $Location --workspace $lawId -o none
}
$appiCs = Az monitor app-insights component show -g $ResourceGroup -a $n.appi --query connectionString -o tsv

# ------------------------------------------------------------------ registry, identity, environment
Step "Container registry, managed identity, Container Apps environment"
if (-not (AzTry acr show -g $ResourceGroup -n $n.acr -o none)) { Az acr create -g $ResourceGroup -n $n.acr --sku Basic --admin-enabled true -o none }
$acrServer = Az acr show -g $ResourceGroup -n $n.acr --query loginServer -o tsv
if (-not (AzTry identity show -g $ResourceGroup -n $n.id -o none)) { Az identity create -g $ResourceGroup -n $n.id -o none }
$idJson = Az identity show -g $ResourceGroup -n $n.id -o json | ConvertFrom-Json
$acrId = Az acr show -g $ResourceGroup -n $n.acr --query id -o tsv
$useAcrIdentity = $false
if (AzTry role assignment create --assignee-object-id $idJson.principalId --assignee-principal-type ServicePrincipal --role AcrPull --scope $acrId -o none) {
  $useAcrIdentity = $true; Info "AcrPull granted to managed identity"
} else { Info "No permission for role assignments: using ACR admin credentials (stored as a Container Apps secret)" }
if (-not (AzTry containerapp env show -g $ResourceGroup -n $n.cae -o none)) {
  Az containerapp env create -g $ResourceGroup -n $n.cae -l $Location --logs-workspace-id $lawCustomer --logs-workspace-key $lawKey -o none
}
$caeId = Az containerapp env show -g $ResourceGroup -n $n.cae --query id -o tsv

# ------------------------------------------------------------------ messaging
Step "Service Bus topics and subscriptions (max delivery 5, dead-letter queue)"
if (-not (AzTry servicebus namespace show -g $ResourceGroup -n $n.sb -o none)) { Az servicebus namespace create -g $ResourceGroup -n $n.sb -l $Location --sku Standard -o none }
$topology = @{
  "patient-events" = @("billing-service", "emr-service", "notification-service")
  "appointment-events" = @("emr-service", "notification-service", "doctor-service")
  "emr-events" = @("billing-service", "lab-service", "pharmacy-service", "agents-service")
  "lab-events" = @("billing-service", "emr-service", "notification-service", "agents-service")
  "pharmacy-events" = @("billing-service", "emr-service", "notification-service")
  "bed-events" = @("billing-service", "emr-service", "notification-service")
  "billing-events" = @("notification-service")
}
foreach ($t in $topology.Keys) {
  if (-not (AzTry servicebus topic show -g $ResourceGroup --namespace-name $n.sb -n $t -o none)) { Az servicebus topic create -g $ResourceGroup --namespace-name $n.sb -n $t -o none }
  foreach ($s in $topology[$t]) {
    if (-not (AzTry servicebus topic subscription show -g $ResourceGroup --namespace-name $n.sb --topic-name $t -n $s -o none)) {
      Az servicebus topic subscription create -g $ResourceGroup --namespace-name $n.sb --topic-name $t -n $s --max-delivery-count 5 --enable-dead-lettering-on-message-expiration true -o none
    }
  }
}
$sbCs = Az servicebus namespace authorization-rule keys list -g $ResourceGroup --namespace-name $n.sb -n RootManageSharedAccessKey --query primaryConnectionString -o tsv
$sbId = Az servicebus namespace show -g $ResourceGroup -n $n.sb --query id -o tsv
AzTry monitor diagnostic-settings create -n to-law --resource $sbId --workspace $lawId --metrics '[{\"category\":\"AllMetrics\",\"enabled\":true}]' -o none | Out-Null

# ------------------------------------------------------------------ data
Step "PostgreSQL Flexible Server (one database per service) + Storage"
if (-not (AzTry postgres flexible-server show -g $ResourceGroup -n $n.pg -o none)) {
  Az postgres flexible-server create -g $ResourceGroup -n $n.pg -l $Location --tier Burstable --sku-name Standard_B1ms --version 16 `
    --storage-size 32 --admin-user pgadmin --admin-password $state.pgPassword --public-access 0.0.0.0 --yes -o none
}
$pgHost = Az postgres flexible-server show -g $ResourceGroup -n $n.pg --query fullyQualifiedDomainName -o tsv
$dbs = "identity", "patient", "doctor", "appointment", "emr", "lab", "pharmacy", "billing", "bed", "notification", "orchestrator", "agents"
$existingDbs = (Az postgres flexible-server db list -g $ResourceGroup -s $n.pg --query "[].name" -o tsv) -split "`n"
foreach ($d in $dbs) { if ($existingDbs -notcontains $d) { Az postgres flexible-server db create -g $ResourceGroup -s $n.pg -d $d -o none } }
if (-not (AzTry storage account show -g $ResourceGroup -n $n.st -o none)) { Az storage account create -g $ResourceGroup -n $n.st -l $Location --sku Standard_LRS --min-tls-version TLS1_2 -o none }
$stCs = Az storage account show-connection-string -g $ResourceGroup -n $n.st --query connectionString -o tsv

# ------------------------------------------------------------------ AI Search (optional)
$searchEndpoint = ""; $searchKey = ""
if ($WithSearch) {
  Step "Azure AI Search (free tier, falls back to basic)"
  if (-not (AzTry search service show -g $ResourceGroup -n $n.search -o none)) {
    if (-not (AzTry search service create -g $ResourceGroup -n $n.search -l $Location --sku free -o none)) {
      Info "Free tier unavailable (only one per subscription); creating basic"; Az search service create -g $ResourceGroup -n $n.search -l $Location --sku basic -o none
    }
  }
  $searchEndpoint = "https://$($n.search).search.windows.net"
  $searchKey = Az search admin-key show -g $ResourceGroup --service-name $n.search --query primaryKey -o tsv
}

# ------------------------------------------------------------------ Key Vault (secrets) with access policies (no Owner needed)
Step "Key Vault secrets (managed identity reads them; nothing secret in images or Git)"
if (-not (AzTry keyvault show -g $ResourceGroup -n $n.kv -o none)) { Az keyvault create -g $ResourceGroup -n $n.kv -l $Location --enable-rbac-authorization false -o none }
$me = Az ad signed-in-user show --query id -o tsv
AzTry keyvault set-policy -n $n.kv --object-id $me --secret-permissions get list set delete -o none | Out-Null
Az keyvault set-policy -n $n.kv --object-id $idJson.principalId --secret-permissions get list -o none
$aoaiKey = $env:AOAI_API_KEY
if ($AoaiEndpoint -and -not $aoaiKey) { $sec = Read-Host "Azure OpenAI API key (input hidden)" -AsSecureString; $aoaiKey = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)) }
$secrets = @{
  "appinsights-cs" = $appiCs; "sb-conn" = $sbCs; "storage-cs" = $stCs; "patient-ref-key" = $state.hmacKey
  "service-password" = $state.servicePassword; "aoai-key" = $(if ($aoaiKey) { $aoaiKey } else { "none" }); "search-key" = $(if ($searchKey) { $searchKey } else { "none" })
}
foreach ($d in $dbs) { $secrets["db-$d"] = "postgresql+asyncpg://pgadmin:$($state.pgPassword)@${pgHost}:5432/${d}?ssl=require" }
foreach ($k in $secrets.Keys) { Az keyvault secret set --vault-name $n.kv -n $k --value $secrets[$k] -o none }
$kvUri = "https://$($n.kv).vault.azure.net/secrets"

# ------------------------------------------------------------------ images
if (-not $ImageTag) { $ImageTag = (git -C $Root rev-parse --short HEAD 2>$null); if (-not $ImageTag) { $ImageTag = Get-Date -Format "yyyyMMddHHmm" } }
$images = [ordered]@{
  identity = "services/identity/Dockerfile"; patient = "services/patient/Dockerfile"; doctor = "services/doctor_staff/Dockerfile"
  appointment = "services/appointment/Dockerfile"; emr = "services/emr/Dockerfile"; lab = "services/lab/Dockerfile"
  pharmacy = "services/pharmacy/Dockerfile"; billing = "services/billing/Dockerfile"; bed = "services/bed_ward/Dockerfile"
  notification = "services/notification/Dockerfile"; agents = "agents/Dockerfile"; gateway = "services/gateway/Dockerfile"
}
if (-not $SkipBuild) {
  Step "Building images in ACR (az acr build, tag $ImageTag) - this takes a while"
  foreach ($img in $images.Keys) { Info "build $img"; Az acr build -r $n.acr -t "${img}:$ImageTag" -f $images[$img] $Root --only-show-errors -o none }
}
$state.imageTag = $ImageTag; Save

# ------------------------------------------------------------------ container apps
Step "Container Apps (internal ingress for everything except the gateway)"
$acrPassword = if ($useAcrIdentity) { "" } else { Az acr credential show -n $n.acr --query "passwords[0].value" -o tsv }
$url = { param($a) "http://$Prefix-$a" }
$commonEnv = @(
  @{ name = "ENVIRONMENT"; value = "azure" }, @{ name = "TZ"; value = "Asia/Kolkata" }, @{ name = "BUS_BACKEND"; value = "servicebus" },
  @{ name = "SERVICEBUS_CONNECTION_STRING"; secretRef = "sb-conn" }, @{ name = "APPLICATIONINSIGHTS_CONNECTION_STRING"; secretRef = "appinsights-cs" },
  @{ name = "PATIENT_REF_HMAC_KEY"; secretRef = "patient-ref-key" }, @{ name = "SERVICE_ACCOUNT_PASSWORD"; secretRef = "service-password" },
  @{ name = "JWT_PUBLIC_KEY_URL"; value = "$(& $url identity)/v1/auth/jwks" }
)
foreach ($svc in "identity", "patient", "doctor", "appointment", "emr", "lab", "pharmacy", "billing", "bed", "notification", "orchestrator", "agents", "mcp") {
  $commonEnv += @{ name = ($svc.ToUpper() + "_URL"); value = (& $url $svc) }
}
$agentEnv = @(
  @{ name = "AOAI_ENDPOINT"; value = $AoaiEndpoint }, @{ name = "AOAI_API_KEY"; secretRef = "aoai-key" },
  @{ name = "CHAT_DEPLOYMENT"; value = $ChatDeployment }, @{ name = "EMBED_DEPLOYMENT"; value = $EmbedDeployment },
  @{ name = "SEARCH_ENDPOINT"; value = $searchEndpoint }, @{ name = "SEARCH_API_KEY"; secretRef = "search-key" }
)
$secretNames = @("sb-conn", "appinsights-cs", "patient-ref-key", "service-password", "aoai-key", "search-key", "storage-cs") + ($dbs | ForEach-Object { "db-$_" })

function Deploy-App($name, $image, $db, [hashtable]$extraEnv = @{}, [bool]$external = $false, $module = "", [int]$min = 1, [int]$max = 3, $sbScale = $null) {
  $envList = @() + $commonEnv + @(@{ name = "SERVICE_NAME"; value = $(if ($extraEnv.SERVICE_NAME) { $extraEnv.SERVICE_NAME } else { "$name-service" }) })
  if ($db) { $envList += @{ name = "DATABASE_URL"; secretRef = "db-$db" } }
  if ($module) { $envList += @{ name = "APP_MODULE"; value = $module }; $envList += $agentEnv }
  foreach ($k in $extraEnv.Keys) { if ($k -ne "SERVICE_NAME") { $envList += @{ name = $k; value = $extraEnv[$k] } } }
  $secretsYaml = ($secretNames | ForEach-Object { "      - name: $_`n        keyVaultUrl: $kvUri/$_`n        identity: $($idJson.id)" }) -join "`n"
  if (-not $useAcrIdentity) { $secretsYaml += "`n      - name: acr-password`n        value: '$acrPassword'" }
  $registry = if ($useAcrIdentity) { "      - server: $acrServer`n        identity: $($idJson.id)" } else { "      - server: $acrServer`n        username: $($n.acr)`n        passwordSecretRef: acr-password" }
  $envYaml = ($envList | ForEach-Object { if ($_.secretRef) { "          - name: $($_.name)`n            secretRef: $($_.secretRef)" } else { "          - name: $($_.name)`n            value: '$($_.value)'" } }) -join "`n"
  $rules = "        - name: http`n          http:`n            metadata:`n              concurrentRequests: '50'"
  if ($sbScale) { $rules += "`n        - name: servicebus`n          custom:`n            type: azure-servicebus`n            metadata:`n              topicName: $($sbScale.topic)`n              subscriptionName: $($sbScale.sub)`n              messageCount: '20'`n            auth:`n              - secretRef: sb-conn`n                triggerParameter: connection" }
  $yaml = @"
location: $Location
identity:
  type: UserAssigned
  userAssignedIdentities:
    $($idJson.id): {}
properties:
  managedEnvironmentId: $caeId
  configuration:
    activeRevisionsMode: Single
    ingress:
      external: $($external.ToString().ToLower())
      targetPort: 8000
      transport: auto
      allowInsecure: false
    registries:
$registry
    secrets:
$secretsYaml
  template:
    containers:
      - name: $name
        image: $acrServer/${image}:$ImageTag
        resources:
          cpu: 0.5
          memory: 1Gi
        env:
$envYaml
        probes:
          - type: Liveness
            httpGet: { path: /health, port: 8000 }
            initialDelaySeconds: 10
            periodSeconds: 15
          - type: Readiness
            httpGet: { path: $(if ($name -eq "mcp" -or $name -eq "gateway") { "/health" } else { "/ready" }), port: 8000 }
            initialDelaySeconds: 10
            periodSeconds: 10
            failureThreshold: 6
    scale:
      minReplicas: $min
      maxReplicas: $max
      rules:
$rules
"@
  $file = Join-Path ([IO.Path]::GetTempPath()) "$Prefix-$name.yaml"
  $yaml | Set-Content -Encoding utf8 $file
  $app = "$Prefix-$name"
  if (AzTry containerapp show -g $ResourceGroup -n $app -o none) { Az containerapp update -g $ResourceGroup -n $app --yaml $file -o none }
  else { Az containerapp create -g $ResourceGroup -n $app --yaml $file -o none }
  Remove-Item $file
  Info "deployed $app"
}

Deploy-App identity identity identity
Deploy-App patient patient patient
Deploy-App doctor doctor doctor -extraEnv @{ SERVICE_NAME = "doctor-service" }
Deploy-App appointment appointment appointment -max 5
Deploy-App emr emr emr
Deploy-App lab lab lab -sbScale @{ topic = "emr-events"; sub = "lab-service" }
Deploy-App pharmacy pharmacy pharmacy
Deploy-App billing billing billing
Deploy-App bed bed bed -extraEnv @{ SERVICE_NAME = "bed-service" }
Deploy-App notification notification notification -sbScale @{ topic = "appointment-events"; sub = "notification-service" }
Deploy-App mcp agents $null -module "mcp_servers.main:app" -extraEnv @{ SERVICE_NAME = "mcp-servers" }
Deploy-App agents agents agents -module "host.main:app" -extraEnv @{ SERVICE_NAME = "agents-service"; SUBSCRIPTION_NAME = "agents-service" } -max 5
Deploy-App orchestrator agents orchestrator -module "orchestrator.main:app" -extraEnv @{ SERVICE_NAME = "orchestrator" } -max 5
Deploy-App gateway gateway $null -external $true -extraEnv @{ SERVICE_NAME = "api-gateway" } -max 5

$gw = Az containerapp show -g $ResourceGroup -n "$Prefix-gateway" --query properties.configuration.ingress.fqdn -o tsv
$state.gatewayUrl = "https://$gw"; $state.names = $n; Save

# ------------------------------------------------------------------ monitoring as code
Step "Workbooks (6 dashboards) and availability tests"
Az deployment group create -g $ResourceGroup -n "$Prefix-workbooks" --template-file (Join-Path $Root "infra/monitoring/workbooks.arm.json") --parameters workspaceId=$lawId -o none
foreach ($t in @(@{ n = "gateway-health"; u = "https://$gw/health" }, @{ n = "search-slots"; u = "https://$gw/api/platform/health" })) {
  AzTry monitor app-insights web-test create -g $ResourceGroup -n "$Prefix-$($t.n)" -l $Location --web-test-kind standard --kind standard `
    --defined-web-test-name "$Prefix-$($t.n)" --enabled true --frequency 300 --timeout 30 --retry-enabled true `
    --locations Id="emea-se-sto-edge" --locations Id="emea-nl-ams-azr" --request-url $t.u --http-verb GET `
    --tags "hidden-link:$(Az monitor app-insights component show -g $ResourceGroup -a $n.appi --query id -o tsv)=Resource" -o none | Out-Null
}
if ($AlertEmail) { & (Join-Path $PSScriptRoot "alerts.ps1") -ResourceGroup $ResourceGroup -AlertEmail $AlertEmail }

Write-Host "`nDone. Smart Hospital is live at https://$gw" -ForegroundColor Green
Write-Host "Run the scenarios:  python tests/e2e/run_scenarios.py --base https://$gw"
Write-Host "Resource names saved in $StateFile (contains generated passwords: keep it private, it is git-ignored)."
