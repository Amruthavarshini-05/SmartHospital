"""MCP servers for the services agents use (Phase 12, step 1).

One process hosts several MCP servers (streamable HTTP), one per service:
  /appointment/mcp  /patient/mcp  /emr/mcp  /lab/mcp  /pharmacy/mcp  /billing/mcp  /notify/mcp  /operations/mcp

Tools are curated and typed. Each tool forwards the caller's own token to the
service, so the service enforces role and patient-scope rules: an agent can never
see data the user could not see. Write tools validate their inputs (for example
book_appointment refuses without explicit patient confirmation).
"""
from __future__ import annotations

import contextlib
from datetime import date

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from common.auth import decode_token
from common.config import get_settings
from common.context import correlation_id_var
from common.http import ServiceClient
from common.logging import log_event, setup_logging
from common.telemetry import setup_telemetry

SERVICE = "mcp-servers"
setup_logging(SERVICE, get_settings().LOG_LEVEL)
setup_telemetry(SERVICE)
s = get_settings()


def _token(ctx: Context) -> str:
    req = ctx.request_context.request
    auth = req.headers.get("authorization", "") if req is not None else ""
    if not auth.lower().startswith("bearer "):
        raise PermissionError("Caller identity is required for every tool call")
    cid = req.headers.get("x-correlation-id")
    if cid:
        correlation_id_var.set(cid)
    return auth[7:]


def api(name: str) -> ServiceClient:
    url = {"appointment": s.APPOINTMENT_URL, "patient": s.PATIENT_URL, "emr": s.EMR_URL, "lab": s.LAB_URL,
           "pharmacy": s.PHARMACY_URL, "billing": s.BILLING_URL, "notification": s.NOTIFICATION_URL, "bed": s.BED_URL,
           "doctor": s.DOCTOR_URL}[name]
    return ServiceClient(url, f"{name}-service")


def server(name: str) -> FastMCP:
    # The MCP servers are internal-only (no external ingress) and are called by service name (http://mcp:8000).
    # FastMCP's default DNS-rebinding protection only accepts localhost Host headers, which would reject those calls.
    return FastMCP(f"{name}-mcp", stateless_http=True, json_response=True, streamable_http_path="/mcp",
                   transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))


# ----------------------------------------------------------------------------- appointment
appointment = server("appointment")


@appointment.tool()
async def list_departments(ctx: Context) -> list[dict]:
    """List hospital departments (id, name, block)."""
    return await api("doctor").get("/v1/departments", token=_token(ctx))


@appointment.tool()
async def search_slots(department: str, day: str, ctx: Context, part: str = "any", limit: int = 6) -> dict:
    """Return free appointment slots for a department on a date (YYYY-MM-DD). part: any | morning | afternoon."""
    date.fromisoformat(day)
    return await api("appointment").get("/v1/appointments/search", token=_token(ctx),
                                        params={"date": day, "department": department, "part": part, "limit": limit})


@appointment.tool()
async def book_appointment(slot_id: str, confirmed: bool, ctx: Context, patient_id: str | None = None,
                           reason: str | None = None) -> dict:
    """Book a slot. Only allowed when the patient has explicitly confirmed this exact slot."""
    if not confirmed:
        raise ValueError("Patient confirmation required before booking")
    tok = _token(ctx)
    caller = decode_token(tok)
    if caller.role == "patient":
        patient_id = caller.patient_id  # a patient can only ever book for themselves
    return await api("appointment").post("/v1/appointments", token=tok,
                                         json={"slot_id": slot_id, "patient_id": patient_id, "reason": reason, "channel": "agent"})


@appointment.tool()
async def reschedule(appointment_id: str, slot_id: str, confirmed: bool, ctx: Context) -> dict:
    """Move an appointment to another free slot. Requires explicit confirmation."""
    if not confirmed:
        raise ValueError("Patient confirmation required before rescheduling")
    return await api("appointment").put(f"/v1/appointments/{appointment_id}", token=_token(ctx), json={"slot_id": slot_id})


@appointment.tool()
async def cancel(appointment_id: str, confirmed: bool, ctx: Context) -> dict:
    """Cancel an appointment. Requires explicit confirmation."""
    if not confirmed:
        raise ValueError("Patient confirmation required before cancelling")
    return await api("appointment").post(f"/v1/appointments/{appointment_id}/cancel", token=_token(ctx))


@appointment.tool()
async def list_my_appointments(ctx: Context, status: str = "booked,checked_in") -> list[dict]:
    """List the caller's upcoming appointments (patients see only their own)."""
    return await api("appointment").get("/v1/appointments", token=_token(ctx), params={"status": status})


# ----------------------------------------------------------------------------- patient (lite)
patient = server("patient")


@patient.tool()
async def get_patient_contact(patient_id: str, ctx: Context) -> dict:
    """Return only the first name, preferred reminder channel and language (never phone or address)."""
    c = await api("patient").get(f"/v1/patients/{patient_id}/contact", token=_token(ctx))
    return {"patient_id": c["patient_id"], "first_name": c["first_name"], "channel": c["channel"], "language": c["language"]}


# ----------------------------------------------------------------------------- emr (read + drafts)
emr = server("emr")


@emr.tool()
async def get_encounter(encounter_id: str, ctx: Context) -> dict:
    """Full encounter record: complaint, vitals, notes, orders, prescriptions, allergies."""
    return await api("emr").get(f"/v1/encounters/{encounter_id}", token=_token(ctx))


@emr.tool()
async def get_vitals(encounter_id: str, ctx: Context) -> list[dict]:
    """Vitals recorded in an encounter."""
    rec = await api("emr").get(f"/v1/encounters/{encounter_id}", token=_token(ctx))
    return rec["vitals"]


@emr.tool()
async def get_orders(encounter_id: str, ctx: Context) -> list[dict]:
    """Lab orders of an encounter."""
    rec = await api("emr").get(f"/v1/encounters/{encounter_id}", token=_token(ctx))
    return rec["lab_orders"]


@emr.tool()
async def get_allergies(patient_id: str, ctx: Context) -> list[dict]:
    """Recorded allergies of a patient."""
    return await api("emr").get(f"/v1/emr/patients/{patient_id}/allergies", token=_token(ctx))


@emr.tool()
async def create_triage_note(encounter_id: str, text: str, ctx: Context) -> dict:
    """Save an AI triage suggestion as a labelled note (L1: the nurse decides)."""
    return await api("emr").post(f"/v1/encounters/{encounter_id}/notes", token=_token(ctx),
                                 json={"text": text, "kind": "triage_ai", "ai_generated": True})


@emr.tool()
async def save_summary_draft(encounter_id: str, sections: list[dict], ctx: Context) -> dict:
    """Save an encounter summary DRAFT (sections with sources). Only a doctor can approve it."""
    return await api("emr").post(f"/v1/encounters/{encounter_id}/summary-draft", token=_token(ctx), json={"sections": sections})


@emr.tool()
async def get_admission_record(admission_id: str, ctx: Context) -> dict:
    """All encounters, vitals, notes, orders and prescriptions for an admission."""
    return await api("emr").get(f"/v1/emr/admissions/{admission_id}/record", token=_token(ctx))


@emr.tool()
async def save_discharge_draft(admission_id: str, sections: list[dict], ctx: Context) -> dict:
    """Save a discharge summary DRAFT. Only a doctor can approve it."""
    return await api("emr").post(f"/v1/emr/admissions/{admission_id}/summary-draft", token=_token(ctx), json={"sections": sections})


# ----------------------------------------------------------------------------- lab
lab = server("lab")


@lab.tool()
async def get_result(order_id: str, ctx: Context) -> dict:
    """Lab order with results, flags and reference ranges."""
    return await api("lab").get(f"/v1/lab/orders/{order_id}", token=_token(ctx))


@lab.tool()
async def get_results(patient_id: str, ctx: Context) -> list[dict]:
    """All lab orders and results of a patient."""
    return await api("lab").get("/v1/lab/results", token=_token(ctx), params={"patient_id": patient_id})


@lab.tool()
async def get_reference_range(ctx: Context, test: str | None = None) -> list[dict]:
    """Reference and critical ranges (optionally one test code)."""
    rows = await api("lab").get("/v1/lab/reference-ranges", token=_token(ctx))
    return [r for r in rows if not test or r["code"] == test]


@lab.tool()
async def list_critical_alerts(order_id: str, ctx: Context) -> list[dict]:
    """Critical value alerts for one order."""
    rows = await api("lab").get("/v1/lab/critical-alerts", token=_token(ctx))
    return [r for r in rows if r["order_id"] == order_id]


@lab.tool()
async def mark_alert_sent(alert_id: int, ctx: Context) -> dict:
    """Record that the critical alert was delivered to the doctor."""
    return await api("lab").post(f"/v1/lab/critical-alerts/{alert_id}/sent", token=_token(ctx))


@lab.tool()
async def save_explanation_draft(order_id: str, text: str, ctx: Context) -> dict:
    """Save a patient-friendly explanation DRAFT. The doctor must release it."""
    return await api("lab").post(f"/v1/lab/orders/{order_id}/explanation", token=_token(ctx), json={"text": text})


# ----------------------------------------------------------------------------- notifications
notify = server("notify")


@notify.tool()
async def notify_doctor(doctor_id: str, message: str, ctx: Context, related_id: str | None = None,
                        priority: str = "urgent", dedupe_key: str | None = None) -> dict:
    """Send an in-app alert to a doctor (used for critical lab values: L3 within rules)."""
    return await api("notification").post("/v1/notifications", token=_token(ctx), json={
        "recipient_type": "doctor", "recipient_id": doctor_id, "message": message[:500], "channel": "inapp",
        "priority": priority, "related_id": related_id, "dedupe_key": dedupe_key})


# ----------------------------------------------------------------------------- pharmacy
pharmacy = server("pharmacy")


@pharmacy.tool()
async def get_prescription(rx_id: str, ctx: Context) -> dict:
    """Prescription in the pharmacy queue with items and current status."""
    return await api("pharmacy").get(f"/v1/pharmacy/prescriptions/{rx_id}", token=_token(ctx))


@pharmacy.tool()
async def check_stock(drug_ids: list[str], ctx: Context) -> list[dict]:
    """Stock, reorder level, max daily dose and allergy class for the given drugs."""
    return await api("pharmacy").get("/v1/pharmacy/stock", token=_token(ctx), params={"drug_ids": ",".join(drug_ids)})


@pharmacy.tool()
async def save_safety_review(rx_id: str, warnings: list[dict], summary: str, ctx: Context) -> dict:
    """Attach the AI safety review (warnings with sources) for the pharmacist to approve or override."""
    return await api("pharmacy").post(f"/v1/pharmacy/prescriptions/{rx_id}/safety-review", token=_token(ctx),
                                      json={"warnings": warnings, "summary": summary})


# ----------------------------------------------------------------------------- billing
billing = server("billing")


@billing.tool()
async def get_invoice(invoice_id: str, ctx: Context) -> dict:
    """Invoice with line items, totals, paid amount and balance."""
    return await api("billing").get(f"/v1/invoices/{invoice_id}", token=_token(ctx))


@billing.tool()
async def list_invoices(ctx: Context, patient_id: str | None = None) -> list[dict]:
    """Invoices (patients see only their own)."""
    params = {"patient_id": patient_id} if patient_id else None
    return await api("billing").get("/v1/invoices", token=_token(ctx), params=params)


@billing.tool()
async def get_charges(patient_id: str, ctx: Context, status: str = "unbilled") -> list[dict]:
    """Charges collected for a patient."""
    return await api("billing").get("/v1/charges", token=_token(ctx), params={"patient_id": patient_id, "status": status})


@billing.tool()
async def precheck_claim(invoice_id: str, documents: list[str], ctx: Context, insurance_id: str | None = None) -> dict:
    """Run the deterministic claim rules and return findings (missing items, coding issues, limits)."""
    return await api("billing").post("/v1/claims/precheck", token=_token(ctx),
                                     json={"invoice_id": invoice_id, "documents": documents, "insurance_id": insurance_id})


@billing.tool()
async def generate_invoice(patient_id: str, type: str, ctx: Context, admission_id: str | None = None) -> dict:
    """Generate an itemised invoice from unbilled charges (opd or ipd)."""
    return await api("billing").post("/v1/invoices", token=_token(ctx),
                                     json={"patient_id": patient_id, "type": type, "admission_id": admission_id})


# ----------------------------------------------------------------------------- operations metrics
operations = server("operations")


@operations.tool()
async def get_occupancy(ctx: Context) -> dict:
    """Bed occupancy by ward and overall."""
    return await api("bed").get("/v1/occupancy", token=_token(ctx))


@operations.tool()
async def get_waiting_times(ctx: Context, day: str | None = None) -> dict:
    """Today's OPD bookings by channel, waiting patients, average wait and no-shows by department."""
    params = {"date": day} if day else None
    return await api("appointment").get("/v1/appointments/stats", token=_token(ctx), params=params)


@operations.tool()
async def get_stock_alerts(ctx: Context) -> dict:
    """Drugs at or below reorder level and the prescription queue."""
    return await api("pharmacy").get("/v1/pharmacy/stats", token=_token(ctx))


@operations.tool()
async def get_lab_stats(ctx: Context) -> dict:
    """Pending lab orders, average turnaround and critical alerts in the last 24 hours."""
    return await api("lab").get("/v1/lab/stats", token=_token(ctx))


@operations.tool()
async def get_billing_stats(ctx: Context) -> dict:
    """Invoices and collections today."""
    return await api("billing").get("/v1/billing/stats", token=_token(ctx))


@operations.tool()
async def query_metrics(ctx: Context) -> dict:
    """Platform metrics from Prometheus (local) when configured: request rate, error rate, agent runs."""
    _token(ctx)
    prom = __import__("os").environ.get("PROMETHEUS_URL")
    if not prom:
        return {"available": False, "note": "No metrics backend configured; using service statistics instead"}
    import httpx

    queries = {"requests_per_min": 'sum(rate(http_server_duration_milliseconds_count[5m]))*60',
               "error_ratio": 'sum(rate(http_server_duration_milliseconds_count{http_status_code=~"5.."}[5m]))'
                              '/sum(rate(http_server_duration_milliseconds_count[5m]))',
               "agent_runs_1h": 'sum(increase(sh_agent_runs_total[1h]))'}
    out = {"available": True, "source": "prometheus"}
    async with httpx.AsyncClient(timeout=5) as c:
        for k, q in queries.items():
            try:
                r = (await c.get(f"{prom}/api/v1/query", params={"query": q})).json()
                v = r["data"]["result"]
                out[k] = round(float(v[0]["value"][1]), 3) if v else 0.0
            except Exception:  # noqa: BLE001
                out[k] = None
    return out


SERVERS = {"appointment": appointment, "patient": patient, "emr": emr, "lab": lab, "pharmacy": pharmacy,
           "billing": billing, "notify": notify, "operations": operations}


@contextlib.asynccontextmanager
async def lifespan(app):
    async with contextlib.AsyncExitStack() as stack:
        for srv in SERVERS.values():
            await stack.enter_async_context(srv.session_manager.run())
        log_event("service.started", servers=",".join(SERVERS))
        yield


async def health(request):
    return JSONResponse({"status": "ok", "service": SERVICE})


async def catalogue(request):
    out = {}
    for name, srv in SERVERS.items():
        tools = await srv.list_tools()
        out[name] = [{"name": t.name, "description": t.description} for t in tools]
    return JSONResponse(out)


app = Starlette(routes=[Route("/health", health), Route("/ready", health), Route("/tools", catalogue)]
                + [Mount(f"/{n}", srv.streamable_http_app()) for n, srv in SERVERS.items()], lifespan=lifespan)
