# Incident drill (section 7.11)

Run each fault in the **deployed** environment. Start a stopwatch when you inject the fault; record when the alert fired,
when you knew the cause, and when service was restored. Screenshot the alert email, the dashboard and the trace.

Set variables first (PowerShell):
```powershell
$rg = "Clahan"; $p = (Get-Content infra/.deploy-Clahan.json | ConvertFrom-Json).prefix
$gw = (Get-Content infra/.deploy-Clahan.json | ConvertFrom-Json).gatewayUrl
```

| # | Fault | How to inject | Expected signal | Recovery |
|---|---|---|---|---|
| 1 | Lab service stopped | `$r = az containerapp show -g $rg -n "$p-lab" --query properties.latestRevisionName -o tsv; az containerapp revision deactivate -g $rg -n "$p-lab" --revision $r` then order tests from the Doctor UI | `sb-backlog` on `emr-events/lab-service`, availability/failure alerts, lab turnaround rises, gateway 503 for `/v1/lab` | `az containerapp revision activate ...`; watch the backlog drain; check every order arrived (no lost events) |
| 2 | Slow appointment DB | Connect with psql to the `appointment` DB and run `BEGIN; LOCK TABLE appointments IN ACCESS EXCLUSIVE MODE; SELECT pg_sleep(600);` while running `k6 run -e BASE=$gw tests/load/booking.js` | `booking-latency`, `pg` alerts; traces show long `db.query` / waiting spans | Cancel the query (`Ctrl+C` / `pg_terminate_backend`); compare dashboard 2 before/after |
| 3 | Wrong Azure OpenAI deployment for the agents | `az containerapp update -g $rg -n "$p-agents" --set-env-vars CHAT_DEPLOYMENT=does-not-exist` | `sh.llm.errors{code=deployment}`, agent errors; chat still works with "rule-based fallback" | `--set-env-vars CHAT_DEPLOYMENT=gpt-4.1-mini` (new revision) |
| 4 | 20 forged/expired tokens | `python tests/security/security_tests.py --base $gw` (sends 20 forged-token requests) | `sh.auth.failures`, `suspicious-access` alert, `access.denied` audit lines | Identify source IP in dashboard 6; confirm 401 only (no data returned) |
| 5 | Malformed event | Service Bus Explorer → topic `lab-events` → *Send messages* → body `{"event_type":"LabResultReady","data":"oops"}` | consumer `event.dead_lettered`, `dead-letter` alerts, item in SRE → Failed work | Fix validation if needed; discard or re-drive; other messages unaffected |

Locally the same faults work with `docker compose stop lab`, Prometheus alerts (http://localhost:9090/alerts) and Grafana.

## Results table (fill in)
| # | Injected at | Alert fired at | Time to detect | Cause found at | Restored at | Screenshots |
|---|---|---|---|---|---|---|
| 1 | | | | | | |
| 2 | | | | | | |
| 3 | | | | | | |
| 4 | | | | | | |
| 5 | | | | | | |

---

# Post-incident review (template)

**Incident:** e.g. Drill 1 – Lab service unavailable  **Date:**  **Severity:**  **Author:**

## Summary
Two or three sentences: what happened, impact, duration.

## Impact
Who was affected (lab orders delayed, critical alerts at risk), how many requests/events, any SLO budget consumed.

## Timeline (IST)
| Time | Event |
|---|---|
| | Fault injected |
| | Alert `sb-backlog` fired (email received) |
| | On-call opened dashboard 4, saw consume rate 0 for lab-service |
| | Application map showed lab-service with no healthy replica |
| | Revision re-activated |
| | Backlog drained, alerts resolved |

## Root cause
What failed and why (for the drill: revision deactivated; in reality, e.g. a bad deployment).

## What monitoring caught / missed
- Caught: …
- Missed or late: … (e.g. the availability test only checks the gateway, so the lab outage was first seen as backlog)

## What went well / what went badly

## Improvements (owner, due date)
| Action | Owner | Due |
|---|---|---|
| Add an availability test for `/api/platform/health` with a lab check | | |
| Alert on `sh.events.latency_ms` p95 for LabResultReady | | |
