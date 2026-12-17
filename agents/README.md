# Agent layer

Seven specialised agents and an orchestrator (section 5). One image (`agents/Dockerfile`) runs three ways:

| Process | `APP_MODULE` | What it does |
|---|---|---|
| Orchestrator | `orchestrator.main:app` | LangGraph workflow: input guardrails → route → agent (A2A) → output guardrails → **approval interrupt** → execute → audit. Approval queue, discharge chain, ops brief, consented preferences. |
| Agent host | `host.main:app` | The seven agents, each with an A2A agent card and JSON-RPC endpoint. Subscribes to clinical events and starts the matching workflow through the orchestrator. |
| MCP servers | `mcp_servers.main:app` | Curated, typed tools per service (`/appointment/mcp`, `/emr/mcp`, `/lab/mcp`, …). Every tool forwards the caller's token, so services enforce role and patient scope. |

## Agents

| Agent | Autonomy | Tools (MCP) | Knowledge (RAG) | Approval |
|---|---|---|---|---|
| Appointment Concierge | L3 after explicit confirmation | search_slots, book_appointment, reschedule, cancel, list_my_appointments | hospital FAQ | `book_appointment` refuses without `confirmed=true` |
| Triage Assistant | L1 | get_vitals, get_allergies, create_triage_note | triage protocol | Rules decide emergencies; nurse confirms |
| Clinical Documentation | L2 | get_encounter, get_results, save_summary_draft, get_admission_record, save_discharge_draft | – | Doctor edits and approves |
| Lab Results | L3 alert / L2 explanation | get_result, list_critical_alerts, notify_doctor, mark_alert_sent, save_explanation_draft | lab guide | Doctor releases explanation |
| Pharmacy Safety | L1 | get_prescription, get_allergies, check_stock, save_safety_review | interactions, dose ranges | Pharmacist approves/adjusts/overrides with reason |
| Billing and Insurance | L2 | get_invoice, get_charges, precheck_claim, generate_invoice | tariff and claim rules | Billing officer approves submission |
| Operations | L1 | get_occupancy, get_waiting_times, get_stock_alerts, get_lab_stats, get_billing_stats, query_metrics | – | Advisory only |

## Safety design (section 5.3)
- `shared/guardrails.py`: red-flag rules (run before the model), diagnosis/dosing output filter, prompt-injection screening,
  privacy check, tool allow-list per agent, contact-detail masking.
- Untrusted text is wrapped as data (`<untrusted_text>`), never instructions. Tool permissions come from the user's role.
- Every agent has a deterministic fallback, so the platform keeps working when Azure OpenAI is throttled or not configured
  (runbook: *LLM throttling*). The response field `mode` shows `llm`, `rules` or `foundry`.
- Model output is validated: summaries must cite known facts, bill explanations and briefs may only contain numbers that exist in the source data.

## Memory
Short-term: LangGraph checkpoints per conversation/workflow thread. Long-term: only non-clinical preferences with consent (`/v1/memory/preferences`).

## Knowledge base
`rag/knowledge/*.md` (synthetic). Local index by default; `python -m rag.ingest` loads Azure AI Search (keyword + vector).

## Foundry Agent Service
`python -m foundry.create_agent` creates the billing explanation agent; set `FOUNDRY_AGENT_ID` and `USE_FOUNDRY_BILLING_AGENT=true`.
Compare latency, control, cost and observability with the self-hosted agent in your design note.

## Evaluation
`python agents/evaluation/build_sets.py` then `python agents/evaluation/run_eval.py --base http://localhost:8800`.
