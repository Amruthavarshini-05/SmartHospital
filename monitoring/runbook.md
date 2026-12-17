# Runbook (section 7.11)

Every alert links here. Use dashboards → traces → logs: metrics say *something* is wrong, traces say *where*, logs say *why*.
All three share `trace_id` and `correlation_id`. Telemetry contains no patient identity: follow a case with `patient_ref`.

Escalation contacts: fill in for your team.

| Role | Name | Contact |
|---|---|---|
| Service owners | | |
| Platform owner | | |
| Clinical lead (fictional) | | |
| Security contact | | |

---

## Service down or high failure rate
**Alerts:** `service-down` (Sev 1), `high-failure-rate` (Sev 2). **Dashboards:** 1 Platform health, Application map.
1. Confirm: App Insights → *Failures* → which service, which exception/error code? Was there a deployment
   (dashboard 1 "Current revision")? `az containerapp revision list -g Clahan -n <prefix>-<app> -o table`.
2. Logs: `AppTraces | where AppRoleName == '<service>' and SeverityLevel >= 3 | order by TimeGenerated desc | take 50`.
3. Mitigate: roll back `az containerapp revision activate -g Clahan -n <app> --revision <previous>`
   (traffic set to 100 % on it), or restart `az containerapp revision restart ...`, or scale up `--min-replicas 2`.
4. Escalate to the service owner if not resolved in 15 minutes.

## Booking latency
**Alert:** `booking-latency` (Sev 3, p95 POST /v1/appointments > 800 ms for 10 min). **Dashboard:** 2 API performance.
1. Open a slow request in *Performance* → end-to-end transaction. Slow `db.query` spans → database (next section);
   slow `doctor-service` dependency → that service; long gaps → CPU throttling (dashboard 1 CPU).
2. Mitigate: scale the appointment app, fix the slow query, check PostgreSQL CPU/connection alerts.

## Database pressure
**Alerts:** `pg-cpu` (>85 %), `pg-connections` (>80 % of 50 on B1ms). Find the noisy service in dashboard 2
"Database query duration"; reduce pool size (`pool_size` in `common/db.py`), scale the server SKU temporarily, kill long queries
(`SELECT pid, now()-query_start, query FROM pg_stat_activity ORDER BY 2 DESC;` then `SELECT pg_terminate_backend(pid)`).

## Dead-letter messages
**Alerts:** `dead-letter` (log), `sb-deadletter` (metric). **Dashboard:** 4 Messaging.
1. Is it one bad message or a broken consumer? UI → SRE → *Platform health* → *Failed work* shows the event type and error;
   Service Bus Explorer → subscription → *Dead-letter* shows the message and `DeadLetterReason`.
2. Malformed payload (poison): fix the producer or the consumer's validation, then discard.
3. Consumer bug: deploy the fix, then **Re-drive** in the SRE view (or `POST /api/x/<service>/v1/admin/failed-work/<id>/redrive`).
   Consumers are idempotent, so replaying is safe.

## Event backlog
**Alert:** `sb-backlog` (active messages > 50) / oldest message age on lab and prescription topics.
1. Dashboard 4: publish vs consume rate. Are consumer replicas running? Is the database slow?
2. Mitigate: scale consumers (`az containerapp update -n <prefix>-lab --min-replicas 2`), fix the slow query, pause producers if needed.
3. Confirm the backlog drains and `sh.events.latency_ms` returns to normal.

## Critical lab alert late
**Alert:** `critical-lab-late` (Sev 1). **Dashboard:** 3 Clinical operations "Critical alerts by status".
1. Trace the event: query 3 with the correlation id from the `lab.critical_alert_late` log → did `CriticalLabValueDetected`
   reach the agents service? Did `notify_doctor` run? Did the doctor's notification get created?
2. Mitigate: re-send manually (Doctor → Alerts), **phone the ordering doctor**, fix the failing hop (agents app, notification app, Service Bus).
3. Escalate to the clinical lead and the service owner immediately.

## LLM throttling
**Alert:** `llm-throttling` (429 > 10 % for 10 min). **Dashboard:** 5 Agents and LLM.
1. `AppMetrics | where Name == 'sh.llm.errors' | summarize sum(Sum) by tostring(Properties.code)` and the deployment's quota in Foundry.
2. Mitigate: agents already fall back to rule-based flows (booking keeps working; responses show `mode: rules`).
   Reduce parallelism (scale agents app down), raise the deployment's TPM, or lower `MAX_TOKENS_PER_REQUEST`.
3. A wrong deployment name shows code `deployment`: fix `CHAT_DEPLOYMENT` and deploy a new revision.

## Guardrail spike
Dashboard 5 "Guardrail blocks by rule". Red-flag spikes may be genuine (surge) – inform the clinical lead. Injection/privacy
spikes from one source → treat as *suspicious access*.

## Suspicious access
**Alerts:** `suspicious-access`, `after-hours-access` (Sev 2). **Dashboard:** 6 Security and audit.
1. Who (role, source IP), which records (`audit_log` table of the service), when.
2. Mitigate: disable the account (`identity` DB: `UPDATE users SET active=false WHERE username='...'`), rotate keys if a
   token leaked (delete the row in `signing_keys` → new key on restart; all tokens become invalid), review the audit log.
3. Inform the security contact; confirm no data was returned (403/401 in the logs).

## Container instability
**Alert:** `container-restarts` (>3 in 15 min). `az containerapp logs show -g Clahan -n <app> --type system` → OOM? Raise memory.
Probe failures? Check `/ready` dependencies. Image pull errors? AcrPull / registry secret.

## Token or cost budget
**Alert:** `token-budget`. Dashboard 5 "Tokens and estimated cost". Lower `DAILY_TOKEN_BUDGET` per agent or move
low-value tasks to the rule-based path.

---

## Service level objectives (section 7.8)
| SLI | Target | Window | Where |
|---|---|---|---|
| Gateway availability (health checks) | 99.5 % | 30 days | availability tests, dashboard 1 |
| Booking requests < 800 ms | 95 % | 30 days | dashboard 2 |
| Booking requests non-5xx | 99 % | 30 days | dashboard 1 |
| Lab results in EMR within 60 s | 95 % | 7 days | `sh.events.latency_ms` (LabResultReady) |
| Critical alerts to a doctor within 1 min | 99 % | 7 days | dashboard 3 |
| Events processed without dead-lettering | 99.9 % | 7 days | dashboard 4 tile |
| Agent requests without system error | 97 % | 7 days | dashboard 5 |
| Time to detect a drill incident | ≤ 5 min | per drill | drill report |
