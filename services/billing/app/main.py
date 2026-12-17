"""Billing and Insurance service: charges collected from events, itemised invoices with PDF,
payments, claim pre-check and a mock insurer (BIL-1, BIL-2, AG-6)."""
from __future__ import annotations

import io
import os
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import JSON, Index, String, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from common import metrics
from common.app import create_service
from common.audit import audit
from common.auth import Principal, ensure_patient_scope, require_role
from common.config import get_settings
from common.db import Base, get_session, utcnow
from common.errors import AppError, not_found
from common.events import add_event
from common.http import ServiceClient, service_token
from common.logging import log_event
from common.synthetic import LAB_TESTS, TARIFF, TAX_RATE, WARDS

SERVICE = "billing-service"
LAB_PRICES = {t[0]: (t[1], float(t[7])) for t in LAB_TESTS}
WARD_RATES = {w[0]: (w[1], float(w[4]), w[2]) for w in WARDS}
INVOICE_DIR = os.environ.get("INVOICE_DIR", "./invoices")
POLICY_LIMIT = 200000.0
ROOM_RENT_CAP = 5000.0
REQUIRED_DOCS = {"opd": ["itemised_bill", "prescription", "id_proof", "insurance_card"],
                 "ipd": ["itemised_bill", "discharge_summary", "id_proof", "insurance_card", "admission_note",
                         "investigation_reports"]}


def nid(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8].upper()}"


class Charge(Base):
    __tablename__ = "charges"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    patient_id: Mapped[str] = mapped_column(String(20), index=True)
    source_event_id: Mapped[str] = mapped_column(String(64))
    code: Mapped[str] = mapped_column(String(30))
    description: Mapped[str] = mapped_column(String(160))
    ref_type: Mapped[str] = mapped_column(String(20))
    ref_id: Mapped[str | None] = mapped_column(String(30), nullable=True)
    admission_id: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    qty: Mapped[float]
    unit_price: Mapped[float]
    amount: Mapped[float]
    status: Mapped[str] = mapped_column(String(10), default="unbilled")  # unbilled | billed | void
    invoice_id: Mapped[str | None] = mapped_column(String(20), nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    __table_args__ = (Index("uq_charge_source", "source_event_id", "code", "ref_id", unique=True),)


class AdmissionRef(Base):
    __tablename__ = "admissions"
    admission_id: Mapped[str] = mapped_column(String(20), primary_key=True)
    patient_id: Mapped[str] = mapped_column(String(20), index=True)
    ward_id: Mapped[str | None] = mapped_column(String(20), nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="active")


class Invoice(Base):
    __tablename__ = "invoices"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    patient_id: Mapped[str] = mapped_column(String(20), index=True)
    type: Mapped[str] = mapped_column(String(6))
    admission_id: Mapped[str | None] = mapped_column(String(20), nullable=True)
    items: Mapped[list] = mapped_column(JSON)
    subtotal: Mapped[float]
    tax: Mapped[float]
    total: Mapped[float]
    paid: Mapped[float] = mapped_column(default=0.0)
    status: Mapped[str] = mapped_column(String(10), default="issued")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    pdf_path: Mapped[str | None] = mapped_column(String(300), nullable=True)


class Payment(Base):
    __tablename__ = "payments"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    invoice_id: Mapped[str] = mapped_column(String(20), index=True)
    amount: Mapped[float]
    method: Mapped[str] = mapped_column(String(20))
    received_at: Mapped[datetime] = mapped_column(default=utcnow)


class Claim(Base):
    __tablename__ = "claims"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    invoice_id: Mapped[str] = mapped_column(String(20), index=True)
    patient_id: Mapped[str] = mapped_column(String(20))
    insurer: Mapped[str] = mapped_column(String(60), default="MockCare Insurance")
    status: Mapped[str] = mapped_column(String(20), default="prechecked")  # prechecked | ready | submitted | rejected
    findings: Mapped[list] = mapped_column(JSON)
    documents: Mapped[list] = mapped_column(JSON)
    insurer_ref: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


def inv_dict(i: Invoice) -> dict:
    return {"id": i.id, "patient_id": i.patient_id, "type": i.type, "admission_id": i.admission_id, "items": i.items,
            "subtotal": i.subtotal, "tax": i.tax, "total": i.total, "paid": i.paid, "balance": round(i.total - i.paid, 2),
            "status": i.status, "created_at": i.created_at.isoformat()}


def charge_dict(c: Charge) -> dict:
    return {"id": c.id, "code": c.code, "description": c.description, "qty": c.qty, "unit_price": c.unit_price,
            "amount": c.amount, "status": c.status, "ref_type": c.ref_type, "ref_id": c.ref_id,
            "admission_id": c.admission_id, "created_at": c.created_at.isoformat()}


def compute_totals(items: list[dict]) -> tuple[float, float, float]:
    """Invoice totals reconcile exactly with the line items (unit-tested)."""
    subtotal = round(sum(round(i["qty"] * i["unit_price"], 2) for i in items), 2)
    tax = round(subtotal * TAX_RATE, 2)
    return subtotal, tax, round(subtotal + tax, 2)


def render_pdf(inv: Invoice) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, title=f"Invoice {inv.id}")
    st = getSampleStyleSheet()
    rows = [["Code", "Description", "Qty", "Unit price (INR)", "Amount (INR)"]]
    rows += [[i["code"], i["description"], f"{i['qty']:g}", f"{i['unit_price']:,.2f}", f"{i['qty'] * i['unit_price']:,.2f}"]
             for i in inv.items]
    rows += [["", "", "", "Subtotal", f"{inv.subtotal:,.2f}"], ["", "", "", "Tax", f"{inv.tax:,.2f}"],
             ["", "", "", "Total", f"{inv.total:,.2f}"]]
    t = Table(rows, colWidths=[60, 220, 40, 90, 90])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0f4c5c")),
                           ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("FONTSIZE", (0, 0), (-1, -1), 9),
                           ("GRID", (0, 0), (-1, -4), 0.3, colors.grey), ("ALIGN", (2, 1), (-1, -1), "RIGHT")]))
    doc.build([Paragraph("CityCare Multi-Specialty Hospital (fictional)", st["Title"]),
               Paragraph(f"Invoice {inv.id} &nbsp;|&nbsp; Patient {inv.patient_id} &nbsp;|&nbsp; {inv.type.upper()} "
                         f"&nbsp;|&nbsp; {inv.created_at:%d %b %Y}", st["Normal"]),
               Spacer(1, 12), t, Spacer(1, 12),
               Paragraph("Synthetic training data. Not a real bill.", st["Italic"])])
    return buf.getvalue()


def _store_pdf(inv: Invoice, data: bytes) -> str:
    conn = os.environ.get("AZURE_STORAGE_CONNECTION_STRING")
    if conn:
        from azure.storage.blob import BlobServiceClient

        client = BlobServiceClient.from_connection_string(conn).get_container_client("invoices")
        try:
            client.create_container()
        except Exception:  # noqa: BLE001
            pass
        client.upload_blob(f"{inv.id}.pdf", data, overwrite=True)
        return f"blob://invoices/{inv.id}.pdf"
    os.makedirs(INVOICE_DIR, exist_ok=True)
    path = os.path.join(INVOICE_DIR, f"{inv.id}.pdf")
    with open(path, "wb") as f:
        f.write(data)
    return path


router = APIRouter(prefix="/v1", tags=["billing"])
OFFICER = ("billing_officer",)


@router.get("/charges")
async def charges(patient_id: str, status: str = "unbilled", session: AsyncSession = Depends(get_session),
                  p: Principal = Depends(require_role("billing_officer", "service", "administrator"))):
    rows = (await session.execute(select(Charge).where(Charge.patient_id == patient_id, Charge.status.in_(status.split(",")))
                                  .order_by(Charge.created_at))).scalars().all()
    return [charge_dict(c) for c in rows]


class InvoiceIn(BaseModel):
    patient_id: str
    type: str = Field(pattern="^(opd|ipd)$")
    admission_id: str | None = None


@router.post("/invoices", status_code=201)
async def generate_invoice(body: InvoiceIn, request: Request, session: AsyncSession = Depends(get_session),
                           p: Principal = Depends(require_role("billing_officer", "service"))):
    stmt = select(Charge).where(Charge.patient_id == body.patient_id, Charge.status == "unbilled")
    if body.type == "ipd":
        if not body.admission_id:
            raise AppError("VALIDATION_ERROR", "admission_id is required for an IPD invoice", 422)
        stmt = stmt.where(Charge.admission_id == body.admission_id)
    else:
        stmt = stmt.where(Charge.admission_id.is_(None))
    rows = (await session.execute(stmt.order_by(Charge.created_at))).scalars().all()
    if not rows:
        raise AppError("NOTHING_TO_BILL", "No unbilled charges for this patient", 422)
    items = [{"code": c.code, "description": c.description, "qty": c.qty, "unit_price": c.unit_price,
              "amount": round(c.qty * c.unit_price, 2), "ref": c.ref_id} for c in rows]
    subtotal, tax, total = compute_totals(items)
    inv = Invoice(id=nid("INV"), patient_id=body.patient_id, type=body.type, admission_id=body.admission_id, items=items,
                  subtotal=subtotal, tax=tax, total=total, created_at=utcnow(), paid=0.0, status="issued")
    for c in rows:
        c.status, c.invoice_id = "billed", inv.id
    try:
        inv.pdf_path = _store_pdf(inv, render_pdf(inv))
    except Exception as e:  # noqa: BLE001  PDF failure must not block billing
        log_event("invoice.pdf_failed", level=30, error=str(e)[:200])
    session.add(inv)
    await add_event(session, "InvoiceGenerated", {"invoice_id": inv.id, "patient_id": inv.patient_id, "amount": total,
                                                  "type": inv.type}, patient_id=inv.patient_id)
    await audit(session, p, "create", "invoice", inv.id, patient_id=inv.patient_id, request=request)
    await session.commit()
    metrics.invoices_generated.add(1, {"type": body.type})
    return inv_dict(inv)


@router.get("/invoices")
async def list_invoices(request: Request, patient_id: str | None = None, session: AsyncSession = Depends(get_session),
                        p: Principal = Depends(require_role("patient", "billing_officer", "administrator", "service"))):
    if p.role == "patient":
        patient_id = p.patient_id
    stmt = select(Invoice)
    if patient_id:
        stmt = stmt.where(Invoice.patient_id == patient_id)
    rows = (await session.execute(stmt.order_by(Invoice.created_at.desc()).limit(100))).scalars().all()
    return [inv_dict(i) for i in rows]


async def _invoice(session, request, p, invoice_id) -> Invoice:
    inv = await session.get(Invoice, invoice_id)
    if not inv:
        raise not_found("Invoice")
    ensure_patient_scope(request, p, inv.patient_id)
    return inv


@router.get("/invoices/{invoice_id}")
async def get_invoice(invoice_id: str, request: Request, session: AsyncSession = Depends(get_session),
                      p: Principal = Depends(require_role("patient", "billing_officer", "administrator", "service"))):
    inv = await _invoice(session, request, p, invoice_id)
    await audit(session, p, "read", "invoice", inv.id, patient_id=inv.patient_id, request=request, commit=True)
    return inv_dict(inv)


@router.get("/invoices/{invoice_id}/pdf")
async def invoice_pdf(invoice_id: str, request: Request, session: AsyncSession = Depends(get_session),
                      p: Principal = Depends(require_role("patient", "billing_officer"))):
    inv = await _invoice(session, request, p, invoice_id)
    return StreamingResponse(io.BytesIO(render_pdf(inv)), media_type="application/pdf",
                             headers={"Content-Disposition": f'inline; filename="{inv.id}.pdf"'})


class PaymentIn(BaseModel):
    invoice_id: str
    amount: float = Field(gt=0, le=10_000_000)
    method: str = Field(pattern="^(cash|card|upi|insurance)$")


@router.post("/payments", status_code=201)
async def record_payment(body: PaymentIn, request: Request, session: AsyncSession = Depends(get_session),
                         p: Principal = Depends(require_role(*OFFICER))):
    inv = await session.get(Invoice, body.invoice_id)
    if not inv:
        raise not_found("Invoice")
    if body.amount > round(inv.total - inv.paid, 2) + 0.001:
        raise AppError("VALIDATION_ERROR", "Payment exceeds the balance due", 422)
    pay = Payment(id=nid("PAY"), invoice_id=inv.id, amount=body.amount, method=body.method)
    inv.paid = round(inv.paid + body.amount, 2)
    if inv.paid >= inv.total:
        inv.status = "paid"
    session.add(pay)
    await add_event(session, "PaymentReceived", {"invoice_id": inv.id, "patient_id": inv.patient_id, "amount": body.amount},
                    patient_id=inv.patient_id)
    await audit(session, p, "create", "payment", pay.id, patient_id=inv.patient_id, request=request)
    await session.commit()
    return inv_dict(inv)


class PrecheckIn(BaseModel):
    invoice_id: str
    insurance_id: str | None = None
    documents: list[str] = Field(default_factory=list)


def precheck_rules(inv: Invoice, insurance_id: str | None, documents: list[str]) -> list[dict]:
    """Deterministic claim rules (unit-tested). The agent explains these findings; it never invents them."""
    findings = []
    if not insurance_id:
        findings.append({"severity": "blocker", "code": "NO_POLICY", "message": "Insurance policy number is missing"})
    for doc in REQUIRED_DOCS[inv.type]:
        if doc not in documents:
            findings.append({"severity": "blocker", "code": "MISSING_DOCUMENT", "message": f"Missing document: {doc.replace('_', ' ')}"})
    for it in inv.items:
        if not it.get("code"):
            findings.append({"severity": "blocker", "code": "MISSING_CODE", "message": f"Line '{it['description']}' has no tariff code"})
        if it["code"].startswith("BED-") and it["unit_price"] > ROOM_RENT_CAP:
            findings.append({"severity": "warning", "code": "ROOM_RENT_CAP",
                             "message": f"Room rent {it['unit_price']:,.0f}/day exceeds the policy cap of {ROOM_RENT_CAP:,.0f}/day; "
                                        "the difference may be payable by the patient"})
    if inv.total > POLICY_LIMIT:
        findings.append({"severity": "warning", "code": "OVER_LIMIT",
                         "message": f"Invoice total {inv.total:,.2f} exceeds the mock policy limit {POLICY_LIMIT:,.2f}"})
    return findings


@router.post("/claims/precheck")
async def claim_precheck(body: PrecheckIn, request: Request, session: AsyncSession = Depends(get_session),
                         p: Principal = Depends(require_role("billing_officer", "service"))):
    inv = await session.get(Invoice, body.invoice_id)
    if not inv:
        raise not_found("Invoice")
    findings = precheck_rules(inv, body.insurance_id, body.documents)
    ready = not any(f["severity"] == "blocker" for f in findings)
    claim = Claim(id=nid("CLM"), invoice_id=inv.id, patient_id=inv.patient_id, findings=findings,
                  documents=body.documents, status="ready" if ready else "prechecked")
    session.add(claim)
    await audit(session, p, "create", "claim_precheck", claim.id, patient_id=inv.patient_id, request=request)
    await session.commit()
    return {"claim_id": claim.id, "invoice_id": inv.id, "ready_to_submit": ready, "findings": findings,
            "required_documents": REQUIRED_DOCS[inv.type], "invoice_total": inv.total}


@router.post("/claims/{claim_id}/submit")
async def submit_claim(claim_id: str, request: Request, session: AsyncSession = Depends(get_session),
                       p: Principal = Depends(require_role(*OFFICER))):
    """Called after the billing officer approves the agent-prepared submission (L2)."""
    c = await session.get(Claim, claim_id)
    if not c:
        raise not_found("Claim")
    if c.status != "ready":
        raise AppError("INVALID_STATE", "Claim has unresolved blockers; run the pre-check again", 409)
    resp = await mock_insurer_submit({"claim_id": c.id, "invoice_id": c.invoice_id})
    c.status, c.insurer_ref = "submitted", resp["insurer_ref"]
    await audit(session, p, "approve", "claim_submission", c.id, patient_id=c.patient_id, request=request)
    await session.commit()
    return {"claim_id": c.id, "status": c.status, "insurer_ref": c.insurer_ref}


@router.get("/claims")
async def list_claims(invoice_id: str | None = None, session: AsyncSession = Depends(get_session),
                      p: Principal = Depends(require_role("billing_officer", "service"))):
    stmt = select(Claim)
    if invoice_id:
        stmt = stmt.where(Claim.invoice_id == invoice_id)
    rows = (await session.execute(stmt.order_by(Claim.created_at.desc()).limit(50))).scalars().all()
    return [{"id": c.id, "invoice_id": c.invoice_id, "status": c.status, "findings": c.findings,
             "insurer_ref": c.insurer_ref, "created_at": c.created_at.isoformat()} for c in rows]


async def mock_insurer_submit(payload: dict) -> dict:
    """Mock insurer (no real insurer connection in scope)."""
    return {"insurer_ref": "MOCK-" + uuid.uuid4().hex[:6].upper(), "status": "received"}


@router.get("/billing/stats")
async def stats(session: AsyncSession = Depends(get_session), p: Principal = Depends(require_role("administrator", "service"))):
    today = datetime.combine(datetime.now().date(), datetime.min.time())
    rows = (await session.execute(select(Invoice).where(Invoice.created_at >= today))).scalars().all()
    unbilled = (await session.execute(select(func.coalesce(func.sum(Charge.amount), 0)).where(Charge.status == "unbilled"))).scalar_one()
    return {"invoices_today": len(rows), "billed_today": round(sum(i.total for i in rows), 2),
            "collected_today": round(sum(i.paid for i in rows), 2), "unbilled_amount": round(float(unbilled), 2),
            "source": "billing-service:/v1/billing/stats"}


# ------------------------------------------------------------------ event consumers: charges
async def _active_admission(session: AsyncSession, patient_id: str) -> AdmissionRef | None:
    return (await session.execute(select(AdmissionRef).where(AdmissionRef.patient_id == patient_id,
                                                             AdmissionRef.status == "active"))).scalars().first()


async def _charge(session, env, code, desc, qty, price, ref_type, ref_id, admission_id=None):
    exists = (await session.execute(select(Charge).where(Charge.source_event_id == env["event_id"], Charge.code == code,
                                                         Charge.ref_id == ref_id))).scalars().first()
    if exists:
        return
    session.add(Charge(id=nid("CH"), patient_id=env["data"]["patient_id"], source_event_id=env["event_id"], code=code,
                       description=desc, ref_type=ref_type, ref_id=ref_id, admission_id=admission_id, qty=qty,
                       unit_price=price, amount=round(qty * price, 2)))


async def on_registered(session, env):
    desc, price = TARIFF["REG"]
    await _charge(session, env, "REG", desc, 1, price, "registration", env["data"]["patient_id"])


async def on_encounter_closed(session, env):
    d = env["data"]
    adm = await _active_admission(session, d["patient_id"])
    for svc in d.get("services", []):
        if svc["code"] == "CONSULT":
            fee, name = 500.0, "Consultation"
            try:
                doc = await ServiceClient(get_settings().DOCTOR_URL, "doctor-service").get(
                    f"/v1/doctors/{svc.get('doctor_id')}", token=await service_token.get())
                fee, name = float(doc["consult_fee"]), f"Consultation - {doc['specialty']}"
            except Exception:  # noqa: BLE001  fall back to the standard tariff
                pass
            await _charge(session, env, "CONSULT", name, 1, fee, "encounter", d["encounter_id"], adm.admission_id if adm else None)


async def on_lab_result(session, env):
    d = env["data"]
    adm = await _active_admission(session, d["patient_id"])
    for t in d.get("tests", []):
        name, price = LAB_PRICES.get(t, (t, 200.0))
        await _charge(session, env, f"LAB-{t}", f"Lab test - {name}", 1, price, "lab", f"{d['order_id']}:{t}",
                      adm.admission_id if adm else None)


async def on_dispensed(session, env):
    d = env["data"]
    adm = await _active_admission(session, d["patient_id"])
    for it in d.get("items", []):
        await _charge(session, env, f"RX-{it['drug_id']}", f"Medicine - {it['drug_name']}", it["quantity"],
                      float(it["unit_price"]), "rx", f"{d['prescription_id']}:{it['drug_id']}", adm.admission_id if adm else None)


async def on_admitted(session, env):
    d = env["data"]
    if not await session.get(AdmissionRef, d["admission_id"]):
        session.add(AdmissionRef(admission_id=d["admission_id"], patient_id=d["patient_id"], ward_id=d.get("ward_id")))


async def on_discharged(session, env):
    d = env["data"]
    adm = await session.get(AdmissionRef, d["admission_id"])
    if adm:
        adm.status = "discharged"
    days = max(1, int(d.get("days", 1)))
    ward_name, rate, _ = WARD_RATES.get(d.get("ward_id"), ("Ward", 2500.0, "general"))
    await _charge(session, env, f"BED-{d.get('ward_id', 'GEN')}", f"Bed charge - {ward_name}", days, rate, "admission",
                  d["admission_id"], d["admission_id"])
    desc, nursing = TARIFF["NURSING"]
    await _charge(session, env, "NURSING", desc, days, nursing, "admission", d["admission_id"] + ":n", d["admission_id"])


async def on_admission_cancelled(session, env):
    """Saga compensation: a cancelled admission voids its unbilled charges."""
    d = env["data"]
    rows = (await session.execute(select(Charge).where(Charge.admission_id == d["admission_id"], Charge.status == "unbilled"))).scalars().all()
    for c in rows:
        c.status = "void"
    adm = await session.get(AdmissionRef, d["admission_id"])
    if adm:
        adm.status = "cancelled"


app = create_service(SERVICE, [router], title="Billing and Insurance Service",
                     description="Charges, invoices, payments, claim pre-check (mock insurer)",
                     consumers={"PatientRegistered": on_registered, "EncounterClosed": on_encounter_closed,
                                "LabResultReady": on_lab_result, "MedicationDispensed": on_dispensed,
                                "PatientAdmitted": on_admitted, "PatientDischarged": on_discharged,
                                "AdmissionCancelled": on_admission_cancelled})
