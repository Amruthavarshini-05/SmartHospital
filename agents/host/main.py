"""Agent host: runs the seven specialised agents as A2A services.

Every agent has its own card (/agents/<name>/.well-known/agent.json) and JSON-RPC endpoint
(/agents/<name>/a2a). AGENTS_ENABLED lets you deploy the same image once per agent on Azure
(for example AGENTS_ENABLED=lab_results) or all together locally.

The host also subscribes to clinical events and starts the matching agent workflow through
the Orchestrator (so approvals, guardrails and audit always apply):
  CriticalLabValueDetected -> Lab Results Agent (critical alert, L3) + explanation draft (L2)
  LabResultReady           -> Lab Results Agent explanation draft (L2)
  PrescriptionIssued       -> Pharmacy Safety Agent review (L1)
  EncounterClosed          -> Clinical Documentation Agent encounter summary draft (L2)
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from billing_insurance.agent import agent as billing_agent
from clinical_docs.agent import agent as docs_agent
from common.app import create_service
from common.config import get_settings
from common.errors import AppError
from common.http import ServiceClient, service_token
from concierge.agent import agent as concierge_agent
from lab_results.agent import agent as lab_agent
from operations.agent import agent as ops_agent
from pharmacy_safety.agent import agent as pharmacy_agent
from shared.a2a import agent_card, parse_request, task_response
from shared.config import agent_settings
from triage.agent import agent as triage_agent

SERVICE = "agents-service"
ALL = {a.name: a for a in [concierge_agent, triage_agent, docs_agent, lab_agent, pharmacy_agent, billing_agent, ops_agent]}
enabled = agent_settings().AGENTS_ENABLED
AGENTS = ALL if enabled == "all" else {k: v for k, v in ALL.items() if k in enabled.split(",")}

router = APIRouter(tags=["a2a"])


@router.get("/agents")
async def list_agents(request: Request):
    base = str(request.base_url).rstrip("/")
    return [agent_card(a, base) for a in AGENTS.values()]


@router.get("/agents/{name}/.well-known/agent.json")
async def card(name: str, request: Request):
    if name not in AGENTS:
        raise AppError("NOT_FOUND", "Unknown agent", 404)
    return agent_card(AGENTS[name], str(request.base_url).rstrip("/"))


@router.post("/agents/{name}/a2a")
async def a2a(name: str, request: Request):
    if name not in AGENTS:
        raise AppError("NOT_FOUND", "Unknown agent", 404)
    body = await request.json()
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        return JSONResponse({"jsonrpc": "2.0", "id": body.get("id"), "error": {"code": -32001, "message": "caller identity required"}},
                            status_code=401)
    task, data, context_id = parse_request(body)
    result = await AGENTS[name].run(task, data.get("args", {}), auth[7:], data.get("context", {}))
    return task_response(body.get("id"), context_id, result)


# ------------------------------------------------------------------ event-driven starts (through the orchestrator)
async def _start(agent: str, task: str, args: dict) -> None:
    res = await ServiceClient(get_settings().ORCHESTRATOR_URL, "orchestrator").post(
        f"/v1/agents/{agent}/invoke", token=await service_token.get(), json={"task": task, "args": args}, timeout=90)
    if res.get("status") == "failed":
        # e.g. the owning service has not processed the same event yet: raise so the bus retries with backoff
        raise RuntimeError(f"{agent}/{task} failed; will retry")


async def on_critical(session, env):
    await _start("lab_results", "critical_alert", {"order_id": env["data"]["order_id"]})


async def on_result_ready(session, env):
    if not env["data"].get("critical"):  # critical orders are handled by on_critical
        await _start("lab_results", "result_ready", {"order_id": env["data"]["order_id"]})


async def on_rx(session, env):
    await _start("pharmacy_safety", "review", {"rx_id": env["data"]["prescription_id"]})


async def on_encounter_closed(session, env):
    if env["data"].get("kind", "opd") == "opd":
        await _start("clinical_docs", "encounter_summary", {"encounter_id": env["data"]["encounter_id"]})


consumers = {}
if "lab_results" in AGENTS:
    consumers.update({"CriticalLabValueDetected": on_critical, "LabResultReady": on_result_ready})
if "pharmacy_safety" in AGENTS:
    consumers["PrescriptionIssued"] = on_rx
if "clinical_docs" in AGENTS:
    consumers["EncounterClosed"] = on_encounter_closed

app = create_service(SERVICE, [router], consumers=consumers, publishes=False, title="Smart Hospital Agents (A2A host)",
                     description="Seven specialised agents exposed over A2A")
