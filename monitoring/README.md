# Monitoring pack

| Item | Location |
|---|---|
| Instrumentation (traces, metrics, logs) | `common/common/telemetry.py`, `metrics.py`, `logging.py` |
| Six dashboards (spec → Azure Workbooks + Grafana) | `build_dashboards.py` → `workbooks/`, `grafana/`, `../infra/monitoring/workbooks.arm.json` |
| Query pack (6 reference + 8 own) | `queries/*.kql` |
| Alert rules | Azure: `../infra/azure/alerts.ps1`; local: `alerts/prometheus-alerts.yml` |
| Runbook, SLOs | `runbook.md` (copy of `docs/RUNBOOK.md`) |
| Error catalogue and cost controls | `error_catalogue.md` |
| Incident drill + post-incident review template | `../docs/INCIDENT_DRILL.md` |

Import a Workbook by hand: Azure portal → Monitor → Workbooks → New → Advanced editor → paste a file from `workbooks/` → Apply → Save.
