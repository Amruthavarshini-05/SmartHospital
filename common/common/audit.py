"""Append-only audit of every read and write of restricted data (who, what, when, why, from where)."""
from __future__ import annotations

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from .auth import Principal
from .context import get_correlation_id
from .db import AuditLog
from .logging import log_event
from .privacy import patient_ref


async def audit(session: AsyncSession, p: Principal | None, action: str, resource_type: str,
                resource_id: str | None = None, patient_id: str | None = None, purpose: str | None = None,
                outcome: str = "success", request: Request | None = None, commit: bool = False) -> None:
    pref = patient_ref(patient_id)
    ip = request.client.host if request is not None and request.client else None
    session.add(AuditLog(actor=p.sub if p else "system", role=p.role if p else "system", action=action,
                         resource_type=resource_type, resource_id=resource_id, patient_ref=pref,
                         purpose=purpose or (f"{p.role} workflow" if p else "event processing"),
                         outcome=outcome, source_ip=ip, correlation_id=get_correlation_id()))
    log_event("audit.record", audit=True, action=action, resource_type=resource_type, resource_id=resource_id,
              patient_ref=pref, user_role=p.role if p else "system", outcome=outcome)
    if commit:
        await session.commit()
