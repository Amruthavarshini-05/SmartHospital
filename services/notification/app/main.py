"""Notification service: templates, scheduled reminders (24 h and 2 h), mock SMS/email/in-app
providers, delivery status and retries (NOT-1). Sending is idempotent: one dedupe key per message."""
from __future__ import annotations

import asyncio
import os
import random
import uuid
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import String, Text, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from common.app import create_service
from common.auth import Principal, require_role
from common.bus import dumps
from common.config import get_settings
from common.db import Base, FailedWork, get_session, session_factory, utcnow
from common.errors import AppError, not_found
from common.http import ServiceClient, service_token
from common.logging import log_event
from common.privacy import patient_ref

SERVICE = "notification-service"
MAX_ATTEMPTS = 4
MOCK_FAILURE_RATE = float(os.environ.get("MOCK_FAILURE_RATE", "0"))

TEMPLATES = {
    "welcome": ("Welcome to CityCare", "Your patient ID is {patient_id}. You can book appointments online or by chat."),
    "appt_confirmed": ("Appointment confirmed", "Your appointment {appointment_id} is confirmed for {slot}."),
    "appt_reminder_24h": ("Reminder: appointment tomorrow", "Reminder: appointment {appointment_id} at {slot}. Reply to reschedule."),
    "appt_reminder_2h": ("Reminder: appointment in 2 hours", "Your appointment {appointment_id} starts at {slot}. Please arrive 15 minutes early."),
    "appt_rescheduled": ("Appointment rescheduled", "Appointment {appointment_id} moved to {slot}."),
    "appt_cancelled": ("Appointment cancelled", "Appointment {appointment_id} on {slot} has been cancelled."),
    "waitlist_offer": ("A slot is available", "A slot opened on {slot}. Open the portal to book it."),
    "lab_ready_doctor": ("Lab results ready", "Results for order {order_id} are ready{abnormal_text}."),
    "critical_lab_doctor": ("CRITICAL lab value", "CRITICAL value for test {test} on order {order_id}. Please review and acknowledge now."),
    "stock_low": ("Low stock", "Drug {drug_id} is at {level} units (reorder level reached)."),
    "admitted": ("Admission confirmed", "Admission {admission_id} confirmed, bed {bed_id}."),
    "discharged": ("Discharged", "You have been discharged ({admission_id}). Your bill and instructions will follow."),
    "invoice": ("Your bill is ready", "Invoice {invoice_id} for INR {amount} is ready in the portal."),
    "payment": ("Payment received", "We received INR {amount} for invoice {invoice_id}. Thank you."),
    "custom": ("Message from CityCare", "{message}"),
}


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    dedupe_key: Mapped[str] = mapped_column(String(120), unique=True)
    recipient_type: Mapped[str] = mapped_column(String(12))  # patient | doctor | role
    recipient_id: Mapped[str] = mapped_column(String(40), index=True)
    channel: Mapped[str] = mapped_column(String(10))         # sms | email | inapp
    template: Mapped[str] = mapped_column(String(40))
    subject: Mapped[str] = mapped_column(String(120))
    body: Mapped[str] = mapped_column(Text)
    related_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    priority: Mapped[str] = mapped_column(String(10), default="normal")
    scheduled_for: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    status: Mapped[str] = mapped_column(String(12), default="scheduled")  # scheduled | sent | failed | cancelled
    attempts: Mapped[int] = mapped_column(default=0)
    last_error: Mapped[str | None] = mapped_column(String(200), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(nullable=True)
    delivery_ref: Mapped[str | None] = mapped_column(String(40), nullable=True)
    read: Mapped[bool] = mapped_column(default=False)


def n_dict(n: Notification) -> dict:
    return {"id": n.id, "recipient_type": n.recipient_type, "recipient_id": n.recipient_id, "channel": n.channel,
            "template": n.template, "subject": n.subject, "body": n.body, "priority": n.priority, "related_id": n.related_id,
            "scheduled_for": n.scheduled_for.isoformat(), "status": n.status, "attempts": n.attempts,
            "sent_at": n.sent_at.isoformat() if n.sent_at else None, "read": n.read}


def _fmt_slot(s: str | None) -> str:
    try:
        return datetime.fromisoformat(s).strftime("%a %d %b, %I:%M %p")
    except Exception:  # noqa: BLE001
        return s or ""


async def schedule(session: AsyncSession, key: str, recipient_type: str, recipient_id: str, template: str, params: dict,
                   when: datetime | None = None, channel: str = "sms", related_id: str | None = None,
                   priority: str = "normal") -> None:
    if (await session.execute(select(Notification.id).where(Notification.dedupe_key == key))).first():
        return  # idempotent: never schedule the same message twice
    subject, body = TEMPLATES[template]
    session.add(Notification(id=f"N-{uuid.uuid4().hex[:8].upper()}", dedupe_key=key, recipient_type=recipient_type,
                             recipient_id=recipient_id, channel=channel, template=template, subject=subject,
                             body=body.format(**params), related_id=related_id, priority=priority,
                             scheduled_for=when or utcnow()))


# ------------------------------------------------------------------ mock providers
async def mock_send(n: Notification) -> str:
    """Mock SMS/email gateway. MOCK_FAILURE_RATE simulates provider failures to exercise retries."""
    await asyncio.sleep(0.05)
    if random.random() < MOCK_FAILURE_RATE:
        raise RuntimeError("mock provider timeout")
    if n.recipient_type == "patient" and n.channel in ("sms", "email"):
        tok = await service_token.get()
        contact = await ServiceClient(get_settings().PATIENT_URL, "patient-service").get(
            f"/v1/patients/{n.recipient_id}/contact", token=tok)
        destination = contact["phone"] if n.channel == "sms" else contact.get("email")
        if not destination:
            raise RuntimeError("no destination on file")
    return f"MOCK-{uuid.uuid4().hex[:8]}"


async def sender_loop() -> None:
    while True:
        await asyncio.sleep(3)
        try:
            async with session_factory()() as s:
                due = (await s.execute(select(Notification).where(Notification.status == "scheduled",
                                                                  Notification.scheduled_for <= utcnow())
                                       .order_by(Notification.priority.desc(), Notification.scheduled_for).limit(50))).scalars().all()
                for n in due:
                    n.attempts += 1
                    try:
                        n.delivery_ref = await mock_send(n)
                        n.status, n.sent_at = "sent", utcnow()
                        log_event("notification.sent", template=n.template, channel=n.channel,
                                  patient_ref=patient_ref(n.recipient_id) if n.recipient_type == "patient" else None)
                    except Exception as e:  # noqa: BLE001
                        n.last_error = str(e)[:200]
                        if n.attempts >= MAX_ATTEMPTS:
                            n.status = "failed"
                            s.add(FailedWork(kind="failed_notification", payload=dumps({"notification_id": n.id}),
                                             error=n.last_error))
                            log_event("notification.failed", level=40, error_code="NOTIFICATION_FAILED", template=n.template)
                        else:
                            n.scheduled_for = utcnow() + timedelta(seconds=5 * 2 ** n.attempts)
                await s.commit()
        except Exception as e:  # noqa: BLE001
            log_event("notification.loop_error", level=40, error=str(e)[:200])


# ------------------------------------------------------------------ event consumers
async def _patient_channel(pid: str) -> str:
    return "sms"


async def on_registered(session, env):
    d = env["data"]
    await schedule(session, f"{env['event_id']}:welcome", "patient", d["patient_id"], "welcome", d, channel="sms")


async def on_booked(session, env):
    d = env["data"]
    slot = datetime.fromisoformat(d["slot"])
    p = {"appointment_id": d["appointment_id"], "slot": _fmt_slot(d["slot"])}
    await schedule(session, f"{d['appointment_id']}:confirm", "patient", d["patient_id"], "appt_confirmed", p,
                   related_id=d["appointment_id"])
    for tpl, delta in (("appt_reminder_24h", timedelta(hours=24)), ("appt_reminder_2h", timedelta(hours=2))):
        when = slot - delta
        if when > datetime.now():
            await schedule(session, f"{d['appointment_id']}:{d['slot']}:{tpl}", "patient", d["patient_id"], tpl, p,
                           when=when, related_id=d["appointment_id"])


async def _cancel_reminders(session, appointment_id: str) -> None:
    rows = (await session.execute(select(Notification).where(Notification.related_id == appointment_id,
                                                             Notification.status == "scheduled",
                                                             Notification.template.like("appt_reminder%")))).scalars().all()
    for n in rows:
        n.status = "cancelled"


async def on_rescheduled(session, env):
    d = env["data"]
    await _cancel_reminders(session, d["appointment_id"])
    await schedule(session, f"{env['event_id']}:resched", "patient", d["patient_id"], "appt_rescheduled",
                   {"appointment_id": d["appointment_id"], "slot": _fmt_slot(d["slot"])}, related_id=d["appointment_id"])
    await on_booked(session, {"event_id": env["event_id"], "data": d})


async def on_cancelled(session, env):
    d = env["data"]
    await _cancel_reminders(session, d["appointment_id"])
    await schedule(session, f"{env['event_id']}:cancel", "patient", d["patient_id"], "appt_cancelled",
                   {"appointment_id": d["appointment_id"], "slot": _fmt_slot(d.get("slot"))}, related_id=d["appointment_id"])
    if d.get("offered_to_patient_id"):
        await schedule(session, f"{env['event_id']}:offer", "patient", d["offered_to_patient_id"], "waitlist_offer",
                       {"slot": _fmt_slot(d.get("slot"))})


async def on_lab_ready(session, env):
    d = env["data"]
    if d.get("doctor_id"):
        await schedule(session, f"{env['event_id']}:labready", "doctor", d["doctor_id"], "lab_ready_doctor",
                       {"order_id": d["order_id"], "abnormal_text": " (abnormal values flagged)" if d.get("abnormal") else ""},
                       channel="inapp", related_id=d["order_id"])


async def on_critical(session, env):
    d = env["data"]
    if d.get("doctor_id"):
        await schedule(session, f"{env['event_id']}:critical", "doctor", d["doctor_id"], "critical_lab_doctor",
                       {"order_id": d["order_id"], "test": d["test"]}, channel="inapp", related_id=d["order_id"], priority="urgent")


async def on_stock_low(session, env):
    d = env["data"]
    await schedule(session, f"{env['event_id']}:stock", "role", "pharmacist", "stock_low", d, channel="inapp")


async def on_admitted(session, env):
    d = env["data"]
    await schedule(session, f"{env['event_id']}:adm", "patient", d["patient_id"], "admitted", d, related_id=d["admission_id"])


async def on_discharged(session, env):
    d = env["data"]
    await schedule(session, f"{env['event_id']}:dis", "patient", d["patient_id"], "discharged", d, related_id=d["admission_id"])


async def on_invoice(session, env):
    d = env["data"]
    await schedule(session, f"{env['event_id']}:inv", "patient", d["patient_id"], "invoice",
                   {"invoice_id": d["invoice_id"], "amount": f"{d['amount']:,.2f}"}, channel="email", related_id=d["invoice_id"])


async def on_payment(session, env):
    d = env["data"]
    await schedule(session, f"{env['event_id']}:pay", "patient", d["patient_id"], "payment",
                   {"invoice_id": d["invoice_id"], "amount": f"{d['amount']:,.2f}"}, channel="email", related_id=d["invoice_id"])


# ------------------------------------------------------------------ API
router = APIRouter(prefix="/v1/notifications", tags=["notifications"])


class NotifyIn(BaseModel):
    recipient_type: str = Field(pattern="^(patient|doctor|role)$")
    recipient_id: str
    message: str = Field(min_length=1, max_length=500)
    channel: str = Field(default="inapp", pattern="^(sms|email|inapp)$")
    priority: str = Field(default="normal", pattern="^(normal|urgent)$")
    related_id: str | None = None
    dedupe_key: str | None = Field(default=None, max_length=100)


@router.post("", status_code=201)
async def create(body: NotifyIn, session: AsyncSession = Depends(get_session),
                 p: Principal = Depends(require_role("service", "receptionist", "doctor", "nurse", "administrator"))):
    key = body.dedupe_key or f"manual:{uuid.uuid4().hex}"
    await schedule(session, key, body.recipient_type, body.recipient_id, "custom", {"message": body.message},
                   channel=body.channel, related_id=body.related_id, priority=body.priority)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
    n = (await session.execute(select(Notification).where(Notification.dedupe_key == key))).scalar_one()
    return n_dict(n)


@router.get("")
async def list_notifications(request: Request, recipient_id: str | None = None, status: str | None = None,
                             limit: int = Query(50, le=200), session: AsyncSession = Depends(get_session),
                             p: Principal = Depends(require_role("patient", "doctor", "pharmacist", "administrator", "receptionist", "service"))):
    if p.role == "patient":
        recipient_id = p.patient_id
    elif p.role == "doctor":
        recipient_id = p.doctor_id
    elif p.role == "pharmacist":
        recipient_id = "pharmacist"
    stmt = select(Notification)
    if recipient_id:
        stmt = stmt.where(Notification.recipient_id == recipient_id)
    if status:
        stmt = stmt.where(Notification.status.in_(status.split(",")))
    rows = (await session.execute(stmt.order_by(Notification.scheduled_for.desc()).limit(limit))).scalars().all()
    return [n_dict(n) for n in rows]


@router.get("/stats")
async def stats(session: AsyncSession = Depends(get_session), p: Principal = Depends(require_role("administrator", "service"))):
    rows = (await session.execute(select(Notification.status, func.count()).group_by(Notification.status))).all()
    return {"by_status": {s: n for s, n in rows}, "source": "notification-service:/v1/notifications/stats"}


@router.get("/{notification_id}")
async def get_notification(notification_id: str, session: AsyncSession = Depends(get_session),
                           p: Principal = Depends(require_role("patient", "doctor", "administrator", "service"))):
    n = await session.get(Notification, notification_id)
    if not n:
        raise not_found("Notification")
    if (p.role == "patient" and n.recipient_id != p.patient_id) or (p.role == "doctor" and n.recipient_id != p.doctor_id):
        raise AppError("AUTH_FORBIDDEN", "Not your notification", 403)
    return n_dict(n)


@router.post("/{notification_id}/read")
async def mark_read(notification_id: str, session: AsyncSession = Depends(get_session),
                    p: Principal = Depends(require_role("patient", "doctor", "pharmacist"))):
    n = await session.get(Notification, notification_id)
    if not n:
        raise not_found("Notification")
    n.read = True
    await session.commit()
    return {"id": n.id, "read": True}


app = create_service(SERVICE, [router], background=[sender_loop], title="Notification Service",
                     description="Templates, reminders, mock SMS/email/in-app delivery with retries", publishes=False,
                     consumers={"PatientRegistered": on_registered, "AppointmentBooked": on_booked,
                                "AppointmentRescheduled": on_rescheduled, "AppointmentCancelled": on_cancelled,
                                "LabResultReady": on_lab_ready, "CriticalLabValueDetected": on_critical,
                                "StockBelowReorderLevel": on_stock_low, "PatientAdmitted": on_admitted,
                                "PatientDischarged": on_discharged, "InvoiceGenerated": on_invoice,
                                "PaymentReceived": on_payment})
