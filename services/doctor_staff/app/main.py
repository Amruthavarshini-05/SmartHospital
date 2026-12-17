"""Doctor and Staff service: departments, doctors, weekly schedules and slot generation (DOC-1)."""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import String, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from common.app import create_service
from common.auth import Principal, any_user, require_role
from common.db import Base, get_session, session_factory
from common.errors import AppError, not_found
from common.logging import log_event
from common.synthetic import DEPARTMENTS, DOCTORS

SERVICE = "doctor-service"
SLOT_MINUTES = 30
DAILY_BLOCKS = [(9, 0, 13, 0), (14, 0, 17, 0)]  # weekly availability: Mon-Sat, 09-13 and 14-17
HORIZON_DAYS = 14


class Department(Base):
    __tablename__ = "departments"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    block: Mapped[str] = mapped_column(String(40))


class Doctor(Base):
    __tablename__ = "doctors"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    department_id: Mapped[str] = mapped_column(String(20), index=True)
    specialty: Mapped[str] = mapped_column(String(80))
    consult_fee: Mapped[float]
    active: Mapped[bool] = mapped_column(default=True)


class Slot(Base):
    __tablename__ = "slots"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    doctor_id: Mapped[str] = mapped_column(String(20), index=True)
    department_id: Mapped[str] = mapped_column(String(20), index=True)
    start: Mapped[datetime] = mapped_column(index=True)
    end: Mapped[datetime]
    status: Mapped[str] = mapped_column(String(12), default="open")  # open | blocked
    booked: Mapped[bool] = mapped_column(default=False)              # informational copy from appointment events


def slot_dict(s: Slot, doctors: dict[str, Doctor] | None = None) -> dict:
    d = {"id": s.id, "doctor_id": s.doctor_id, "department_id": s.department_id, "start": s.start.isoformat(timespec="minutes"),
         "end": s.end.isoformat(timespec="minutes"), "status": s.status, "booked": s.booked}
    if doctors and s.doctor_id in doctors:
        d["doctor_name"] = doctors[s.doctor_id].name
        d["consult_fee"] = doctors[s.doctor_id].consult_fee
    return d


async def generate_slots(session: AsyncSession, start_day: date, days: int) -> int:
    doctors = (await session.execute(select(Doctor).where(Doctor.active))).scalars().all()
    existing = set((await session.execute(select(Slot.id).where(Slot.start >= datetime.combine(start_day, datetime.min.time())))).scalars())
    created = 0
    for offset in range(days):
        day = start_day + timedelta(days=offset)
        if day.weekday() == 6:  # Sunday OPD closed (emergency runs separately)
            continue
        for doc in doctors:
            for h1, m1, h2, m2 in DAILY_BLOCKS:
                t = datetime(day.year, day.month, day.day, h1, m1)
                end = datetime(day.year, day.month, day.day, h2, m2)
                while t < end:
                    sid = f"S-{doc.id}-{t:%Y%m%d%H%M}"
                    if sid not in existing:
                        session.add(Slot(id=sid, doctor_id=doc.id, department_id=doc.department_id, start=t,
                                         end=t + timedelta(minutes=SLOT_MINUTES)))
                        created += 1
                    t += timedelta(minutes=SLOT_MINUTES)
    await session.commit()
    return created


async def seed() -> None:
    async with session_factory()() as s:
        if (await s.execute(select(func.count()).select_from(Department))).scalar_one() == 0:
            for i, n, b in DEPARTMENTS:
                s.add(Department(id=i, name=n, block=b))
            for i, n, dep, spec, fee in DOCTORS:
                s.add(Doctor(id=i, name=n, department_id=dep, specialty=spec, consult_fee=fee))
            await s.commit()


async def slot_horizon_job() -> None:
    """Keep two weeks of slots available (runs at start-up and every 6 hours)."""
    while True:
        async with session_factory()() as s:
            n = await generate_slots(s, date.today(), HORIZON_DAYS)
        if n:
            log_event("slots.generated", count=n)
        await asyncio.sleep(6 * 3600)


async def resolve_department(session: AsyncSession, department: str | None) -> str | None:
    if not department:
        return None
    key = department.strip().lower()
    aliases = {"skin": "dermatology", "heart": "cardiology", "bones": "orthopaedics", "orthopedics": "orthopaedics",
               "children": "paediatrics", "pediatrics": "paediatrics", "ear": "ent", "general": "general medicine",
               "brain": "neurology", "nerves": "neurology"}
    key = aliases.get(key, key)
    dep = (await session.execute(select(Department).where(or_(func.lower(Department.id) == key,
                                                                 func.lower(Department.name) == key,
                                                                 func.lower(Department.name).like(f"%{key}%"))))).scalars().first()
    if not dep:
        raise AppError("VALIDATION_ERROR", f"Unknown department '{department}'", 422)
    return dep.id


router = APIRouter(prefix="/v1", tags=["doctors"])


@router.get("/departments")
async def departments(session: AsyncSession = Depends(get_session), p: Principal = Depends(any_user)):
    rows = (await session.execute(select(Department).order_by(Department.name))).scalars().all()
    return [{"id": d.id, "name": d.name, "block": d.block} for d in rows]


@router.get("/doctors")
async def doctors(department: str | None = None, session: AsyncSession = Depends(get_session), p: Principal = Depends(any_user)):
    stmt = select(Doctor).where(Doctor.active)
    dep = await resolve_department(session, department)
    if dep:
        stmt = stmt.where(Doctor.department_id == dep)
    rows = (await session.execute(stmt.order_by(Doctor.name))).scalars().all()
    return [{"id": d.id, "name": d.name, "department_id": d.department_id, "specialty": d.specialty,
             "consult_fee": d.consult_fee} for d in rows]


@router.get("/doctors/{doctor_id}")
async def doctor(doctor_id: str, session: AsyncSession = Depends(get_session), p: Principal = Depends(any_user)):
    d = await session.get(Doctor, doctor_id)
    if not d:
        raise not_found("Doctor")
    return {"id": d.id, "name": d.name, "department_id": d.department_id, "specialty": d.specialty, "consult_fee": d.consult_fee}


@router.get("/doctors/{doctor_id}/slots")
async def doctor_slots(doctor_id: str, day: date = Query(alias="date"), session: AsyncSession = Depends(get_session),
                       p: Principal = Depends(any_user)):
    return await list_slots(day=day, doctor_id=doctor_id, department=None, session=session, p=p)


@router.get("/slots")
async def list_slots(day: date = Query(alias="date"), department: str | None = None, doctor_id: str | None = None,
                     session: AsyncSession = Depends(get_session), p: Principal = Depends(any_user)):
    start = datetime.combine(day, datetime.min.time())
    stmt = select(Slot).where(Slot.start >= start, Slot.start < start + timedelta(days=1), Slot.status == "open")
    dep = await resolve_department(session, department)
    if dep:
        stmt = stmt.where(Slot.department_id == dep)
    if doctor_id:
        stmt = stmt.where(Slot.doctor_id == doctor_id)
    rows = (await session.execute(stmt.order_by(Slot.start, Slot.doctor_id))).scalars().all()
    docs = {d.id: d for d in (await session.execute(select(Doctor))).scalars().all()}
    return [slot_dict(s, docs) for s in rows]


@router.get("/slots/{slot_id}")
async def get_slot(slot_id: str, session: AsyncSession = Depends(get_session), p: Principal = Depends(any_user)):
    s = await session.get(Slot, slot_id)
    if not s:
        raise not_found("Slot")
    docs = {d.id: d for d in (await session.execute(select(Doctor).where(Doctor.id == s.doctor_id))).scalars().all()}
    return slot_dict(s, docs)


class SlotIn(BaseModel):
    doctor_id: str
    start: datetime
    minutes: int = Field(default=SLOT_MINUTES, ge=10, le=120)


@router.post("/slots", status_code=201)
async def create_slot(body: SlotIn, session: AsyncSession = Depends(get_session),
                      p: Principal = Depends(require_role("administrator", "receptionist"))):
    d = await session.get(Doctor, body.doctor_id)
    if not d:
        raise not_found("Doctor")
    sid = f"S-{d.id}-{body.start:%Y%m%d%H%M}"
    if await session.get(Slot, sid):
        raise AppError("DB_CONFLICT", "Slot already exists", 409)
    s = Slot(id=sid, doctor_id=d.id, department_id=d.department_id, start=body.start,
             end=body.start + timedelta(minutes=body.minutes))
    session.add(s)
    await session.commit()
    return slot_dict(s)


class BlockIn(BaseModel):
    blocked: bool


@router.put("/slots/{slot_id}/block")
async def block_slot(slot_id: str, body: BlockIn, session: AsyncSession = Depends(get_session),
                     p: Principal = Depends(require_role("administrator", "receptionist", "doctor"))):
    s = await session.get(Slot, slot_id)
    if not s:
        raise not_found("Slot")
    s.status = "blocked" if body.blocked else "open"
    await session.commit()
    return slot_dict(s)


async def on_booked(session: AsyncSession, env: dict) -> None:
    s = await session.get(Slot, env["data"].get("slot_id"))
    if s:
        s.booked = True


async def on_released(session: AsyncSession, env: dict) -> None:
    sid = env["data"].get("old_slot_id") or env["data"].get("slot_id")
    s = await session.get(Slot, sid)
    if s:
        s.booked = False
    if env["event_type"] == "AppointmentRescheduled":
        n = await session.get(Slot, env["data"].get("slot_id"))
        if n:
            n.booked = True


app = create_service(SERVICE, [router], seed=seed, background=[slot_horizon_job],
                     consumers={"AppointmentBooked": on_booked, "AppointmentCancelled": on_released,
                                "AppointmentRescheduled": on_released},
                     title="Doctor and Staff Service", description="Departments, doctors, schedules and slots",
                     publishes=False)
