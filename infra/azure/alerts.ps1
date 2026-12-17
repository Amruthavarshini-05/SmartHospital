<#
.SYNOPSIS
  Creates the action group and the alert rules of section 7.7 (metric, log/KQL and availability alerts).
  Run after deploy.ps1 (it reads infra/.deploy-<rg>.json).
.EXAMPLE
  ./infra/azure/alerts.ps1 -ResourceGroup Clahan -AlertEmail you@example.com [-TeamsWebhook https://...]
#>
param([string]$ResourceGroup = "Clahan", [Parameter(Mandatory)][string]$AlertEmail, [string]$TeamsWebhook = "")
$ErrorActionPreference = "Stop"
$Root = Resolve-Path (Join-Path $PSScriptRoot "../..")
$state = Get-Content (Join-Path $Root "infra/.deploy-$ResourceGroup.json") | ConvertFrom-Json
$p = $state.prefix
function Az { $out = az @args 2>&1; if ($LASTEXITCODE -ne 0) { Write-Warning "az $($args[0..2] -join ' ') failed: $out" }; return $out }
$appiId = az monitor app-insights component show -g $ResourceGroup -a "$p-appi" --query id -o tsv
$lawId = az monitor log-analytics workspace show -g $ResourceGroup -n "$p-law" --query id -o tsv
$sbId = az servicebus namespace show -g $ResourceGroup -n "$p-sb" --query id -o tsv
$pgId = az postgres flexible-server show -g $ResourceGroup -n "$p-pg" --query id -o tsv

Write-Host "Action group" -ForegroundColor Cyan
$ag = "$p-oncall"
$actions = @("--action", "email", "oncall", $AlertEmail)
if ($TeamsWebhook) { $actions += @("--action", "webhook", "teams", $TeamsWebhook) }
Az monitor action-group create -g $ResourceGroup -n $ag --short-name shoncall @actions -o none
$agId = az monitor action-group show -g $ResourceGroup -n $ag --query id -o tsv

function LogAlert($name, $sev, $query, $threshold, $window = "PT5M", $desc = "") {
  Az monitor scheduled-query create -g $ResourceGroup -n "$p-$name" --scopes $lawId --severity $sev --description "$desc Runbook: docs/RUNBOOK.md" `
    --condition "count 'Q' > $threshold" --condition-query Q="$query" --window-size $window --evaluation-frequency PT5M --action-groups $agId -o none
  Write-Host "  log alert $name" -ForegroundColor DarkGray
}

Write-Host "Log (KQL) alerts" -ForegroundColor Cyan
LogAlert "service-down" 1 "AppAvailabilityResults | where Success == false | summarize fails = dcount(Location) by Name | where fails >= 2" 0 "PT5M" "Service down: availability test fails from 2 locations."
LogAlert "high-failure-rate" 2 "AppRequests | summarize total=count(), failed=countif(Success==false) by AppRoleName | where total > 20 and todouble(failed)/total > 0.05" 0 "PT5M" "Failed requests above 5% for 5 minutes."
LogAlert "booking-latency" 3 "AppRequests | where AppRoleName == 'appointment-service' and Name has 'POST /v1/appointments' | summarize p95=percentile(DurationMs,95), n=count() | where n > 5 and p95 > 800" 0 "PT10M" "Booking p95 above 800 ms for 10 minutes."
LogAlert "dead-letter" 2 "AppTraces | where Message == 'event.dead_lettered'" 5 "PT10M" "More than 5 dead-lettered events in 10 minutes."
LogAlert "critical-lab-late" 1 "AppTraces | where Message == 'lab.critical_alert_late'" 0 "PT5M" "Critical lab value not acknowledged within target. Page the clinical lead."
LogAlert "llm-throttling" 3 "AppMetrics | where Name == 'sh.llm.errors' and tostring(Properties.code) == '429' | summarize e=sum(Sum) | where e > 5" 0 "PT10M" "Azure OpenAI throttling (429) sustained. Fallback to rule-based flow is automatic."
LogAlert "guardrail-spike" 3 "AppMetrics | where Name == 'sh.agent.guardrail_blocks' | summarize n=sum(Sum) | where n > 30" 0 "PT1H" "Guardrail blocks above 3x daily baseline (tune threshold after a week)."
LogAlert "suspicious-access" 2 "AppTraces | where Message == 'access.denied' | summarize n=count() by src=tostring(Properties.source_ip), role=tostring(Properties.user_role) | where n > 10" 0 "PT5M" "More than 10 forbidden accesses in 5 minutes from one source or role."
LogAlert "after-hours-access" 2 "AppTraces | where Message == 'audit.record' and tostring(Properties.action) == 'read' | extend h=datetime_part('hour', TimeGenerated + 5h + 30m) | where h >= 22 or h < 6" 20 "PT1H" "Unusual restricted-record access outside working hours."
LogAlert "container-restarts" 2 "ContainerAppSystemLogs_CL | where Reason_s in ('BackOff','ContainerTerminated') | summarize n=count() by ContainerAppName_s | where n > 3" 0 "PT15M" "More than 3 restarts in 15 minutes."
LogAlert "token-budget" 3 "AppMetrics | where Name == 'sh.llm.tokens' | summarize t=sum(Sum) | where t > 1000000" 0 "P1D" "Daily token use above budget."

Write-Host "Metric alerts" -ForegroundColor Cyan
Az monitor metrics alert create -g $ResourceGroup -n "$p-sb-backlog" --scopes $sbId --condition "max ActiveMessages > 50" --window-size 5m --evaluation-frequency 1m --severity 2 --action $agId --description "Event backlog on Service Bus. Runbook: event backlog" -o none
Az monitor metrics alert create -g $ResourceGroup -n "$p-sb-deadletter" --scopes $sbId --condition "max DeadletteredMessages > 0" --window-size 15m --evaluation-frequency 5m --severity 2 --action $agId --description "Dead-letter messages present for 15 minutes" -o none
Az monitor metrics alert create -g $ResourceGroup -n "$p-pg-cpu" --scopes $pgId --condition "avg cpu_percent > 85" --window-size 10m --evaluation-frequency 5m --severity 3 --action $agId --description "Database CPU above 85%" -o none
Az monitor metrics alert create -g $ResourceGroup -n "$p-pg-connections" --scopes $pgId --condition "avg active_connections > 40" --window-size 10m --evaluation-frequency 5m --severity 3 --action $agId --description "Connection use above 80% of B1ms limit (50)" -o none
Write-Host "Alerts created. Trigger them with the incident drill (docs/INCIDENT_DRILL.md)." -ForegroundColor Green
