"""Bed and Ward service: wards, beds, admission, transfer, discharge and occupancy (BED-1).

A bed holds one patient at a time: enforced by a partial unique index on active admissions.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import Index, String, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from common.app import create_service
from common.audit import audit
from common.auth import Principal, require_role
from common.db import Base, get_session, session_factory, utcnow
from common.errors import AppError, not_found
from common.events import add_event
from common.metrics import register_gauge
from common.synthetic import WARDS

SERVICE = "bed-service"
_occupancy_cache: dict[str, float] = {}


class Ward(Base):
    __tablename__ = "wards"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(60))
    type: Mapped[str] = mapped_column(String(20))
    daily_rate: Mapped[float]


class Bed(Base):
    __tablename__ = "beds"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    ward_id: Mapped[str] = mapped_column(String(20), index=True)
    label: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(12), default="free")  # free | occupied | cleaning | blocked
    patient_id: Mapped[str | None] = mapped_column(String(20), nullable=True)


class Admission(Base):
    __tablename__ = "admissions"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    patient_id: Mapped[str] = mapped_column(String(20), index=True)
    bed_id: Mapped[str] = mapped_column(String(20))
    ward_id: Mapped[str] = mapped_column(String(20))
    doctor_id: Mapped[str | None] = mapped_column(String(20), nullable=True)
    reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="active")  # active | discharged | cancelled
    admitted_at: Mapped[datetime] = mapped_column(default=utcnow)
    discharged_at: Mapped[datetime | None] = mapped_column(nullable=True)
    __table_args__ = (
        Index("uq_active_bed", "bed_id", unique=True, postgresql_where=text("status = 'active'"),
              sqlite_where=text("status = 'active'")),
        Index("uq_active_patient", "patient_id", unique=True, postgresql_where=text("status = 'active'"),
              sqlite_where=text("status = 'active'")),
    )


async def seed() -> None:
    async with session_factory()() as s:
        if (await s.execute(select(func.count()).select_from(Ward))).scalar_one() > 0:
            return
        for wid, name, wtype, beds, rate in WARDS:
            s.add(Ward(id=wid, name=name, type=wtype, daily_rate=rate))
            for i in range(1, beds + 1):
                s.add(Bed(id=f"{wid}-{i:02d}", ward_id=wid, label=f"{name.split()[0][:3].upper()}-{i:02d}"))
        await s.commit()
    await refresh_occupancy()


async def refresh_occupancy() -> dict:
    async with session_factory()() as s:
        rows = (await s.execute(select(Bed.ward_id, Bed.status, func.count()).group_by(Bed.ward_id, Bed.status))).all()
    totals: dict[str, list[int]] = {}
    for ward, status, n in rows:
        t = totals.setdefault(ward, [0, 0])
        t[0] += n
        t[1] += n if status == "occupied" else 0
    _occupancy_cache.clear()
    _occupancy_cache.update({w: round(o / tot, 3) if tot else 0.0 for w, (tot, o) in totals.items()})
    return {w: {"total": tot, "occupied": o} for w, (tot, o) in totals.items()}


register_gauge("sh.beds.occupancy_ratio", lambda: [(v, {"ward": k}) for k, v in _occupancy_cache.items()],
               "Bed occupancy ratio per ward")


def adm_dict(a: Admission) -> dict:
    days = max(1, ((a.discharged_at or utcnow()) - a.admitted_at).days + 1)
    return {"id": a.id, "patient_id": a.patient_id, "bed_id": a.bed_id, "ward_id": a.ward_id, "doctor_id": a.doctor_id,
            "reason": a.reason, "status": a.status, "admitted_at": a.admitted_at.isoformat(),
            "discharged_at": a.discharged_at.isoformat() if a.discharged_at else None, "days": days}


router = APIRouter(prefix="/v1", tags=["beds"])
WARD_STAFF = ("nurse", "doctor", "administrator", "receptionist")


@router.get("/wards")
async def wards(session: AsyncSession = Depends(get_session), p: Principal = Depends(require_role(*WARD_STAFF, "service"))):
    occ = await refresh_occupancy()
    rows = (await session.execute(select(Ward).order_by(Ward.id))).scalars().all()
    return [{"id": w.id, "name": w.name, "type": w.type, "daily_rate": w.daily_rate, **occ.get(w.id, {"total": 0, "occupied": 0}),
             "occupancy_ratio": _occupancy_cache.get(w.id, 0.0)} for w in rows]


@router.get("/beds")
async def beds(ward_id: str | None = None, status: str | None = None, session: AsyncSession = Depends(get_session),
               p: Principal = Depends(require_role(*WARD_STAFF))):
    stmt = select(Bed)
    if ward_id:
        stmt = stmt.where(Bed.ward_id == ward_id)
    if status:
        stmt = stmt.where(Bed.status == status)
    rows = (await session.execute(stmt.order_by(Bed.id))).scalars().all()
    show_patient = p.role != "administrator"
    return [{"id": b.id, "ward_id": b.ward_id, "label": b.label, "status": b.status,
             "patient_id": b.patient_id if show_patient else None} for b in rows]


class BedStatusIn(BaseModel):
    status: str = Field(pattern="^(free|cleaning|blocked)$")


@router.put("/beds/{bed_id}")
async def set_bed_status(bed_id: str, body: BedStatusIn, session: AsyncSession = Depends(get_session),
                         p: Principal = Depends(require_role("nurse", "administrator"))):
    b = await session.get(Bed, bed_id)
    if not b:
        raise not_found("Bed")
    if b.status == "occupied":
        raise AppError("INVALID_STATE", "Bed is occupied; discharge or transfer the patient first", 409)
    b.status = body.status
    await session.commit()
    await refresh_occupancy()
    return {"id": b.id, "status": b.status}


class AdmitIn(BaseModel):
    patient_id: str
    bed_id: str
    doctor_id: str | None = None
    reason: str | None = Field(default=None, max_length=200)


@router.post("/admissions", status_code=201)
async def admit(body: AdmitIn, request: Request, session: AsyncSession = Depends(get_session),
                p: Principal = Depends(require_role("nurse", "doctor", "receptionist"))):
    bed = await session.get(Bed, body.bed_id)
    if not bed:
        raise not_found("Bed")
    if bed.status != "free":
        raise AppError("BED_UNAVAILABLE", f"Bed {bed.label} is {bed.status}", 409)
    a = Admission(id=f"ADM-{uuid.uuid4().hex[:6].upper()}", patient_id=body.patient_id, bed_id=bed.id, ward_id=bed.ward_id,
                  doctor_id=body.doctor_id or p.doctor_id, reason=body.reason)
    bed.status, bed.patient_id = "occupied", body.patient_id
    session.add(a)
    await add_event(session, "PatientAdmitted", {"admission_id": a.id, "patient_id": a.patient_id, "bed_id": bed.id,
                                                 "ward_id": bed.ward_id, "doctor_id": a.doctor_id}, patient_id=a.patient_id)
    await audit(session, p, "create", "admission", a.id, patient_id=a.patient_id, request=request)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise AppError("DB_CONFLICT", "Bed already taken or patient already admitted", 409)
    await refresh_occupancy()
    return adm_dict(a)


class TransferIn(BaseModel):
    bed_id: str


@router.post("/admissions/{adm_id}/transfer")
async def transfer(adm_id: str, body: TransferIn, request: Request, session: AsyncSession = Depends(get_session),
                   p: Principal = Depends(require_role("nurse", "doctor"))):
    a = await session.get(Admission, adm_id)
    if not a or a.status != "active":
        raise not_found("Active admission")
    new = await session.get(Bed, body.bed_id)
    if not new or new.status != "free":
        raise AppError("BED_UNAVAILABLE", "Target bed is not free", 409)
    old = await session.get(Bed, a.bed_id)
    old.status, old.patient_id = "cleaning", None
    new.status, new.patient_id = "occupied", a.patient_id
    a.bed_id, a.ward_id = new.id, new.ward_id
    await audit(session, p, "update", "admission", a.id, patient_id=a.patient_id, purpose="transfer", request=request)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise AppError("DB_CONFLICT", "Target bed was just taken", 409)
    await refresh_occupancy()
    return adm_dict(a)


@router.post("/admissions/{adm_id}/discharge")
async def discharge(adm_id: str, request: Request, session: AsyncSession = Depends(get_session),
                    p: Principal = Depends(require_role("nurse", "doctor"))):
    a = await session.get(Admission, adm_id)
    if not a or a.status != "active":
        raise not_found("Active admission")
    a.status, a.discharged_at = "discharged", utcnow()
    bed = await session.get(Bed, a.bed_id)
    bed.status, bed.patient_id = "cleaning", None
    d = adm_dict(a)
    await add_event(session, "PatientDischarged", {"admission_id": a.id, "patient_id": a.patient_id, "bed_id": a.bed_id,
                                                   "ward_id": a.ward_id, "days": d["days"]}, patient_id=a.patient_id)
    await audit(session, p, "update", "admission", a.id, patient_id=a.patient_id, purpose="discharge", request=request)
    await session.commit()
    await refresh_occupancy()
    return d


@router.post("/admissions/{adm_id}/cancel")
async def cancel(adm_id: str, request: Request, session: AsyncSession = Depends(get_session),
                 p: Principal = Depends(require_role("nurse", "doctor", "receptionist"))):
    """Saga compensation entry point: releases the bed and tells Billing to void the admission's charges."""
    a = await session.get(Admission, adm_id)
    if not a or a.status != "active":
        raise not_found("Active admission")
    a.status = "cancelled"
    bed = await session.get(Bed, a.bed_id)
    bed.status, bed.patient_id = "free", None
    await add_event(session, "AdmissionCancelled", {"admission_id": a.id, "patient_id": a.patient_id}, patient_id=a.patient_id)
    await audit(session, p, "update", "admission", a.id, patient_id=a.patient_id, purpose="cancel", request=request)
    await session.commit()
    await refresh_occupancy()
    return adm_dict(a)


@router.get("/admissions")
async def list_admissions(status: str | None = "active", session: AsyncSession = Depends(get_session),
                          p: Principal = Depends(require_role(*WARD_STAFF, "billing_officer", "service"))):
    stmt = select(Admission)
    if status:
        stmt = stmt.where(Admission.status.in_(status.split(",")))
    rows = (await session.execute(stmt.order_by(Admission.admitted_at.desc()).limit(100))).scalars().all()
    return [adm_dict(a) for a in rows]


@router.get("/admissions/{adm_id}")
async def get_admission(adm_id: str, session: AsyncSession = Depends(get_session),
                        p: Principal = Depends(require_role(*WARD_STAFF, "billing_officer", "service"))):
    a = await session.get(Admission, adm_id)
    if not a:
        raise not_found("Admission")
    return adm_dict(a)


@router.get("/occupancy")
async def occupancy(p: Principal = Depends(require_role("administrator", "nurse", "service", "doctor"))):
    occ = await refresh_occupancy()
    total = sum(v["total"] for v in occ.values())
    occupied = sum(v["occupied"] for v in occ.values())
    return {"wards": {w: v | {"ratio": _occupancy_cache.get(w, 0.0)} for w, v in occ.items()},
            "total_beds": total, "occupied": occupied, "overall_ratio": round(occupied / total, 3) if total else 0.0,
            "source": "bed-service:/v1/occupancy"}


app = create_service(SERVICE, [router], seed=seed, title="Bed and Ward Service",
                     description="Wards, beds, admission, transfer, discharge and occupancy")
