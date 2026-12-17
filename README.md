# CityCare Smart Hospital Platform (Milestone 3)

Microservices, AI agents, monitoring and observability on Microsoft Azure. Fictional hospital, **synthetic data only**,
decision support only: never use it for real clinical decisions.

**Start here:** [`docs/STEP_BY_STEP.md`](docs/STEP_BY_STEP.md) takes you from an empty machine to the deployed platform, the demo and the deliverables.

```mermaid
flowchart LR
  U[Patients and staff<br/>web UI] --> APIM[API Management<br/>optional] --> GW[Gateway + UI<br/>JWT, rate limit]
  GW --> ID[Identity] & PAT[Patient] & DOC[Doctor/Staff] & APP[Appointment] & EMR[EMR] & LAB[Lab] & PH[Pharmacy] & BIL[Billing] & BED[Bed/Ward] & NOT[Notification]
  GW --> ORC[Orchestrator<br/>LangGraph + approvals]
  ORC -- A2A --> AG[7 agents]
  AG -- MCP --> MCP[MCP servers] --> APP & EMR & LAB & PH & BIL & BED & NOT
  AG --> AOAI[Azure OpenAI] & SRCH[AI Search / local RAG]
  APP & EMR & LAB & PH & BIL & BED & PAT -- outbox --> SB[(Service Bus topics)]
  SB --> EMR & LAB & PH & BIL & NOT & AG
  subgraph each service
    DB[(own PostgreSQL DB)]
  end
  ALL[every service and agent] -. OpenTelemetry .-> MON[App Insights / Log Analytics<br/>Workbooks, alerts]
```

## What is in the box

| Area | Where |
|---|---|
| 10 business services + gateway (FastAPI, database per service, outbox, idempotent consumers) | `services/` |
| Shared standards library (logging, telemetry, auth, events, resilience, service template) | `common/` |
| 7 agents + orchestrator, MCP servers, A2A, RAG, guardrails, memory, Foundry option, evaluation sets | `agents/` |
| Web UI for all nine personas (React) | `frontend/` (built into the gateway image) |
| Local platform: Postgres, RabbitMQ, OTel collector, Jaeger, Prometheus, Grafana | `docker-compose.yml`, `infra/local/` |
| Azure deployment (one resource group, Contributor rights), alerts, APIM, teardown | `infra/azure/*.ps1` |
| Monitoring pack: 6 dashboards (Workbooks + Grafana), 14 KQL queries, alert rules, runbook, error catalogue | `monitoring/`, `docs/` |
| CI/CD (GitHub Actions with OIDC, image scan, smoke test, rollback) | `.github/workflows/` |
| Tests: unit, contract, integration (T1), e2e scenarios 1-5, security, load (k6/Locust), agent evaluation | `tests/`, `agents/evaluation/` |

## Quick start (local)

```powershell
copy .env.example .env        # set the three passwords; Azure OpenAI values optional
docker compose up --build
```
Open http://localhost:8800 and click a demo person (password for all: `Passw0rd!`). Then run the scenarios:
```powershell
pip install httpx
python tests/e2e/run_scenarios.py --base http://localhost:8800
```
No Docker? `pip install -e common -r agents/requirements.txt reportlab bcrypt` then `python scripts/run_lite.py --reset`
(every service as a local process with SQLite and a file-based message bus; build the UI first with `cd frontend && npm install && npm run build`).

## Ports (local)
| URL | What |
|---|---|
| http://localhost:8800 | UI and API (`/api/docs` for the gateway) |
| http://localhost:3000 | Grafana (admin / `GRAFANA_ADMIN_PASSWORD`) – 6 dashboards in folder *Smart Hospital* |
| http://localhost:16686 | Jaeger traces |
| http://localhost:9090 | Prometheus (alerts tab shows local alert rules) |
| http://localhost:15672 | RabbitMQ (guest/guest) – queues, dead-letter queues |

8800 is used instead of 8080 so it doesn't clash with other local apps.

## Ownership table (fill in for your team)
| Area | Owner |
|---|---|
| Identity, Patient, Doctor/Staff, Appointment | |
| EMR, Lab, Pharmacy | |
| Billing, Bed/Ward, Notification | |
| Agent layer | |
| Platform (Azure, CI/CD) | |
| Observability | |
