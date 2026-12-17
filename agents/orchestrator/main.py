"""Orchestrator Agent service: chat entry point, agent selection, approvals, chains and memory.
Routes only; it never changes clinical data itself (approved actions run with the approver's token)."""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from common.app import create_service
from common.audit import audit
from common.auth import Principal, require_role
from common.bus import dumps
from common.config import get_settings
from common.db import FailedWork, get_session, session_factory, utcnow
from common.errors import AppError, not_found
from common.http import ServiceClient, service_token
from common.logging import log_event
from shared.config import agent_settings

from .graph import execute_action, graph, record_approval_metrics
from .store import Approval, Preference, approval_dict

SERVICE = "orchestrator"
AGENT_ROLES = {
    "concierge": {"chat": ("patient", "receptionist")},
    "triage": {"triage": ("nurse", "doctor", "patient")},
    "clinical_docs": {"encounter_summary": ("doctor", "service"), "discharge_summary": ("doctor", "service")},
    "lab_results": {"critical_alert": ("service",), "result_ready": ("service", "doctor"), "patient_results": ("patient",)},
    "pharmacy_safety": {"review": ("pharmacist", "service")},
    "billing_insurance": {"precheck": ("billing_officer", "service"), "explain_bill": ("billing_officer", "patient"),
                          "discharge_billing": ("service", "billing_officer")},
    "operations": {"brief": ("administrator", "service"), "surge_check": ("administrator", "service")},
}


def _user(p: Principal) -> dict:
    return {"sub": p.sub, "role": p.role, "patient_id": p.patient_id, "doctor_id": p.doctor_id}


async def _store_approval(result: dict, thread_id: str | None, agent: str) -> Approval:
    ap = result["approval"]
    timeout = agent_settings().APPROVAL_TIMEOUT_MIN
    a = Approval(id="AP-" + uuid.uuid4().hex[:8].upper(), thread_id=thread_id, agent=agent, kind=ap["kind"], role=ap["role"],
                 target_doctor_id=ap.get("target_doctor_id"), patient_id=ap.get("patient_id"), title=ap["title"][:200],
                 summary=ap.get("summary", "")[:500], draft=ap.get("draft"),
                 payload={k: v for k, v in ap.items() if k not in ("draft",)}, expires_at=utcnow() + timedelta(minutes=timeout))
    async with session_factory()() as s:
        s.add(a)
        await s.commit()
    log_event("approval.queued", agent=agent, kind=a.kind, role=a.role, approval_id=a.id)
    return a


async def run_workflow(p: Principal, *, mode: str, agent: str | None = None, task: str | None = None, args: dict | None = None,
                       message: str = "", thread_id: str | None = None) -> dict:
    thread_id = thread_id or f"wf-{uuid.uuid4().hex}"
    config = {"configurable": {"thread_id": thread_id, "token": p.token}}
    inp = {"mode": mode, "message": message, "agent": agent, "task": task, "args": args or {}, "user": _user(p),
           "result": {}, "needs_approval": False, "decision": None, "executed": None, "red_flags": [], "blocked": False}
    final = await graph.ainvoke(inp, config)
    snap = await graph.aget_state(config)
    if snap.next and "approval" in snap.next:
        result = final["result"]
        a = await _store_approval(result, thread_id, final.get("agent") or agent)
        return {**result, "status": "awaiting_approval", "approval_id": a.id, "thread_id": thread_id}
    resp = final.get("response") or final.get("result") or {}
    if resp.get("status") == "escalated":
        await _escalate(p, final)
    return {**resp, "thread_id": thread_id}


async def _escalate(p: Principal, state: dict) -> None:
    """Red flags: queue an escalation for nurses and send an urgent in-app alert."""
    flags = state.get("red_flags") or (state.get("result") or {}).get("data", {}).get("red_flags", [])
    a = Approval(id="AP-" + uuid.uuid4().hex[:8].upper(), agent="triage", kind="escalation", role="nurse",
                 patient_id=p.patient_id, title=f"EMERGENCY red flag reported by {'patient ' + p.patient_id if p.patient_id else p.role}",
                 summary="Red flags: " + ", ".join(flags), payload={"red_flags": flags, "action": {"type": "acknowledge_escalation"}},
                 expires_at=utcnow() + timedelta(minutes=15))
    async with session_factory()() as s:
        s.add(a)
        await s.commit()
    try:
        await ServiceClient(get_settings().NOTIFICATION_URL, "notification-service").post(
            "/v1/notifications", token=await service_token.get(),
            json={"recipient_type": "role", "recipient_id": "nurse", "priority": "urgent", "channel": "inapp",
                  "message": f"Emergency red flag ({', '.join(flags)}) reported via chat. Contact the patient now."})
    except Exception:  # noqa: BLE001
        pass
    log_event("triage.escalated", red_flags=",".join(flags), approval_id=a.id)


router = APIRouter(prefix="/v1", tags=["orchestrator"])


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: str = Field(default="default", max_length=60)


@router.post("/chat")
async def chat(body: ChatIn, p: Principal = Depends(require_role("patient", "receptionist", "nurse"))):
    return await run_workflow(p, mode="chat", message=body.message, thread_id=f"chat-{p.sub}-{body.session_id}")


class InvokeIn(BaseModel):
    task: str
    args: dict = Field(default_factory=dict)


@router.post("/agents/{name}/invoke")
async def invoke(name: str, body: InvokeIn, request: Request,
                 p: Principal = Depends(require_role("patient", "doctor", "nurse", "pharmacist", "billing_officer",
                                                     "administrator", "receptionist", "service"))):
    roles = AGENT_ROLES.get(name, {}).get(body.task)
    if roles is None:
        raise AppError("NOT_FOUND", f"Unknown agent task {name}/{body.task}", 404)
    if p.role not in roles:
        raise AppError("AUTH_FORBIDDEN", "Your role cannot run this agent task", 403)
    return await run_workflow(p, mode="invoke", agent=name, task=body.task, args=body.args)


@router.get("/agents")
async def agents(p: Principal = Depends(require_role("administrator", "sre", "doctor", "nurse", "pharmacist", "billing_officer"))):
    import httpx

    async with httpx.AsyncClient(timeout=5) as c:
        r = await c.get(f"{get_settings().AGENTS_URL}/agents")
    return {"orchestrator": {"name": "orchestrator", "autonomy": "routes only", "graph": "langgraph"}, "agents": r.json()}


# ------------------------------------------------------------------ approvals
@router.get("/approvals")
async def list_approvals(status: str = "pending", session: AsyncSession = Depends(get_session),
                         p: Principal = Depends(require_role("doctor", "nurse", "billing_officer", "pharmacist", "administrator"))):
    stmt = select(Approval).where(Approval.status.in_(status.split(",")))
    if p.role != "administrator":
        stmt = stmt.where(Approval.role == p.role)
    if p.role == "doctor":
        stmt = stmt.where(or_(Approval.target_doctor_id == p.doctor_id, Approval.target_doctor_id.is_(None)))
    rows = (await session.execute(stmt.order_by(Approval.created_at.desc()).limit(100))).scalars().all()
    return [approval_dict(a) for a in rows]


@router.get("/approvals/{approval_id}")
async def get_approval(approval_id: str, session: AsyncSession = Depends(get_session),
                       p: Principal = Depends(require_role("doctor", "nurse", "billing_officer", "pharmacist", "administrator"))):
    a = await session.get(Approval, approval_id)
    if not a:
        raise not_found("Approval")
    return approval_dict(a)


class DecisionIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    final_text: str | None = Field(default=None, max_length=12000)
    note: str | None = Field(default=None, max_length=400)


@router.post("/approvals/{approval_id}/decision")
async def decide(approval_id: str, body: DecisionIn, request: Request, session: AsyncSession = Depends(get_session),
                 p: Principal = Depends(require_role("doctor", "nurse", "billing_officer"))):
    a = await session.get(Approval, approval_id)
    if not a:
        raise not_found("Approval")
    if a.status != "pending":
        raise AppError("INVALID_STATE", f"Approval is already {a.status}", 409)
    if a.role != p.role or (p.role == "doctor" and a.target_doctor_id and a.target_doctor_id != p.doctor_id):
        raise AppError("AUTH_FORBIDDEN", "This approval is assigned to another role or doctor", 403)
    if body.decision == "reject" and not body.note:
        raise AppError("VALIDATION_ERROR", "Please give a reason when rejecting", 422)
    outcome = "approved" if body.decision == "approve" else "rejected"
    final_text = body.final_text or a.draft or ""
    result = None
    resumed = False
    if a.thread_id:
        config = {"configurable": {"thread_id": a.thread_id, "token": p.token}}
        snap = await graph.aget_state(config)
        if snap.next and "approval" in snap.next:
            await graph.aupdate_state(config, {"decision": {"outcome": outcome, "final_text": final_text, "by": p.sub}})
            final = await graph.ainvoke(None, config)
            result = (final.get("executed") or {}).get("result")
            resumed = True
    if not resumed and outcome == "approved":  # checkpoint gone (restart) or no thread: run the action directly
        result = await execute_action(a.payload["action"], final_text, p.token)
    a.status, a.decided_at, a.decided_by, a.decision_note = outcome, utcnow(), p.sub, body.note
    a.final_text = final_text if outcome == "approved" else None
    a.result = result if isinstance(result, dict) else None
    await audit(session, p, "approve" if outcome == "approved" else "reject", f"ai_{a.kind}", a.id, patient_id=a.patient_id,
                purpose=f"human approval of {a.agent} output", request=request)
    await session.commit()
    record_approval_metrics(a.agent, outcome, a.created_at.timestamp() if a.created_at.tzinfo else
                            (a.created_at - datetime(1970, 1, 1)).total_seconds())
    return approval_dict(a) | {"resumed_workflow": resumed}


# ------------------------------------------------------------------ chains
class DischargeIn(BaseModel):
    admission_id: str
    patient_id: str
    insurance_id: str | None = None


@router.post("/chains/discharge")
async def discharge_chain(body: DischargeIn, p: Principal = Depends(require_role("doctor"))):
    """Sequential chain: Clinical Documentation -> Billing -> Notification."""
    steps = []
    docs = await run_workflow(p, mode="invoke", agent="clinical_docs", task="discharge_summary", args={"admission_id": body.admission_id})
    steps.append({"step": "clinical_documentation", "status": docs.get("status"), "approval_id": docs.get("approval_id")})
    svc = await service_token.get()
    from common.auth import decode_token

    sp = decode_token(svc)
    bill = await run_workflow(sp, mode="invoke", agent="billing_insurance", task="discharge_billing",
                              args={"patient_id": body.patient_id, "admission_id": body.admission_id, "insurance_id": body.insurance_id})
    steps.append({"step": "billing", "status": bill.get("status"), "message": bill.get("message"),
                  "invoice_id": (bill.get("data") or {}).get("invoice", {}).get("id")})
    try:
        await ServiceClient(get_settings().NOTIFICATION_URL, "notification-service").post("/v1/notifications", token=svc, json={
            "recipient_type": "patient", "recipient_id": body.patient_id, "channel": "sms",
            "message": "Your discharge summary is with your doctor for sign-off and your bill is ready in the portal. "
                       "Bill explanation and discharge instructions are available under My Bills and My Records.",
            "dedupe_key": f"discharge-chain-{body.admission_id}"})
        steps.append({"step": "notification", "status": "sent"})
    except Exception as e:  # noqa: BLE001
        steps.append({"step": "notification", "status": "failed", "error": str(e)[:100]})
    return {"chain": "discharge", "admission_id": body.admission_id, "steps": steps}


@router.get("/ops/brief")
async def ops_brief(p: Principal = Depends(require_role("administrator"))):
    """Operations brief: the Operations Agent fans out to the metrics tools in parallel."""
    return await run_workflow(p, mode="invoke", agent="operations", task="brief")


# ------------------------------------------------------------------ long-term memory (consented preferences)
class PrefIn(BaseModel):
    key: str = Field(pattern="^(language|reminder_channel|preferred_department|preferred_time)$")
    value: str = Field(max_length=80)
    consent: bool


@router.get("/memory/preferences")
async def get_prefs(session: AsyncSession = Depends(get_session), p: Principal = Depends(require_role("patient"))):
    rows = (await session.execute(select(Preference).where(Preference.user == p.sub))).scalars().all()
    return [{"key": r.key, "value": r.value, "consent": r.consent} for r in rows]


@router.put("/memory/preferences")
async def put_pref(body: PrefIn, session: AsyncSession = Depends(get_session), p: Principal = Depends(require_role("patient"))):
    if not body.consent:
        row = await session.get(Preference, (p.sub, body.key))
        if row:
            await session.delete(row)
        await session.commit()
        return {"stored": False, "reason": "no consent: preference removed"}
    row = await session.get(Preference, (p.sub, body.key)) or Preference(user=p.sub, key=body.key)
    row.value, row.consent, row.updated_at = body.value, True, utcnow()
    session.add(row)
    await session.commit()
    return {"stored": True, "key": body.key}


async def expiry_job() -> None:
    while True:
        await asyncio.sleep(30)
        try:
            async with session_factory()() as s:
                rows = (await s.execute(select(Approval).where(Approval.status == "pending", Approval.expires_at < utcnow()))).scalars().all()
                for a in rows:
                    a.status = "expired"
                    s.add(FailedWork(kind="expired_approval", payload=dumps({"approval_id": a.id, "kind": a.kind}),
                                     error="APPROVAL_EXPIRED"))
                    record_approval_metrics(a.agent, "expired", (a.created_at - datetime(1970, 1, 1)).total_seconds())
                    log_event("approval.expired", level=30, error_code="APPROVAL_EXPIRED", approval_id=a.id, kind=a.kind)
                await s.commit()
        except Exception as e:  # noqa: BLE001
            log_event("approval.expiry_job_error", level=40, error=str(e)[:200])


app = create_service(SERVICE, [router], background=[expiry_job], publishes=False, title="Orchestrator Agent",
                     description="LangGraph orchestration, A2A routing, human approvals, chains and memory")
