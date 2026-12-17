"""Orchestrator storage: approval queue (human-in-the-loop) and consented long-term preferences."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from common.db import Base, utcnow


class Approval(Base):
    __tablename__ = "approvals"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    thread_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    agent: Mapped[str] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(40))              # encounter_summary | discharge_summary | lab_explanation | claim_submission | escalation
    role: Mapped[str] = mapped_column(String(30), index=True)   # role that must decide
    target_doctor_id: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    patient_id: Mapped[str | None] = mapped_column(String(20), nullable=True)
    title: Mapped[str] = mapped_column(String(200))
    summary: Mapped[str] = mapped_column(String(500), default="")
    draft: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(12), default="pending", index=True)  # pending | approved | rejected | expired
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    expires_at: Mapped[datetime]
    decided_at: Mapped[datetime | None] = mapped_column(nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    decision_note: Mapped[str | None] = mapped_column(String(400), nullable=True)
    final_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class Preference(Base):
    """Long-term memory: only non-clinical preferences, only with consent (section 5.2)."""
    __tablename__ = "preferences"
    user: Mapped[str] = mapped_column(String(80), primary_key=True)
    key: Mapped[str] = mapped_column(String(40), primary_key=True)   # language | reminder_channel | preferred_department | preferred_time
    value: Mapped[str] = mapped_column(String(80))
    consent: Mapped[bool] = mapped_column(default=False)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)


def approval_dict(a: Approval) -> dict:
    return {"id": a.id, "agent": a.agent, "kind": a.kind, "role": a.role, "target_doctor_id": a.target_doctor_id,
            "patient_id": a.patient_id, "title": a.title, "summary": a.summary, "draft": a.draft, "payload": a.payload,
            "status": a.status, "created_at": a.created_at.isoformat(), "expires_at": a.expires_at.isoformat(),
            "decided_at": a.decided_at.isoformat() if a.decided_at else None, "decided_by": a.decided_by,
            "decision_note": a.decision_note, "final_text": a.final_text, "result": a.result, "ai_generated": True}
