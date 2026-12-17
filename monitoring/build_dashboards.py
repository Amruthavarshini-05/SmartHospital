"""Dashboards as code (section 7.6): one spec -> six Azure Workbooks + six Grafana dashboards.

    python monitoring/build_dashboards.py

Writes:
  monitoring/workbooks/<n>-<name>.workbook.json    (gallery template, import in Azure portal)
  infra/monitoring/workbooks.arm.json              (ARM template deploying all six; used by deploy.ps1)
  monitoring/grafana/<n>-<name>.json               (provisioned automatically by docker compose)

Each panel has a KQL query (Application Insights / Log Analytics) and a PromQL query (local stack).
Table and column names follow workspace-based Application Insights; confirm them in the Logs blade.
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SVC = "{Service}"  # workbook parameter

H = lambda m: f'{{__name__=~"{m}"}}'  # noqa: E731  (tolerates exporter unit suffixes)
HTTP_COUNT = 'http_server_duration(_milliseconds)?_count'
HTTP_BUCKET = 'http_server_duration(_milliseconds)?_bucket'

DASHBOARDS = [
    {"id": 1, "name": "platform-service-health", "title": "1. Platform and Service Health", "audience": "SRE, on-call", "panels": [
        ("Request rate per service", "timechart",
         f"AppRequests | where AppRoleName in ({SVC}) or '*' in ({SVC}) | summarize requests=count() by bin(TimeGenerated, 5m), AppRoleName",
         f'sum by (service_name) (rate({H(HTTP_COUNT)}[5m]))'),
        ("Failure rate per service (%)", "timechart",
         "AppRequests | summarize failed=100.0*countif(Success==false)/count() by bin(TimeGenerated, 5m), AppRoleName",
         f'100 * sum by (service_name) (rate({{__name__=~"{HTTP_COUNT}", http_status_code=~"5.."}}[5m])) / sum by (service_name) (rate({H(HTTP_COUNT)}[5m]))'),
        ("p95 latency per service (ms)", "timechart",
         "AppRequests | summarize p95=percentile(DurationMs, 95) by bin(TimeGenerated, 5m), AppRoleName",
         f'histogram_quantile(0.95, sum by (le, service_name) (rate({H(HTTP_BUCKET)}[5m])))'),
        ("Availability tests", "table",
         "AppAvailabilityResults | summarize availability=100.0*countif(Success==true)/count(), runs=count() by Name, Location | order by availability asc",
         'up'),
        ("Replica restarts (Container Apps)", "table",
         "ContainerAppSystemLogs_CL | where Reason_s in ('BackOff','ContainerTerminated','ProbeFailed') | summarize events=count() by ContainerAppName_s, Reason_s | order by events desc",
         'changes(process_start_time_seconds[1h])'),
        ("Current revision per app", "table",
         "ContainerAppSystemLogs_CL | summarize arg_max(TimeGenerated, RevisionName_s) by ContainerAppName_s | project ContainerAppName_s, RevisionName_s, TimeGenerated",
         'count by (service_name) (target_info)'),
    ]},
    {"id": 2, "name": "api-dependency-performance", "title": "2. API and Dependency Performance", "audience": "Engineers", "panels": [
        ("Top slow operations (p95 ms)", "table",
         "AppRequests | summarize p95=percentile(DurationMs,95), calls=count() by AppRoleName, Name | top 15 by p95 desc",
         f'topk(15, histogram_quantile(0.95, sum by (le, service_name, http_route) (rate({H(HTTP_BUCKET)}[15m]))))'),
        ("Error codes by operation", "table",
         "AppTraces | where Message == 'request.error' | summarize n=count() by AppRoleName, code=tostring(Properties.error_code), op=tostring(Properties.operation) | order by n desc",
         f'sum by (service_name, http_route, http_status_code) (increase({{__name__=~"{HTTP_COUNT}", http_status_code=~"[45].."}}[1h]))'),
        ("Database query duration (p95 ms)", "timechart",
         "AppDependencies | where Type in ('postgresql','SQL','sqlite') or Target has 'postgres' | summarize p95=percentile(DurationMs,95) by bin(TimeGenerated,5m), AppRoleName",
         'histogram_quantile(0.95, sum by (le, service_name) (rate({__name__=~"db_client_operation_duration.*_bucket"}[5m])))'),
        ("Outbound dependency failures", "timechart",
         "AppDependencies | where Success == false | summarize failures=count() by bin(TimeGenerated,5m), Target",
         f'sum by (service_name) (rate({{__name__=~"http_client_duration(_milliseconds)?_count", http_status_code=~"5.."}}[5m]))'),
        ("Circuit-breaker and retry events", "table",
         "AppTraces | where Message in ('circuit.opened','dependency.call_failed') | summarize n=count() by Message, AppRoleName, dep=tostring(Properties.dependency) | order by n desc",
         'sum(rate(sh_auth_failures_total[5m]))'),
        ("Booking API p95 vs SLO (800 ms)", "timechart",
         "AppRequests | where Name has 'POST /v1/appointments' | summarize p95=percentile(DurationMs,95) by bin(TimeGenerated,5m) | extend slo=800",
         f'histogram_quantile(0.95, sum by (le) (rate({{__name__=~"{HTTP_BUCKET}", service_name="appointment-service", http_method="POST"}}[5m])))'),
    ]},
    {"id": 3, "name": "clinical-operations", "title": "3. Clinical Operations", "audience": "Administrator, managers", "panels": [
        ("Appointments booked by channel", "timechart",
         "AppMetrics | where Name == 'sh.appointments.booked' | summarize booked=sum(Sum) by bin(TimeGenerated,1h), channel=tostring(Properties.channel)",
         'sum by (channel) (increase(sh_appointments_booked_total[1h]))'),
        ("No-shows by department", "barchart",
         "AppMetrics | where Name == 'sh.appointments.noshow' | summarize noshow=sum(Sum) by department=tostring(Properties.department)",
         'sum by (department) (increase(sh_appointments_noshow_total[24h]))'),
        ("OPD wait time by department (avg min)", "barchart",
         "AppMetrics | where Name == 'sh.opd.wait_ms' | summarize avg_min=sum(Sum)/sum(ItemCount)/60000 by department=tostring(Properties.department)",
         'sum by (department) (rate({__name__=~"sh_opd_wait_ms.*_sum"}[1h])) / sum by (department) (rate({__name__=~"sh_opd_wait_ms.*_count"}[1h])) / 60000'),
        ("Lab turnaround by test group (avg min)", "barchart",
         "AppMetrics | where Name == 'sh.lab.turnaround_ms' | summarize avg_min=sum(Sum)/sum(ItemCount)/60000 by group=tostring(Properties.test_group)",
         'sum by (test_group) (rate({__name__=~"sh_lab_turnaround_ms.*_sum"}[1h])) / sum by (test_group) (rate({__name__=~"sh_lab_turnaround_ms.*_count"}[1h])) / 60000'),
        ("Critical alerts by status", "barchart",
         "AppMetrics | where Name == 'sh.lab.critical_alerts' | summarize n=sum(Sum) by status=tostring(Properties.status)",
         'sum by (status) (increase(sh_lab_critical_alerts_total[24h]))'),
        ("Bed occupancy by ward", "barchart",
         "AppMetrics | where Name == 'sh.beds.occupancy_ratio' | summarize occupancy=round(100*avg(Sum),1) by ward=tostring(Properties.ward)",
         '100 * max by (ward) (sh_beds_occupancy_ratio)'),
        ("Stock alerts", "table",
         "AppMetrics | where Name == 'sh.pharmacy.stock_low' | summarize n=sum(Sum) by category=tostring(Properties.category)",
         'sum by (category) (increase(sh_pharmacy_stock_low_total[24h]))'),
    ]},
    {"id": 4, "name": "messaging-workflow", "title": "4. Messaging and Workflow", "audience": "Engineers, SRE", "panels": [
        ("Active and dead-letter messages per entity", "timechart",
         "AzureMetrics | where ResourceProvider == 'MICROSOFT.SERVICEBUS' and MetricName in ('ActiveMessages','DeadletteredMessages') | summarize v=max(Maximum) by bin(TimeGenerated,5m), MetricName, Resource",
         'sum by (queue) (rabbitmq_queue_messages_ready)'),
        ("Publish vs consume rate", "timechart",
         "AppMetrics | where Name in ('sh.events.published','sh.events.consumed') | summarize n=sum(Sum) by bin(TimeGenerated,5m), Name",
         'sum(rate(sh_events_published_total[5m])) or sum(rate(sh_events_consumed_total[5m]))'),
        ("Event end-to-end latency p95 (ms)", "timechart",
         "AppMetrics | where Name == 'sh.events.latency_ms' | summarize avg_ms=sum(Sum)/sum(ItemCount), max_ms=max(Max) by bin(TimeGenerated,5m), event_type=tostring(Properties.event_type)",
         'histogram_quantile(0.95, sum by (le, event_type) (rate({__name__=~"sh_events_latency_ms.*_bucket"}[5m])))'),
        ("Dead-lettered events", "table",
         "AppMetrics | where Name == 'sh.events.dead_lettered' | summarize n=sum(Sum) by event_type=tostring(Properties.event_type), service=tostring(Properties.service)",
         'sum by (event_type, service) (increase(sh_events_dead_lettered_total[1h]))'),
        ("Outbox relay errors", "table",
         "AppTraces | where Message == 'outbox.relay_error' | summarize n=count() by AppRoleName, bin(TimeGenerated, 15m)",
         'sum by (service) (rate(sh_events_published_total[5m]))'),
        ("Admission saga progress", "table",
         (ROOT / "monitoring/queries/08_saga_progress.kql").read_text().split("\n", 1)[1] if (ROOT / "monitoring/queries/08_saga_progress.kql").exists() else "AppTraces | take 1",
         'sum by (event_type) (increase(sh_events_consumed_total{event_type=~"PatientAdmitted|PatientDischarged|InvoiceGenerated"}[1h]))'),
        ("SLO: events processed without dead-lettering (%)", "tile",
         "AppMetrics | where Name in ('sh.events.consumed','sh.events.dead_lettered') | summarize c=sumif(Sum, Name=='sh.events.consumed'), d=sumif(Sum, Name=='sh.events.dead_lettered') | extend slo_pct=round(100.0*c/(c+d),3)",
         '100 * sum(increase(sh_events_consumed_total[7d])) / (sum(increase(sh_events_consumed_total[7d])) + sum(increase(sh_events_dead_lettered_total[7d])))'),
    ]},
    {"id": 5, "name": "agents-llm", "title": "5. Agents and LLM", "audience": "Tech lead, AI engineers", "panels": [
        ("Agent runs by agent and status", "barchart",
         "AppMetrics | where Name == 'sh.agent.runs' | summarize runs=sum(Sum) by agent=tostring(Properties.agent), status=tostring(Properties.status)",
         'sum by (agent, status) (increase(sh_agent_runs_total[1h]))'),
        ("Agent duration p50 / p95 (ms)", "table",
         "AppDependencies | where Name == 'agent.run' or Name has 'agent.run' | summarize p50=percentile(DurationMs,50), p95=percentile(DurationMs,95) by agent=tostring(Properties.agent)",
         'histogram_quantile(0.95, sum by (le, agent) (rate({__name__=~"sh_agent_duration_ms.*_bucket"}[15m])))'),
        ("Guardrail blocks by rule", "barchart",
         "AppMetrics | where Name == 'sh.agent.guardrail_blocks' | summarize n=sum(Sum) by rule=tostring(Properties.rule)",
         'sum by (rule) (increase(sh_agent_guardrail_blocks_total[24h]))'),
        ("Human approvals and wait", "table",
         (ROOT / "monitoring/queries/09_approvals_waiting.kql").read_text().split("\n", 1)[1],
         'sum by (agent, outcome) (increase(sh_agent_approvals_total[24h]))'),
        ("Tokens and estimated cost per agent per day", "table",
         (ROOT / "monitoring/queries/11_llm_tokens_and_cost.kql").read_text().split("\n", 1)[1],
         'sum by (agent, kind) (increase(sh_llm_tokens_total[24h]))'),
        ("Model errors (429, timeout, filter)", "timechart",
         "AppMetrics | where Name == 'sh.llm.errors' | summarize n=sum(Sum) by bin(TimeGenerated,5m), code=tostring(Properties.code)",
         'sum by (code) (rate(sh_llm_errors_total[5m]))'),
        ("RAG latency and empty results", "table",
         "AppDependencies | where Name == 'rag.retrieve' | summarize p95=percentile(DurationMs,95), empty=countif(toint(Properties.hits)==0), calls=count() by index=tostring(Properties.index)",
         'sum(rate(sh_agent_runs_total{agent="concierge"}[5m]))'),
    ]},
    {"id": 6, "name": "security-audit", "title": "6. Security and Audit", "audience": "Security, compliance", "panels": [
        ("Failed logins and token errors", "timechart",
         "AppMetrics | where Name == 'sh.auth.failures' | summarize n=sum(Sum) by bin(TimeGenerated,5m), reason=tostring(Properties.reason)",
         'sum by (reason) (rate(sh_auth_failures_total[5m]))'),
        ("403 by role and service", "table",
         "AppTraces | where Message == 'access.denied' and tostring(Properties.reason) in ('role_not_allowed','patient_scope') | summarize n=count() by role=tostring(Properties.user_role), AppRoleName | order by n desc",
         'sum by (service, reason) (increase(sh_auth_failures_total{reason=~"role_not_allowed|patient_scope"}[1h]))'),
        ("Access to restricted records by role", "barchart",
         "AppTraces | where Message == 'audit.record' and tostring(Properties.action) == 'read' | summarize reads=count() by role=tostring(Properties.user_role), resource=tostring(Properties.resource_type)",
         'sum by (service) (increase(sh_auth_failures_total[1h]))'),
        ("After-hours record access", "table",
         (ROOT / "monitoring/queries/12_after_hours_record_access.kql").read_text().split("\n", 1)[1],
         'sum(increase(sh_auth_failures_total[1h]))'),
        ("Unusual access volume (reads per actor role per hour)", "timechart",
         "AppTraces | where Message == 'audit.record' | summarize n=count() by bin(TimeGenerated,1h), role=tostring(Properties.user_role)",
         'sum(rate(sh_auth_failures_total[1h]))'),
        ("Audit-event volume by service", "barchart",
         "AppTraces | where Message == 'audit.record' | summarize n=count() by AppRoleName",
         'sum by (service_name) (rate({__name__=~"http_server_duration(_milliseconds)?_count"}[1h]))'),
    ]},
]

VIS = {"timechart": "timechart", "table": "table", "barchart": "barchart", "tile": "tiles"}


def workbook(d: dict) -> dict:
    items = [{"type": 1, "content": {"json": f"## {d['title']}\nAudience: {d['audience']}. Smart Hospital platform (synthetic data)."}, "name": "title"},
             {"type": 9, "name": "parameters", "content": {"version": "KqlParameterItem/1.0", "parameters": [
                 {"id": str(uuid.uuid4()), "version": "KqlParameterItem/1.0", "name": "TimeRange", "type": 4, "isRequired": True,
                  "value": {"durationMs": 86400000}, "typeSettings": {"selectableValues": [{"durationMs": v} for v in
                                                                                         (900000, 3600000, 14400000, 86400000, 604800000, 2592000000)]}},
                 {"id": str(uuid.uuid4()), "version": "KqlParameterItem/1.0", "name": "Service", "type": 2, "multiSelect": True,
                  "quote": "'", "delimiter": ",", "value": ["*"], "query": "AppRequests | distinct AppRoleName",
                  "typeSettings": {"showDefault": False, "additionalResourceOptions": ["value::all"]},
                  "queryType": 0, "resourceType": "microsoft.operationalinsights/workspaces"}]}}]
    for i, (title, vis, kql, _prom) in enumerate(d["panels"]):
        q = kql.replace(f"AppRoleName in ({SVC}) or '*' in ({SVC})", "AppRoleName in ({Service}) or '*' in ({Service})")
        items.append({"type": 3, "name": f"panel-{i}", "customWidth": "50", "content": {
            "version": "KqlItem/1.0", "query": q, "size": 0, "title": title, "timeContextFromParameter": "TimeRange",
            "queryType": 0, "resourceType": "microsoft.operationalinsights/workspaces", "visualization": VIS[vis]}})
    return {"version": "Notebook/1.0", "items": items, "isLocked": False, "fallbackResourceIds": []}


def grafana(d: dict) -> dict:
    panels = []
    for i, (title, vis, _kql, prom) in enumerate(d["panels"]):
        ptype = {"timechart": "timeseries", "table": "table", "barchart": "bargauge", "tile": "stat"}[vis]
        panels.append({"id": i + 1, "type": ptype, "title": title, "datasource": {"type": "prometheus", "uid": "prometheus"},
                       "gridPos": {"h": 8, "w": 12, "x": (i % 2) * 12, "y": (i // 2) * 8},
                       "targets": [{"refId": "A", "expr": prom, "instant": ptype in ("table", "bargauge", "stat"),
                                    "legendFormat": "__auto"}],
                       "options": {"legend": {"displayMode": "list", "placement": "bottom"}} if ptype == "timeseries" else {}})
    return {"uid": f"sh-{d['name']}", "title": f"Smart Hospital - {d['title']}", "tags": ["smart-hospital"], "timezone": "browser",
            "schemaVersion": 39, "refresh": "30s", "time": {"from": "now-6h", "to": "now"}, "panels": panels,
            "description": f"Audience: {d['audience']}"}


def main() -> None:
    wb_dir, gf_dir = ROOT / "monitoring/workbooks", ROOT / "monitoring/grafana"
    wb_dir.mkdir(parents=True, exist_ok=True)
    gf_dir.mkdir(parents=True, exist_ok=True)
    resources = []
    for d in DASHBOARDS:
        wb = workbook(d)
        (wb_dir / f"{d['id']}-{d['name']}.workbook.json").write_text(json.dumps(wb, indent=2))
        (gf_dir / f"{d['id']}-{d['name']}.json").write_text(json.dumps(grafana(d), indent=2))
        resources.append({
            "type": "Microsoft.Insights/workbooks", "apiVersion": "2022-04-01", "kind": "shared",
            "name": f"[guid(resourceGroup().id, '{d['name']}')]", "location": "[parameters('location')]",
            "properties": {"displayName": f"Smart Hospital - {d['title']}", "category": "workbook",
                           "sourceId": "[parameters('workspaceId')]",
                           "serializedData": json.dumps(wb)},
            "tags": {"hidden-title": f"Smart Hospital - {d['title']}"}})
    arm = {"$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentTemplate.json#", "contentVersion": "1.0.0.0",
           "parameters": {"workspaceId": {"type": "string"}, "location": {"type": "string", "defaultValue": "[resourceGroup().location]"}},
           "resources": resources}
    out = ROOT / "infra/monitoring/workbooks.arm.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(arm, indent=2))
    print(f"wrote {len(DASHBOARDS)} workbooks, {len(DASHBOARDS)} grafana dashboards and {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
