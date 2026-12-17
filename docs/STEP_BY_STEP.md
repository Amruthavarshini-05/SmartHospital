# Smart Hospital: step-by-step guide

This guide follows the case study's 18 phases. The code for every phase is already in this repository, so each step
tells you **what to run, what to check and what evidence to capture** for the assessment. Commands are for Windows
PowerShell; macOS/Linux commands are the same unless noted.

> Keep everything synthetic. Never paste real patient data, and never commit `.env` or `infra/.deploy-*.json`.

---

## 0. What you need to prepare (one time)

| Item | Why | Where to get it |
|---|---|---|
| Python 3.12, Node 20, Git, Docker Desktop | build and run locally | python.org, nodejs.org, docker.com |
| Azure CLI (`az`) | deploy to Azure | `winget install Microsoft.AzureCLI` |
| Azure OpenAI endpoint + key | real AI in the agents (optional locally: rule-based fallback works without it) | Azure portal → **Amrutha-foundry** → *Keys and Endpoint* (endpoint looks like `https://amrutha-foundry.openai.azure.com/`) |
| Deployment names | the model the agents call | Foundry portal → *Deployments*: `gpt-4.1-mini` (chat), `text-embedding-ada-002` (embeddings) |
| An email address | Azure Monitor action group (alerts) | yours |
| GitHub repository | CI/CD and submission | github.com → New repository (private) |

Nothing else needs creating by hand: the deploy script creates the registry, database, Service Bus, Key Vault,
App Insights, Log Analytics and the Container Apps inside your resource group **Clahan** (Sweden Central).

---

## Phase 1 – Plan, team and repository
1. Unzip the project and push it to your GitHub repository:
   ```powershell
   cd smart-hospital
   git init; git add .; git commit -m "Smart Hospital platform"
   git branch -M main; git remote add origin https://github.com/<you>/smart-hospital.git; git push -u origin main
   ```
2. GitHub → *Settings → Branches*: protect `main`, require a pull request review and the `ci` check.
3. Create a GitHub Project board and copy the user stories from section 2 of the case study (PAT-1 … AG-7) as items.
   Each acceptance criterion maps to a test in `tests/e2e/run_scenarios.py` or `agents/evaluation/`.
4. Fill in the ownership table in `README.md`.
5. Definition of Done (put it in the README or your board): tests pass, `/health` and `/ready` work, telemetry and
   structured logs present, README and `openapi.json` updated, no secrets in code, security checks pass.
6. Synthetic data plan: `common/common/synthetic.py` (fixed seed 20261217): 40 patients, 10 doctors in 8 departments,
   14 drugs, 11 lab tests with reference and critical ranges, 5 wards / 44 beds, 13 demo users. Services seed themselves on first start.

**Checkpoint evidence:** repository screenshot, board screenshot, ownership table.

## Phase 2 – Azure foundation
Run once from the repository root:
```powershell
az login
az account set --subscription "<your training subscription>"
$env:AOAI_API_KEY = "<key from Amrutha-foundry>"      # stays in this terminal only
./infra/azure/deploy.ps1 -ResourceGroup Clahan -Location swedencentral `
    -AoaiEndpoint "https://amrutha-foundry.openai.azure.com/" -AlertEmail "you@example.com"
```
What it does (and re-runs safely): Log Analytics + workspace-based App Insights, ACR, user-assigned managed identity,
Container Apps environment, Service Bus (7 topics, one subscription per consumer, max delivery 5, dead-lettering),
PostgreSQL Flexible Server B1ms with 12 databases, Storage, Key Vault with all secrets, image builds, 14 Container Apps,
6 Workbooks, availability tests and (with `-AlertEmail`) the alert rules. Add `-WithSearch` to create Azure AI Search.

Contributor-only note: if creating role assignments is not allowed, the script automatically uses Key Vault access
policies (managed identity still reads secrets), ACR admin credentials and a Service Bus connection string. Mention this
in your design note as a conscious trade-off.

If PowerShell blocks scripts: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

**Checkpoint evidence:** resource group screenshot; in Service Bus Explorer send/receive a test message on `appointment-events`;
in Foundry playground send a test prompt to `gpt-4.1-mini`.

## Phase 3 – Service template and shared libraries
Already built in `common/common/`:
`config.py`, `logging.py` (JSON logs), `telemetry.py` + `metrics.py`, `errors.py` (error taxonomy), `auth.py`
(JWT + `require_role`), `http.py` (timeouts, retries, circuit breaker), `events.py` (envelope, outbox relay,
idempotent consumer), `bus.py` (Service Bus / RabbitMQ / file bus), `app.py` (`create_service`: health, ready,
correlation-id middleware, failed-work re-drive). Every service is ~200-500 lines of business logic on top.

**Checkpoint:** run `python -m pytest -q tests/unit tests/contract` (54 tests) and show a log line with `correlation_id`.

## Phase 4 – Identity service and gateway
- Identity issues RS256 JWTs (30 min), publishes JWKS, audits sign-ins; demo users in `synthetic.py`.
- The gateway (`services/gateway`) validates tokens, rate-limits, limits body size, adds correlation ids and serves the UI.
- Optional API Management in front: `./infra/azure/apim.ps1 -ResourceGroup Clahan` (validate-jwt, rate-limit, size limit).

**Checkpoint:** `python tests/security/security_tests.py --base https://<gateway>` → 401 without token, 403 with wrong role,
tampered token rejected. Find the `access.denied` lines in Logs (query 5).

## Phase 5 – Core services
Patient (duplicate check, consent), Doctor/Staff (14-day slot horizon), Appointment (search, book, reschedule, cancel,
check-in, waiting list). Double booking is blocked by a partial unique index → 409.

**Checkpoint:** `python tests/integration/test_concurrency.py --base https://<gateway>` → exactly 1 success, 19 × 409.

## Phase 6 – Clinical services
EMR (encounters, vitals, notes with amendment history, allergies shown prominently, orders, prescriptions, summary drafts),
Lab (reference ranges, abnormal/critical flags, `CriticalLabValueDetected`, late-alert job), Pharmacy (queue, safety review,
verify/override with reason, dispense, reorder events). Every read/write of restricted data writes an `audit_log` row and an `audit.record` log.

## Phase 7 – Billing, Bed/Ward, Notification
Billing collects charges from events and generates itemised invoices with a PDF, payments, claim pre-check and a mock
insurer. Bed/Ward enforces one patient per bed. Notification schedules reminders 24 h and 2 h before visits, retries with
backoff, and is idempotent (one dedupe key per message).

## Phase 8 – Event-driven integration
Topology in `common/common/topology.py`; schemas in `events/schemas/` (regenerate with `python events/build_schemas.py`).
Saga: admission → charges → discharge → invoice; compensation `POST /v1/admissions/{id}/cancel` → `AdmissionCancelled`
→ billing voids charges.

**Failure tests:** stop a consumer (`$rev = az containerapp show -g Clahan -n <prefix>-notification --query properties.latestRevisionName -o tsv; az containerapp revision deactivate -g Clahan -n <prefix>-notification --revision $rev`),
book, then `az containerapp revision activate ...` → reminder sent once (T3). Locally: `docker compose stop notification` / `start`. Publish a malformed event (drill 5) → dead-letter queue + alert.

## Phase 9 – Containerise and run locally
```powershell
copy .env.example .env     # set PG_PASSWORD, SERVICE_ACCOUNT_PASSWORD, PATIENT_REF_HMAC_KEY (+ AOAI_* optional)
docker compose up --build
python tests/e2e/run_scenarios.py --base http://localhost:8800
```
All 36 checks should pass. Without Docker: `python scripts/run_lite.py --reset`.

## Phase 10 – Deploy with CI/CD
- `.github/workflows/ci.yml`: lint, unit + contract tests, integration smoke of the whole platform, privacy test,
  UI build, image build + Trivy scan.
- `.github/workflows/deploy.yml`: OIDC login, `az acr build` tagged with the commit SHA, new revisions, smoke test,
  automatic rollback. Needs repository variables `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`,
  `RESOURCE_GROUP=Clahan`, `PREFIX=<prefix from infra/.deploy-Clahan.json>` and a federated credential on an app
  registration. If your training tenant does not let you create one, deploy updates with `./infra/azure/update.ps1`
  and show the CI workflow plus the script as the pipeline.

## Phase 11 – Observability instrumentation
`setup_telemetry()` runs in every service: Azure Monitor OpenTelemetry on Azure, OTLP → collector → Jaeger/Prometheus
locally. Custom metrics use the exact names of section 7.3. Logs are JSON with `trace_id`, `correlation_id`,
`patient_ref` (keyed hash) and never names, phones, notes or values.

**Checkpoint:** Application Insights → *Transaction search* → open a booking → one end-to-end trace through gateway,
appointment service, outbox publish, Service Bus, notification consume. Run `monitoring/queries/14_telemetry_privacy_check.kql` → 0 rows.

## Phase 12 – Agent foundations
MCP servers (`agents/mcp_servers`), RAG (`agents/rag`, run `python -m rag.ingest` from `agents/` if you created AI Search),
guardrails (`agents/shared/guardrails.py`), memory (LangGraph checkpoints + consented preferences), base agent with telemetry.

## Phase 13 – The seven agents
See `agents/README.md`. Each has a golden set: `python agents/evaluation/build_sets.py` then
`python agents/evaluation/run_eval.py --base https://<gateway>`.

## Phase 14 – Orchestration, A2A, approvals, Foundry
- LangGraph graph with interrupt before `approval` (`agents/orchestrator/graph.py`).
- Agents expose A2A cards: `GET /agents/<name>/.well-known/agent.json` on the agents app.
- Foundry Agent Service: from `agents/`, `az login`, set `FOUNDRY_PROJECT_ENDPOINT` (Foundry portal → project overview),
  `python -m foundry.create_agent`, then set `FOUNDRY_AGENT_ID` and `USE_FOUNDRY_BILLING_AGENT=true` on the agents app
  (`az containerapp update -n <prefix>-agents --set-env-vars FOUNDRY_PROJECT_ENDPOINT=... FOUNDRY_AGENT_ID=... USE_FOUNDRY_BILLING_AGENT=true`).
  The agents app needs an identity with the *Azure AI User* role on the project for this; if you can't assign it, demo it locally after `az login`.
- Chains: discharge chain (`POST /v1/chains/discharge`, sequential) and operations brief (parallel fan-out).

## Phase 15 – Dashboards, logs, error tracking
Six Workbooks are deployed by `deploy.ps1` (portal → Monitor → Workbooks → *Smart Hospital - …*). Regenerate them from
one spec with `python monitoring/build_dashboards.py`. The same six dashboards appear in local Grafana.
Query pack: `monitoring/queries/` (6 reference + 8 own). Error taxonomy: `docs/ERROR_CATALOGUE.md`.
Failed work (dead letters, failed notifications, expired approvals) is listed and re-driven in the SRE view of the UI.

## Phase 16 – Alerts, SLOs, runbook, drill
`./infra/azure/alerts.ps1 -ResourceGroup Clahan -AlertEmail you@example.com` creates the action group and every alert in
section 7.7. SLO tiles: dashboards 1 and 4. Runbook: `docs/RUNBOOK.md`. Drill: `docs/INCIDENT_DRILL.md` (record times,
take screenshots, write one post-incident review from the template).

## Phase 17 – Testing, security, evaluation
| Level | Command |
|---|---|
| Unit + contract | `python -m pytest -q tests/unit tests/contract` |
| Integration (T1) | `python tests/integration/test_concurrency.py --base <url>` |
| End to end (scenarios 1-5) | `python tests/e2e/run_scenarios.py --base <url>` |
| Security | `python tests/security/security_tests.py --base <url>` |
| Load | `k6 run -e BASE=<url> tests/load/booking.js` (or Locust) |
| Privacy (T9) | `python tests/security/telemetry_privacy.py .lite` locally, KQL 14 on Azure |
| Agent evaluation | `python agents/evaluation/run_eval.py --base <url>` → `agents/evaluation/report.md` |
Fill in `docs/TEST_REPORT.md`.

## Phase 18 – Demo and handover
30-minute demo script: `docs/DEMO_SCRIPT.md`. Design note: `docs/DESIGN_NOTE.md` (edit with your own findings).
After the demo: `./infra/azure/teardown.ps1 -ResourceGroup Clahan` (deletes only resources with your prefix).

---

## Troubleshooting quick list
| Symptom | Fix |
|---|---|
| `docker compose up` fails on port 8800/3000 | change the left side of the port mapping in `docker-compose.yml` |
| Agents answer with "rule-based fallback" | `AOAI_ENDPOINT`/`AOAI_API_KEY` not set or wrong deployment name; check `sh.llm.errors` |
| Container App stuck "Activating" | `az containerapp logs show -n <prefix>-<app> -g Clahan --follow`; usually a DB or secret typo |
| `az acr build` slow | normal for 12 images (~15-25 min first time); later use `update.ps1 -Only <image>` |
| Postgres create fails (quota/region) | try `-Location` of the shared RG region or ask the trainer; B1ms is the smallest SKU |
| No data in App Insights | wait 2-5 min; check the `appinsights-cs` secret; use Live Metrics |
