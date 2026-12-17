"""Patient service: registration with duplicate check and consent, demographics, search (PAT-1, PAT-2)."""
from __future__ import annotations

from datetime import date, datetime

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import String, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from common.app import create_service
from common.audit import audit
from common.auth import Principal, ensure_patient_scope, require_role
from common.db import Base, get_session, session_factory, utcnow
from common.errors import AppError, not_found
from common.events import add_event
from common.privacy import patient_ref
from common.synthetic import patients as synthetic_patients

SERVICE = "patient-service"
READ_ROLES = ("patient", "receptionist", "doctor", "nurse", "administrator", "lab_technician", "pharmacist",
              "billing_officer", "service")


class Patient(Base):
    __tablename__ = "patients"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    first_name: Mapped[str] = mapped_column(String(80))
    last_name: Mapped[str] = mapped_column(String(80))
    dob: Mapped[date]
    gender: Mapped[str] = mapped_column(String(20))
    phone: Mapped[str] = mapped_column(String(30), index=True)
    email: Mapped[str | None] = mapped_column(String(120), nullable=True)
    address: Mapped[str | None] = mapped_column(String(200), nullable=True)
    insurance_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    preferred_language: Mapped[str] = mapped_column(String(20), default="en")
    reminder_channel: Mapped[str] = mapped_column(String(10), default="sms")
    consent_given: Mapped[bool] = mapped_column(default=False)
    consent_at: Mapped[datetime | None] = mapped_column(nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class PatientIn(BaseModel):
    first_name: str = Field(min_length=1, max_length=80)
    last_name: str = Field(min_length=1, max_length=80)
    dob: date
    gender: str = Field(pattern="^(female|male|other)$")
    phone: str = Field(min_length=8, max_length=30)
    email: str | None = Field(default=None, max_length=120)
    address: str | None = Field(default=None, max_length=200)
    insurance_id: str | None = Field(default=None, max_length=40)
    consent_given: bool
    reminder_channel: str = Field(default="sms", pattern="^(sms|email)$")


class PatientUpdate(BaseModel):
    phone: str | None = Field(default=None, min_length=8, max_length=30)
    email: str | None = Field(default=None, max_length=120)
    address: str | None = Field(default=None, max_length=200)
    insurance_id: str | None = Field(default=None, max_length=40)
    reminder_channel: str | None = Field(default=None, pattern="^(sms|email)$")
    preferred_language: str | None = Field(default=None, max_length=20)


def to_dict(p: Patient, minimal: bool = False) -> dict:
    base = {"id": p.id, "name": f"{p.first_name} {p.last_name}", "dob": p.dob.isoformat(), "gender": p.gender,
            "patient_ref": patient_ref(p.id)}
    if minimal:
        return base
    return base | {"first_name": p.first_name, "last_name": p.last_name, "phone": p.phone, "email": p.email,
                   "address": p.address, "insurance_id": p.insurance_id, "consent_given": p.consent_given,
                   "reminder_channel": p.reminder_channel, "preferred_language": p.preferred_language,
                   "created_at": p.created_at.isoformat()}


async def seed() -> None:
    async with session_factory()() as s:
        if (await s.execute(select(func.count()).select_from(Patient))).scalar_one() > 0:
            return
        for d in synthetic_patients():
            s.add(Patient(id=d["id"], first_name=d["first_name"], last_name=d["last_name"], dob=date.fromisoformat(d["dob"]),
                          gender=d["gender"], phone=d["phone"], email=d["email"], address=d["address"],
                          insurance_id=d["insurance_id"], consent_given=True, consent_at=utcnow()))
        await s.commit()


router = APIRouter(prefix="/v1/patients", tags=["patients"])


@router.post("", status_code=201)
async def register(body: PatientIn, request: Request, session: AsyncSession = Depends(get_session),
                   p: Principal = Depends(require_role("receptionist", "administrator"))):
    if not body.consent_given:
        raise AppError("VALIDATION_ERROR", "Consent is required to register a patient", 422)
    dup = (await session.execute(select(Patient).where(
        func.lower(Patient.first_name) == body.first_name.lower(), func.lower(Patient.last_name) == body.last_name.lower(),
        Patient.dob == body.dob, Patient.phone == body.phone))).scalar_one_or_none()
    if dup:
        raise AppError("DB_CONFLICT", "A patient with the same name, date of birth and phone exists", 409,
                       {"existing_patient_id": dup.id})
    count = (await session.execute(select(func.count()).select_from(Patient))).scalar_one()
    pid = f"P-{1001 + count}"
    while await session.get(Patient, pid):
        count += 1
        pid = f"P-{1001 + count}"
    pat = Patient(id=pid, consent_at=utcnow(), **body.model_dump())
    session.add(pat)
    await add_event(session, "PatientRegistered", {"patient_id": pid}, patient_id=pid)
    await audit(session, p, "create", "patient", pid, patient_id=pid, request=request)
    await session.commit()
    return to_dict(pat)


@router.get("")
async def search(q: str = Query("", max_length=80), limit: int = Query(20, le=100), offset: int = 0,
                 request: Request = None, session: AsyncSession = Depends(get_session),
                 p: Principal = Depends(require_role("receptionist", "doctor", "nurse", "administrator", "billing_officer"))):
    stmt = select(Patient)
    if q:
        like = f"%{q.lower()}%"
        stmt = stmt.where(or_(func.lower(Patient.first_name).like(like), func.lower(Patient.last_name).like(like),
                              Patient.id.ilike(f"%{q}%"), Patient.phone.like(f"%{q}%")))
    rows = (await session.execute(stmt.order_by(Patient.id).offset(offset).limit(limit))).scalars().all()
    await audit(session, p, "search", "patient", None, request=request, commit=True)
    minimal = p.role in ("billing_officer",)
    return {"items": [to_dict(r, minimal) for r in rows], "offset": offset, "limit": limit}


@router.get("/stats")
async def stats(session: AsyncSession = Depends(get_session), p: Principal = Depends(require_role("administrator", "service"))):
    total = (await session.execute(select(func.count()).select_from(Patient))).scalar_one()
    return {"registered_patients": total}


@router.get("/{patient_id}")
async def get_patient(patient_id: str, request: Request, session: AsyncSession = Depends(get_session),
                      p: Principal = Depends(require_role(*READ_ROLES))):
    ensure_patient_scope(request, p, patient_id)
    pat = await session.get(Patient, patient_id)
    if not pat:
        raise not_found("Patient")
    await audit(session, p, "read", "patient", patient_id, patient_id=patient_id, request=request, commit=True)
    minimal = p.role in ("lab_technician", "pharmacist", "billing_officer")  # 'R minimal' in the access matrix
    return to_dict(pat, minimal)


@router.get("/{patient_id}/contact")
async def get_contact(patient_id: str, request: Request, session: AsyncSession = Depends(get_session),
                      p: Principal = Depends(require_role("patient", "receptionist", "service"))):
    ensure_patient_scope(request, p, patient_id)
    pat = await session.get(Patient, patient_id)
    if not pat:
        raise not_found("Patient")
    await audit(session, p, "read", "patient_contact", patient_id, patient_id=patient_id, request=request, commit=True)
    return {"patient_id": pat.id, "first_name": pat.first_name, "channel": pat.reminder_channel,
            "phone": pat.phone, "email": pat.email, "language": pat.preferred_language}


@router.put("/{patient_id}")
async def update(patient_id: str, body: PatientUpdate, request: Request, session: AsyncSession = Depends(get_session),
                 p: Principal = Depends(require_role("patient", "receptionist", "administrator"))):
    ensure_patient_scope(request, p, patient_id)
    pat = await session.get(Patient, patient_id)
    if not pat:
        raise not_found("Patient")
    changes = body.model_dump(exclude_none=True)
    for k, v in changes.items():
        setattr(pat, k, v)
    await audit(session, p, "update", "patient", patient_id, patient_id=patient_id,
                purpose="fields: " + ",".join(sorted(changes)), request=request)
    await session.commit()
    return to_dict(pat)


app = create_service(SERVICE, [router], seed=seed, title="Patient Service",
                     description="Registration, demographics, consent and patient search")
