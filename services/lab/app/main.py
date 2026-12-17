"""Lab service: orders, sample tracking, results with reference ranges, abnormal and critical flags (LAB-1, AG-4)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import JSON, String, Text, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from common import metrics
from common.app import create_service
from common.audit import audit
from common.auth import Principal, ensure_patient_scope, require_role
from common.config import get_settings
from common.db import Base, get_session, session_factory, utcnow
from common.errors import AppError, not_found
from common.events import add_event
from common.logging import log_event
from common.synthetic import LAB_TESTS

SERVICE = "lab-service"


class RefRange(Base):
    __tablename__ = "reference_ranges"
    code: Mapped[str] = mapped_column(String(10), primary_key=True)
    name: Mapped[str] = mapped_column(String(60))
    unit: Mapped[str] = mapped_column(String(20))
    low: Mapped[float]
    high: Mapped[float]
    critical_low: Mapped[float]
    critical_high: Mapped[float]
    price: Mapped[float]
    test_group: Mapped[str] = mapped_column(String(20))


class LabOrder(Base):
    __tablename__ = "orders"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)  # same id as the EMR order (reference)
    encounter_id: Mapped[str] = mapped_column(String(20))
    patient_id: Mapped[str] = mapped_column(String(20), index=True)
    doctor_id: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    tests: Mapped[list] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(12), default="ordered")  # ordered | collected | resulted
    ordered_at: Mapped[datetime] = mapped_column(default=utcnow)
    collected_at: Mapped[datetime | None] = mapped_column(nullable=True)
    resulted_at: Mapped[datetime | None] = mapped_column(nullable=True)
    explanation_status: Mapped[str] = mapped_column(String(10), default="none")  # none | draft | released
    explanation_draft: Mapped[str | None] = mapped_column(Text, nullable=True)
    explanation_final: Mapped[str | None] = mapped_column(Text, nullable=True)


class Result(Base):
    __tablename__ = "results"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(String(20), index=True)
    test: Mapped[str] = mapped_column(String(10))
    value: Mapped[float]
    unit: Mapped[str] = mapped_column(String(20))
    flag: Mapped[str] = mapped_column(String(14))  # normal | low | high | critical_low | critical_high
    entered_by: Mapped[str] = mapped_column(String(80))
    entered_at: Mapped[datetime] = mapped_column(default=utcnow)


class CriticalAlert(Base):
    __tablename__ = "critical_alerts"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(String(20), index=True)
    patient_id: Mapped[str] = mapped_column(String(20))
    doctor_id: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    test: Mapped[str] = mapped_column(String(10))
    value: Mapped[float]
    status: Mapped[str] = mapped_column(String(14), default="open")  # open | sent | acknowledged | late
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(nullable=True)
    acknowledged_by: Mapped[str | None] = mapped_column(String(80), nullable=True)


def flag_value(r: RefRange, value: float) -> str:
    """Reference-range flagging (unit-tested)."""
    if value <= r.critical_low:
        return "critical_low"
    if value >= r.critical_high:
        return "critical_high"
    if value < r.low:
        return "low"
    if value > r.high:
        return "high"
    return "normal"


async def seed() -> None:
    async with session_factory()() as s:
        if (await s.execute(select(func.count()).select_from(RefRange))).scalar_one() > 0:
            return
        for code, name, unit, lo, hi, clo, chi, price, grp in LAB_TESTS:
            s.add(RefRange(code=code, name=name, unit=unit, low=lo, high=hi, critical_low=clo, critical_high=chi,
                           price=price, test_group=grp))
        await s.commit()


def order_dict(o: LabOrder, results: list[Result] | None = None, ranges: dict | None = None, patient_view=False) -> dict:
    d = {"id": o.id, "encounter_id": o.encounter_id, "patient_id": o.patient_id, "doctor_id": o.doctor_id, "tests": o.tests,
         "status": o.status, "ordered_at": o.ordered_at.isoformat(),
         "resulted_at": o.resulted_at.isoformat() if o.resulted_at else None,
         "explanation_status": o.explanation_status}
    if patient_view:
        d["explanation"] = o.explanation_final
    else:
        d["explanation_draft"], d["explanation_final"] = o.explanation_draft, o.explanation_final
    if results is not None:
        d["results"] = [{"test": r.test, "name": ranges[r.test].name if ranges else r.test, "value": r.value, "unit": r.unit,
                         "flag": r.flag, "range": f"{ranges[r.test].low}-{ranges[r.test].high}" if ranges else None}
                        for r in results]
    return d


async def _ranges(session) -> dict[str, RefRange]:
    return {r.code: r for r in (await session.execute(select(RefRange))).scalars().all()}


router = APIRouter(prefix="/v1/lab", tags=["lab"])
STAFF_READ = ("lab_technician", "doctor", "nurse", "service")


@router.get("/reference-ranges")
async def reference_ranges(session: AsyncSession = Depends(get_session),
                           p: Principal = Depends(require_role(*STAFF_READ, "pharmacist", "patient"))):
    return [{"code": r.code, "name": r.name, "unit": r.unit, "low": r.low, "high": r.high, "critical_low": r.critical_low,
             "critical_high": r.critical_high, "price": r.price, "group": r.test_group}
            for r in (await _ranges(session)).values()]


@router.get("/orders")
async def list_orders(status: str | None = None, patient_id: str | None = None, doctor_id: str | None = None,
                      limit: int = Query(50, le=200), session: AsyncSession = Depends(get_session),
                      p: Principal = Depends(require_role(*STAFF_READ))):
    stmt = select(LabOrder)
    if status:
        stmt = stmt.where(LabOrder.status.in_(status.split(",")))
    if patient_id:
        stmt = stmt.where(LabOrder.patient_id == patient_id)
    if doctor_id:
        stmt = stmt.where(LabOrder.doctor_id == doctor_id)
    rows = (await session.execute(stmt.order_by(LabOrder.ordered_at.desc()).limit(limit))).scalars().all()
    return [order_dict(o) for o in rows]


@router.get("/orders/{order_id}")
async def get_order(order_id: str, request: Request, session: AsyncSession = Depends(get_session),
                    p: Principal = Depends(require_role(*STAFF_READ))):
    o = await session.get(LabOrder, order_id)
    if not o:
        raise not_found("Lab order")
    results = (await session.execute(select(Result).where(Result.order_id == o.id))).scalars().all()
    await audit(session, p, "read", "lab_result", o.id, patient_id=o.patient_id, request=request, commit=True)
    return order_dict(o, results, await _ranges(session))


@router.post("/orders/{order_id}/collect")
async def collect(order_id: str, request: Request, session: AsyncSession = Depends(get_session),
                  p: Principal = Depends(require_role("lab_technician", "nurse"))):
    o = await session.get(LabOrder, order_id)
    if not o:
        raise not_found("Lab order")
    if o.status != "ordered":
        raise AppError("INVALID_STATE", f"Order is {o.status}", 409)
    o.status, o.collected_at = "collected", utcnow()
    await session.commit()
    return order_dict(o)


class ResultItem(BaseModel):
    test: str
    value: float = Field(ge=-1000, le=100000)


class ResultsIn(BaseModel):
    results: list[ResultItem] = Field(min_length=1, max_length=20)


@router.post("/orders/{order_id}/results")
async def enter_results(order_id: str, body: ResultsIn, request: Request, session: AsyncSession = Depends(get_session),
                        p: Principal = Depends(require_role("lab_technician"))):
    o = await session.get(LabOrder, order_id)
    if not o:
        raise not_found("Lab order")
    if o.status == "resulted":
        raise AppError("INVALID_STATE", "Results already entered", 409)
    ranges = await _ranges(session)
    flagged, criticals = [], []
    for item in body.results:
        if item.test not in o.tests or item.test not in ranges:
            raise AppError("VALIDATION_ERROR", f"Test {item.test} is not part of this order", 422)
        r = ranges[item.test]
        flag = flag_value(r, item.value)
        session.add(Result(order_id=o.id, test=item.test, value=item.value, unit=r.unit, flag=flag, entered_by=p.sub))
        flagged.append({"test": item.test, "flag": flag})
        if flag.startswith("critical"):
            alert = CriticalAlert(order_id=o.id, patient_id=o.patient_id, doctor_id=o.doctor_id, test=item.test, value=item.value)
            session.add(alert)
            criticals.append(item)
    o.status, o.resulted_at = "resulted", utcnow()
    abnormal = any(f["flag"] != "normal" for f in flagged)
    await add_event(session, "LabResultReady", {"order_id": o.id, "emr_order_id": o.id, "patient_id": o.patient_id,
                                                "doctor_id": o.doctor_id, "encounter_id": o.encounter_id,
                                                "result_ref": f"lab:{o.id}", "abnormal": abnormal,
                                                "critical": bool(criticals), "tests": o.tests,
                                                "flags": flagged}, patient_id=o.patient_id)
    await session.flush()
    for c in criticals:
        # value is carried as a reference-flag only in telemetry; the event lets the agent fetch it via the API
        await add_event(session, "CriticalLabValueDetected", {"order_id": o.id, "test": c.test, "patient_id": o.patient_id,
                                                              "doctor_id": o.doctor_id, "value_ref": f"lab:{o.id}:{c.test}"},
                        patient_id=o.patient_id)
    await audit(session, p, "create", "lab_result", o.id, patient_id=o.patient_id, request=request)
    await session.commit()
    for t in o.tests:
        metrics.lab_turnaround_ms.record((o.resulted_at - o.ordered_at).total_seconds() * 1000,
                                         {"test_group": ranges[t].test_group})
    log_event("lab.results_entered", order_id=o.id, abnormal=abnormal, critical_count=len(criticals))
    results = (await session.execute(select(Result).where(Result.order_id == o.id))).scalars().all()
    return order_dict(o, results, ranges) | {"critical_alerts": len(criticals)}


@router.get("/results")
async def patient_results(request: Request, patient_id: str, session: AsyncSession = Depends(get_session),
                          p: Principal = Depends(require_role("patient", "doctor", "nurse", "service"))):
    ensure_patient_scope(request, p, patient_id)
    orders = (await session.execute(select(LabOrder).where(LabOrder.patient_id == patient_id)
                                    .order_by(LabOrder.ordered_at.desc()).limit(30))).scalars().all()
    ranges = await _ranges(session)
    out = []
    for o in orders:
        if p.role == "patient" and o.explanation_status != "released":
            out.append(order_dict(o, None, None, patient_view=True) | {"results": None, "note": "Awaiting doctor review"})
            continue
        results = (await session.execute(select(Result).where(Result.order_id == o.id))).scalars().all()
        out.append(order_dict(o, results, ranges, patient_view=p.role == "patient"))
    await audit(session, p, "read", "lab_results", patient_id, patient_id=patient_id, request=request, commit=True)
    return out


@router.get("/critical-alerts")
async def list_alerts(doctor_id: str | None = None, status: str | None = None, session: AsyncSession = Depends(get_session),
                      p: Principal = Depends(require_role("doctor", "lab_technician", "service", "administrator"))):
    stmt = select(CriticalAlert)
    if p.role == "doctor" and not doctor_id:
        doctor_id = p.doctor_id
    if doctor_id:
        stmt = stmt.where(CriticalAlert.doctor_id == doctor_id)
    if status:
        stmt = stmt.where(CriticalAlert.status.in_(status.split(",")))
    rows = (await session.execute(stmt.order_by(CriticalAlert.created_at.desc()).limit(100))).scalars().all()
    ranges = await _ranges(session)
    return [{"id": a.id, "order_id": a.order_id, "patient_id": a.patient_id, "doctor_id": a.doctor_id, "test": a.test,
             "test_name": ranges[a.test].name if a.test in ranges else a.test,
             "value": a.value if p.role != "administrator" else None, "unit": ranges[a.test].unit if a.test in ranges else "",
             "status": a.status, "created_at": a.created_at.isoformat(),
             "acknowledged_at": a.acknowledged_at.isoformat() if a.acknowledged_at else None} for a in rows]


@router.post("/critical-alerts/{alert_id}/sent")
async def mark_sent(alert_id: int, session: AsyncSession = Depends(get_session),
                    p: Principal = Depends(require_role("service"))):
    a = await session.get(CriticalAlert, alert_id)
    if not a:
        raise not_found("Alert")
    if a.status == "open":
        a.status, a.sent_at = "sent", utcnow()
        metrics.lab_critical_alerts.add(1, {"status": "sent"})
    await session.commit()
    return {"id": a.id, "status": a.status}


@router.post("/critical-alerts/{alert_id}/ack")
async def acknowledge(alert_id: int, request: Request, session: AsyncSession = Depends(get_session),
                      p: Principal = Depends(require_role("doctor"))):
    a = await session.get(CriticalAlert, alert_id)
    if not a:
        raise not_found("Alert")
    if a.status == "acknowledged":
        return {"id": a.id, "status": a.status}
    a.status, a.acknowledged_at, a.acknowledged_by = "acknowledged", utcnow(), p.sub
    secs = (a.acknowledged_at - a.created_at).total_seconds()
    metrics.lab_critical_alerts.add(1, {"status": "acknowledged"})
    await audit(session, p, "approve", "critical_alert", str(a.id), patient_id=a.patient_id, purpose="acknowledge", request=request)
    await session.commit()
    log_event("lab.critical_acknowledged", alert_id=a.id, seconds_to_ack=round(secs, 1),
              within_target=secs <= get_settings().CRITICAL_ACK_TARGET_SEC)
    return {"id": a.id, "status": a.status, "seconds_to_ack": round(secs, 1)}


class ExplanationIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


@router.post("/orders/{order_id}/explanation")
async def save_explanation_draft(order_id: str, body: ExplanationIn, request: Request, session: AsyncSession = Depends(get_session),
                                 p: Principal = Depends(require_role("service", "doctor"))):
    o = await session.get(LabOrder, order_id)
    if not o:
        raise not_found("Lab order")
    o.explanation_draft, o.explanation_status = body.text, "draft"
    await audit(session, p, "create", "result_explanation_draft", o.id, patient_id=o.patient_id, request=request)
    await session.commit()
    return order_dict(o)


@router.post("/orders/{order_id}/explanation/release")
async def release_explanation(order_id: str, body: ExplanationIn, request: Request, session: AsyncSession = Depends(get_session),
                              p: Principal = Depends(require_role("doctor"))):
    o = await session.get(LabOrder, order_id)
    if not o:
        raise not_found("Lab order")
    o.explanation_final, o.explanation_status = body.text, "released"
    await audit(session, p, "approve", "result_explanation", o.id, patient_id=o.patient_id, purpose="release to patient",
                request=request)
    await session.commit()
    return order_dict(o)


@router.get("/stats")
async def stats(session: AsyncSession = Depends(get_session), p: Principal = Depends(require_role("administrator", "service"))):
    pending = (await session.execute(select(func.count()).select_from(LabOrder).where(LabOrder.status != "resulted"))).scalar_one()
    since = utcnow() - timedelta(hours=24)
    done = (await session.execute(select(LabOrder).where(LabOrder.resulted_at >= since))).scalars().all()
    tat = [(o.resulted_at - o.ordered_at).total_seconds() / 60 for o in done]
    alerts = (await session.execute(select(CriticalAlert.status, func.count()).where(CriticalAlert.created_at >= since)
                                    .group_by(CriticalAlert.status))).all()
    return {"pending_orders": pending, "resulted_24h": len(done),
            "avg_turnaround_min": round(sum(tat) / len(tat), 1) if tat else None,
            "critical_alerts_24h": {s: n for s, n in alerts}, "source": "lab-service:/v1/lab/stats"}


async def late_alert_job() -> None:
    """Critical alerts not acknowledged within the target become 'late' (alert: Critical lab alert late)."""
    target = get_settings().CRITICAL_ACK_TARGET_SEC
    while True:
        await asyncio.sleep(15)
        try:
            async with session_factory()() as s:
                cutoff = utcnow() - timedelta(seconds=target)
                rows = (await s.execute(select(CriticalAlert).where(CriticalAlert.status.in_(("open", "sent")),
                                                                    CriticalAlert.created_at < cutoff))).scalars().all()
                for a in rows:
                    a.status = "late"
                    metrics.lab_critical_alerts.add(1, {"status": "late"})
                    log_event("lab.critical_alert_late", level=40, error_code="CRITICAL_ALERT_LATE", alert_id=a.id)
                await s.commit()
        except Exception as e:  # noqa: BLE001
            log_event("lab.late_job_error", level=40, error=str(e)[:200])


async def on_lab_ordered(session: AsyncSession, env: dict) -> None:
    d = env["data"]
    if not await session.get(LabOrder, d["order_id"]):
        session.add(LabOrder(id=d["order_id"], encounter_id=d["encounter_id"], patient_id=d["patient_id"],
                             doctor_id=d.get("doctor_id"), tests=d["tests"]))


app = create_service(SERVICE, [router], seed=seed, background=[late_alert_job],
                     consumers={"LabOrdered": on_lab_ordered}, title="Lab Service",
                     description="Lab orders, results, reference ranges and critical values")
