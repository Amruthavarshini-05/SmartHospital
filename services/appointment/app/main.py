"""Appointment service: search, book, reschedule, cancel, check-in, waiting list (APP-1..3).

Double booking is impossible: a partial unique index on slot_id for active
appointments makes the database reject the second writer; the API returns 409.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import Index, String, select, text
from sqlalchemy.exc import IntegrityError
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
from common.http import ServiceClient
from common.logging import log_event

SERVICE = "appointment-service"
ACTIVE = ("booked", "checked_in", "in_consultation")


class Appointment(Base):
    __tablename__ = "appointments"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    patient_id: Mapped[str] = mapped_column(String(20), index=True)
    doctor_id: Mapped[str] = mapped_column(String(20), index=True)
    doctor_name: Mapped[str] = mapped_column(String(120), default="")
    department_id: Mapped[str] = mapped_column(String(20))
    slot_id: Mapped[str] = mapped_column(String(40))
    slot_start: Mapped[datetime] = mapped_column(index=True)
    status: Mapped[str] = mapped_column(String(20), default="booked")
    channel: Mapped[str] = mapped_column(String(20), default="portal")
    reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    checked_in_at: Mapped[datetime | None] = mapped_column(nullable=True)
    consult_started_at: Mapped[datetime | None] = mapped_column(nullable=True)
    version: Mapped[int] = mapped_column(default=1)

    __table_args__ = (
        Index("uq_active_slot", "slot_id", unique=True,
              postgresql_where=text("status IN ('booked','checked_in','in_consultation')"),
              sqlite_where=text("status IN ('booked','checked_in','in_consultation')")),
    )


class WaitlistEntry(Base):
    __tablename__ = "waitlist"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    patient_id: Mapped[str] = mapped_column(String(20))
    department_id: Mapped[str] = mapped_column(String(20))
    day: Mapped[date]
    status: Mapped[str] = mapped_column(String(12), default="waiting")  # waiting | offered | booked
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


def to_dict(a: Appointment) -> dict:
    return {"id": a.id, "patient_id": a.patient_id, "doctor_id": a.doctor_id, "doctor_name": a.doctor_name,
            "department_id": a.department_id, "slot_id": a.slot_id, "slot_start": a.slot_start.isoformat(timespec="minutes"),
            "status": a.status, "channel": a.channel, "reason": a.reason,
            "checked_in_at": a.checked_in_at.isoformat() if a.checked_in_at else None}


def doctor_api() -> ServiceClient:
    return ServiceClient(get_settings().DOCTOR_URL, "doctor-service")


async def _active_slot_ids(session: AsyncSession, slot_ids: list[str]) -> set[str]:
    if not slot_ids:
        return set()
    rows = await session.execute(select(Appointment.slot_id).where(Appointment.slot_id.in_(slot_ids),
                                                                   Appointment.status.in_(ACTIVE)))
    return set(rows.scalars())


async def _next_id(session: AsyncSession) -> str:
    return "A-" + uuid.uuid4().hex[:8].upper()  # random ids: no race between concurrent bookings


router = APIRouter(prefix="/v1", tags=["appointments"])


@router.get("/appointments/search")
async def search_free_slots(day: date = Query(alias="date"), department: str | None = None, doctor_id: str | None = None,
                            part: str = Query("any", pattern="^(any|morning|afternoon)$"), limit: int = Query(20, le=100),
                            session: AsyncSession = Depends(get_session), p: Principal = Depends(require_role(
                                "patient", "receptionist", "doctor", "nurse", "administrator", "service"))):
    params = {"date": day.isoformat()}
    if department:
        params["department"] = department
    if doctor_id:
        params["doctor_id"] = doctor_id
    slots = await doctor_api().get("/v1/slots", params=params)
    taken = await _active_slot_ids(session, [s["id"] for s in slots])
    now = datetime.now()
    free = []
    for s in slots:
        start = datetime.fromisoformat(s["start"])
        if s["id"] in taken or start <= now:
            continue
        if part == "morning" and start.hour >= 12 or part == "afternoon" and start.hour < 12:
            continue
        free.append(s)
    return {"date": day.isoformat(), "department": department, "free_slots": free[:limit], "total_free": len(free)}


class BookIn(BaseModel):
    slot_id: str = Field(min_length=3, max_length=40)
    patient_id: str | None = None
    reason: str | None = Field(default=None, max_length=200)
    channel: str = Field(default="portal", pattern="^(portal|agent|reception)$")


@router.post("/appointments", status_code=201)
async def book(body: BookIn, request: Request, session: AsyncSession = Depends(get_session),
               p: Principal = Depends(require_role("patient", "receptionist", "service"))):
    patient_id = p.patient_id if p.role == "patient" else body.patient_id
    if not patient_id:
        raise AppError("VALIDATION_ERROR", "patient_id is required", 422)
    slot = await doctor_api().get(f"/v1/slots/{body.slot_id}")
    if slot["status"] != "open":
        raise AppError("SLOT_UNAVAILABLE", "This slot is not available", 409)
    start = datetime.fromisoformat(slot["start"])
    if start <= datetime.now():
        raise AppError("VALIDATION_ERROR", "Cannot book a slot in the past", 422)
    appt = Appointment(id=await _next_id(session), patient_id=patient_id, doctor_id=slot["doctor_id"],
                       doctor_name=slot.get("doctor_name", ""), department_id=slot["department_id"], slot_id=slot["id"],
                       slot_start=start, channel=body.channel, reason=body.reason)
    session.add(appt)
    await add_event(session, "AppointmentBooked", {
        "appointment_id": appt.id, "patient_id": patient_id, "doctor_id": appt.doctor_id, "slot_id": appt.slot_id,
        "slot": slot["start"], "department_id": appt.department_id, "channel": body.channel}, patient_id=patient_id)
    await audit(session, p, "create", "appointment", appt.id, patient_id=patient_id, request=request)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        log_event("appointment.slot_conflict", error_code="DB_CONFLICT", slot_id=body.slot_id)
        raise AppError("DB_CONFLICT", "This slot was just booked by someone else. Please choose another.", 409)
    metrics.appointments_booked.add(1, {"channel": body.channel, "department": appt.department_id})
    log_event("appointment.booked", appointment_id=appt.id, channel=body.channel, department=appt.department_id)
    return to_dict(appt)


@router.get("/appointments")
async def list_appointments(request: Request, patient_id: str | None = None, doctor_id: str | None = None,
                            day: date | None = Query(None, alias="date"), status: str | None = None,
                            limit: int = Query(50, le=200), session: AsyncSession = Depends(get_session),
                            p: Principal = Depends(require_role("patient", "receptionist", "doctor", "nurse",
                                                                "administrator", "billing_officer", "service"))):
    if p.role == "patient":
        patient_id = p.patient_id
    stmt = select(Appointment)
    if patient_id:
        stmt = stmt.where(Appointment.patient_id == patient_id)
    if doctor_id:
        stmt = stmt.where(Appointment.doctor_id == doctor_id)
    if day:
        start = datetime.combine(day, datetime.min.time())
        stmt = stmt.where(Appointment.slot_start >= start, Appointment.slot_start < start + timedelta(days=1))
    if status:
        stmt = stmt.where(Appointment.status.in_(status.split(",")))
    rows = (await session.execute(stmt.order_by(Appointment.slot_start).limit(limit))).scalars().all()
    return [to_dict(a) for a in rows]


@router.get("/appointments/stats")
async def stats(day: date | None = Query(None, alias="date"), session: AsyncSession = Depends(get_session),
                p: Principal = Depends(require_role("administrator", "service", "receptionist"))):
    day = day or date.today()
    start = datetime.combine(day, datetime.min.time())
    rows = (await session.execute(select(Appointment).where(Appointment.slot_start >= start,
                                                            Appointment.slot_start < start + timedelta(days=1)))).scalars().all()
    by_channel: dict[str, int] = {}
    by_dept: dict[str, dict] = {}
    waits: list[float] = []
    for a in rows:
        if a.status != "cancelled":
            by_channel[a.channel] = by_channel.get(a.channel, 0) + 1
        d = by_dept.setdefault(a.department_id, {"booked": 0, "no_show": 0, "checked_in": 0, "waits": []})
        d["booked"] += a.status != "cancelled"
        d["no_show"] += a.status == "no_show"
        d["checked_in"] += a.checked_in_at is not None
        if a.checked_in_at and a.consult_started_at:
            w = (a.consult_started_at - a.checked_in_at).total_seconds() / 60
            d["waits"].append(w)
            waits.append(w)
    departments = {k: {"booked": v["booked"], "no_show": v["no_show"], "checked_in": v["checked_in"],
                       "avg_wait_min": round(sum(v["waits"]) / len(v["waits"]), 1) if v["waits"] else None}
                   for k, v in by_dept.items()}
    total = sum(by_channel.values())
    no_shows = sum(v["no_show"] for v in departments.values())
    waiting_now = sum(1 for a in rows if a.status == "checked_in")
    return {"date": day.isoformat(), "booked_total": total, "by_channel": by_channel, "departments": departments,
            "no_show_rate": round(no_shows / total, 3) if total else 0.0, "waiting_now": waiting_now,
            "avg_wait_min": round(sum(waits) / len(waits), 1) if waits else None,
            "source": "appointment-service:/v1/appointments/stats"}


async def _get_owned(session: AsyncSession, request: Request, p: Principal, appt_id: str) -> Appointment:
    a = await session.get(Appointment, appt_id)
    if not a:
        raise not_found("Appointment")
    ensure_patient_scope(request, p, a.patient_id)
    return a


@router.get("/appointments/{appt_id}")
async def get_appointment(appt_id: str, request: Request, session: AsyncSession = Depends(get_session),
                          p: Principal = Depends(require_role("patient", "receptionist", "doctor", "nurse", "administrator", "service"))):
    return to_dict(await _get_owned(session, request, p, appt_id))


class RescheduleIn(BaseModel):
    slot_id: str


@router.put("/appointments/{appt_id}")
async def reschedule(appt_id: str, body: RescheduleIn, request: Request, session: AsyncSession = Depends(get_session),
                     p: Principal = Depends(require_role("patient", "receptionist", "service"))):
    a = await _get_owned(session, request, p, appt_id)
    if a.status != "booked":
        raise AppError("INVALID_STATE", f"Cannot reschedule an appointment that is {a.status}", 409)
    slot = await doctor_api().get(f"/v1/slots/{body.slot_id}")
    if slot["status"] != "open" or datetime.fromisoformat(slot["start"]) <= datetime.now():
        raise AppError("SLOT_UNAVAILABLE", "This slot is not available", 409)
    old = a.slot_id
    a.slot_id, a.slot_start, a.doctor_id = slot["id"], datetime.fromisoformat(slot["start"]), slot["doctor_id"]
    a.doctor_name, a.department_id, a.version = slot.get("doctor_name", a.doctor_name), slot["department_id"], a.version + 1
    await add_event(session, "AppointmentRescheduled", {"appointment_id": a.id, "patient_id": a.patient_id,
                                                        "doctor_id": a.doctor_id, "slot_id": a.slot_id, "old_slot_id": old,
                                                        "slot": slot["start"]}, patient_id=a.patient_id)
    await audit(session, p, "update", "appointment", a.id, patient_id=a.patient_id, purpose="reschedule", request=request)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise AppError("DB_CONFLICT", "This slot was just booked by someone else", 409)
    return to_dict(a)


@router.post("/appointments/{appt_id}/cancel")
async def cancel(appt_id: str, request: Request, session: AsyncSession = Depends(get_session),
                 p: Principal = Depends(require_role("patient", "receptionist", "service"))):
    a = await _get_owned(session, request, p, appt_id)
    if a.status not in ("booked",):
        raise AppError("INVALID_STATE", f"Cannot cancel an appointment that is {a.status}", 409)
    a.status = "cancelled"
    # Offer the released slot to the first waiting patient for that department and day
    wl = (await session.execute(select(WaitlistEntry).where(
        WaitlistEntry.department_id == a.department_id, WaitlistEntry.day == a.slot_start.date(),
        WaitlistEntry.status == "waiting").order_by(WaitlistEntry.id))).scalars().first()
    offered_to = None
    if wl:
        wl.status, offered_to = "offered", wl.patient_id
    await add_event(session, "AppointmentCancelled", {"appointment_id": a.id, "patient_id": a.patient_id,
                                                      "doctor_id": a.doctor_id, "slot_id": a.slot_id,
                                                      "slot": a.slot_start.isoformat(), "offered_to_patient_id": offered_to},
                    patient_id=a.patient_id)
    await audit(session, p, "update", "appointment", a.id, patient_id=a.patient_id, purpose="cancel", request=request)
    await session.commit()
    return to_dict(a) | {"offered_to_waitlist": bool(offered_to)}


@router.post("/appointments/{appt_id}/checkin")
async def checkin(appt_id: str, request: Request, session: AsyncSession = Depends(get_session),
                  p: Principal = Depends(require_role("receptionist", "nurse"))):
    a = await _get_owned(session, request, p, appt_id)
    if a.status != "booked":
        raise AppError("INVALID_STATE", f"Cannot check in an appointment that is {a.status}", 409)
    a.status, a.checked_in_at = "checked_in", utcnow()
    await add_event(session, "PatientCheckedIn", {"appointment_id": a.id, "patient_id": a.patient_id,
                                                  "doctor_id": a.doctor_id, "department_id": a.department_id,
                                                  "time": a.checked_in_at.isoformat()}, patient_id=a.patient_id)
    await audit(session, p, "update", "appointment", a.id, patient_id=a.patient_id, purpose="check-in", request=request)
    await session.commit()
    return to_dict(a)


@router.post("/appointments/{appt_id}/start")
async def start_consultation(appt_id: str, request: Request, session: AsyncSession = Depends(get_session),
                             p: Principal = Depends(require_role("doctor"))):
    a = await _get_owned(session, request, p, appt_id)
    if a.status != "checked_in":
        raise AppError("INVALID_STATE", "Patient has not checked in", 409)
    a.status, a.consult_started_at = "in_consultation", utcnow()
    wait_ms = (a.consult_started_at - a.checked_in_at).total_seconds() * 1000
    metrics.opd_wait_ms.record(wait_ms, {"department": a.department_id})
    await session.commit()
    return to_dict(a) | {"wait_minutes": round(wait_ms / 60000, 1)}


@router.post("/appointments/{appt_id}/complete")
async def complete(appt_id: str, request: Request, session: AsyncSession = Depends(get_session),
                   p: Principal = Depends(require_role("doctor", "service"))):
    a = await _get_owned(session, request, p, appt_id)
    a.status = "completed"
    await session.commit()
    return to_dict(a)


@router.post("/appointments/{appt_id}/noshow")
async def no_show(appt_id: str, request: Request, session: AsyncSession = Depends(get_session),
                  p: Principal = Depends(require_role("receptionist"))):
    a = await _get_owned(session, request, p, appt_id)
    if a.status != "booked":
        raise AppError("INVALID_STATE", "Only booked appointments can be marked as no-show", 409)
    a.status = "no_show"
    metrics.appointments_noshow.add(1, {"department": a.department_id})
    await session.commit()
    return to_dict(a)


class WaitIn(BaseModel):
    department_id: str
    day: date = Field(alias="date")
    patient_id: str | None = None


@router.post("/waitlist", status_code=201)
async def join_waitlist(body: WaitIn, request: Request, session: AsyncSession = Depends(get_session),
                        p: Principal = Depends(require_role("patient", "receptionist", "service"))):
    pid = p.patient_id if p.role == "patient" else body.patient_id
    if not pid:
        raise AppError("VALIDATION_ERROR", "patient_id is required", 422)
    e = WaitlistEntry(patient_id=pid, department_id=body.department_id, day=body.day)
    session.add(e)
    await session.commit()
    return {"id": e.id, "status": e.status}


@router.get("/waitlist")
async def list_waitlist(session: AsyncSession = Depends(get_session),
                        p: Principal = Depends(require_role("receptionist", "administrator"))):
    rows = (await session.execute(select(WaitlistEntry).order_by(WaitlistEntry.id.desc()).limit(100))).scalars().all()
    return [{"id": r.id, "patient_id": r.patient_id, "department_id": r.department_id, "date": r.day.isoformat(),
             "status": r.status} for r in rows]


app = create_service(SERVICE, [router], title="Appointment Service",
                     description="Booking, rescheduling, cancellation, check-in and waiting list")
