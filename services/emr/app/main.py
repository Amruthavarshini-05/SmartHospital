"""Clinical Records (EMR) service: encounters, vitals, notes with amendment history, allergies,
lab orders, prescriptions and AI summary drafts that need doctor approval (EMR-1, EMR-2, AG-3)."""
from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import JSON, String, Text, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from common import metrics
from common.app import create_service
from common.audit import audit
from common.auth import Principal, ensure_patient_scope, require_role
from common.db import Base, get_session, session_factory, utcnow
from common.errors import AppError, not_found
from common.events import add_event
from common.synthetic import ALLERGIES, LAB_TESTS

SERVICE = "emr-service"
CLINICAL = ("doctor", "nurse")
LAB_CODES = {t[0] for t in LAB_TESTS}


def nid(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8].upper()}"


class Encounter(Base):
    __tablename__ = "encounters"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    patient_id: Mapped[str] = mapped_column(String(20), index=True)
    doctor_id: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    department_id: Mapped[str | None] = mapped_column(String(20), nullable=True)
    appointment_id: Mapped[str | None] = mapped_column(String(20), nullable=True)
    admission_id: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(8), default="opd")
    status: Mapped[str] = mapped_column(String(10), default="open")
    opened_at: Mapped[datetime] = mapped_column(default=utcnow)
    closed_at: Mapped[datetime | None] = mapped_column(nullable=True)
    chief_complaint: Mapped[str | None] = mapped_column(String(300), nullable=True)
    diagnosis: Mapped[str | None] = mapped_column(String(300), nullable=True)
    plan: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_status: Mapped[str] = mapped_column(String(10), default="none")  # none | draft | approved
    summary_draft: Mapped[list | None] = mapped_column(JSON, nullable=True)
    summary_final: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_approved_by: Mapped[str | None] = mapped_column(String(80), nullable=True)


class Vitals(Base):
    __tablename__ = "vitals"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    encounter_id: Mapped[str] = mapped_column(String(20), index=True)
    bp_systolic: Mapped[int | None]
    bp_diastolic: Mapped[int | None]
    pulse: Mapped[int | None]
    temp_c: Mapped[float | None]
    spo2: Mapped[int | None]
    resp_rate: Mapped[int | None]
    weight_kg: Mapped[float | None]
    recorded_by: Mapped[str] = mapped_column(String(80))
    ts: Mapped[datetime] = mapped_column(default=utcnow)


class Note(Base):
    __tablename__ = "notes"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    encounter_id: Mapped[str] = mapped_column(String(20), index=True)
    root_id: Mapped[str] = mapped_column(String(20))       # first version id: amendments share it
    version: Mapped[int] = mapped_column(default=1)
    kind: Mapped[str] = mapped_column(String(20), default="clinical")  # clinical | triage_ai | nursing
    text: Mapped[str] = mapped_column(Text)
    ai_generated: Mapped[bool] = mapped_column(default=False)
    author: Mapped[str] = mapped_column(String(80))
    author_role: Mapped[str] = mapped_column(String(30))
    ts: Mapped[datetime] = mapped_column(default=utcnow)
    superseded: Mapped[bool] = mapped_column(default=False)


class Allergy(Base):
    __tablename__ = "allergies"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    patient_id: Mapped[str] = mapped_column(String(20), index=True)
    substance: Mapped[str] = mapped_column(String(80))
    reaction: Mapped[str] = mapped_column(String(120))
    severity: Mapped[str] = mapped_column(String(20))
    recorded_by: Mapped[str] = mapped_column(String(80), default="seed")


class LabOrderRef(Base):
    __tablename__ = "lab_orders"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    encounter_id: Mapped[str] = mapped_column(String(20), index=True)
    patient_id: Mapped[str] = mapped_column(String(20), index=True)
    doctor_id: Mapped[str | None] = mapped_column(String(20), nullable=True)
    tests: Mapped[list] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(12), default="ordered")
    abnormal: Mapped[bool] = mapped_column(default=False)
    critical: Mapped[bool] = mapped_column(default=False)
    ordered_at: Mapped[datetime] = mapped_column(default=utcnow)
    resulted_at: Mapped[datetime | None] = mapped_column(nullable=True)


class Prescription(Base):
    __tablename__ = "prescriptions"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    encounter_id: Mapped[str] = mapped_column(String(20), index=True)
    patient_id: Mapped[str] = mapped_column(String(20), index=True)
    doctor_id: Mapped[str | None] = mapped_column(String(20), nullable=True)
    items: Mapped[list] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(12), default="issued")
    issued_at: Mapped[datetime] = mapped_column(default=utcnow)


class AdmissionRef(Base):
    __tablename__ = "admissions"
    admission_id: Mapped[str] = mapped_column(String(20), primary_key=True)
    patient_id: Mapped[str] = mapped_column(String(20), index=True)
    bed_id: Mapped[str | None] = mapped_column(String(20), nullable=True)
    admitted_at: Mapped[datetime] = mapped_column(default=utcnow)
    discharged_at: Mapped[datetime | None] = mapped_column(nullable=True)
    summary_status: Mapped[str] = mapped_column(String(10), default="none")
    summary_draft: Mapped[list | None] = mapped_column(JSON, nullable=True)
    summary_final: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_approved_by: Mapped[str | None] = mapped_column(String(80), nullable=True)


async def seed() -> None:
    async with session_factory()() as s:
        if (await s.execute(select(func.count()).select_from(Allergy))).scalar_one() > 0:
            return
        for pid, items in ALLERGIES.items():
            for sub, reaction, sev in items:
                s.add(Allergy(patient_id=pid, substance=sub, reaction=reaction, severity=sev))
        await s.commit()


# ------------------------------------------------------------------ serialisers
def enc_dict(e: Encounter) -> dict:
    return {"id": e.id, "patient_id": e.patient_id, "doctor_id": e.doctor_id, "department_id": e.department_id,
            "appointment_id": e.appointment_id, "admission_id": e.admission_id, "kind": e.kind, "status": e.status,
            "opened_at": e.opened_at.isoformat(), "closed_at": e.closed_at.isoformat() if e.closed_at else None,
            "chief_complaint": e.chief_complaint, "diagnosis": e.diagnosis, "plan": e.plan,
            "summary_status": e.summary_status, "summary_draft": e.summary_draft, "summary_final": e.summary_final}


def vit_dict(v: Vitals) -> dict:
    return {"id": v.id, "bp": f"{v.bp_systolic}/{v.bp_diastolic}" if v.bp_systolic else None, "bp_systolic": v.bp_systolic,
            "bp_diastolic": v.bp_diastolic, "pulse": v.pulse, "temp_c": v.temp_c, "spo2": v.spo2, "resp_rate": v.resp_rate,
            "weight_kg": v.weight_kg, "recorded_by": v.recorded_by, "ts": v.ts.isoformat()}


def note_dict(n: Note) -> dict:
    return {"id": n.id, "root_id": n.root_id, "version": n.version, "kind": n.kind, "text": n.text,
            "ai_generated": n.ai_generated, "author": n.author, "author_role": n.author_role, "ts": n.ts.isoformat(),
            "superseded": n.superseded}


def allergy_dict(a: Allergy) -> dict:
    return {"id": a.id, "substance": a.substance, "reaction": a.reaction, "severity": a.severity}


def order_dict(o: LabOrderRef) -> dict:
    return {"id": o.id, "encounter_id": o.encounter_id, "tests": o.tests, "status": o.status, "abnormal": o.abnormal,
            "critical": o.critical, "ordered_at": o.ordered_at.isoformat()}


def rx_dict(r: Prescription) -> dict:
    return {"id": r.id, "encounter_id": r.encounter_id, "patient_id": r.patient_id, "items": r.items, "status": r.status,
            "issued_at": r.issued_at.isoformat()}


async def _encounter(session: AsyncSession, enc_id: str) -> Encounter:
    e = await session.get(Encounter, enc_id)
    if not e:
        raise not_found("Encounter")
    return e


async def full_record(session: AsyncSession, e: Encounter) -> dict:
    vitals = (await session.execute(select(Vitals).where(Vitals.encounter_id == e.id).order_by(Vitals.ts))).scalars().all()
    notes = (await session.execute(select(Note).where(Note.encounter_id == e.id).order_by(Note.ts))).scalars().all()
    orders = (await session.execute(select(LabOrderRef).where(LabOrderRef.encounter_id == e.id))).scalars().all()
    rxs = (await session.execute(select(Prescription).where(Prescription.encounter_id == e.id))).scalars().all()
    allergies = (await session.execute(select(Allergy).where(Allergy.patient_id == e.patient_id))).scalars().all()
    return enc_dict(e) | {"vitals": [vit_dict(v) for v in vitals],
                          "notes": [note_dict(n) for n in notes if not n.superseded],
                          "note_history_count": sum(1 for n in notes if n.superseded),
                          "lab_orders": [order_dict(o) for o in orders], "prescriptions": [rx_dict(r) for r in rxs],
                          "allergies": [allergy_dict(a) for a in allergies]}


router = APIRouter(prefix="/v1", tags=["emr"])


class EncounterIn(BaseModel):
    patient_id: str
    appointment_id: str | None = None
    chief_complaint: str | None = Field(default=None, max_length=300)


@router.post("/encounters", status_code=201)
async def open_encounter(body: EncounterIn, request: Request, session: AsyncSession = Depends(get_session),
                         p: Principal = Depends(require_role(*CLINICAL))):
    e = Encounter(id=nid("E"), patient_id=body.patient_id, appointment_id=body.appointment_id,
                  doctor_id=p.doctor_id, chief_complaint=body.chief_complaint)
    session.add(e)
    await audit(session, p, "create", "encounter", e.id, patient_id=e.patient_id, request=request)
    await session.commit()
    return enc_dict(e)


@router.get("/encounters")
async def list_encounters(request: Request, patient_id: str | None = None, doctor_id: str | None = None,
                          status: str | None = None, admission_id: str | None = None, limit: int = Query(50, le=200),
                          session: AsyncSession = Depends(get_session),
                          p: Principal = Depends(require_role("doctor", "nurse", "service", "administrator"))):
    stmt = select(Encounter)
    if patient_id:
        stmt = stmt.where(Encounter.patient_id == patient_id)
    if doctor_id:
        stmt = stmt.where(Encounter.doctor_id == doctor_id)
    if status:
        stmt = stmt.where(Encounter.status == status)
    if admission_id:
        stmt = stmt.where(Encounter.admission_id == admission_id)
    rows = (await session.execute(stmt.order_by(Encounter.opened_at.desc()).limit(limit))).scalars().all()
    if p.role == "administrator":  # administrators see workload only, not clinical content
        return [{"id": e.id, "status": e.status, "kind": e.kind, "department_id": e.department_id} for e in rows]
    return [enc_dict(e) for e in rows]


@router.get("/encounters/{enc_id}")
async def get_encounter(enc_id: str, request: Request, session: AsyncSession = Depends(get_session),
                        p: Principal = Depends(require_role("doctor", "nurse", "service"))):
    e = await _encounter(session, enc_id)
    await audit(session, p, "read", "encounter", e.id, patient_id=e.patient_id, request=request, commit=True)
    return await full_record(session, e)


class EncounterUpdate(BaseModel):
    chief_complaint: str | None = Field(default=None, max_length=300)
    diagnosis: str | None = Field(default=None, max_length=300)
    plan: str | None = Field(default=None, max_length=4000)


@router.put("/encounters/{enc_id}")
async def update_encounter(enc_id: str, body: EncounterUpdate, request: Request, session: AsyncSession = Depends(get_session),
                           p: Principal = Depends(require_role("doctor"))):
    e = await _encounter(session, enc_id)
    if e.status != "open":
        raise AppError("INVALID_STATE", "Encounter is closed; add an amendment note instead", 409)
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(e, k, v)
    if not e.doctor_id:
        e.doctor_id = p.doctor_id
    await audit(session, p, "update", "encounter", e.id, patient_id=e.patient_id, request=request)
    await session.commit()
    return enc_dict(e)


class VitalsIn(BaseModel):
    bp_systolic: int | None = Field(default=None, ge=40, le=300)
    bp_diastolic: int | None = Field(default=None, ge=20, le=200)
    pulse: int | None = Field(default=None, ge=20, le=250)
    temp_c: float | None = Field(default=None, ge=30, le=45)
    spo2: int | None = Field(default=None, ge=40, le=100)
    resp_rate: int | None = Field(default=None, ge=4, le=80)
    weight_kg: float | None = Field(default=None, ge=0.5, le=400)


@router.post("/encounters/{enc_id}/vitals", status_code=201)
async def add_vitals(enc_id: str, body: VitalsIn, request: Request, session: AsyncSession = Depends(get_session),
                     p: Principal = Depends(require_role(*CLINICAL))):
    e = await _encounter(session, enc_id)
    v = Vitals(encounter_id=e.id, recorded_by=p.sub, **body.model_dump())
    session.add(v)
    await audit(session, p, "create", "vitals", e.id, patient_id=e.patient_id, request=request)
    await session.commit()
    return vit_dict(v)


class NoteIn(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    kind: str = Field(default="clinical", pattern="^(clinical|nursing|triage_ai)$")
    ai_generated: bool = False


@router.post("/encounters/{enc_id}/notes", status_code=201)
async def add_note(enc_id: str, body: NoteIn, request: Request, session: AsyncSession = Depends(get_session),
                   p: Principal = Depends(require_role("doctor", "nurse", "service"))):
    e = await _encounter(session, enc_id)
    note_id = nid("N")
    ai = body.ai_generated or body.kind == "triage_ai" or p.role == "service"
    n = Note(id=note_id, root_id=note_id, encounter_id=e.id, kind=body.kind, text=body.text, ai_generated=ai,
             author=p.sub, author_role=p.role)
    session.add(n)
    await audit(session, p, "create", "note", note_id, patient_id=e.patient_id, request=request)
    await session.commit()
    return note_dict(n)


@router.post("/encounters/{enc_id}/notes/{note_id}/amend", status_code=201)
async def amend_note(enc_id: str, note_id: str, body: NoteIn, request: Request, session: AsyncSession = Depends(get_session),
                     p: Principal = Depends(require_role(*CLINICAL))):
    e = await _encounter(session, enc_id)
    old = await session.get(Note, note_id)
    if not old or old.encounter_id != enc_id or old.superseded:
        raise not_found("Current note version")
    old.superseded = True
    n = Note(id=nid("N"), root_id=old.root_id, version=old.version + 1, encounter_id=e.id, kind=old.kind,
             text=body.text, author=p.sub, author_role=p.role)
    session.add(n)
    await audit(session, p, "update", "note", n.id, patient_id=e.patient_id, purpose="amendment", request=request)
    await session.commit()
    return note_dict(n)


@router.get("/encounters/{enc_id}/notes/{root_id}/history")
async def note_history(enc_id: str, root_id: str, request: Request, session: AsyncSession = Depends(get_session),
                       p: Principal = Depends(require_role(*CLINICAL))):
    rows = (await session.execute(select(Note).where(Note.root_id == root_id, Note.encounter_id == enc_id)
                                  .order_by(Note.version))).scalars().all()
    return [note_dict(n) for n in rows]


class OrderIn(BaseModel):
    tests: list[str] = Field(min_length=1, max_length=15)


@router.post("/encounters/{enc_id}/orders", status_code=201)
async def order_tests(enc_id: str, body: OrderIn, request: Request, session: AsyncSession = Depends(get_session),
                      p: Principal = Depends(require_role("doctor"))):
    e = await _encounter(session, enc_id)
    unknown = [t for t in body.tests if t not in LAB_CODES]
    if unknown:
        raise AppError("VALIDATION_ERROR", f"Unknown test codes: {', '.join(unknown)}", 422)
    o = LabOrderRef(id=nid("LO"), encounter_id=e.id, patient_id=e.patient_id, doctor_id=p.doctor_id or e.doctor_id,
                    tests=body.tests)
    session.add(o)
    await add_event(session, "LabOrdered", {"order_id": o.id, "encounter_id": e.id, "patient_id": e.patient_id,
                                            "doctor_id": o.doctor_id, "tests": body.tests}, patient_id=e.patient_id)
    await audit(session, p, "create", "lab_order", o.id, patient_id=e.patient_id, request=request)
    await session.commit()
    return order_dict(o)


class RxItem(BaseModel):
    drug_id: str
    drug_name: str = Field(max_length=120)
    dose_mg: float = Field(ge=0, le=10000)
    frequency_per_day: int = Field(ge=1, le=8)
    days: int = Field(ge=1, le=180)
    quantity: int | None = Field(default=None, ge=1, le=2000)


class RxIn(BaseModel):
    encounter_id: str
    items: list[RxItem] = Field(min_length=1, max_length=20)


@router.post("/prescriptions", status_code=201)
async def prescribe(body: RxIn, request: Request, session: AsyncSession = Depends(get_session),
                    p: Principal = Depends(require_role("doctor"))):
    e = await _encounter(session, body.encounter_id)
    items = []
    for it in body.items:
        d = it.model_dump()
        d["quantity"] = it.quantity or it.frequency_per_day * it.days
        items.append(d)
    rx = Prescription(id=nid("RX"), encounter_id=e.id, patient_id=e.patient_id, doctor_id=p.doctor_id or e.doctor_id, items=items)
    session.add(rx)
    await add_event(session, "PrescriptionIssued", {"prescription_id": rx.id, "encounter_id": e.id, "patient_id": e.patient_id,
                                                    "doctor_id": rx.doctor_id, "items": items}, patient_id=e.patient_id)
    await audit(session, p, "create", "prescription", rx.id, patient_id=e.patient_id, request=request)
    await session.commit()
    metrics.prescriptions_issued.add(1)
    return rx_dict(rx)


@router.get("/prescriptions/{rx_id}")
async def get_prescription(rx_id: str, request: Request, session: AsyncSession = Depends(get_session),
                           p: Principal = Depends(require_role("doctor", "pharmacist", "nurse", "service"))):
    rx = await session.get(Prescription, rx_id)
    if not rx:
        raise not_found("Prescription")
    await audit(session, p, "read", "prescription", rx.id, patient_id=rx.patient_id, request=request, commit=True)
    return rx_dict(rx)


@router.post("/encounters/{enc_id}/close")
async def close_encounter(enc_id: str, request: Request, session: AsyncSession = Depends(get_session),
                          p: Principal = Depends(require_role("doctor"))):
    e = await _encounter(session, enc_id)
    if e.status == "closed":
        raise AppError("INVALID_STATE", "Encounter already closed", 409)
    e.status, e.closed_at = "closed", utcnow()
    services = [{"code": "CONSULT", "doctor_id": e.doctor_id or p.doctor_id}] if e.kind == "opd" else []
    await add_event(session, "EncounterClosed", {"encounter_id": e.id, "patient_id": e.patient_id,
                                                 "doctor_id": e.doctor_id or p.doctor_id, "kind": e.kind,
                                                 "appointment_id": e.appointment_id, "services": services},
                    patient_id=e.patient_id)
    await audit(session, p, "update", "encounter", e.id, patient_id=e.patient_id, purpose="close", request=request)
    await session.commit()
    return enc_dict(e)


# ------------------------------------------------------------------ allergies and patient views
class AllergyIn(BaseModel):
    substance: str = Field(max_length=80)
    reaction: str = Field(max_length=120)
    severity: str = Field(pattern="^(mild|moderate|severe)$")


@router.get("/emr/patients/{patient_id}/allergies")
async def get_allergies(patient_id: str, request: Request, session: AsyncSession = Depends(get_session),
                        p: Principal = Depends(require_role("doctor", "nurse", "pharmacist", "service", "patient"))):
    ensure_patient_scope(request, p, patient_id)
    rows = (await session.execute(select(Allergy).where(Allergy.patient_id == patient_id))).scalars().all()
    await audit(session, p, "read", "allergies", patient_id, patient_id=patient_id, request=request, commit=True)
    return [allergy_dict(a) for a in rows]


@router.post("/emr/patients/{patient_id}/allergies", status_code=201)
async def add_allergy(patient_id: str, body: AllergyIn, request: Request, session: AsyncSession = Depends(get_session),
                      p: Principal = Depends(require_role(*CLINICAL))):
    a = Allergy(patient_id=patient_id, recorded_by=p.sub, **body.model_dump())
    session.add(a)
    await audit(session, p, "create", "allergy", patient_id, patient_id=patient_id, request=request)
    await session.commit()
    return allergy_dict(a)


@router.get("/emr/patients/{patient_id}/history")
async def patient_history(patient_id: str, request: Request, session: AsyncSession = Depends(get_session),
                          p: Principal = Depends(require_role("doctor", "nurse", "service"))):
    encs = (await session.execute(select(Encounter).where(Encounter.patient_id == patient_id)
                                  .order_by(Encounter.opened_at.desc()).limit(20))).scalars().all()
    allergies = (await session.execute(select(Allergy).where(Allergy.patient_id == patient_id))).scalars().all()
    rxs = (await session.execute(select(Prescription).where(Prescription.patient_id == patient_id)
                                 .order_by(Prescription.issued_at.desc()).limit(20))).scalars().all()
    await audit(session, p, "read", "history", patient_id, patient_id=patient_id, request=request, commit=True)
    return {"patient_id": patient_id, "encounters": [enc_dict(e) for e in encs],
            "allergies": [allergy_dict(a) for a in allergies], "prescriptions": [rx_dict(r) for r in rxs]}


@router.get("/emr/patients/{patient_id}/summary")
async def patient_summary(patient_id: str, request: Request, session: AsyncSession = Depends(get_session),
                          p: Principal = Depends(require_role("patient", "doctor"))):
    """Patient view: only doctor-approved summaries and prescriptions ('R summary (O)')."""
    ensure_patient_scope(request, p, patient_id)
    encs = (await session.execute(select(Encounter).where(Encounter.patient_id == patient_id)
                                  .order_by(Encounter.opened_at.desc()).limit(20))).scalars().all()
    rxs = (await session.execute(select(Prescription).where(Prescription.patient_id == patient_id)
                                 .order_by(Prescription.issued_at.desc()).limit(20))).scalars().all()
    adms = (await session.execute(select(AdmissionRef).where(AdmissionRef.patient_id == patient_id))).scalars().all()
    await audit(session, p, "read", "summary", patient_id, patient_id=patient_id, request=request, commit=True)
    return {"visits": [{"id": e.id, "date": e.opened_at.date().isoformat(), "kind": e.kind, "status": e.status,
                        "summary": e.summary_final if e.summary_status == "approved" else None} for e in encs],
            "prescriptions": [{"id": r.id, "date": r.issued_at.date().isoformat(), "status": r.status,
                               "items": [{"drug_name": i["drug_name"], "dose_mg": i["dose_mg"],
                                          "frequency_per_day": i["frequency_per_day"], "days": i["days"]} for i in r.items]}
                              for r in rxs],
            "discharge_summaries": [{"admission_id": a.admission_id, "summary": a.summary_final}
                                    for a in adms if a.summary_status == "approved"]}


# ------------------------------------------------------------------ AI summary drafts (L2: doctor approves)
class DraftSection(BaseModel):
    heading: str = Field(max_length=80)
    text: str = Field(max_length=4000)
    sources: list[str] = Field(default_factory=list)


class DraftIn(BaseModel):
    sections: list[DraftSection] = Field(min_length=1, max_length=12)


class ApproveIn(BaseModel):
    final_text: str = Field(min_length=1, max_length=12000)


@router.post("/encounters/{enc_id}/summary-draft")
async def save_summary_draft(enc_id: str, body: DraftIn, request: Request, session: AsyncSession = Depends(get_session),
                             p: Principal = Depends(require_role("doctor", "service"))):
    e = await _encounter(session, enc_id)
    if e.summary_status == "approved":
        raise AppError("INVALID_STATE", "Summary already approved", 409)
    e.summary_draft = [s.model_dump() for s in body.sections]
    e.summary_status = "draft"
    await audit(session, p, "create", "summary_draft", e.id, patient_id=e.patient_id, purpose="AI-generated draft", request=request)
    await session.commit()
    return enc_dict(e)


@router.post("/encounters/{enc_id}/summary/approve")
async def approve_summary(enc_id: str, body: ApproveIn, request: Request, session: AsyncSession = Depends(get_session),
                          p: Principal = Depends(require_role("doctor"))):
    e = await _encounter(session, enc_id)
    e.summary_final, e.summary_status, e.summary_approved_by = body.final_text, "approved", p.sub
    await audit(session, p, "approve", "summary", e.id, patient_id=e.patient_id, request=request)
    await session.commit()
    return enc_dict(e)


@router.get("/emr/admissions/{admission_id}/record")
async def admission_record(admission_id: str, request: Request, session: AsyncSession = Depends(get_session),
                           p: Principal = Depends(require_role("doctor", "service"))):
    adm = await session.get(AdmissionRef, admission_id)
    if not adm:
        raise not_found("Admission")
    encs = (await session.execute(select(Encounter).where(Encounter.patient_id == adm.patient_id)
                                  .order_by(Encounter.opened_at))).scalars().all()
    relevant = [e for e in encs if e.admission_id == admission_id or (e.opened_at >= adm.admitted_at - _week())]
    records = [await full_record(session, e) for e in relevant]
    await audit(session, p, "read", "admission_record", admission_id, patient_id=adm.patient_id, request=request, commit=True)
    return {"admission_id": admission_id, "patient_id": adm.patient_id, "bed_id": adm.bed_id,
            "admitted_at": adm.admitted_at.isoformat(), "discharged_at": adm.discharged_at.isoformat() if adm.discharged_at else None,
            "summary_status": adm.summary_status, "summary_draft": adm.summary_draft, "summary_final": adm.summary_final,
            "encounters": records}


def _week():
    from datetime import timedelta
    return timedelta(days=7)


@router.post("/emr/admissions/{admission_id}/summary-draft")
async def save_discharge_draft(admission_id: str, body: DraftIn, request: Request, session: AsyncSession = Depends(get_session),
                               p: Principal = Depends(require_role("doctor", "service"))):
    adm = await session.get(AdmissionRef, admission_id)
    if not adm:
        raise not_found("Admission")
    adm.summary_draft, adm.summary_status = [s.model_dump() for s in body.sections], "draft"
    await audit(session, p, "create", "discharge_summary_draft", admission_id, patient_id=adm.patient_id, request=request)
    await session.commit()
    return {"admission_id": admission_id, "summary_status": adm.summary_status}


@router.post("/emr/admissions/{admission_id}/summary/approve")
async def approve_discharge(admission_id: str, body: ApproveIn, request: Request, session: AsyncSession = Depends(get_session),
                            p: Principal = Depends(require_role("doctor"))):
    adm = await session.get(AdmissionRef, admission_id)
    if not adm:
        raise not_found("Admission")
    adm.summary_final, adm.summary_status, adm.summary_approved_by = body.final_text, "approved", p.sub
    await audit(session, p, "approve", "discharge_summary", admission_id, patient_id=adm.patient_id, request=request)
    await session.commit()
    return {"admission_id": admission_id, "summary_status": "approved"}


@router.get("/emr/admissions")
async def list_admissions(session: AsyncSession = Depends(get_session), p: Principal = Depends(require_role("doctor", "nurse"))):
    rows = (await session.execute(select(AdmissionRef).order_by(AdmissionRef.admitted_at.desc()).limit(50))).scalars().all()
    return [{"admission_id": a.admission_id, "patient_id": a.patient_id, "bed_id": a.bed_id, "admitted_at": a.admitted_at.isoformat(),
             "discharged_at": a.discharged_at.isoformat() if a.discharged_at else None, "summary_status": a.summary_status}
            for a in rows]


@router.get("/emr/stats")
async def stats(session: AsyncSession = Depends(get_session), p: Principal = Depends(require_role("administrator", "service"))):
    open_enc = (await session.execute(select(func.count()).select_from(Encounter).where(Encounter.status == "open"))).scalar_one()
    rx = (await session.execute(select(func.count()).select_from(Prescription))).scalar_one()
    pending = (await session.execute(select(func.count()).select_from(LabOrderRef).where(LabOrderRef.status == "ordered"))).scalar_one()
    return {"open_encounters": open_enc, "prescriptions_total": rx, "lab_orders_pending": pending,
            "source": "emr-service:/v1/emr/stats"}


# ------------------------------------------------------------------ event consumers
async def on_checked_in(session: AsyncSession, env: dict) -> None:
    d = env["data"]
    exists = (await session.execute(select(Encounter).where(Encounter.appointment_id == d["appointment_id"]))).scalars().first()
    if not exists:
        session.add(Encounter(id=nid("E"), patient_id=d["patient_id"], doctor_id=d.get("doctor_id"),
                              department_id=d.get("department_id"), appointment_id=d["appointment_id"]))


async def on_result_ready(session: AsyncSession, env: dict) -> None:
    d = env["data"]
    o = await session.get(LabOrderRef, d.get("emr_order_id") or d["order_id"])
    if o:
        o.status, o.abnormal, o.critical, o.resulted_at = "resulted", bool(d.get("abnormal")), bool(d.get("critical")), utcnow()


async def on_dispensed(session: AsyncSession, env: dict) -> None:
    rx = await session.get(Prescription, env["data"]["prescription_id"])
    if rx:
        rx.status = "dispensed"


async def on_admitted(session: AsyncSession, env: dict) -> None:
    d = env["data"]
    if not await session.get(AdmissionRef, d["admission_id"]):
        session.add(AdmissionRef(admission_id=d["admission_id"], patient_id=d["patient_id"], bed_id=d.get("bed_id")))
        session.add(Encounter(id=nid("E"), patient_id=d["patient_id"], doctor_id=d.get("doctor_id"),
                              admission_id=d["admission_id"], kind="ipd", chief_complaint=d.get("reason")))


async def on_discharged(session: AsyncSession, env: dict) -> None:
    d = env["data"]
    adm = await session.get(AdmissionRef, d["admission_id"])
    if adm:
        adm.discharged_at = utcnow()
    encs = (await session.execute(select(Encounter).where(Encounter.admission_id == d["admission_id"],
                                                          Encounter.status == "open"))).scalars().all()
    for e in encs:
        e.status, e.closed_at = "closed", utcnow()


async def on_registered(session: AsyncSession, env: dict) -> None:
    return None  # record shell is created lazily; kept to show the subscription in the catalogue


app = create_service(SERVICE, [router], seed=seed, title="Clinical Records (EMR) Service",
                     description="Encounters, vitals, notes, allergies, orders, prescriptions, summaries",
                     consumers={"PatientCheckedIn": on_checked_in, "LabResultReady": on_result_ready,
                                "MedicationDispensed": on_dispensed, "PatientAdmitted": on_admitted,
                                "PatientDischarged": on_discharged, "PatientRegistered": on_registered})
