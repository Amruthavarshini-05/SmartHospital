"""Pharmacy and Inventory service: verification queue, safety review, dispense, stock and reorder levels (PHA-1, AG-5)."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import JSON, String, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from common import metrics
from common.app import create_service
from common.audit import audit
from common.auth import Principal, require_role
from common.db import Base, get_session, session_factory, utcnow
from common.errors import AppError, not_found
from common.events import add_event
from common.logging import log_event
from common.synthetic import DRUGS

SERVICE = "pharmacy-service"


class Drug(Base):
    __tablename__ = "drugs"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    category: Mapped[str] = mapped_column(String(40))
    unit_price: Mapped[float]
    stock: Mapped[int]
    reorder_level: Mapped[int]
    max_daily_dose_mg: Mapped[float]
    allergy_class: Mapped[str | None] = mapped_column(String(40), nullable=True)


class RxQueue(Base):
    __tablename__ = "prescription_queue"
    rx_id: Mapped[str] = mapped_column(String(20), primary_key=True)
    patient_id: Mapped[str] = mapped_column(String(20), index=True)
    encounter_id: Mapped[str] = mapped_column(String(20))
    doctor_id: Mapped[str | None] = mapped_column(String(20), nullable=True)
    items: Mapped[list] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending | verified | dispensed | rejected
    safety_review: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    decision: Mapped[str | None] = mapped_column(String(12), nullable=True)
    decision_reason: Mapped[str | None] = mapped_column(String(400), nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    received_at: Mapped[datetime] = mapped_column(default=utcnow)
    dispensed_at: Mapped[datetime | None] = mapped_column(nullable=True)


async def seed() -> None:
    async with session_factory()() as s:
        if (await s.execute(select(func.count()).select_from(Drug))).scalar_one() > 0:
            return
        for i, n, cat, price, stock, reorder, maxd, acls in DRUGS:
            s.add(Drug(id=i, name=n, category=cat, unit_price=price, stock=stock, reorder_level=reorder,
                       max_daily_dose_mg=maxd, allergy_class=acls))
        await s.commit()


def drug_dict(d: Drug) -> dict:
    return {"id": d.id, "name": d.name, "category": d.category, "unit_price": d.unit_price, "stock": d.stock,
            "reorder_level": d.reorder_level, "max_daily_dose_mg": d.max_daily_dose_mg, "allergy_class": d.allergy_class,
            "low_stock": d.stock <= d.reorder_level}


def rx_dict(r: RxQueue) -> dict:
    return {"rx_id": r.rx_id, "patient_id": r.patient_id, "encounter_id": r.encounter_id, "doctor_id": r.doctor_id,
            "items": r.items, "status": r.status, "safety_review": r.safety_review, "decision": r.decision,
            "decision_reason": r.decision_reason, "decided_by": r.decided_by, "received_at": r.received_at.isoformat(),
            "dispensed_at": r.dispensed_at.isoformat() if r.dispensed_at else None}


router = APIRouter(prefix="/v1/pharmacy", tags=["pharmacy"])


@router.get("/drugs")
async def drugs(session: AsyncSession = Depends(get_session),
                p: Principal = Depends(require_role("doctor", "pharmacist", "service", "nurse", "administrator"))):
    return [drug_dict(d) for d in (await session.execute(select(Drug).order_by(Drug.name))).scalars().all()]


@router.get("/stock")
async def stock(drug_ids: str | None = None, low_only: bool = False, session: AsyncSession = Depends(get_session),
                p: Principal = Depends(require_role("pharmacist", "service", "administrator", "doctor"))):
    stmt = select(Drug)
    if drug_ids:
        stmt = stmt.where(Drug.id.in_(drug_ids.split(",")))
    rows = [drug_dict(d) for d in (await session.execute(stmt.order_by(Drug.name))).scalars().all()]
    return [r for r in rows if r["low_stock"]] if low_only else rows


class RestockIn(BaseModel):
    add: int = Field(ge=1, le=100000)


@router.put("/stock/{drug_id}")
async def restock(drug_id: str, body: RestockIn, session: AsyncSession = Depends(get_session),
                  p: Principal = Depends(require_role("pharmacist", "administrator"))):
    d = await session.get(Drug, drug_id)
    if not d:
        raise not_found("Drug")
    d.stock += body.add
    await session.commit()
    return drug_dict(d)


@router.get("/queue")
async def queue(status: str = Query("pending,verified"), session: AsyncSession = Depends(get_session),
                p: Principal = Depends(require_role("pharmacist", "service"))):
    rows = (await session.execute(select(RxQueue).where(RxQueue.status.in_(status.split(",")))
                                  .order_by(RxQueue.received_at))).scalars().all()
    return [rx_dict(r) for r in rows]


@router.get("/prescriptions/{rx_id}")
async def get_rx(rx_id: str, request: Request, session: AsyncSession = Depends(get_session),
                 p: Principal = Depends(require_role("pharmacist", "service", "doctor"))):
    r = await session.get(RxQueue, rx_id)
    if not r:
        raise not_found("Prescription")
    await audit(session, p, "read", "prescription", rx_id, patient_id=r.patient_id, request=request, commit=True)
    return rx_dict(r)


class Warning_(BaseModel):
    type: str = Field(pattern="^(interaction|allergy|dose|stock|duplicate)$")
    severity: str = Field(pattern="^(info|moderate|major|contraindicated)$")
    message: str = Field(max_length=600)
    drugs: list[str] = Field(default_factory=list)
    source: str | None = Field(default=None, max_length=200)


class SafetyReviewIn(BaseModel):
    warnings: list[Warning_]
    summary: str = Field(max_length=1200)
    generated_by: str = "pharmacy-safety-agent"


@router.post("/prescriptions/{rx_id}/safety-review")
async def save_safety_review(rx_id: str, body: SafetyReviewIn, request: Request, session: AsyncSession = Depends(get_session),
                             p: Principal = Depends(require_role("service", "pharmacist"))):
    r = await session.get(RxQueue, rx_id)
    if not r:
        raise not_found("Prescription")
    r.safety_review = body.model_dump() | {"ai_generated": True, "at": utcnow().isoformat()}
    await audit(session, p, "create", "safety_review", rx_id, patient_id=r.patient_id, request=request)
    await session.commit()
    return rx_dict(r)


class VerifyIn(BaseModel):
    decision: str = Field(pattern="^(approve|override|adjust|reject)$")
    reason: str | None = Field(default=None, max_length=400)
    items: list[dict] | None = None  # adjusted items when decision == adjust


@router.post("/prescriptions/{rx_id}/verify")
async def verify(rx_id: str, body: VerifyIn, request: Request, session: AsyncSession = Depends(get_session),
                 p: Principal = Depends(require_role("pharmacist"))):
    r = await session.get(RxQueue, rx_id)
    if not r:
        raise not_found("Prescription")
    if r.status != "pending":
        raise AppError("INVALID_STATE", f"Prescription is {r.status}", 409)
    warnings = (r.safety_review or {}).get("warnings", [])
    serious = [w for w in warnings if w.get("severity") in ("major", "contraindicated")]
    if body.decision in ("override", "adjust", "reject") and not body.reason:
        raise AppError("VALIDATION_ERROR", "A reason is required for override, adjust or reject", 422)
    if body.decision == "approve" and serious:
        raise AppError("SAFETY_WARNING_UNRESOLVED",
                       "Serious warnings exist: adjust the prescription or override with a documented reason", 409)
    if body.decision == "adjust":
        if not body.items:
            raise AppError("VALIDATION_ERROR", "Adjusted items are required", 422)
        r.items = body.items
    r.status = "rejected" if body.decision == "reject" else "verified"
    r.decision, r.decision_reason, r.decided_by = body.decision, body.reason, p.sub
    await audit(session, p, "approve", "prescription", rx_id, patient_id=r.patient_id,
                purpose=f"pharmacist {body.decision}", request=request)
    await session.commit()
    metrics.agent_approvals.add(1, {"agent": "pharmacy_safety", "outcome": "approved" if body.decision != "reject" else "rejected"})
    return rx_dict(r)


class DispenseIn(BaseModel):
    prescription_id: str


@router.post("/dispense")
async def dispense(body: DispenseIn, request: Request, session: AsyncSession = Depends(get_session),
                   p: Principal = Depends(require_role("pharmacist"))):
    r = await session.get(RxQueue, body.prescription_id)
    if not r:
        raise not_found("Prescription")
    if r.status != "verified":
        raise AppError("INVALID_STATE", "Prescription must be verified before dispensing", 409)
    lines = []
    for it in r.items:
        d = await session.get(Drug, it["drug_id"])
        if not d:
            raise AppError("VALIDATION_ERROR", f"Unknown drug {it['drug_id']}", 422)
        qty = int(it.get("quantity") or 1)
        if d.stock < qty:
            raise AppError("OUT_OF_STOCK", f"Not enough stock for {d.name} (have {d.stock}, need {qty})", 409)
        was_above = d.stock > d.reorder_level
        d.stock -= qty
        lines.append({"drug_id": d.id, "drug_name": d.name, "quantity": qty, "unit_price": d.unit_price})
        if was_above and d.stock <= d.reorder_level:
            await add_event(session, "StockBelowReorderLevel", {"drug_id": d.id, "level": d.stock,
                                                                "reorder_level": d.reorder_level, "category": d.category})
            metrics.pharmacy_stock_low.add(1, {"category": d.category})
            log_event("pharmacy.stock_low", drug_id=d.id, level=d.stock)
    r.status, r.dispensed_at = "dispensed", utcnow()
    await add_event(session, "MedicationDispensed", {"prescription_id": r.rx_id, "patient_id": r.patient_id,
                                                     "encounter_id": r.encounter_id, "items": lines}, patient_id=r.patient_id)
    await audit(session, p, "create", "dispense", r.rx_id, patient_id=r.patient_id, request=request)
    await session.commit()
    return rx_dict(r) | {"dispensed": lines}


@router.get("/stats")
async def stats(session: AsyncSession = Depends(get_session), p: Principal = Depends(require_role("administrator", "service"))):
    drugs_ = (await session.execute(select(Drug))).scalars().all()
    q = (await session.execute(select(RxQueue.status, func.count()).group_by(RxQueue.status))).all()
    return {"low_stock": [{"drug_id": d.id, "name": d.name, "stock": d.stock, "reorder_level": d.reorder_level}
                          for d in drugs_ if d.stock <= d.reorder_level],
            "queue": {s: n for s, n in q}, "source": "pharmacy-service:/v1/pharmacy/stats"}


async def on_rx_issued(session: AsyncSession, env: dict) -> None:
    d = env["data"]
    if not await session.get(RxQueue, d["prescription_id"]):
        session.add(RxQueue(rx_id=d["prescription_id"], patient_id=d["patient_id"], encounter_id=d["encounter_id"],
                            doctor_id=d.get("doctor_id"), items=d["items"]))


app = create_service(SERVICE, [router], seed=seed, consumers={"PrescriptionIssued": on_rx_issued},
                     title="Pharmacy and Inventory Service", description="Verification, dispensing, stock and reorder levels")
