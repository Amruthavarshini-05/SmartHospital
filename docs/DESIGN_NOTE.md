# Design note

Edit this with your own observations from the deployed system (marked *TODO*). It covers the points the rubric asks for:
service boundaries, event design, agent safety decisions, what monitoring revealed, trade-offs and improvements.

## 1. Service boundaries
Ten business services follow the hospital's departments and data ownership: Identity, Patient, Doctor/Staff, Appointment,
EMR, Lab, Pharmacy, Billing, Bed/Ward, Notification. Each owns one PostgreSQL database; there are no cross-service joins.
- **Slots vs appointments:** Doctor/Staff owns availability; Appointment owns bookings. Search asks Doctor/Staff for open
  slots and removes the ones it has booked. The double-booking guarantee lives where the write happens: a partial unique
  index on `appointments(slot_id)` for active bookings (409 on a race; 20 parallel requests → exactly 1 success).
- **Clinical record vs lab/pharmacy:** EMR owns orders and prescriptions as clinical facts; Lab and Pharmacy keep their own
  working copies created from events (`LabOrdered`, `PrescriptionIssued`). Lab values live only in Lab; EMR stores a reference and flags.
- **Billing** never calls clinical services for amounts: charges come from events (consultation, lab, dispensed medicine,
  bed days). The one synchronous call (doctor's consultation fee) has a tariff fallback.
- **Gateway** is the only public ingress and also serves the UI, so the browser never needs CORS or service URLs.

## 2. Event design
- Facts in the past tense, one topic per producing domain, one subscription per consumer (`common/topology.py`).
- Common envelope with `event_id`, `event_version`, `correlation_id`, W3C `traceparent` and a pseudonymous `patient_ref`.
  Events carry identifiers only: no names, notes or lab values (`CriticalLabValueDetected` carries `value_ref`, the agent reads the value via the API).
- **Outbox** in the same transaction as the business change; relay with `SKIP LOCKED` so replicas don't double-publish.
- **Idempotent consumers:** `processed_events(event_id, subscription)` written in the handler's transaction; duplicate deliveries are ignored.
- **Retries and dead-lettering:** backoff, max delivery 5, poison messages (bad envelope) go straight to dead-letter;
  every dead letter is copied to `failed_work` and can be re-driven from the SRE view.
- **Saga by choreography:** admission → charges accumulate → discharge → invoice; compensation `AdmissionCancelled` voids charges.
- Consumer-driven schemas in `events/schemas`; the contract test validates every event captured during the integration run.

## 3. Agent safety decisions
- **Rules before the model:** red-flag regexes run in the orchestrator's input guard *and* inside the triage agent;
  only rules can declare an emergency (the model can at most suggest "urgent").
- **Humans decide on clinical matters:** summaries, patient-facing lab explanations and claim submissions pause the
  LangGraph workflow (interrupt before `approval`) until the right role approves; the action then runs with the approver's token.
- **Identity flows end to end:** the user's token travels over A2A and MCP; services enforce role and patient scope, so an
  agent can never see more than the user. Tool allow-lists per agent; write tools validate inputs (`confirmed=true` for booking).
- **Grounding checks in code:** summaries must cite known facts; every number in a bill explanation or ops brief must exist in the source data; otherwise the deterministic template is used.
- **Prompt injection:** free text is wrapped as `<untrusted_text>`; injection patterns are flagged and requests to reveal prompts are refused.
- **Graceful degradation:** every agent has a rule-based path, used when Azure OpenAI is not configured, throttled or failing.
  This keeps booking available during LLM incidents (runbook) and makes the platform testable without keys.
- **Over-reliance:** every AI output is labelled (violet rule in the UI, `ai_generated` flag, disclaimer), approvals are audited.

## 4. Security and privacy (regulatory awareness)
RS256 JWTs (30 min), validated at the gateway and in each service; deny by default; 403s audited. Secrets in Key Vault read by
managed identity. Append-only `audit_log` in every service for each read/write of restricted data. Telemetry uses a keyed hash
(`PATIENT_REF_HMAC_KEY`) and the formatter drops personal fields; the privacy test (T9) scans logs for synthetic names/phones.
These controls map to purpose limitation, data minimisation, security safeguards and accountability in India's DPDP Act
(and HIPAA/GDPR equivalents). No real compliance is claimed.

## 5. Trade-offs
| Decision | Why | Cost |
|---|---|---|
| One PostgreSQL server, one database per service | B1ms fits the training budget | shared blast radius for server-level incidents |
| Key Vault access policies, ACR admin credentials, Service Bus connection string | Contributor-only training subscription cannot create role assignments | weaker than RBAC + managed identity everywhere; documented to change when Owner is available |
| One agents image, three apps | simpler build, same standards | agents scale together unless `AGENTS_ENABLED` is used per app |
| LangGraph `MemorySaver` | simple; approvals also stored in the DB and executed directly if a checkpoint is lost | conversation memory lost on restart (acceptable: short-term) |
| Gateway in Python + optional APIM | works locally and on Azure identically | APIM adds cost/latency; both validate tokens (defence in depth) |
| Deterministic fallbacks | safety, testability, resilience | less natural language when the model is off |

## 6. What monitoring revealed (TODO: fill in from your drill and load test)
- e.g. *The first load test showed p95 booking at … ms; traces showed time in the Doctor/Staff slot lookup; we … and p95 dropped to … ms.*
- e.g. *Drill 1: backlog alert fired after … min; the availability test did not catch the lab outage, so we added …*

## 7. Self-hosted vs Foundry-hosted agent (TODO: measure)
| | Self-hosted (Container Apps) | Foundry Agent Service |
|---|---|---|
| Latency p95 | | |
| Control (tools, guardrails) | full: code-level guardrails, MCP, A2A | instructions + tools configured in Foundry |
| Cost | container + tokens | tokens + agent service |
| Observability | our spans and metrics end to end | Foundry tracing + our wrapper span `agent.run (billing_insurance_foundry)` |

## 8. Improvements
Microsoft Entra ID instead of the custom identity service; private endpoints for PostgreSQL and Service Bus; Alembic
migrations as a pipeline step; Redis cache for slot search; field-level encryption of insurance ids; Azure Managed Grafana;
Microsoft Agent Framework version of the operations agent; clinician feedback loop on agent outputs.
